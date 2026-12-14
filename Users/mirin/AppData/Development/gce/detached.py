"""Launch once on the guest and reconnect by log offset, never by rebuilding."""
import shlex
import subprocess as sp
import sys
import time

from drive import check

def launch(branch,profile):
    from cef_profiles import profile as lookup
    lookup(branch,profile)
    inner=f"""bash ~/scripts/cef.sh build {branch} {profile}
rc=$?
printf '%s\\n' "$rc" > ~/forge-build/exit.next && mv ~/forge-build/exit.next ~/forge-build/exit"""
    return f"""set -eu
umask 077
if mkdir ~/forge-build 2>/dev/null; then
  nohup bash -c {shlex.quote(inner)} </dev/null > ~/forge-build/output 2>&1 &
  echo $! > ~/forge-build/pid
else
  test -s ~/forge-build/pid
fi"""

def poll(offset):
    return f"""set -eu
cd ~/forge-build
if test -s exit; then cat exit
elif kill -0 "$(cat pid)" 2>/dev/null; then echo active
else echo lost; fi
tail -c +{offset+1} output | head -c 2097152"""

def follow(ssh,work,branch,profile,reconnect,deadline):
    launched=False
    failures=0
    with (work/'progress.log').open('ab') as log:
        while time.time()<deadline:
            try:
                if not launched:
                    sp.run([*ssh,launch(branch,profile)],check=True,timeout=60)
                    launched=True
                chunk=sp.check_output([*ssh,poll(log.tell())],timeout=90)
            except (sp.CalledProcessError,sp.TimeoutExpired) as exc:
                if isinstance(exc,sp.CalledProcessError) and exc.returncode!=255:
                    raise
                failures+=1
                if failures>4 or not reconnect: raise
                reconnect()
                continue
            failures=0
            status,sep,data=chunk.partition(b'\n')
            check(sep and (status==b'active' or status.isdigit()),'Remote build process missing')
            if data:
                log.write(data)
                log.flush()
                sys.stdout.buffer.write(data)
            if len(data)==2097152: continue
            if status!=b'active':
                check(status==b'0','CEF build failed, see progress.log')
                return
            time.sleep(15)
    raise TimeoutError('E2 controller reached the original instance deadline')
