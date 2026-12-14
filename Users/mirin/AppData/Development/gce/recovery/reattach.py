"""Follow the original E2 cold compiler after a dropped SSH stream. Never provision."""
import fcntl
import json
import os
from pathlib import Path
import re
import subprocess as sp
import sys
import time
sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
from builder import ROOT, require
from control import cloud,check_vm
from controller import prepare,finalize
from live import atomic
from cold import COLD,ZONE,HOURLY_USD
from cef_profiles import profile
from nix_remote import delete_owned

PROBE="""set -e
cd ~/work/src/chromium/src/out/Release_GN_x64
if test -s ~/release.json && test -s ~/libcef.tar.zst; then echo ready
elif pgrep -u builder -x siso >/dev/null || pgrep -u builder -f '^bash .*/cef[.]sh build ' >/dev/null; then echo building
elif test -s ~/continued.exit; then echo failed
elif test -e ~/continued.started; then echo continuing
else echo interrupted; fi
wc -l < siso_metrics.json
tail -1 .ninja_log | cut -f4 | head -c 250
"""

def main(name):
    require(re.fullmatch('build-[0-9a-f]{16}',name),'Invalid job')
    w=ROOT/name
    lock=(ROOT/'lock').open('a')
    fcntl.flock(lock,fcntl.LOCK_EX|fcntl.LOCK_NB)
    config=json.loads((ROOT/'project.json').read_text())
    budget=json.loads((w/'spent.json').read_text())
    c=json.loads((w/'connection.json').read_text())
    branch=(w/'branch').read_text().strip()
    profile(branch,COLD)
    require(c['profile']==budget['profile']==COLD and budget['branch']==branch and
            c['minutes']==budget['minutes']==360 and budget['project']==config['project'] and
            budget['zone']==ZONE and not (w/'finished.json').exists(),'Unexpected job')
    deadline=c['started']+c['minutes']*60
    identity=(w/'instance-id').read_text().strip()
    zone='--zone='+ZONE
    def verify():
        vm=cloud(config,'instances','describe',name,zone)
        check_vm(vm,name,identity)
        require(int(vm['scheduling']['maxRunDuration']['seconds'])==21600,'Unexpected TTL')
    verify()
    ssh=['ssh','-i',str(w/'id'),'-oIdentitiesOnly=yes','-oBatchMode=yes',
         '-oConnectTimeout=16','-oServerAliveInterval=20','-oServerAliveCountMax=3',
         '-oHostKeyAlias='+c['ip'],'-p',str(c['port']),'-oStrictHostKeyChecking=yes',
         '-oUserKnownHostsFile='+str(w/'known'),'builder@127.0.0.1']
    interrupted=0
    while time.time()<deadline:
        if (w/'finished.json').exists(): return
        try:
            rows=sp.check_output([*ssh,PROBE],timeout=40,text=True).splitlines()
        except (sp.SubprocessError,OSError):
            print('Connection unavailable',flush=True)
            time.sleep(15)
            continue
        phase,count=rows[:2]
        print(time.strftime('%T'),phase,count,flush=True)
        atomic(w/'follow.json',dict(phase=phase,steps=int(count),time=time.time(),
                                    target=rows[2] if len(rows)>2 else ''))
        if phase=='ready':
            verify()
            drive,job=prepare(branch,config['project'],cold_start=True)
            finalize(ssh,config['project'],branch,w,drive,job,
                     dict(chosen=[],stats=dict(cache_mode='cold',restore_bytes=0,restore_seconds=0)))
            verify()
            compute=['gcloud','--quiet','--project',config['project'],'compute']
            def info(*args):return json.loads(sp.check_output([*args,'--format=json']))
            delete_owned(info,lambda *cmd:sp.run(cmd,check=True),compute,name,zone,identity)
            end=time.time()
            seconds=end-c['started']
            (w/'id').unlink(missing_ok=True)
            atomic(w/'finished.json',dict(end=end,instance_seconds=round(seconds,2),
                                          estimated_usd=round(seconds*HOURLY_USD/3600,4)))
            return
        if phase=='failed': raise SystemExit('Inspect continued.log')
        interrupted=interrupted+1 if phase=='interrupted' else 0
        if interrupted>=2 and time.time()<deadline-180:
            verify()
            resume="""set -eu
test ! -e ~/continued.started && test ! -e ~/release.json || exit 0
if pgrep -u builder -x siso >/dev/null || pgrep -u builder -f '^bash .*/cef[.]sh build ' >/dev/null; then exit 0; fi
mkdir ~/continued.started
cd ~/work/src/chromium/src/out/Release_GN_x64
cp siso_metrics.json ~/before-disconnect.jsonl
sed '/^ccache -z$/d' ~/scripts/cef.sh > ~/scripts/continue-build.sh
nohup bash -c 'bash ~/scripts/continue-build.sh build """+branch+""" cef-e2-cold; echo $? > ~/continued.exit' </dev/null > ~/continued.log 2>&1 &
"""
            sp.run([*ssh,resume],check=True,timeout=45)
        time.sleep(30)
    for attempt in range(15):
        if (w/'finished.json').exists(): return
        if all(not cloud(config,kind,'list','--filter=name='+name) for kind in ('instances','disks')):
            (w/'id').unlink(missing_ok=True)
            atomic(w/'finished.json',dict(end=time.time(),stopped=True,reason='timeout',
                  instance_seconds=21600,estimated_usd=round(6*HOURLY_USD,2)))
            return
        time.sleep(20)
    raise SystemExit('Resource cleanup not confirmed')

if __name__=='__main__':
    os.umask(0o077)
    main(sys.argv[1])
