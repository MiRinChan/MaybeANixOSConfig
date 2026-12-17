"""Local executor. The board never supplies a shell command."""
import datetime as dt
import json, os, re, shutil, subprocess as sp, sys, time
from pathlib import Path
from nix_prewarm import calc_lock_jpy
ROOT=Path.home()/'.local/state/gce-build'
ZONE='us-central1-a'
HERE=Path(__file__).resolve().parent
BRANCH_OR_VER=re.compile(r'(?:\d{4,5}|\d{2,3}\.\d+\.\d+(?:\+g[0-9a-f]{7,40}\+chromium-\d+\.\d+\.\d+\.\d+)?)')

def require(ok):
    if not ok: raise ValueError('Control guard rejected the operation')

def read(p): return json.loads(p.read_text())
def put(p,v):
    tmp=p.with_suffix('.next')
    tmp.write_text(json.dumps(v))
    tmp.replace(p)

def cef_spent_jpy(root=None):
    base=root or ROOT
    total=0
    for p in base.glob('web-*.reserved'):
        try:
            d=json.loads(p.read_text())
            total+=int(d['cap']) if isinstance(d,dict) and d.get('cap') else 300
        except (OSError,ValueError,TypeError):
            total+=300
    return total

def validate(msg,latest,now):
    require(isinstance(msg,dict))
    fields={'action','job','created','id'}
    act=msg.get('action')
    if act=='prebuild':
        require(isinstance(msg.get('rev'),str) and re.fullmatch('[a-f0-9]{40}',msg['rev']))
        require(msg.get('profile')=='small')
        fields.update(['rev','profile'])
        if 'minutes' in msg:
            require(type(msg['minutes']) is int and 30<=msg['minutes']<=360)
            fields.add('minutes')
    elif act=='start':
        import cold
        require(isinstance(msg.get('branch'),str) and bool(BRANCH_OR_VER.fullmatch(msg['branch'].strip())))
        require(msg.get('profile') in cold.E2)
        fields.update(['branch','profile'])
        if 'minutes' in msg:
            require(type(msg['minutes']) is int and 30<=msg['minutes']<=360)
            fields.add('minutes')
    elif act=='stop' and 'target' in msg:
        require(msg['target'] in ('cef','nix'))
        fields.add('target')
    require(set(msg)==fields)
    require(act in ('start','stop','prebuild','reset_quota') and re.fullmatch('[a-f0-9]{24}',msg['id']))
    require(msg['job']==latest and re.fullmatch('build-[a-f0-9]{16}',latest))
    require(type(msg['created'])==int and -5<=now-msg['created']<=90)

def allowance(config,now,profile='cef-e2',branch='8078',minutes=None,root=None):
    base=root or ROOT
    policy=read(base/'board-policy.json')
    require(all(policy[k]==config[k] for k in ('project','billing')))
    require(policy['trial_confirmed'] is True and policy['verified']<=now<policy['expires']-7*3600)
    mins=int(minutes) if minutes is not None else (180 if profile=='cef-e2' else 360)
    require(30<=mins<=360)
    cap=calc_lock_jpy(mins)
    require(policy['credit']>=2*cap and cap<=policy['limit']<=policy['credit'])
    saved=cef_spent_jpy(base)
    require(saved+cap<=policy['limit'])
    return dict(config,profile=profile,branch=branch,currency='JPY',zone=ZONE,minutes=mins,
                trial_confirmed=True,credit=policy['credit'],hourly=70,transfer=60,cap=cap,
                expires=policy['expires'],checked=policy['verified'])

def cloud(config,*args):
    return json.loads(sp.check_output(['gcloud','--quiet','--project',config['project'],'compute',
                                       *args,'--format=json'],timeout=75) or b'[]')

def check_vm(vm,name,identity):
    require(str(vm['id'])==identity and vm['name']==name and vm['labels']['temporary-builder']==name)
    require(vm['machineType'].endswith('/e2-standard-8') and vm['zone'].endswith('/'+ZONE))
    require(len(vm['disks'])==1 and vm['disks'][0]['boot'] and vm['disks'][0]['autoDelete'])
    require(vm['disks'][0]['source'].endswith('/disks/'+name))
    require(vm['scheduling']['instanceTerminationAction']=='DELETE')

def stop(work,config):
    name=work.name
    require(read(work/'connection.json')['profile'] in ('cef-e2','cef-e2-cold') and not (work/'finished.json').exists())
    identity=(work/'instance-id').read_text().strip()
    if cloud(config,'instances','list','--filter=name='+name+' AND zone:('+ZONE+')'):
        vm=cloud(config,'instances','describe',name,'--zone='+ZONE)
        check_vm(vm,name,identity)
        cloud(config,'instances','delete',name,'--zone='+ZONE,'--delete-disks=boot')
    for kind in ('instances','disks'):
        require(not cloud(config,kind,'list','--filter=name='+name))
    put(work/'finished.json',dict(end=time.time(),stopped=True))
    (work/'id').unlink(missing_ok=True)

