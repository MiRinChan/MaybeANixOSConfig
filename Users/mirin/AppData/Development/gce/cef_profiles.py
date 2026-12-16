"""Pinned CEF inputs. The inspect command does not access GCP or Drive."""
import argparse
import ast
import hashlib
import json
import os
from pathlib import Path
import subprocess
import urllib.request

DEPOT = '132599ebbd8d22d1b1bd5ea703a6d3bc493edd71'
AUTOMATE = '94d3ddd1e0d35482132f45dc101a593c9371b6eb2d8ff4af6cfe2734d2e48c6a'
PROFILES = {
    '8078': dict(cef='69a489b1dd77e5af1f2523665120b4f882cd39d6',
                 chromium='156.0.8078.129', commit='1a2e4e6fe632976b81792a677a258fff32de7c05',
                 machines=['cef-e2','cef-e2-cold','c4'],depot=DEPOT,automate=AUTOMATE),
    '8127': dict(cef='89004482e7003e635a6178275ac8c294c1512103',
                 chromium='158.0.8127.108', commit='5ff9b21a37fbc784561076fb23670ae4694bb605',
                 machines=['cef-e2','cef-e2-cold','c4'],depot=DEPOT,automate=AUTOMATE),
}

def custom_pins_path(root=None):
    base = Path(root) if root else (Path.home() / '.local/state/gce-build')
    return base / 'cef-pins.json'

def all_profiles(root=None):
    merged = dict(PROFILES)
    p = custom_pins_path(root)
    if p.is_file():
        try:
            for k, v in json.loads(p.read_text()).items():
                if isinstance(v, dict) and 'cef' in v and 'chromium' in v:
                    merged[k] = v
        except ValueError:
            pass
    return merged

def resolve_target(target, root=None):
    import re
    target = str(target).strip()
    known = all_profiles(root)
    if target in known:
        PROFILES[target] = known[target]
        return target, known[target]
    import cef_watch
    idx = cef_watch.versions()
    if re.fullmatch(r'\d{4,5}', target):
        matches = [(k, v) for k, v in idx.items() if cef_watch.VERSION.fullmatch(v)[4] == target]
        if not matches:
            raise ValueError(f'No upstream Linux64 stable CEF release found for branch {target}')
        chosen = max(matches)[1]
    else:
        exact = [v for v in idx.values() if target in (v, v.split('+')[0])]
        if len(exact) != 1:
            raise ValueError(f'Specify an exact CEF branch or Linux64 stable version: {target}')
        chosen = exact[0]
    pin = cef_watch.resolve(chosen)
    pin['machines'] = ['cef-e2', 'cef-e2-cold', 'c4']
    branch = pin['chromium'].split('.')[2]
    path = custom_pins_path(root)
    path.parent.mkdir(parents=True, exist_ok=True)
    saved = {}
    if path.is_file():
        try: saved = json.loads(path.read_text())
        except ValueError: saved = {}
    saved[branch] = pin
    tmp = path.with_suffix('.next')
    tmp.write_text(json.dumps(saved, indent=2))
    tmp.replace(path)
    PROFILES[branch] = pin
    return branch, pin

def profile(branch,machine=None):
    p=PROFILES.get(branch) or all_profiles().get(branch)
    if p and branch not in PROFILES:
        PROFILES[branch]=p
    if not p or (machine and machine not in p['machines']):
        raise SystemExit('Unsupported branch or machine. Run gce-build profiles')
    return p

def fetch(url):
    with urllib.request.urlopen(url,timeout=20) as response:
        return response.read(2**20)

def verify_upstream(p):
    base='https://raw.githubusercontent.com/chromiumembedded/cef/'+p['cef']+'/'
    compat=ast.literal_eval(fetch(base+'CHROMIUM_BUILD_COMPATIBILITY.txt').decode())
    tag='refs/tags/'+p['chromium']
    if compat.get('chromium_checkout')!=tag or compat.get('depot_tools_checkout')!=p['depot']:
        raise SystemExit('CEF compatibility metadata changed')
    if hashlib.sha256(fetch(base+'tools/automate/automate-git.py')).hexdigest()!=p['automate']:
        raise SystemExit('Automation script digest mismatch')
    data=fetch('https://chromium.googlesource.com/chromium/src/+/'+tag+'?format=JSON')
    if json.loads(data.split(b'\n',1)[1])['commit']!=p['commit']:
        raise SystemExit('Chromium commit mismatch')

def inspect(args):
    parser=argparse.ArgumentParser(prog='gce-build profiles')
    parser.add_argument('branch',nargs='?',choices=list(PROFILES))
    parser.add_argument('--verify',action='store_true')
    opts=parser.parse_args(args)
    for branch in ([opts.branch] if opts.branch else PROFILES):
        p=profile(branch)
        if opts.verify: verify_upstream(p)
        print(json.dumps(dict(branch=branch,verified=opts.verify,**p)))

def verify_tree(branch):
    p=profile(branch)
    work=Path('/home/builder/work')
    src=work/'src/chromium/src'
    if src.resolve()!=src or os.environ.get('GN_OUT_CONFIGS')!='Release_GN_x64':
        raise SystemExit('Incorrect CEF build path')
    for folder,expected in [(work/'depot_tools',p['depot']),(src,p['commit']),(src/'cef',p['cef'])]:
        if subprocess.check_output(['git','-C',folder,'rev-parse','HEAD'],text=True).strip()!=expected:
            raise SystemExit('Unexpected revision in '+str(folder))
    for key,value in [('compiler_check','content'),('hash_dir','true'),('base_dir',str(work))]:
        if subprocess.check_output(['ccache','-k',key],text=True).strip()!=value:
            raise SystemExit('Incorrect ccache '+key)
    for item in ['out/Release_GN_x64/args.gn','third_party/llvm-build/Release+Asserts/bin/clang',
                 'third_party/llvm-build/Release+Asserts/bin/ld.lld']:
        if not (src/item).is_file(): raise SystemExit('Missing '+item)
    if branch=='8078' and p['cef']=='69a489b1dd77e5af1f2523665120b4f882cd39d6':
        subprocess.run(['bash',Path(__file__).with_name('profile8078.sh')],check=True,stdout=subprocess.DEVNULL)

if __name__=='__main__':
    import sys
    action,branch,machine=sys.argv[1:]
    selected=Path(__file__).with_name('release-pin.json')
    if selected.exists():
        pin=json.loads(selected.read_text())
        if pin['chromium'].split('.')[2]!=branch: raise SystemExit('Wrong branch')
        PROFILES[branch]=pin
    p=profile(branch,machine)
    if action=='pins':
        print(p['cef'],p['depot'],p['automate'])
    elif action=='check':
        verify_tree(branch)
        from provenance import collect
        print(json.dumps(collect(Path.cwd(),packaged=False)))
    else:
        raise SystemExit('Invalid action')
