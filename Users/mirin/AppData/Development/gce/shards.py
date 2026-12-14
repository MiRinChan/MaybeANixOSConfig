"""Stable ccache hash ranges and immutable, verified Drive snapshots."""
import argparse
from concurrent.futures import ThreadPoolExecutor
import datetime as dt
import fcntl
import hashlib
import json
import os
from pathlib import Path
import re
import shutil
import tarfile
import time

from drive import Drive, GIB, Window, check, command, digest, fetch, send

NAME = re.compile(r'[0-9a-f]{64}')
VERSION = re.compile(r'[0-9]{19}-([0-9a-f]{64})\.json')
KEY = re.compile(r'(?:[0-9a-f]/){1,8}[a-z0-9]{10,80}[RM]')
FORMAT = 2


def encode(value):
    return json.dumps(value, sort_keys=True, separators=(',', ':'), allow_nan=False).encode()


def usage(state, **fields):
    with (state / 'metrics.jsonl').open('ab') as out:
        out.write(encode(dict(time=time.time(), **fields)) + b'\n')


def buckets(root, maximum=GIB):
    # The first two ccache path components are hexadecimal. Split by bits,
    # not file count. Only a range crossing its capacity can split.
    rows = []
    for p in root.glob('[0-9a-f]/**/*'):
        name = p.relative_to(root).as_posix()
        if not KEY.fullmatch(name) or p.is_symlink() or not p.is_file():
            continue
        st = p.stat()
        key = name.replace('/', '')
        bits = f'{int(key[:2], 16):08b}' + ''.join(f'{int(c,32):05b}' for c in key[2:10])
        rows.append((bits, name, 512 + (st.st_size+511)//512*512, st.st_mtime_ns))
    rows.sort()

    def split(items, prefix):
        size = sum(x[2] for x in items)
        if (prefix and size + 10240 <= maximum) or len(items) == 1:
            yield prefix, items
            return
        check(len(prefix) < 48, 'Unsplittable collision')
        for bit in '01':
            sub = [x for x in items if x[0][len(prefix)] == bit]
            if sub:
                yield from split(sub, prefix + bit)
    if rows:
        yield from split(rows, '')


def pack(root, paths, dest):
    with tarfile.open(dest, 'w', format=tarfile.USTAR_FORMAT) as tar:
        for _, name, _, _ in paths:
            with (root / name).open('rb') as f:
                info = tarfile.TarInfo(name)
                info.size = os.fstat(f.fileno()).st_size
                info.mode = 0o644
                tar.addfile(info, f)


def unpack(src, root):
    root = root.resolve()
    records = {}
    with tarfile.open(src, 'r:') as tar:
        for member in tar:
            check(member.isfile() and KEY.fullmatch(member.name), 'Invalid ccache record')
            dest = root / member.name
            check(dest.resolve().is_relative_to(root), 'Cache path escapes root')
            dest.parent.mkdir(parents=True, exist_ok=True)
            tmp = dest.with_suffix('.restoring')
            check(not tmp.is_symlink(), 'Unexpected staging symlink')
            with tmp.open('wb') as f:
                shutil.copyfileobj(tar.extractfile(member), f, 1 << 20)
            tmp.replace(dest)
            records[member.name] = digest(dest)
    return records


def installed(index, root):
    if not index.exists():
        return False
    try:
        records = json.loads(index.read_text())
        return bool(records) and all(KEY.fullmatch(k) and digest(root/k) == sha
                                     for k,sha in records.items())
    except (OSError, ValueError):
        return False


def load_manifest(drive, version):
    meta = json.loads(command('rclone', 'cat', drive.base + '/' + getattr(drive, 'manifest_dir', 'manifests') + '/' + version))
    check(hashlib.sha256(encode(meta)).hexdigest() == VERSION.fullmatch(version)[1]
          and meta['format'] == FORMAT, 'Invalid manifest digest')
    return meta


def verify(meta, objects, artifacts):
    check(meta['shards'] and len({x['sha'] for x in meta['shards']}) == len(meta['shards']),
          'Empty or duplicate shard list')
    for item in meta['shards']:
        sha = item['sha']
        check(NAME.fullmatch(sha) and objects[sha]['sha'] == sha and
              objects[sha]['size'] == item['size'], 'Shard missing or corrupt')
    if meta.get('artifact'):
        sha = meta['artifact']
        check(NAME.fullmatch(sha) and artifacts[sha]['sha'] == sha, 'Artifact missing or corrupt')


def latest(drive):
    versions = drive.index('manifests')
    objects = drive.index('objects')
    artifacts = drive.index('artifacts')
    for name in sorted(versions, reverse=True):
        if not VERSION.fullmatch(name):
            continue
        try:
            meta = load_manifest(drive, name)
            verify(meta, objects, artifacts)
            return meta, objects, artifacts
        except (KeyError, ValueError, RuntimeError):
            continue
    check(not versions, 'No intact manifest available')
    return None, objects, artifacts


def publish_data(root, state, objects, artifacts, upload, window, artifact=None,
                 maximum=GIB, parent=None, restored=None, stats=None):
    start = time.monotonic()
    check(shutil.disk_usage(state).free > maximum * window.maximum + 2*GIB, "Low staging space")
    def one(group):
        prefix, rows = group
        tmp = state / ('stage-' + prefix + '.tar')
        try:
            pack(root, rows, tmp)
            sha = digest(tmp)
            size = tmp.stat().st_size
            if sha not in objects:
                upload(tmp, sha, 'objects', sha)
            else:
                check(objects[sha]['sha'] == sha, 'Corrupt existing shard')
            return dict(prefix=prefix, sha=sha, size=size, count=len(rows),
                        hot=max(row[3] for row in rows))
        finally:
            tmp.unlink(missing_ok=True)
    with ThreadPoolExecutor(window.maximum) as pool:
        shards = list(pool.map(one, buckets(root, maximum)))
    check(shards, 'No ccache records')
    fresh = {s['sha'] for s in shards}
    # Never discard ranges intentionally skipped by a partial restore.
    if parent and restored is not None:
        shards = [s for s in parent['shards'] if s['sha'] not in fresh | restored] + shards
    sha = None
    if artifact:
        sha = digest(artifact)
        if sha not in artifacts:
            upload(artifact, sha, 'artifacts', sha)
    stats = dict(stats or {}, upload_seconds=round(time.monotonic()-start, 3),
                 new=len(fresh - objects.keys()), reused=len(fresh & objects.keys()),
                 retries=window.retries, transfers=window.limit)
    return dict(format=FORMAT, created=time.time_ns(), shards=shards, artifact=sha, stats=stats)


def commit(drive, state, meta, window):
    verify(meta, drive.index('objects'), drive.index('artifacts'))
    payload = encode(meta)
    sha = hashlib.sha256(payload).hexdigest()
    name = f"{meta['created']}-{sha}.json"
    p = state / name
    p.write_bytes(payload)
    send(p, sha, 'manifests', name, drive.session, state, window)
    check(load_manifest(drive, name) == meta, 'Manifest readback mismatch')
    usage(state, event='commit', version=name, **meta['stats'])
    print(name, meta['stats'], flush=True)
    return name


def measurement_path(state,meta):
    return state/'restore-measurements'/(hashlib.sha256(encode(meta)).hexdigest()+'.json')


def record_measurement(state,meta,metrics):
    # A skipped layer or a resumed download cannot measure a clean restore.
    if (not meta.get('artifact') or metrics['selected']!=len(meta['shards'])
            or metrics['restore_bytes']!=sum(s['size'] for s in meta['shards'])):
        return
    from live import atomic
    path=measurement_path(state,meta)
    path.parent.mkdir(mode=0o700,parents=True,exist_ok=True)
    atomic(path,dict(manifest=path.stem,time=time.time(),**metrics))


def recommendation(meta, cap, measured=None):
    stats = meta.get('stats', {})
    seconds = stats.get('build_seconds', 0)
    restored = stats.get('restore_bytes', 0)
    if not restored or not seconds or 'hit_rate' not in stats:
        return min(cap, 8*GIB)
    ratio = stats['hit_rate']
    if ratio < .1 or stats['restore_seconds'] > seconds * ratio:
        return min(cap, restored // 2)
    if ratio > .5 and stats['restore_seconds'] < .1 * seconds:
        # Use an exact, recent measurement only for a proven high-hit cache.
        # The configured byte ceiling and the 10% time limit still apply.
        if measured:
            total=sum(s['size'] for s in meta['shards'])
            if (measured.get('manifest')==hashlib.sha256(encode(meta)).hexdigest()
                    and 0<=time.time()-measured['time']<86400
                    and measured['selected']==len(meta['shards'])
                    and measured['restore_bytes']==total
                    and 0<measured['restore_seconds']<seconds*.1):
                return min(cap,total)
        return min(cap, restored * 2)
    return min(cap, restored)


def restore(meta, objects, root, state, token, window, cap, full=False, measured=None):
    start = time.monotonic()
    budget = sum(s["size"] for s in meta["shards"]) if full else recommendation(meta, cap, measured)
    chosen = set()
    for item in sorted(meta['shards'], key=lambda s: -s['hot']):
        if item['size'] <= budget:
            chosen.add(item['sha'])
            budget -= item['size']
    def marker(sha):
        return state / (sha + '.installed')
    selected = []
    for x in meta['shards']:
        if x['sha'] in chosen and (selected or not installed(marker(x['sha']), root)):
            # Replay subsequent overlays in order if an earlier layer was repaired.
            selected.append(x)
    size = sum(x['size'] for x in selected)
    check(shutil.disk_usage(state).free > size*2 + 2*GIB, 'Low restore space')
    def download(item):
        sha = item['sha']
        path = state / sha
        fetch(objects[sha], path, token, window)
        return path
    with ThreadPoolExecutor(window.maximum) as pool:
        for path in pool.map(download, selected):
            records = unpack(path, root)
            marker(path.name).write_bytes(encode(records))
            path.unlink()
    metrics = dict(restore_seconds=round(time.monotonic()-start, 3), restore_bytes=size,
                   selected=len(selected), skipped_installed=len(chosen)-len(selected), available=len(meta['shards']))
    usage(state, event='restore', **metrics)
    return chosen, metrics


def gc(drive, apply=False):
    # Fail closed. All historical manifests remain roots. Never permanently delete.
    versions = drive.index('manifests')
    check(versions and all(VERSION.fullmatch(k) for k in versions), "Unknown version")
    objects, artifacts = drive.index('objects'), drive.index('artifacts')
    refs = set()
    sources = [(drive, versions)]
    if 'snapshots' in drive.folders:
        from live import Snapshots
        snapshots = Snapshots(drive.base)
        sources.append((snapshots, snapshots.index('manifests')))
    for source, names in sources:
        check(all(VERSION.fullmatch(k) for k in names), "Unknown snapshot")
        for name in names:
            meta = load_manifest(source, name)
            verify(meta, objects, artifacts)
            refs.update(x['sha'] for x in meta['shards'])
    for key, record in objects.items():
        age = time.time() - dt.datetime.fromisoformat(record['modified']).timestamp()
        if NAME.fullmatch(key) and key == record['sha'] and key not in refs and age > 7*86400:
            print('Unreferenced', key)
            if apply:
                check(all(d.index('manifests') == v for d,v in sources), 'Concurrent publication')
                command('rclone', 'deletefile', drive.base+'/objects/'+key, '--drive-use-trash=true')


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument('job', choices=['publish','restore','gc'])
    parser.add_argument('root', type=Path)
    parser.add_argument('--state', type=Path, required=True)
    parser.add_argument('--base', default='gdrive:gce-build/cef/8078/v2')
    parser.add_argument('--artifact', type=Path)
    parser.add_argument('--stats', type=Path)
    parser.add_argument('--max-gib', type=int, default=32, choices=range(101))
    parser.add_argument('--apply', action='store_true')
    parser.add_argument('--snapshot', action='store_true')
    parser.add_argument('--full', action='store_true')
    args = parser.parse_args()
    if args.job != 'restore' and (args.snapshot or args.full):
        parser.error('Snapshot selection is for restore only')
    state = args.state
    os.umask(0o077)
    state.mkdir(parents=True, exist_ok=True)
    shared = Path.home()/'.local/state/gce-build'
    shared.mkdir(parents=True,exist_ok=True)
    lock = (shared/'lock').open('a')
    fcntl.flock(lock, fcntl.LOCK_EX)
    window = Window()
    from live import BASE, STATE, ROOT, Snapshots, run
    if (args.job == 'publish' and args.artifact and args.base == BASE
            and state.resolve() == STATE.resolve() and args.root.resolve() == ROOT.resolve()):
        return run(args.root, state, args.artifact,
                   json.loads(args.stats.read_text()) if args.stats else {})
    drive = Snapshots(args.base) if args.snapshot else Drive(args.base)
    if args.job == 'gc':
        return gc(drive, args.apply)
    prev, objects, artifacts = latest(drive)
    if args.job == 'restore':
        check(prev, 'Empty cache')
        clean=not any(state.iterdir()) and (not args.root.exists() or not any(args.root.iterdir()))
        result=restore(prev, objects, args.root, state, drive.access, window, args.max_gib*GIB, args.full)
        if clean: record_measurement(shared,prev,result[1])
        return result
    check(json.loads(command("rclone","about","gdrive:","--json"))["free"] > 150*GIB,
          "Low Drive space")
    def upload(*a):
        send(*a, drive.session, state, window)
    stats = json.loads(args.stats.read_text()) if args.stats else {}
    meta = publish_data(args.root, state, objects, artifacts, upload, window, args.artifact, stats=stats)
    commit(drive, state, meta, window)


if __name__ == '__main__':
    main()