def stop_nix(config):
    sp.run(['systemctl','--user','stop','forge-manual-rins.service'],check=False)
    pending_file=ROOT/'prewarm/pending.json'
    rev=read(pending_file).get('rev','') if pending_file.is_file() else ''
    run_file=ROOT/'prewarm/runs'/(rev+'.json') if re.fullmatch('[a-f0-9]{40}',rev) else None
    job_rec=read(run_file) if run_file and run_file.is_file() else {}
    cand_name=job_rec.get('cloud_job') or ((ROOT/'latest-nix-job').read_text().strip() if (ROOT/'latest-nix-job').is_file() else '')
    if cand_name and re.fullmatch('build-[0-9a-f]{16}',cand_name):
        nwork=ROOT/cand_name
        if (nwork/'instance-id').is_file() and not (nwork/'cleaned.json').is_file():
            identity=(nwork/'instance-id').read_text().strip()
            if cloud(config,'instances','list','--filter=name='+cand_name+' AND zone:('+ZONE+')'):
                vm=cloud(config,'instances','describe',cand_name,'--zone='+ZONE)
                check_vm(vm,cand_name,identity)
                cloud(config,'instances','delete',cand_name,'--zone='+ZONE,'--delete-disks=boot')
            for kind in ('instances','disks'):
                require(not cloud(config,kind,'list','--filter=name='+cand_name))
            put(nwork/'cleaned.json',dict(end=time.time(),instance_id=identity,stopped=True))
            put(nwork/'finished.json',dict(end=time.time(),stopped=True,reason='cancelled'))
            (nwork/'id').unlink(missing_ok=True)
    if run_file and job_rec.get('status') in ('building','publishing'):
        from log_extract import append_event
        if cand_name and (ROOT/cand_name).is_dir():
            append_event(ROOT/cand_name,'W','CLEAN','已手动停止构建并销毁云端实例','')
        job_rec.update(status='stopped',end=time.time())
        put(run_file,job_rec)

def reset_trial_quota(config,now):
    require(sp.run(['systemctl','--user','is-active','--quiet','forge-manual-rins.service']).returncode!=0)
    policies=[p for p in (ROOT/'board-policy.json',ROOT/'prewarm/nix-gce/policy.json') if p.is_file()]
    require(bool(policies))
    for p in policies:
        pol=read(p)
        require(all(pol.get(k)==config[k] for k in ('project','billing')))
        require(pol.get('trial_confirmed') is True and now<pol.get('expires',0))
    archive=ROOT/'reset-archive'/str(int(now))
    moved=0
    for item in [*ROOT.glob('web-*.reserved'),*(ROOT/'prewarm/nix-gce').glob('????-??-*.reserved')]:
        archive.mkdir(parents=True,exist_ok=True)
        shutil.move(str(item),str(archive/item.name))
        moved+=1
    for p in policies:
        pol=read(p)
        pol['verified']=int(now)
        put(p,pol)
    return moved

def trigger_sync():
    sp.run(['systemctl','--user','start','--no-block','cef-board-sync.service'],check=False)

def board(cmd,data=None):
    return sp.check_output(['ssh','-oBatchMode=yes','-oConnectTimeout=6','lightsail',
                            'cd ~/.local/share/cef-board && '+cmd],input=data,timeout=12)

def tick():
    msg=json.loads(board("if test -s action.json; then cat action.json; else echo null; fi"))
    if not msg: return
    if not isinstance(msg,dict) or not re.fullmatch('[a-f0-9]{24}',str(msg.get('id',''))): return
    rid=msg['id']
    latest=(ROOT/'latest-job').read_text().strip()
    work=ROOT/latest
    result='rejected'
    try:
        now=time.time()
        validate(msg,latest,now)
        config=read(ROOT/'project.json')
        flag=ROOT/('action-'+rid)
        with flag.open('x') as f: f.write(str(now))
        if msg['action']=='prebuild':
            from prewarm import sync
            from nix_prewarm import allowance as nix_allowance
            mins=msg.get('minutes')
            nix_allowance(ROOT,config,now,minutes=mins)
            task=sync()
            require(task.get('run_id') and task['rev']==msg['rev'])
            require(msg.get('profile')=='small')
            extra=['--minutes',str(mins)] if mins else []
            sp.run(['systemd-run','--user','--collect','--unit=forge-manual-rins',
                    '--property=UMask=0077','--property=Nice=15','--property=IOSchedulingClass=idle',
                    '--setenv=PATH='+os.environ['PATH'],
                    sys.executable,'-Bu',str(HERE/'builder.py'),'prewarm','build',msg['rev'],*extra],check=True)
            result='prebuilding'
        elif msg['action']=='stop':
            if msg.get('target')=='nix' or ('target' not in msg and (work/'finished.json').exists()):
                stop_nix(config)
            else:
                require(not (work/'finished.json').exists())
                stop(work,config)
            result='stopped'
            trigger_sync()
        elif msg['action']=='reset_quota':
            require((work/'finished.json').exists())
            reset_trial_quota(config,now)
            result='reset'
            trigger_sync()
        else:
            require((work/'finished.json').exists())
            import cold
            from cef_profiles import resolve_target
            from web_plans import single,choices
            branch,pin=resolve_target(msg['branch'],ROOT)
            profile=msg['profile']
            mins=msg.get('minutes')
            if (ROOT/'budget.json').is_file():
                signature,_=single(ROOT,config,branch,profile,now)
                extra=['--budget-digest',signature]
            else:
                if profile==cold.WARM:
                    from releases import read as read_releases
                    require(any(r.get('branch')==branch and r.get('revision')==pin['cef'] for r in read_releases(ROOT)))
                allowance(config,now,profile=profile,branch=branch,minutes=mins,root=ROOT)
                extra=['--web-id',rid,*(['--minutes',str(mins)] if mins else [])]
            from builder import builder_available
            require(builder_available(ROOT,cloud(config,'instances','list','--filter=labels.temporary-builder:*'),'cef'))
            sp.run(['systemd-run','--user','--collect','--unit=cef-web-'+rid,
                    '--setenv=PATH='+os.environ['PATH'],'--property=UMask=0077',
                    sys.executable,'-Bu',str(HERE/'builder.py'),'cef',branch,'--profile',profile,
                    '--create',*extra],check=True)
            result='starting'
    finally:
        board('python3 queuectl.py',json.dumps(dict(id=rid,result=result)).encode())

if __name__=='__main__':
    os.umask(0o077)
    tick()
