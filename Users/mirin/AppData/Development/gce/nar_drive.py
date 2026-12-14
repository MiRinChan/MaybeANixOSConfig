"""Sign only verified metadata locally. Never relay NAR contents over SSH."""
import base64
from concurrent.futures import ThreadPoolExecutor
import json
from pathlib import Path
import re
import subprocess as sp
import threading
import time

from drive import Drive,Window,command,check,digest
from nix_inventory import PUB,URL
from nix_publish import STORE,atomic

class BinaryDrive(Drive):
    def __init__(self):
        self.base='gdrive:gce-build/nix'
        self.mu=threading.Lock()
        self.token=None
        self.until=0
        folders=json.loads(command('rclone','lsjson',self.base,'--dirs-only'))
        folder,=[x['ID'] for x in folders if x['Name']=='nar']
        self.folders={'nar':folder}

def decode(value):
    alphabet='0123456789abcdfghijklmnpqrsvwxyz'
    check(value.startswith('sha256:') and len(value)==59,'Invalid hash')
    n=0
    for digit in value[7:]: n=n*32+alphabet.index(digit)
    return n.to_bytes(32,'little')

def validate(infos,closure,output):
    paths={}
    blobs={}
    for name,text in infos.items():
        check(re.fullmatch('[a-z0-9]{32}\\.narinfo',name) and len(text)<2**20,'Invalid metadata')
        fields={}
        for line in text.splitlines():
            k,sep,value=line.partition(': ')
            if k=='Sig': continue
            check(sep and k not in fields and k in ('StorePath','URL','Compression','NarHash','NarSize',
                  'References','Deriver','CA','FileHash','FileSize','System'),'Unexpected NAR metadata')
            fields[k]=value
        p=fields['StorePath']
        check(STORE.fullmatch(p) and Path(p).name[:32]==name[:32] and p in closure,'Invalid store path')
        item=closure[p]
        refs=['/nix/store/'+x for x in fields.get('References','').split()]
        check(sorted(refs)==sorted(item['references']) and all(x in closure for x in refs),'Invalid references')
        check(item['narHash']=='sha256-'+base64.b64encode(decode(fields['NarHash'])).decode()
              and item['narSize']==int(fields['NarSize']),'NAR digest mismatch')
        filehash=decode(fields['FileHash']).hex()
        ext={'zstd':'zst','xz':'xz','bzip2':'bz2'}[fields['Compression']]
        blob=fields['FileHash'][7:]+'.nar.'+ext
        check(fields['URL']=='nar/'+blob and int(fields['FileSize'])>0,'Invalid NAR URL')
        blobs[blob]=(filehash,int(fields['FileSize']))
        paths[p]=name
    seen=set()
    pending=[output]
    while pending:
        p=pending.pop()
        if p in seen: continue
        seen.add(p)
        pending.extend(closure[p]['references'])
    check(set(paths)==seen==set(closure),'Unrelated or missing paths')
    return paths,blobs

def match(index,name,sha,size):
    if name not in index: return False
    check(index[name]['sha']==sha and index[name]['size']==size,'Drive object conflict: '+name)
    return True

def upload(guest,drive,blobs):
    index=drive.index('nar')
    missing=[(k,*v) for k,v in blobs.items() if not match(index,k,*v)]
    window=Window(8)
    def authorize(item):
        name,sha,size=item
        return [name,sha,size,window.call(drive.session,'nar',name,size)]
    if missing:
        with sp.Popen(guest+['upload'],text=True,stdin=sp.PIPE,stdout=sp.PIPE) as proc, ThreadPoolExecutor(8) as pool:
            try:
                for i in range(0,len(missing),64):
                    batch=list(pool.map(authorize,missing[i:i+64]))
                    print(json.dumps(batch),file=proc.stdin,flush=True)
                    check(json.loads(proc.stdout.readline())==[x[0] for x in batch],'Missing acknowledgments')
                proc.stdin.close()
                check(proc.wait(timeout=30)==0,'Guest transfer failed')
            finally:
                if proc.poll() is None: proc.terminate()
    index=drive.index('nar')
    check(all(match(index,k,*v) for k,v in blobs.items()),'Missing Drive NAR')
    return dict(new=len(missing),reused=len(blobs)-len(missing),bytes=sum(x[2] for x in missing))

