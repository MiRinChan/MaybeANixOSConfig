"""Drive control plane. Only the local process can access the rclone configuration."""
import configparser
import datetime as dt
import hashlib
import http.client as client
import json
from pathlib import Path
import random
import re
import subprocess as sp
import threading
import time
import urllib.error
import urllib.parse
import urllib.request

API = "https://www.googleapis.com"
MIB = 1 << 20
GIB = 1 << 30


def digest(path):
    with path.open("rb") as f:
        return hashlib.file_digest(f, "sha256").hexdigest()


def check(ok, message):
    if not ok:
        raise RuntimeError(message)


def command(*args):
    for attempt in range(4):
        try:
            return sp.check_output(args, text=True).strip()
        except sp.CalledProcessError:
            if attempt == 3:
                raise
            time.sleep(2**attempt)


class Retry(Exception):
    pass


class Expired(Exception):
    pass


class NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, *args):
        return None


def http(url, method="GET", data=None, headers=None):
    # Upload session URIs and bearer tokens must never be logged.
    check(urllib.parse.urlsplit(url).netloc in ('www.googleapis.com', 'iamcredentials.googleapis.com') and
          url.startswith('https://'), "Unexpected Drive endpoint")
    req = urllib.request.Request(url, method=method, data=data, headers=headers or {})
    try:
        with urllib.request.build_opener(NoRedirect).open(req, timeout=120) as resp:
            return resp.status, resp.headers, resp.read()
    except urllib.error.HTTPError as exc:
        if exc.code == 308:
            return 308, exc.headers, b""
        if exc.code in (404, 410, 401):
            raise Expired() from None
        if exc.code in (403, 429, 408) or exc.code >= 500:
            raise Retry(exc.code, exc.headers.get("Retry-After", "0")) from None
        raise RuntimeError(f"Drive HTTP {exc.code}") from None
    except (OSError, EOFError, client.HTTPException):
        raise Retry(0, "0") from None


