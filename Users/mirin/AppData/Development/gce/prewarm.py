"""Read successful GitHub Actions notifications and build only on request. Never activate a NixOS generation."""
import argparse
import fcntl
import json
import os
from pathlib import Path
import re
import shutil
import subprocess as sp
import tempfile
import time
import urllib.request
import urllib.error

HOME=Path.home()
STATE=HOME/'.local/state/gce-build/prewarm'
TARGET='nixosConfigurations.rins.config.system.build.toplevel'

def save(path,data):
    path.parent.mkdir(parents=True,exist_ok=True)
    with tempfile.NamedTemporaryFile(dir=path.parent,mode='w',delete=False) as f:
        json.dump(data,f)
    os.replace(f.name,path)

def read(path):
    return json.loads(path.read_text()) if path.exists() else {}

SLUG='MiRinChan/MaybeANixOSConfig'
URL='https://github.com/'+SLUG+'.git'
def head():
    rows=sp.check_output(['git','ls-remote','--exit-code',URL,'refs/heads/master'],text=True,
                         env=dict(os.environ,GIT_TERMINAL_PROMPT='0'),timeout=30).split()
    if len(rows)!=2 or rows[1]!='refs/heads/master' or not re.fullmatch('[a-f0-9]{40}',rows[0]):
        raise ValueError('Invalid master response')
    return rows[0]

def check_signal(rev):
    api='https://api.github.com/repos/'+SLUG+'/actions/workflows/forge-ready.yml/runs?branch=master&head_sha='+rev+'&per_page=10'
    try:
        with urllib.request.urlopen(api,timeout=25) as r:
            data=json.loads(r.read(2**20))
    except urllib.error.HTTPError as exc:
        if exc.code not in (403,429): raise
        # Keep GitHub credentials inside the local gh process.
        gh=shutil.which('gh') or str(HOME/'.nix-profile/bin/gh')
        data=json.loads(sp.check_output([gh,'api','--hostname','github.com',api.removeprefix('https://api.github.com')],timeout=25))
    for item in data['workflow_runs']:
        if (item.get('event') in ('push','workflow_dispatch') and item['head_branch']=='master'
                and item['head_sha']==rev and item['conclusion']=='success'
                and item['head_repository']['full_name']==SLUG
                and item['display_title']=='Forge rins '+rev):
            return item['id']
    return None

def sync():
    with (STATE/'sync.lock').open('a') as lock:
        fcntl.flock(lock,fcntl.LOCK_EX)
        return refresh()

def refresh():
    rev=head()
    job=read(STATE/'pending.json')
    if job.get('rev')==rev and job.get('run_id'): return job
    signal=check_signal(rev)
    job=dict(rev=rev,queued=time.time(),run_id=signal)
    save(STATE/'pending.json',job)
    return job

def run(expected):
    if not re.fullmatch('[a-f0-9]{40}',expected): raise SystemExit('Specify the full displayed revision')
    job=sync()
    rev=job['rev']
    if rev!=expected or head()!=expected: raise SystemExit('Master changed. Review the new commit first.')
    if not job['run_id']: raise SystemExit('Waiting for GitHub Actions')
    record=STATE/'runs'/(rev+'.json')
    import builder,nix_prewarm,nar_drive
    from types import SimpleNamespace
    root=STATE.parent
    previous=read(record)
    if previous.get('status')=='ready' and previous.get('cloud_job'):
        return
    job.update(start=time.time(),status='building')
    save(record,job)
    args=SimpleNamespace(job='nix',target=nix_prewarm.target(rev),create=True,profile='small',
                         zone='us-central1-a',web_id=None,gce=False,rins_revision=rev)
    try:
        if shutil.disk_usage(STATE).free<2*2**30: raise RuntimeError('Insufficient metadata space')
        with (root/'lock').open('a') as lock:
            fcntl.flock(lock,fcntl.LOCK_EX|fcntl.LOCK_NB)
            prior=previous.get('cloud_job','')
            work=root/prior if re.fullmatch('build-[0-9a-f]{16}',prior) else None
            if (work and (work/'cleaned.json').is_file() and (work/'nar-plan.json').is_file()
                    and read(work/'spent.json').get('revision')==rev):
                args.work=work
                args.instance_id=read(work/'cleaned.json')['instance_id']
                args.output=nix_prewarm.expected_path(rev)
                if read(work/'nar-plan.json')['output']!=args.output:
                    raise ValueError('Saved output does not match revision')
            else:
                nix_prewarm.allowance(root,read(root/'project.json'),time.time())
                args.output=nix_prewarm.expected_path(rev)
                builder.provision(args,Path(__file__).parent,None)
                work=args.work
            if not (work/'cleaned.json').exists(): raise RuntimeError('Missing cleanup receipt')
            job.update(cloud_job=work.name,status='publishing',output=args.output)
            save(record,job)
            result=nar_drive.publish(root,work,
                    dict(kind='gce-job',revision=rev,target=args.target,profile=args.profile,
                         instance_id=args.instance_id))
            if set(result['outputs'])!={args.output} or result['caches'][0]['mode']!='metadata':
                raise ValueError('Missing cache verification')
            save(work/'finished.json',dict(end=time.time(),cleaned=True))
            job.update(status='ready',end=time.time())
            save(record,job)
    except BaseException as exc:
        if hasattr(args,'work'): job['cloud_job']=args.work.name
        save(record,dict(job,status='failed',error=str(exc)[:500],end=time.time()))
        raise

def status():
    pending=read(STATE/'pending.json')
    if pending:
        job=read(STATE/'runs'/(pending['rev']+'.json'))
        if job and not job.get('cloud_job') and job.get('status')=='ready': job={}
        print(json.dumps(job or dict(pending,status='candidate' if pending.get('run_id') else 'waiting-ci'),indent=2))
    else: print('No local commit queued')
    print(json.dumps(read(STATE/'cef.json'),indent=2))

def main(argv):
    parser=argparse.ArgumentParser(prog='gce-build prewarm')
    parser.add_argument('action',choices=['sync','build','status','scan','daily'])
    parser.add_argument('revision',nargs='?')
    opts=parser.parse_args(argv)
    action=opts.action
    if bool(opts.revision)!=(action=='build'): parser.error('Only build requires a revision')
    os.umask(0o077)
    STATE.mkdir(mode=0o700,parents=True,exist_ok=True)
    if action=='sync': return print(json.dumps(sync()))
    if action=='status': return status()
    with (STATE/('nix.lock' if action=='build' else 'cef.lock')).open('a') as lock:
        fcntl.flock(lock,fcntl.LOCK_EX|fcntl.LOCK_NB)
        if action=='build': return run(opts.revision)
        from cef_watch import scan
        return scan(action=='daily')

if __name__=='__main__':
    import sys
    main(sys.argv[1:])
