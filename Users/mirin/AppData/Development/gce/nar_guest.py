"""Runs on GCE. Each capability permits writing one compressed NAR only."""
from concurrent.futures import ThreadPoolExecutor
import json
import os
from pathlib import Path
import re
import sys

from drive import Window,check,send,digest

def main(cache,mode):
    os.umask(0o077)
    if mode=='index':
        print(json.dumps({p.name:p.read_text() for p in cache.glob('*.narinfo')}))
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
    main(Path(sys.argv[1]),sys.argv[2])