class Window:
    def __init__(self, workers=8):
        self.maximum = self.limit = workers
        self.active = self.good = self.retries = 0
        self.cv = threading.Condition()
        self.until = 0

    def call(self, fn, *args):
        for attempt in range(14):
            with self.cv:
                while self.active >= self.limit or self.until > time.monotonic():
                    self.cv.wait(timeout=1)
                self.active += 1
            try:
                result = fn(*args)
                with self.cv:
                    self.good += 1
                    if self.good >= 16:
                        self.limit = min(self.maximum, self.limit + 1)
                        self.good = 0
                return result
            except Retry as exc:
                if attempt == 13:
                    raise
                with self.cv:
                    self.retries += 1
                    self.good = 0
                    if exc.args[0] in (403,429,503):
                        self.limit = max(1, self.limit // 2)
                    delay = int(exc.args[1]) if str(exc.args[1]).isdigit() else 0
                    self.until = max(self.until, time.monotonic() +
                                     max(delay, min(64 if exc.args[0] else 4, 2**attempt)) + random.random())
            finally:
                with self.cv:
                    self.active -= 1
                    self.cv.notify_all()


class Drive:
    def __init__(self, base):
        check(re.fullmatch(r'gdrive:gce-build/cef/[a-zA-Z0-9_-]+/v2', base), "Bad namespace")
        self.base = base
        self.mu = threading.Lock()
        self.token = None
        self.until = 0
        self.folders = {}
        for kind in ('objects', 'manifests', 'artifacts'):
            folder = base + '/' + kind
            sp.run(['rclone', 'mkdir', folder], check=True)
        rows = json.loads(command("rclone", "lsjson", base, "--dirs-only"))
        for x in rows:
            check(x["Name"] not in self.folders, "Duplicate folders")
            self.folders[x["Name"]] = x["ID"]

    def access(self):
        with self.mu:
            if time.time() + 120 >= self.until:
                command('rclone', 'about', 'gdrive:', '--json')
                cfg = configparser.RawConfigParser()
                cfg.read(command("rclone", "config", "file").splitlines()[-1])
                token = json.loads(cfg['gdrive']['token'])
                self.token = token['access_token']
                self.until = dt.datetime.fromisoformat(token['expiry']).timestamp()
            return self.token

    def index(self, kind):
        rows = json.loads(command('rclone', 'lsjson', self.base + '/' + kind,
                                  '--files-only', '--hash', '--hash-type', 'SHA-256'))
        files = {}
        for x in rows:
            name = x['Name']
            check(name not in files, "Duplicate Drive filename")
            files[name] = dict(id=x['ID'], size=x['Size'], sha=x['Hashes']['sha256'],
                               modified=x['ModTime'])
        return files

    def completed(self, kind, name, size, sha):
        existing = self.index(kind).get(name)
        if not existing:
            return False
        check(existing['sha'] == sha and existing['size'] == size, 'Object name conflict')
        return True

    def session(self, kind, name, size):
        payload = json.dumps(dict(name=name, parents=[self.folders[kind]])).encode()
        _, headers, _ = http(API + "/upload/drive/v3/files?uploadType=resumable&fields=id,size,sha256Checksum",
                             "POST", payload, {"Authorization": "Bearer " + self.access(),
                             "Content-Type": "application/json; charset=UTF-8",
                             "X-Upload-Content-Length": str(size),
                             "X-Upload-Content-Type": "application/octet-stream"})
        return headers['Location']


def send(path, sha, kind, name, session, state, window, chunk=8*MIB, on_chunk=None):
    size = path.stat().st_size
    check(size > 0, "Refusing empty object")
    record = state / (kind + '-' + name + '.session')
    url = record.read_text() if record.exists() else None
    for _ in range(3):
        if not url:
            url = window.call(session, kind, name, size)
            if url is None:  # confirmed complete after losing the final reply
                return
            temp = record.with_suffix('.tmp')
            temp.write_text(url)
            temp.chmod(0o600)
            temp.replace(record)
        offset = None
        with path.open('rb') as f:
            def step():
                nonlocal offset
                if offset is None:
                    data, span = b'', f'bytes */{size}'
                else:
                    f.seek(offset)
                    data = f.read(chunk)
                    span = f'bytes {offset}-{offset+len(data)-1}/{size}'
                offset = None  # probe after an interrupted PUT
                code, headers, body = http(url, 'PUT', data, {'Content-Range': span,
                                                        'Content-Type': 'application/octet-stream'})
                if code == 308:
                    offset = int(headers['Range'].split('-')[-1]) + 1 if 'Range' in headers else 0
                    check(offset < size, "Bad upload offset")
                    if on_chunk and data:
                        on_chunk(offset)
                    return False
                meta = json.loads(body)
                check(meta['sha256Checksum'] == sha and int(meta['size']) == size, "Drive SHA-256 mismatch")
                record.unlink(missing_ok=True)
                return True
            try:
                while not window.call(step):
                    pass
                return
            except Expired:
                owner = getattr(session, '__self__', None)
                if isinstance(owner, Drive) and owner.completed(kind, name, size, sha):
                    record.unlink(missing_ok=True)
                    return
                url = None
                record.unlink(missing_ok=True)
    raise RuntimeError("Session expired repeatedly")


def fetch(info, path, token, window):
    if path.exists() and digest(path) == info['sha']:
        return
    part = path.with_suffix('.partial')
    def step():
        pos = part.stat().st_size if part.exists() else 0
        end = min(info['size'], pos + 8*MIB)
        code, headers, data = http(API + '/drive/v3/files/' + info['id'] + '?alt=media',
            headers={'Authorization': 'Bearer ' + token(), 'Range': f'bytes={pos}-{end-1}'})
        check((code == 206 and headers['Content-Range'].startswith(f'bytes {pos}-')) or
              (code == 200 and pos == 0), "Range refused")
        check(len(data) == end-pos, "Short read")
        with part.open('ab') as f:
            f.write(data)
    while not part.exists() or part.stat().st_size < info['size']:
        window.call(step)
    if digest(part) != info['sha']:
        part.unlink()
        raise RuntimeError('Download SHA-256 mismatch')
    part.replace(path)
