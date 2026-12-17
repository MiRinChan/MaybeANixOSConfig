"""Sign only verified metadata locally. Never relay NAR contents over SSH."""
import base64
from concurrent.futures import ThreadPoolExecutor
import json
from pathlib import Path
import re
import shutil
import subprocess as sp
import sys
import tempfile
import threading
import time

from drive import Drive,Window,command,check,digest
from nix_inventory import PUB,URL
from nix_publish import STORE,atomic

ALPHABET='0123456789abcdfghijklmnpqrsvwxyz'
PUBLIC_SUBSTITUTERS=(
    'https://cache.nixos.org',
    'https://cache.numtide.com',
    'https://nix-community.cachix.org',
    'https://winapps.cachix.org',
)
PUBLIC_KEYS=(
    'cache.nixos.org-1:6NCHdD59X431o0gWypbMrAURkbJ16ZPMQFGspcDShjY=',
    'niks3.numtide.com-1:DTx8wZduET09hRmMtKdQDxNNthLQETkc/yaX7M4qK0g=',
    'nix-community.cachix.org-1:mB9FSh9qf2dCimDSUo8Zy7bkq5CX+/rkCWyvRCYg3Fs=',
    'winapps.cachix.org-1:HI82jWrXZsQRar/PChgIx1unmuEsiQMQq+zt05CD36g=',
)
PUBLIC_PREFIXES=tuple(k.split(':',1)[0]+':' for k in PUBLIC_KEYS)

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
    check(value.startswith('sha256:') and len(value)==59,'Invalid hash')
    n=0
    for digit in value[7:]: n=n*32+ALPHABET.index(digit)
    return n.to_bytes(32,'little')

def encode(raw):
    check(len(raw)==32,'Invalid digest length')
    n=int.from_bytes(raw,'little')
    out=[]
    for _ in range(52):
        n,r=divmod(n,32)
        out.append(ALPHABET[r])
    return ''.join(reversed(out))

def stub_narinfo(path,item,sigs=()):
    check(STORE.fullmatch(path) and item.get('narHash','').startswith('sha256-'),'Invalid closure entry')
    nh=encode(base64.b64decode(item['narHash'].removeprefix('sha256-')))
    refs=' '.join(Path(r).name for r in item.get('references',()))
    sig_lines=''.join(f'Sig: {s}\n' for s in sigs)
    return (f'StorePath: {path}\nURL: nar/{nh}.nar.zst\nCompression: zstd\n'
            f'FileHash: sha256:{nh}\nFileSize: 1\nNarHash: sha256:{nh}\n'
            f'NarSize: {int(item["narSize"])}\nReferences: {refs}\n{sig_lines}')

def verify_public(closure,paths,parent=None):
    paths=sorted(set(paths))
    if not paths: return
    with tempfile.TemporaryDirectory(dir=parent) as tmp:
        cache=Path(tmp)/'cache'
        cache.mkdir()
        (cache/'nix-cache-info').write_text('StoreDir: /nix/store\n')
        for p in paths:
            check(p in closure,'Unknown skipped path')
            sigs=[s for s in closure[p].get('signatures',()) if s.startswith(PUBLIC_PREFIXES)]
            check(sigs,'Missing public signature: '+p)
            (cache/(Path(p).name[:32]+'.narinfo')).write_text(stub_narinfo(p,closure[p],sigs))
        sp.run(['nix','store','verify','--store',cache.as_uri(),'--no-contents','--no-trust',
                '--sigs-needed','1','--option','trusted-public-keys',' '.join(PUBLIC_KEYS),'--stdin'],
               input='\n'.join(paths)+'\n',text=True,check=True,stdout=sp.DEVNULL,stderr=sp.DEVNULL)

def select_skipped(closure,outputs,existing_narinfos,parent=None):
    on_drive={p for p in closure if p not in outputs and Path(p).name[:32]+'.narinfo' in existing_narinfos}
    pub=[p for p in closure if p not in outputs and p not in on_drive
         and any(s.startswith(PUBLIC_PREFIXES) for s in closure[p].get('signatures',()))]
    verify_public(closure,pub,parent)
    return on_drive|set(pub)

def validate(infos,closure,output,skipped=()):
    skipped=set(skipped)
    roots=[output] if isinstance(output,str) else output
    check(not skipped.intersection(roots),'Root output cannot be skipped')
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
    pending=list(roots)
    while pending:
        p=pending.pop()
        if p in seen: continue
        seen.add(p)
        pending.extend(closure[p]['references'])
    check(seen==set(closure) and skipped<seen and set(paths)==seen-skipped,'Unrelated or missing paths')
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

def prepare(guest,work,output,closure,nix_bin=None,local=False):
    drive=BinaryDrive()
    if nix_bin:
        skipped=select_skipped(closure,output,drive.index(''),work)
        stubs={Path(p).name[:32]+'.narinfo':stub_narinfo(p,closure[p]) for p in skipped}
        flags=['--local'] if local else []
        infos=json.loads(sp.check_output(guest+['export',nix_bin,*output,*flags],
                         input=json.dumps(stubs),text=True,timeout=900))
    else:
        skipped=set()
        infos=json.loads(sp.check_output(guest+['index'],timeout=120))
    paths,blobs=validate(infos,closure,output,skipped)
    stats=upload(guest,drive,blobs)
    stats['skipped']=len(skipped)
    atomic(work/'nar-plan.json',dict(infos=infos,closure=closure,output=output[0],outputs=output,
                                     skipped=sorted(skipped),stats=stats))
    return stats

