"""Only a manually selected, current GitHub revision can spend the rins pool."""
import datetime as dt
import json
import os
from pathlib import Path
import re
import secrets
import shlex
import shutil
import subprocess as sp
import time
from urllib.parse import urlencode

from attic_cache import KEY,options
from log_extract import append_event,parse_nix_lines,prioritize,read_events
from nix_inventory import PUB
import nix_publish
import nix_remote
import nar_drive
from prewarm import URL,TARGET,head,read,save

TZ=dt.timezone(dt.timedelta(hours=8))
UNIT=750
LIMIT=4
GIB=2**30
USD_JPY=155
DRV=re.compile(r'/nix/store/[a-z0-9]{32}-[A-Za-z0-9+._?=-]+\.drv')

def calc_lock_jpy(minutes):
    minutes=int(minutes)
    if not 30<=minutes<=360:
        raise ValueError('Duration must be between 30 and 360 minutes')
    return 75+(minutes*75+59)//60

def next_reset_date(now):
    cur=dt.datetime.fromtimestamp(now,TZ)
    year,month=(cur.year+1,1) if cur.month==12 else (cur.year,cur.month+1)
    return f'{year:04d}-{month:02d}-01'

def build_progress(derivs,fetches,built,fetched):
    # Nix emits starts, not completions. Reserve credit for work still in flight.
    if not derivs or built>derivs:
        return None
    downloads=min(fetched,fetches)/fetches if fetches else float(built>0)
    return round(5+15*downloads+50*built/(derivs+1),1)

def parse_nix_log(text,started=None,now=None,total_closure=0,limit=400):
    """Extract structured progress, phase, ETA, and comprehensive log rows from nix build/copy output."""
    derivs=0
    fetches=0
    for raw in text.splitlines():
        line=raw.strip()
        if not line: continue
        m=re.match(r'^these (\d+) derivations will be built:',line)
        if m: derivs=int(m[1]); continue
        if line.startswith('this derivation will be built:'): derivs=1; continue
        m=re.match(r'^these (\d+) paths will be fetched',line)
        if m: fetches=int(m[1]); continue
        if line.startswith('this path will be fetched'): fetches=max(fetches,1)
    events=parse_nix_lines(text)
    built=len({r[4] or r[3] for r in events if r[2]=='BUILD'})
    fetched=sum(r[2]=='FETCH' for r in events)
    exported=sum(r[2]=='EXPORT' for r in events)
    exporting=exported>0
    if exporting:
        phase='exporting'
        total=max(total_closure,exported,derivs+fetches)
        step=exported
        pct=min(95.0,80.0+15.0*(exported/max(total,1))) if total else 85.0
    elif derivs or fetches or built or fetched:
        phase='building'
        total=derivs
        step=built
        pct=build_progress(derivs,fetches,built,fetched)
    else:
        phase='preparing'
        total=0
        step=0
        pct=2.0
    eta=None
    if phase=='exporting' and started is not None and now is not None and 5.0<=pct<99.5:
        elapsed=max(1.0,now-started)
        eta=int(round(elapsed*(100.0-pct)/pct))
    return dict(phase=phase,step=step,total=total,percent=round(pct,1) if pct is not None else None,eta_seconds=eta,
                derivations=derivs,fetches=fetches,built=built,fetched=fetched,exported=exported,
                log=prioritize(events,limit))

def spent_amount(path,default=UNIT):
    try:
        data=json.loads(path.read_text())
        if isinstance(data,dict) and isinstance(data.get('cap'),int) and data['cap']>0:
            return data['cap']
    except (OSError,ValueError):
        pass
    return default

