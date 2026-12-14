"""Only a manually selected, current GitHub revision can spend the rins pool."""
import datetime as dt
import json
from pathlib import Path
import re
import shlex
import shutil
import subprocess as sp
import time
from urllib.parse import urlencode

import nix_publish
import nix_remote
import nar_drive
from prewarm import URL,TARGET,head,read,save

TZ=dt.timezone(dt.timedelta(hours=8))
UNIT=750
LIMIT=4
GIB=2**30

def allowance(root,config,now):
    pool=root/'prewarm'/'nix-gce'
    policy=read(pool/'policy.json')
    month=dt.datetime.fromtimestamp(now,TZ).strftime('%Y-%m')
    spent=list(pool.glob('????-??-*.reserved'))
    used=sum(p.name.startswith(month+'-') for p in spent)
    if (not policy or not all(policy.get(k)==config[k] for k in ('project','billing'))
            or policy.get('trial_confirmed') is not True or not policy['verified']<=now<policy['expires']-7*3600
            or policy.get('currency')!='JPY' or policy.get('limit')!=3000
            or policy['credit']-len(spent)*UNIT<2*UNIT or used>=LIMIT):
        raise ValueError('Nix monthly allowance exhausted or expired')
    return dict(project=config['project'],billing=config['billing'],currency='JPY',zone='us-central1-a',
                trial_confirmed=True,checked=policy['verified'],expires=policy['expires'],
                credit=policy['credit']-len(spent)*UNIT,profile='small',minutes=180,
                hourly=80,transfer=490,cap=UNIT,month=month,remaining=LIMIT-used)

def reserve(root,config,rev,name,now):
    b=allowance(root,config,now)
    if not re.fullmatch('[a-f0-9]{40}',rev) or head()!=rev:
        raise ValueError('Master changed before allocation')
    task=read(root/'prewarm/pending.json')
    if task.get('rev')!=rev or not task.get('run_id'): raise ValueError('Missing action')
    b.update(revision=rev,job=name,reserved_at=now)
    with (root/'prewarm/nix-gce'/(b['month']+'-'+str(LIMIT-b['remaining'])+'.reserved')).open('x') as f:
        json.dump(b,f)
    return b

def target(rev):
    if not re.fullmatch('[0-9a-f]{40}',rev): raise ValueError('Unpinned request')
    return f'git+{URL}?ref=master&rev={rev}#{TARGET}'

def expected_path(rev):
    path=sp.check_output(['nix','eval','--raw','--no-write-lock-file','--no-update-lock-file',
        '--option','allow-import-from-derivation','false','--builders','','--max-jobs','0',
        target(rev)+'.outPath'],text=True,timeout=900).strip()
    if not nix_publish.STORE.fullmatch(path) or '-nixos-system-rins-' not in path:
        raise ValueError('Unexpected NixOS output')
    return path

def build(ssh,host,key,pin,rev,output,work,reconnect,deadline):
    def left():
        remaining=deadline-time.monotonic()
        if remaining<=0: raise TimeoutError('GCE time limit reached')
        return remaining
    remote='ssh-ng://'+host+'?'+urlencode({'ssh-key':str(key),'base64-ssh-public-host-key':pin,'compress':'true'})
    nix=Path(shutil.which('nix')).resolve()
    package=nix.parent.parent
    if not nix_publish.STORE.fullmatch(str(package)): raise ValueError('Nix CLI not pinned')
    setup=nix_remote.SETUP.replace('install -y nix-bin','install -y nix-bin git ca-certificates')
    sp.run([*ssh,setup],check=True,timeout=left())
    sp.run([*ssh,nix_remote.VERIFY],check=True,timeout=left())
    sp.run(['nix','copy','--to',remote,'--substitute-on-destination',str(package)],check=True,timeout=left())
    scripts=Path(__file__).parent
    data=sp.check_output(['tar','-C',scripts,'-cf','-','drive.py','nar_guest.py'])
    sp.run([*ssh,'umask 077 && mkdir -p ~/forge-nar && tar -xf - -C ~/forge-nar'],input=data,
           check=True,timeout=left())
    # The build command runs over SSH, including preferLocalBuild derivations.
    # Only public source and the matching Nix runtime are sent to the guest.
    base=['sudo',str(nix),'--extra-experimental-features','nix-command flakes','--store','local']
    cmd=shlex.join(base+['build','--builders','','--max-jobs','4','--cores','2','--no-update-lock-file',
                          '--no-write-lock-file','--out-link','/home/builder/rins-result','--print-out-paths',target(rev)])
    export=shlex.join(base+['copy','--to','file:///home/builder/forge-nar/cache?compression=zstd',output])
    script='mkdir -p ~/rins; cd ~/rins; if mkdir started 2>/dev/null; then nohup bash -c '+shlex.quote(
        cmd+' >path 2>log && '+export+' >>log 2>&1 && sudo chown -R builder:builder /home/builder/forge-nar/cache; echo $? > exit.tmp; mv exit.tmp exit')+' </dev/null >/dev/null 2>&1 & fi'
    for attempt in range(4):
        try:
            sp.run([*ssh,script],check=True,timeout=min(60,left()))
            while True:
                status=sp.check_output([*ssh,'cd ~/rins && if test -f exit; then cat exit; else echo running; fi'],
                                       timeout=min(60,left()),text=True).strip()
                if status!='running': break
                time.sleep(min(15,left()))
            if status!='0':
                sp.run([*ssh,'tail -c 5000 ~/rins/log'],timeout=min(30,left()))
                raise ValueError('NixOS build failed on GCE')
            if sp.check_output([*ssh,'cat ~/rins/path'],text=True,timeout=left()).strip()!=output:
                raise ValueError('Cloud and local output paths differ')
            closure=json.loads(sp.check_output([*ssh,shlex.join(base+['path-info','-r','--json','--json-format','1',output])],timeout=left()))
            guest=[*ssh,'python3','-B','/home/builder/forge-nar/nar_guest.py','/home/builder/forge-nar/cache']
            stats=nar_drive.prepare(guest,work,output,closure)
            save(work/'transfer.json',dict(paths=len(closure),**stats))
            return [output]
        except (sp.CalledProcessError,sp.TimeoutExpired):
            if attempt==3 or nix_remote.connected(ssh): raise
            left()
            reconnect()