def prepare_local(work,output):
    nix_bin=str(Path(shutil.which('nix')).resolve())
    closure=json.loads(sp.check_output(['nix','path-info','-r','--json','--json-format','1',*output],text=True))
    with tempfile.TemporaryDirectory(dir=work) as tmp:
        cache=Path(tmp)/'cache'
        guest=[sys.executable,'-B',str(Path(__file__).with_name('nar_guest.py')),str(cache)]
        return len(closure),prepare(guest,work,output,closure,nix_bin=nix_bin,local=True)

def publish(root,work,source):
    drive=BinaryDrive()
    plan=json.loads((work/'nar-plan.json').read_text())
    infos,closure,output=plan['infos'],plan['closure'],plan.get('outputs',[plan['output']])
    skipped=set(plan.get('skipped',()))
    paths,blobs=validate(infos,closure,output,skipped)
    index=drive.index('nar')
    check(all(match(index,k,*v) for k,v in blobs.items()),'Incomplete NAR upload')
    before=drive.index('')
    verify_public(closure,[p for p in skipped if Path(p).name[:32]+'.narinfo' not in before],work)
    tops=[paths[p] for p in output]
    to_publish={p:name for p,name in paths.items() if name not in before or name in tops}
    cache=work/'metadata'
    if cache.exists(): shutil.rmtree(cache)
    cache.mkdir()
    (cache/'nix-cache-info').write_text('StoreDir: /nix/store\n')
    for p,name in to_publish.items():
        (cache/name).write_text(''.join(x+'\n' for x in infos[name].splitlines() if not x.startswith('Sig:')))
    key=root/'cache.key'
    check(key.is_file() and not key.stat().st_mode&0o077,'Insecure signing key')
    lines='\n'.join(to_publish)+'\n'
    sp.run(['nix','store','sign','--store',cache.as_uri(),'--key-file',key,'--stdin'],
           input=lines,text=True,check=True)
    sp.run(['nix','store','verify','--store',cache.as_uri(),'--no-contents','--sigs-needed','1',
            '--option','trusted-public-keys',PUB,'--stdin'],input=lines,text=True,check=True)
    def confirmed(idx,name):
        path=cache/name
        return match(idx,name,digest(path),path.stat().st_size)
    def parse_narinfo(text):
        return dict(line.split(': ',1) for line in text.splitlines() if ': ' in line and not line.startswith('Sig: '))
    for top in tops:
        if top in before and (before[top]['sha']!=digest(cache/top) or before[top]['size']!=(cache/top).stat().st_size):
            raw=command('rclone','cat',drive.base+'/'+top)+'\n'
            existing=parse_narinfo(raw)
            local=parse_narinfo((cache/top).read_text())
            for key_field in ('StorePath','NarHash','NarSize','References'):
                check(existing.get(key_field,'')==local.get(key_field,''),'Drive object conflict: '+top)
            blob=existing.get('URL','').removeprefix('nar/')
            check(existing.get('URL','').startswith('nar/') and match(index,blob,decode(existing['FileHash']).hex(),int(existing['FileSize'])),'Drive object conflict: '+top)
            check(any(line.startswith('Sig: '+PUB.split(':')[0]+':') for line in raw.splitlines()),'Drive object conflict: '+top)
            (cache/top).write_text(raw)
            sp.run(['nix','store','verify','--store',cache.as_uri(),'--no-contents','--sigs-needed','1',
                    '--option','trusted-public-keys',PUB,local['StorePath']],check=True)
    deps=[name for name in to_publish.values() if name not in tops]
    if deps:
        sp.run(['rclone','copy',str(cache),drive.base,'--immutable','--checksum','--transfers','8',
                *(arg for top in tops for arg in ('--filter','- /'+top)),'--filter','+ /*.narinfo','--filter','- **'],check=True)
        middle=drive.index('')
        check(all(confirmed(middle,k) for k in deps),'Incomplete dependency metadata')
    else:
        middle=before
    for top in tops:
        if not confirmed(middle,top):
            sp.run(['rclone','copyto',str(cache/top),drive.base+'/'+top,'--immutable','--checksum'],check=True)
        check(confirmed(drive.index(''),top),'Missing root metadata')
        check(command('rclone','cat',drive.base+'/'+top)==(cache/top).read_text().strip(),'Metadata readback mismatch')
    record=dict(schema=2,job=work.name,source=source,outputs={p:closure[p]['narHash'] for p in output},
                caches=[dict(endpoint=URL,key=PUB.split(':')[0],mode='metadata')],verified=int(time.time()),
                transfer=plan['stats'],paths=len(closure),published=len(to_publish),skipped=len(skipped))
    atomic(work/'verified-cache.json',record)
    directory=root/'nix-outputs'
    directory.mkdir(exist_ok=True)
    for path in output:
        atomic(directory/(Path(path).name+'.json'),record)
    return record