def quota_summary(root,config,now):
    pool=root/'prewarm'/'nix-gce'
    policy=read(pool/'policy.json')
    month=dt.datetime.fromtimestamp(now,TZ).strftime('%Y-%m')
    spent=sorted(pool.glob('????-??-*.reserved'))
    month_files=[p for p in spent if p.name.startswith(month+'-')]
    used_count=len(month_files)
    limit_jpy=policy.get('limit',LIMIT*UNIT) if policy else LIMIT*UNIT
    limit_count=max(1,limit_jpy//300)
    used_jpy=sum(spent_amount(p,UNIT) for p in month_files)
    trial_active=bool(policy and policy.get('trial_confirmed') is True and now<policy.get('expires',0))
    return dict(month=month,reset_date=next_reset_date(now),total_jpy=limit_jpy,
                used_jpy=used_jpy,unit_jpy=calc_lock_jpy(180),used_count=used_count,limit_count=limit_count,
                remaining=max(0,(limit_jpy-used_jpy)//calc_lock_jpy(30)),
                avail_jpy=max(0,limit_jpy-used_jpy),trial_active=trial_active)

def allowance(root,config,now,minutes=None):
    pool=root/'prewarm'/'nix-gce'
    policy=read(pool/'policy.json')
    month=dt.datetime.fromtimestamp(now,TZ).strftime('%Y-%m')
    spent=sorted(pool.glob('????-??-*.reserved'))
    month_files=[p for p in spent if p.name.startswith(month+'-')]
    used=len(month_files)
    custom=minutes is not None
    mins=int(minutes) if custom else 180
    cap=calc_lock_jpy(mins) if custom else UNIT
    spent_total=sum(spent_amount(p,UNIT) for p in spent)
    month_spent=sum(spent_amount(p,UNIT) for p in month_files)
    if (not policy or not all(policy.get(k)==config[k] for k in ('project','billing'))
            or policy.get('trial_confirmed') is not True or not policy['verified']<=now<policy['expires']-7*3600
            or policy.get('currency')!='JPY' or policy.get('limit')!=3000
            or policy['credit']-spent_total<2*cap
            or month_spent+cap>policy['limit']
            or (not custom and used>=LIMIT)):
        raise ValueError('Nix monthly allowance exhausted or expired')
    rem=max(0,(policy['limit']-month_spent)//cap) if custom else (LIMIT-used)
    return dict(project=config['project'],billing=config['billing'],currency='JPY',zone='us-central1-a',
                trial_confirmed=True,checked=policy['verified'],expires=policy['expires'],
                credit=policy['credit']-spent_total,profile='small',minutes=mins,
                hourly=70 if custom else 80,transfer=60 if custom else 490,cap=cap,month=month,remaining=rem)

def reserve(root,config,rev,name,now,minutes=None):
    b=allowance(root,config,now,minutes=minutes)
    if not re.fullmatch('[a-f0-9]{40}',rev) or head()!=rev:
        raise ValueError('Master changed before allocation')
    task=read(root/'prewarm/pending.json')
    if task.get('rev')!=rev or not task.get('run_id'): raise ValueError('Missing action')
    b.update(revision=rev,job=name,reserved_at=now)
    pool=root/'prewarm/nix-gce'
    idx=len(list(pool.glob(b['month']+'-*.reserved')))
    while (pool/f"{b['month']}-{idx}.reserved").exists(): idx+=1
    with (pool/f"{b['month']}-{idx}.reserved").open('x') as f:
        json.dump(b,f)
    return b

def target(rev):
    if not re.fullmatch('[0-9a-f]{40}',rev): raise ValueError('Unpinned request')
    return f'git+{URL}?ref=master&rev={rev}#{TARGET}'

def targets(rev):
    system=target(rev)
    return [system,system.split('#')[0]+'#homeConfigurations.mirin.activationPackage']

def expected_paths(rev):
    # Home Manager reads a realized source during evaluation. Keep local jobs disabled here.
    paths=[]
    for installable,suffix in zip(targets(rev),('-nixos-system-rins-','-home-manager-generation')):
        path=sp.check_output(['nix','eval','--raw','--no-write-lock-file','--no-update-lock-file',
            '--option','allow-import-from-derivation','true' if suffix=='-home-manager-generation' else 'false','--builders','','--max-jobs','0',
            installable+'.outPath'],text=True,timeout=900).strip()
        if not nix_publish.STORE.fullmatch(path) or not Path(path).name[32:].startswith(suffix):
            raise ValueError('Unexpected output for '+installable)
        paths.append(path)
    return paths

def verify_outputs(stdout,expected):
    if sorted(stdout.splitlines())!=sorted(expected):
        raise ValueError('Built outputs differ from evaluated NixOS and Home Manager paths')

def is_heavy(drv_info):
    attrs={**drv_info.get('env',{}),**drv_info.get('structuredAttrs',{})}
    def flag(v): return v is True or v=='1'
    fod=any('hash' in o for o in drv_info.get('outputs',{}).values()) or bool(attrs.get('outputHash'))
    return not (fod or flag(attrs.get('preferLocalBuild')) or flag(attrs.get('dontBuild'))
                or str(attrs.get('stdenv','')).endswith('-no-cc'))

def heavy_derivations(rev):
    proc=sp.run(['nix','build','--no-link','--dry-run','--json','--log-format','internal-json',
                 '--no-write-lock-file','--no-update-lock-file','--option','allow-import-from-derivation','true','--max-jobs','0',
                 '--builders','',*options(),*targets(rev)],
                capture_output=True,text=True,env=dict(os.environ,LC_ALL='C'),timeout=900)
    if proc.returncode:
        raise RuntimeError('Nix dry-run failed: '+proc.stderr[-1000:])
    to_build=[]
    for line in proc.stderr.splitlines():
        if not line.startswith('@nix '): continue
        ev=json.loads(line[5:])
        if ev.get('action')!='msg': continue
        msg=ev.get('msg','').strip()
        if ev.get('level')==0 and DRV.fullmatch(msg):
            to_build.append(msg)
        elif ev.get('level') in (0,1) and re.search(
                r'error:|failed to|unable to|disabling binary cache|not signed|could not|timed out',msg,re.I):
            raise RuntimeError('Binary cache check failed during dry-run: '+msg)
    if not to_build: return []
    raw=json.loads(sp.check_output(['nix','derivation','show',*sorted(set(to_build))],text=True,timeout=300))
    drvs=raw.get('derivations',raw)
    return sorted(d for d,info in drvs.items() if is_heavy(info))

def build_local(root,rev,output):
    work=root/('local-'+secrets.token_hex(8))
    work.mkdir()
    started=int(time.time())
    append_event(work,'I','EVAL','无未缓存重型派生，启用本机快速装配',f'目标输出: {output}')
    save(work/'nix-progress.json',dict(phase='building',step=0,total=1,percent=20.0,eta_seconds=15,
         updated=started,log=read_events(work)))
    proc=sp.run(['nix','build','-L','--no-link','--print-out-paths','--no-write-lock-file',
         '--no-update-lock-file','--option','allow-import-from-derivation','true',
         '--builders','',*options(),*targets(rev)],capture_output=True,text=True,timeout=1800)
    if proc.stderr:
        (work/'nix.log').write_text(proc.stderr)
    if proc.returncode:
        append_event(work,'E','ERROR','本机 Nix 装配失败',proc.stderr[-1500:])
        raise RuntimeError('Local Nix build failed: '+proc.stderr[-500:])
    verify_outputs(proc.stdout,output)
    parsed=parse_nix_log(proc.stderr or '',started=started,now=int(time.time()))
    append_event(work,'I','EXPORT','正在过滤公网与已有缓存，仅导出新增路径','\n'.join(output))
    save(work/'nix-progress.json',dict(phase='publishing',step=1,total=1,percent=92.0,eta_seconds=15,
         updated=int(time.time()),log=prioritize(read_events(work)+parsed['log'],400)))
    total,stats=nar_drive.prepare_local(work,output)
    save(work/'transfer.json',dict(paths=total,**stats))
    save(work/'cleaned.json',dict(end=time.time(),mode='local',revision=rev))
    append_event(work,'F','SKIP',f'已跳过 {stats.get("skipped",0)} 条公网或已有缓存路径',f'闭包总路径 {total} 条')
    save(work/'nix-progress.json',dict(phase='done',step=total,total=total,percent=100.0,eta_seconds=0,
         updated=int(time.time()),log=prioritize(read_events(work)+parsed['log'],400)))
    return work

def build(ssh,host,key,pin,rev,output,work,reconnect,deadline,vcpu=8):
    def left():
        remaining=deadline-time.monotonic()
        if remaining<=0: raise TimeoutError('GCE time limit reached')
        return remaining
    remote='ssh-ng://'+host+'?'+urlencode({'ssh-key':str(key),'base64-ssh-public-host-key':pin,'compress':'true'})
    nix=Path(shutil.which('nix')).resolve()
    package=nix.parent.parent
    if not nix_publish.STORE.fullmatch(str(package)): raise ValueError('Nix CLI not pinned')
    subs=' '.join([*nar_drive.PUBLIC_SUBSTITUTERS,'http://127.0.0.1:17892/forge?priority=55','http://127.0.0.1:17891?priority=60'])
    keys=' '.join([*nar_drive.PUBLIC_KEYS,KEY,PUB])
    cache_cfg=(f"printf 'extra-substituters = {subs}\\nextra-trusted-public-keys = {keys}\\n' | sudo tee -a /etc/nix/nix.conf >/dev/null && "
               "printf 'ClientAliveInterval 15\\nClientAliveCountMax 2\\n' | sudo tee /etc/ssh/sshd_config.d/forge.conf >/dev/null && "
               "sudo systemctl reload ssh 2>/dev/null || true")
    setup=nix_remote.SETUP.replace('install -y nix-bin','install -y nix-bin git ca-certificates').replace(
        'sudo systemctl restart nix-daemon',cache_cfg+' && sudo systemctl restart nix-daemon')
    sp.run([*ssh,setup],check=True,timeout=left())
    sp.run([*ssh,nix_remote.VERIFY],check=True,timeout=left())
    sp.run(['nix','copy','--to',remote,'--substitute-on-destination',str(package)],check=True,timeout=left())
    scripts=Path(__file__).parent
    data=sp.check_output(['tar','-C',scripts,'-cf','-','drive.py','nar_guest.py'])
    sp.run([*ssh,'umask 077 && mkdir -p ~/forge-nar && tar -xf - -C ~/forge-nar'],input=data,
           check=True,timeout=left())
    forward=None
    def start_forward():
        nonlocal forward
        if reconnect is None: return
        stop_forward()
        forward=sp.Popen([*ssh,'-N','-oServerAliveInterval=15','-oServerAliveCountMax=2',
                          '-R','127.0.0.1:17891:127.0.0.1:17891','-R','127.0.0.1:17892:127.0.0.1:17892'],
                         stdout=sp.DEVNULL,stderr=sp.DEVNULL)
    def stop_forward():
        nonlocal forward
        if forward and forward.poll() is None:
            forward.terminate()
            try: forward.wait(timeout=3)
            except sp.TimeoutExpired: forward.kill()
        forward=None
    # The build command runs over SSH, including preferLocalBuild derivations.
    # Public caches are pulled directly; private caches are read-only reverse-forwarded without credentials.
    base=['sudo',str(nix),'--extra-experimental-features','nix-command flakes','--store','local']
    cmd=shlex.join(base+['build','-L','--fallback','--builders','','--max-jobs',str(vcpu//2),'--cores','2','--no-update-lock-file',
                          '--no-write-lock-file','--out-link','/home/builder/rins-result','--print-out-paths',*targets(rev)])
    script='mkdir -p ~/rins; cd ~/rins; if mkdir started 2>/dev/null; then nohup bash -c '+shlex.quote(
        cmd+' >path 2>log; echo $? > exit.tmp; mv exit.tmp exit')+' </dev/null >/dev/null 2>&1 & fi'
    try:
        start_forward()
        for attempt in range(4):
            try:
                if forward and forward.poll() is not None: start_forward()
                sp.run([*ssh,script],check=True,timeout=min(60,left()))
                started_ts=int(time.time())
                body=''
                while True:
                    if forward and forward.poll() is not None: start_forward()
                    probe=sp.check_output([*ssh,
                        'cd ~/rins && (if test -f exit; then echo "EXIT=$(cat exit)"; else echo "EXIT=running"; fi); '
                        'echo "---LOG---"; tail -c 524288 ~/rins/log 2>/dev/null || true'],
                        timeout=min(60,left()),text=True,errors='replace')
                    head_line,_,body=probe.partition('---LOG---\n')
                    if body: (work/'nix.log').write_text(body)
                    status=head_line.strip().removeprefix('EXIT=')
                    prog=parse_nix_log(body,started=started_ts,now=int(time.time()))
                    prog['log']=prioritize(read_events(work)+prog['log'],400)
                    prog['updated']=int(time.time())
                    save(work/'nix-progress.json',prog)
                    if status!='running': break
                    time.sleep(min(15,left()))
                if status!='0':
                    sp.run([*ssh,'tail -c 5000 ~/rins/log'],timeout=min(30,left()))
                    append_event(work,'E','ERROR',f'云端 Nix 编译退出码 {status}',body[-1500:])
                    raise ValueError('NixOS/Home Manager build failed on GCE')
                verify_outputs(sp.check_output([*ssh,'cat ~/rins/path'],text=True,timeout=left()),output)
                closure=json.loads(sp.check_output([*ssh,shlex.join(base+['path-info','-r','--json','--json-format','1',*output])],timeout=left()))
                prev_log=read(work/'nix-progress.json').get('log',[])
                append_event(work,'I','EXPORT',f'编译完成，正在过滤 {len(closure)} 条闭包路径并导出新增 NAR','\n'.join(output))
                save(work/'nix-progress.json',dict(phase='publishing',step=len(closure),total=len(closure),
                     percent=96.0,eta_seconds=60,updated=int(time.time()),
                     log=prioritize(prev_log+[['','S','UPLOAD','正在过滤公网与已有缓存并上传新增路径到 Google Drive','']],400)))
                guest=[*ssh,'python3','-B','/home/builder/forge-nar/nar_guest.py','/home/builder/forge-nar/cache']
                stats=nar_drive.prepare(guest,work,output,closure,nix_bin=str(nix))
                save(work/'transfer.json',dict(paths=len(closure),**stats))
                append_event(work,'F','SKIP',f'已跳过 {stats.get("skipped",0)} 条公网或已有缓存路径',f'新上传 {stats.get("new",0)} 条 NAR')
                save(work/'nix-progress.json',dict(phase='done',step=len(closure),total=len(closure),
                     percent=100.0,eta_seconds=0,updated=int(time.time()),
                     log=prioritize(prev_log+[['','F','UPLOAD',f'已验证并上传 {stats.get("new",0)} 条新增 NAR（跳过 {stats.get("skipped",0)} 条）','']],400)))
                return output
            except (sp.CalledProcessError,sp.TimeoutExpired):
                if attempt==3 or nix_remote.connected(ssh): raise
                left()
                reconnect()
                start_forward()
    finally:
        stop_forward()
