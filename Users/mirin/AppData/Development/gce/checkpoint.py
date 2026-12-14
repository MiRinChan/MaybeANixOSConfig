"""Cold E2 checkpoints. The controller commits snapshots and acknowledges them by digest."""
from pathlib import Path
from contextlib import contextmanager
import hashlib
import json
import os
import shutil
import subprocess as sp
import sys
import tempfile
import time

from drive import GIB, Window, check, command
from live import Snapshots, atomic, stage
from shards import VERSION, commit, encode, load_manifest, publish_data, verify


def previous(state):
    path=state/'checkpoint.json'
    return json.loads(path.read_text()) if path.exists() else dict(entries={},shards=[],at=0)


def snapshot(root,state,job,upload,window):
    if (Path.home()/'build.json').exists():
        return None
    check(shutil.disk_usage(state).free>45*GIB,'Low staging space')
    old=previous(state)
    with tempfile.TemporaryDirectory(dir=state) as tmp:
        delta=Path(tmp)
        changes=stage(root,delta,old['entries'],False)
        size=sum(item[1] for item in changes.values())
        if not changes or (not job.get('flush') and size<512*1024**2 and time.time()-old['at']<1800):
            return None
        result=publish_data(delta,state,job['objects'],{},upload,window,
            parent=old,restored=set(),stats=dict(delta_bytes=size,delta_files=len(changes)))
        result.update(kind='snapshot',build=job['build'],branch=job['branch'],
                      environment=json.loads((Path.home()/'environment.json').read_text()))
        old['entries'].update(changes)
        old.update(shards=result['shards'],at=time.time(),sha=hashlib.sha256(encode(result)).hexdigest())
        atomic(state/'candidate.json',old)
        return result


def acknowledge(state,version):
    candidate=state/'candidate.json'
    check(json.loads(candidate.read_text())['sha']==VERSION.fullmatch(version)[1],'Stale acknowledgment')
    candidate.replace(state/'checkpoint.json')


def once(ssh,work,branch,drive,flush=False):
    from controller import transfer
    check(json.loads(command('rclone','about','gdrive:','--json'))['free']>150*GIB,'Drive reserve')
    job=dict(mode='publish',snapshot=True,flush=flush,objects=drive.index('objects'),build=work.name,branch=branch)
    result=transfer(ssh,job,drive,None)
    if not result:
        print('No eligible changes',flush=True)
        return
    check(result['kind']=='snapshot' and result['build']==work.name and not result['artifact'],'Invalid snapshot')
    folder=work/'snapshots'
    folder.mkdir(exist_ok=True)
    version=commit(drive,folder,result,Window(3))
    check(VERSION.fullmatch(version),'Invalid checkpoint version')
    sp.run([*ssh,'python3 ~/scripts/checkpoint.py '+version],check=True,timeout=60)
    atomic(folder/'latest.json',dict(version=version,count=len(result['shards']),
           size=sum(s['size'] for s in result['shards']),created=result['created']))
    # Limit recycling to this job. Other builds and final releases are independent.
    versions=sorted(x for x in drive.index('manifests') if VERSION.fullmatch(x) and (folder/x).exists())
    if len(versions)>3:
        objects=drive.index('objects')
        for name in versions[-3:]:
            meta=load_manifest(drive,name)
            check(meta['kind']=='snapshot' and meta['build']==work.name,'Wrong snapshot')
            verify(meta,objects,{})
        for name in versions[:-3]:
            command('rclone','deletefile',drive.base+'/snapshots/'+name,'--drive-use-trash=true')


@contextmanager
def during_build(work, enabled):
    if not enabled:
        yield
        return
    import threading
    stop=threading.Event()
    def run():
        try:
            if not stop.wait(180):
                monitor(work,stop)
        except Exception as exc:
            print('Checkpoint monitor unavailable:',type(exc).__name__,flush=True)
    thread=threading.Thread(target=run,daemon=True)
    thread.start()
    try:
        yield
    finally:
        stop.set()
        thread.join(timeout=120)


def monitor(work, stop=None):
    import fcntl
    import re
    from releases import BRANCH
    branch=(work/'branch').read_text().strip()
    conf=json.loads((work/'connection.json').read_text())
    check(BRANCH.fullmatch(branch) and re.fullmatch('build-[0-9a-f]{16}',work.name)
          and conf['profile'] in ('cef-e2-cold','cef-e2') and conf['port'],'Invalid cold builder')
    if conf['profile']=='cef-e2':
        spent=json.loads((work/'spent.json').read_text())
        check(spent.get('branch')==branch and VERSION.fullmatch(spent.get('resume_snapshot','')),'No resume budget')
    ssh=['ssh','-i',str(work/'id'),'-oIdentitiesOnly=yes','-oBatchMode=yes',
         '-oConnectTimeout=15','-oServerAliveInterval=30','-oServerAliveCountMax=3',
         '-oHostKeyAlias='+conf['ip'],'-p',str(conf['port']),'-oStrictHostKeyChecking=yes',
         '-oUserKnownHostsFile='+str(work/'known'),'builder@127.0.0.1']
    deadline=conf['started']+60*conf['minutes']
    with (work/'snapshot.lock').open('a') as lock:
        fcntl.flock(lock,fcntl.LOCK_EX|fcntl.LOCK_NB)
        drive=None
        while (work/'id').exists() and not (work/'finished.json').exists() and time.time()<deadline-120:
            if stop and stop.is_set(): return
            start=time.monotonic()
            try:
                ready=sp.run([*ssh,'test ! -s ~/build.json'],timeout=45)
                if ready.returncode==1: return
                ready.check_returncode()
                if not drive: drive=Snapshots('gdrive:gce-build/cef/'+branch+'/v2')
                if stop and stop.is_set(): return
                flush=deadline-time.time()<=300
                once(ssh,work,branch,drive,flush=flush)
                if flush: return
            except Exception as exc:
                print('Retry at next scan:',type(exc).__name__,flush=True)
            wake=min(600,max(30,deadline-time.time()-285))
            while time.monotonic()-start<wake:
                if (work/'finished.json').exists() or not (work/'id').exists(): return
                if stop is None: time.sleep(10)
                elif stop.wait(10): return


if __name__=='__main__':
    os.umask(0o077)
    if sys.argv[1]=='monitor':
        monitor(Path(sys.argv[2]))
    else:
        acknowledge(Path.home()/'.cef-transfer',sys.argv[1])
