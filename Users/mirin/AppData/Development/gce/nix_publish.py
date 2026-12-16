"""Publish on the controller and prove each cache can restore the closure alone."""
import json
import os
from pathlib import Path
import re
import shutil
import subprocess as sp
import tempfile
import time

from attic_cache import ATTIC, KEY, push
from nix_inventory import PUB, URL

STORE = re.compile(r'/nix/store/[0-9a-z]{32}-[A-Za-z0-9+._?=-]+')

def atomic(path, data):
    tmp = path.with_suffix('.next')
    tmp.write_text(json.dumps(data, indent=2) + '\n')
    tmp.replace(path)

def restore(outputs, endpoint, key, parent):
    start = time.monotonic()
    with tempfile.TemporaryDirectory(dir=parent) as tmp:
        env = dict(os.environ, XDG_CACHE_HOME=tmp+'/cache')
        cmd = ['nix-store', '--store', tmp, '--realise', *outputs,
               '--option','substituters',endpoint, '--option','trusted-public-keys',key,
               '--option','require-sigs','true', '--option','max-jobs','0',
               '--option','builders','', '--option','fallback','false',
               '--option','download-attempts','2']
        sp.run(cmd, check=True, env=env, stdout=sp.DEVNULL)
        for path, expected in outputs.items():
            actual = sp.check_output(['nix','hash','path',tmp+path], text=True).strip()
            if actual != expected:
                raise ValueError('Restored NAR hash mismatch: '+path)
    return dict(endpoint=endpoint, key=key.split(':')[0], seconds=round(time.monotonic()-start,3))

def mirror(src, dst, *filters):
    if src.name != 'nar':
        existing = set(sp.check_output(['rclone','lsf',dst,'--files-only'],text=True).splitlines())
        for name in existing:
            if name.endswith('.narinfo') or name == 'nix-cache-info':
                (Path(src)/name).unlink(missing_ok=True)
    sp.run(['rclone','copy',src,dst,'--checksum','--immutable',*filters],check=True)
    sp.run(['rclone','check',src,dst,'--one-way','--download',*filters],check=True)

def publish(root, work, paths, drive, source):
    if not paths or not all(STORE.fullmatch(p) for p in paths):
        raise ValueError('Expected absolute Nix store output paths')
    key = root/'cache.key'
    if not key.is_file() or key.stat().st_mode & 0o077:
        raise ValueError('Missing or insecure signing key')
    paths = sorted(set(paths))
    closure = json.loads(sp.check_output(['nix','path-info','--json','--json-format','1','--recursive',*paths]))
    required = sum(item['narSize'] for item in closure.values())
    if shutil.disk_usage(work).free < 2*required + 5*2**30:
        raise ValueError('Insufficient space for staging and isolated restore')
    hashes = {p:sp.check_output(['nix','hash','path',p],text=True).strip() for p in paths}
    with tempfile.TemporaryDirectory(dir=work) as tmp:
        cache = Path(tmp)/'cache'
        sp.run(['nix','copy','--to',cache.as_uri()+'?compression=zstd&secret-key='+str(key),*paths],check=True)
        infos = list(cache.glob('*.narinfo'))
        if not infos or not all('Sig: mirin-gce-1:' in p.read_text() for p in infos):
            raise ValueError('Missing local signatures')
        push(paths)
        attic = restore(hashes,ATTIC,KEY,work)
        mirror(cache/'nar',drive+'/nix/nar')
        mirror(cache,drive+'/nix','--exclude','/nar/**')
        remote = restore(hashes,URL,PUB,work)
    record = dict(schema=1,job=work.name,source=source,outputs=hashes,
                  caches=[attic,remote],verified=int(time.time()))
    index = root/'nix-outputs'
    index.mkdir(exist_ok=True)
    atomic(work/'verified-cache.json',record)
    for p in paths:
        atomic(index/(Path(p).name+'.json'),record)
    return record
