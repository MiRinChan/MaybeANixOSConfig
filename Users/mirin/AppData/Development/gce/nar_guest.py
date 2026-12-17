"""Runs on GCE or locally. Exports only uncached NARs and uploads each via single-object capabilities."""
from concurrent.futures import ThreadPoolExecutor
import json
import os
from pathlib import Path
import re
import shutil
import subprocess as sp
import sys

from drive import Window,check,send,digest

def export_subset(cache,nix_bin,outputs,stubs,use_sudo):
    if cache.exists(): shutil.rmtree(cache)
    cache.mkdir(parents=True)
    (cache/'nix-cache-info').write_text('StoreDir: /nix/store\n')
    stub_paths=[]
    for name,text in stubs.items():
        check(re.fullmatch('[a-z0-9]{32}\\.narinfo',name),'Invalid stub name')
        p=cache/name
        p.write_text(text)
        stub_paths.append(p)
    prefix=['sudo'] if use_sudo else []
    cmd=[*prefix,nix_bin,'--extra-experimental-features','nix-command flakes']
    if use_sudo: cmd+=['--store','local']
    sp.run([*cmd,'copy','--to',cache.as_uri()+'?compression=zstd',*outputs],
           check=True,stdout=sp.DEVNULL,stderr=sp.DEVNULL)
    if use_sudo:
        sp.run(['sudo','chown','-R',f'{os.geteuid()}:{os.getegid()}',str(cache)],check=True)
    for p in stub_paths:
        p.unlink(missing_ok=True)
    print(json.dumps({p.name:p.read_text() for p in cache.glob('*.narinfo')}))

def main(cache,mode,extra):
    os.umask(0o077)
    if mode=='index':
        print(json.dumps({p.name:p.read_text() for p in cache.glob('*.narinfo')}))
        return
    if mode=='export':
        nix_bin,*flags=extra
        outputs=[arg for arg in flags if arg!='--local']
        export_subset(cache,nix_bin,outputs,json.load(sys.stdin),use_sudo='--local' not in flags)
        return
    window=Window(8)
    state=cache.parent/'nar-sessions'
    state.mkdir(exist_ok=True)
    def put(item):
        name,sha,size,url=item
        check(re.fullmatch('[0-9a-z]{52}\\.nar\\.(xz|zst|bz2)',name),'Invalid NAR name')
        p=cache/'nar'/name
        check(p.is_file() and not p.is_symlink() and p.stat().st_size==size and digest(p)==sha,'NAR mismatch')
        send(p,sha,'nar',name,lambda *args:url,state,window)
        return name
    with ThreadPoolExecutor(8) as pool:
        for line in sys.stdin:
            batch=json.loads(line)
            print(json.dumps(list(pool.map(put,batch))),flush=True)

if __name__=='__main__':
    main(Path(sys.argv[1]),sys.argv[2],sys.argv[3:])
