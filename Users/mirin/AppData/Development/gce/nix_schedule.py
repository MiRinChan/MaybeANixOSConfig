"""Opt-in cache-first scheduling for one pinned Nix installable."""
import json
import os
import re
import subprocess as sp
import sys
from pathlib import Path
from attic_cache import options

DRV=re.compile(r'/nix/store/[a-z0-9]{32}-[A-Za-z0-9+._?=-]+\.drv')
def inspect(target):
    if not target or target.startswith('-'):
        raise SystemExit('Specify one trusted Nix target')
    proc=sp.run(['nix','build','--no-link','--dry-run','--json','--no-write-lock-file',
                 '--builders','','--log-format','internal-json',*options(),target],
                capture_output=True,text=True,env=dict(os.environ,LC_ALL='C'))
    if proc.returncode:
        raise SystemExit('Nix evaluation failed: '+proc.stderr[-1000:])
    rows=json.loads(proc.stdout)
    if len(rows)!=1: raise SystemExit('Expected exactly one derivation')
    drv=rows[0].get('drvPath','')
    outs=rows[0].get('outputs',{})
    if not DRV.fullmatch(drv) or not outs or not all(re.fullmatch('[A-Za-z0-9_+-]+',x) for x in outs):
        raise SystemExit('Cannot pin this target to named derivation outputs')
    # Unknown log formats or interrupted cache queries cannot justify provisioning.
    needs_build=False
    warning=False
    for line in proc.stderr.splitlines():
        if not line.startswith('@nix '):
            warning=True
            continue
        event=json.loads(line[5:])
        if event.get('action')!='msg': continue
        msg=event['msg'].strip()
        if event.get('level')==0 and msg==drv: needs_build=True
        if event.get('level') in (0,1) and re.search(
                r'error:|failed to|unable to|disabling binary cache|not signed|could not|timed out',msg,re.I):
            warning=True
    local=all(isinstance(path,str) and Path(path).exists() for path in outs.values())
    route='local' if local else 'build' if needs_build and not warning else 'substitute-or-local'
    return dict(route=route,installable=drv+'^'+','.join(sorted(outs)),outputs=outs,cache_warning=warning)

def dispatch(args):
    plan=inspect(args.target)
    remote=args.gce and plan['route']=='build'
    if args.plan:
        print(json.dumps(dict(plan,request_gce=remote,creates_instance=False),indent=2))
        return False
    if not remote:
        print('Forge:',plan['route'],file=sys.stderr)
        sp.run(['nix','build','--no-link','--print-out-paths','--builders','',*options(),plan['installable']],check=True)
        return False
    args.job='nix'
    args.target=plan['installable']
    args.profile='small'
    args.create=True
    return True

def confirm(args,info,compute):
    if not args.gce: return True
    if info(*compute,'instances','list','--filter=labels.temporary-builder:*'):
        raise SystemExit('Another temporary builder is present')
    # The target may have become available during quota checks.
    return dispatch(args)
