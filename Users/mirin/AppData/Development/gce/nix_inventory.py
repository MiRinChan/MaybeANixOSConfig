"""Verify every published Nix store path using the local public key."""
import concurrent.futures, json, re, subprocess as sp, time
from pathlib import Path
from urllib.request import urlopen
URL='http://127.0.0.1:17891'
PUB='mirin-gce-1:imO6DYd6iJf7M0Zz6H5D7Hk4U1A1BZbDIAEN5egai8c='
ROOT=Path.home()/'.local/state/gce-build'
def fetch(path):
    with urlopen(URL+'/'+path,timeout=60) as r:
        return r.read(8*1024*1024).decode()
def inspect(name):
    lines=fetch(name).splitlines()
    fields=dict(line.split(': ',1) for line in lines if ': ' in line)
    path=fields['StorePath']
    if not path.startswith('/nix/store/'+name[:32]+'-'): raise ValueError(name)
    ok=any(line.startswith('Sig: mirin-gce-1:') for line in lines)
    return dict(path=path,size=int(fields['FileSize']),narSize=int(fields['NarSize']),signed=ok,url=fields['URL'])
def main():
    names=sorted(set(re.findall(r'[a-z0-9]{32}\.narinfo',fetch(''))))
    with concurrent.futures.ThreadPoolExecutor(4) as ex:
        entries=list(ex.map(inspect,names))
    print(len(entries),sum(e['signed'] for e in entries),sum(e['size'] for e in entries),flush=True)
    if not entries or not all(e['signed'] for e in entries):raise SystemExit('Missing trusted signatures')
    sp.run(['nix','store','verify','--store',URL,'--option','trusted-public-keys',PUB,'--sigs-needed','1',*[e['path'] for e in entries]],check=True)
    data=dict(verified=int(time.time()),paths=len(entries),bytes=sum({e['url']:e['size'] for e in entries}.values()),
              expanded=sum(e['narSize'] for e in entries),objects=len({e['url'] for e in entries}))
    tmp=ROOT/'nix-inventory.next'
    tmp.write_text(json.dumps(data))
    tmp.replace(ROOT/'nix-inventory.json')
if __name__=='__main__':main()
