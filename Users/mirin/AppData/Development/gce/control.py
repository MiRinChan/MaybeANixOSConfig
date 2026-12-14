"""Local executor. Only two operations exist. The board never supplies a shell command."""
import datetime as dt
import json, os, re, subprocess as sp, sys, time
from pathlib import Path
ROOT=Path.home()/'.local/state/gce-build'
ZONE='us-central1-a'
HERE=Path(__file__).resolve().parent

def require(ok):
    if not ok: raise ValueError('Control guard rejected the operation')

def read(p): return json.loads(p.read_text())
def put(p,v):
    tmp=p.with_suffix('.next')
    tmp.write_text(json.dumps(v))
    tmp.replace(p)

def validate(msg,latest,now):
    require(isinstance(msg,dict))
    fields={'action','job','created','id'}
    if msg.get('action')=='prebuild':
        require(isinstance(msg.get('rev'),str) and re.fullmatch('[a-f0-9]{40}',msg['rev']))
        require(msg.get('profile')=='small')
        fields.update(['rev','profile'])
    if msg.get('action')=='start':
        from cef_profiles import PROFILES
        import cold
        require(isinstance(msg.get('branch'),str) and msg['branch'] in PROFILES)
        require(msg.get('profile') in cold.E2 and msg['profile'] in PROFILES[msg['branch']]['machines'])
        fields.update(['branch','profile'])
    require(set(msg)==fields)
    require(msg['action'] in ('start','stop','prebuild') and re.fullmatch('[a-f0-9]{24}',msg['id']))
    require(msg['job']==latest and re.fullmatch('build-[a-f0-9]{16}',latest))
    require(type(msg['created'])==int and -5<=now-msg['created']<=90)

def allowance(config,now):
    policy=read(ROOT/'board-policy.json')
    require(all(policy[k]==config[k] for k in ('project','billing')))
    require(policy['trial_confirmed'] is True and policy['verified']<=now<policy['expires']-7*3600)
    require(policy['credit']>=2*300 and 300<=policy['limit']<=policy['credit'])
    saved=sum(300 for _ in ROOT.glob('web-*.reserved'))
    require(saved+300<=policy['limit'])
    return dict(config,profile='cef-e2',zone=ZONE,minutes=180,trial_confirmed=True,
                credit=policy['credit'],hourly=70,transfer=60,cap=300,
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
    vm=cloud(config,'instances','describe',name,'--zone='+ZONE)
    check_vm(vm,name,identity)
    cloud(config,'instances','delete',name,'--zone='+ZONE,'--delete-disks=boot')
    for kind in ('instances','disks'):
        require(not cloud(config,kind,'list','--filter=name='+name))
    put(work/'finished.json',dict(end=time.time(),stopped=True))
    (work/'id').unlink(missing_ok=True)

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
        validate(msg,latest,time.time())
        config=read(ROOT/'project.json')
        flag=ROOT/('action-'+rid)
        with flag.open('x') as f: f.write(str(time.time()))
        if msg['action']=='prebuild':
            from prewarm import sync
            from nix_prewarm import allowance as nix_allowance
            nix_allowance(ROOT,config,time.time())
            task=sync()
            require(task.get('run_id') and task['rev']==msg['rev'])
            require(msg.get('profile')=='small')
            sp.run(['systemd-run','--user','--collect','--unit=forge-manual-rins',
                    '--property=UMask=0077','--property=Nice=15','--property=IOSchedulingClass=idle',
                    '--setenv=PATH='+os.environ['PATH'],str(Path.home()/'.forge/gce-build'),'prewarm','build',msg['rev']],check=True)
            result='prebuilding'
        elif msg['action']=='stop':
            stop(work,config)
            result='stopped'
        else:
            require((work/'finished.json').exists())
            import cold
            from web_plans import single,choices
            branch,profile=msg['branch'],msg['profile']
            if branch=='8078' and profile==cold.WARM:
                allowance(config,time.time())
                extra=['--web-id',rid]
            else:
                signature,_=single(ROOT,config,branch,profile,time.time())
                extra=['--budget-digest',signature]
            require(any(p['branch']==branch and p['profile']==profile and not p['reason']
                        for p in choices(ROOT,config,time.time(),1)))
            require(not cloud(config,'instances','list','--filter=labels.temporary-builder:*'))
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