def prepare(guest,work,output,closure):
    drive=BinaryDrive()
    infos=json.loads(sp.check_output(guest+['index'],timeout=120))
    paths,blobs=validate(infos,closure,output)
    stats=upload(guest,drive,blobs)
    atomic(work/'nar-plan.json',dict(infos=infos,closure=closure,output=output,stats=stats))
    return stats

def publish(root,work,source):
    drive=BinaryDrive()
    plan=json.loads((work/'nar-plan.json').read_text())
    infos,closure,output=plan['infos'],plan['closure'],plan['output']
    paths,blobs=validate(infos,closure,output)
    index=drive.index('nar')
    check(all(match(index,k,*v) for k,v in blobs.items()),'Incomplete NAR upload')
    cache=work/'metadata'
    cache.mkdir(exist_ok=True)
    (cache/'nix-cache-info').write_text('StoreDir: /nix/store\n')
    for name,info in infos.items():
        (cache/name).write_text(''.join(x+'\n' for x in info.splitlines() if not x.startswith('Sig:')))
    key=root/'cache.key'
    check(key.is_file() and not key.stat().st_mode&0o077,'Insecure signing key')
    lines='\n'.join(paths)+'\n'
    sp.run(['nix','store','sign','--store',cache.as_uri(),'--key-file',key,'--stdin'],
           input=lines,text=True,check=True)
    sp.run(['nix','store','verify','--store',cache.as_uri(),'--no-contents','--sigs-needed','1',
            '--option','trusted-public-keys',PUB,'--stdin'],input=lines,text=True,check=True)
    top=paths[output]
    def confirmed(index,name):
        path=cache/name
        return match(index,name,digest(path),path.stat().st_size)
    before=drive.index('')
    def parse_narinfo(text):
        return dict(line.split(': ',1) for line in text.splitlines() if ': ' in line and not line.startswith('Sig: '))
    def compatible_existing(name):
        raw=command('rclone','cat',drive.base+'/'+name)+'\n'
        existing=parse_narinfo(raw)
        local=parse_narinfo((cache/name).read_text())
        for key_field in ('StorePath','NarHash','NarSize','References'):
            check(existing.get(key_field,'')==local.get(key_field,''),'Drive object conflict: '+name)
        blob=existing.get('URL','').removeprefix('nar/')
        check(existing.get('URL','').startswith('nar/') and match(index,blob,decode(existing['FileHash']).hex(),int(existing['FileSize'])),'Drive object conflict: '+name)
        check(any(line.startswith('Sig: '+PUB.split(':')[0]+':') for line in raw.splitlines()),'Drive object conflict: '+name)
        (cache/name).write_text(raw)
        sp.run(['nix','store','verify','--store',cache.as_uri(),'--no-contents','--sigs-needed','1',
                '--option','trusted-public-keys',PUB,local['StorePath']],check=True)
    for name in infos:
        if name in before:
            path=cache/name
            if before[name]['sha']!=digest(path) or before[name]['size']!=path.stat().st_size:
                compatible_existing(name)
        confirmed(before,name)
    if any(name!=top and name not in before for name in infos):
        sp.run(['rclone','copy',str(cache),drive.base,'--immutable','--checksum','--transfers','8',
                '--filter','- /'+top,'--filter','+ /*.narinfo','--filter','- **'],check=True)
    middle=drive.index('')
    check(all(confirmed(middle,k) for k in infos if k!=top),'Incomplete dependency metadata')
    if not confirmed(middle,top):
        sp.run(['rclone','copyto',str(cache/top),drive.base+'/'+top,'--immutable','--checksum'],check=True)
    check(confirmed(drive.index(''),top),'Missing root metadata')
    check(command('rclone','cat',drive.base+'/'+top)==(cache/top).read_text().strip(),'Metadata readback mismatch')
    record=dict(schema=2,job=work.name,source=source,outputs={output:closure[output]['narHash']},
                caches=[dict(endpoint=URL,key=PUB.split(':')[0],mode='metadata')],verified=int(time.time()),
                transfer=plan['stats'],paths=len(paths))
    atomic(work/'verified-cache.json',record)
    directory=root/'nix-outputs'
    directory.mkdir(exist_ok=True)
    atomic(directory/(Path(output).name+'.json'),record)
    return record
