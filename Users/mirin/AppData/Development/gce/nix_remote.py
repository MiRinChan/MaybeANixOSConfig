"""Bounded recovery for the same pinned SSH host. No VM creation here."""
import subprocess as sp
import time

SETUP=('sudo apt-get update -qq && sudo DEBIAN_FRONTEND=noninteractive apt-get install -y nix-bin && '
       'sudo usermod -aG nix-users builder && '
       "echo 'trusted-users = root builder' | sudo tee -a /etc/nix/nix.conf && "
       'sudo systemctl restart nix-daemon')
VERIFY="id -nG | tr ' ' '\\n' | grep -Fx nix-users && nix-store --version && test -S /nix/var/nix/daemon-socket/socket"

def connected(ssh):
    try:
        return sp.run([*ssh,'true'],timeout=24,stdout=sp.DEVNULL).returncode==0
    except sp.TimeoutExpired:
        return False

def execute(ssh,build,reconnect,deadline):
    def remaining():
        left=deadline-time.monotonic()
        if left<=0: raise TimeoutError('Nix build time limit reached')
        return left
    ready=False
    for attempt in range(3):
        try:
            if not ready:
                sp.run([*ssh,SETUP],check=True,timeout=remaining())
                # A new login is needed to see secondary group membership.
                sp.run([*ssh,VERIFY],check=True,timeout=min(60,remaining()))
                ready=True
            output=sp.run(build,check=True,text=True,stdout=sp.PIPE,timeout=remaining())
            return output.stdout.splitlines()
        except sp.CalledProcessError:
            if attempt==2 or connected(ssh): raise
            remaining()
            reconnect()

def delete_owned(info,run,compute,name,zone,expected_id):
    current=info(*compute,'instances','describe',name,zone)
    disks=current.get('disks',[])
    if not (current['id']==expected_id and current.get('name')==name
            and current.get('labels',{}).get('temporary-builder')==name
            and current['zone'].endswith('/'+zone.split('=',1)[1])
            and len(disks)==1 and disks[0].get('autoDelete') and disks[0].get('boot')
            and disks[0]['source'].endswith('/disks/'+name)):
        raise SystemExit('Instance identity or boot disk changed; refusing deletion')
    run(*compute,'instances','delete',name,zone,'--delete-disks=boot')
    for resource in ('instances','disks'):
        if info(*compute,resource,'list','--filter=name='+name+' AND zone:('+zone.split('=',1)[1]+')'):
            raise SystemExit('Temporary resource still present: '+resource)
