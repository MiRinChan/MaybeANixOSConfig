"""Read build identifiers on the builder. Never include its environment wholesale."""
import hashlib
import json
import os
from pathlib import Path
import re
import subprocess

def sha(path):
    with path.open('rb') as f:
        return hashlib.file_digest(f,'sha256').hexdigest()

def get(*cmd):
    return subprocess.check_output(cmd,text=True).strip()

def mapping():
    return dict(path_map='cwd-v1',wrapper_sha256=sha(Path(__file__).with_name('cef-ccache.sh')))

def collect(work, packaged=True):
    source=work/'src/chromium/src'
    output=Path('out')/os.environ['GN_OUT_CONFIGS']
    info=dict(
                revision=get('git','-C',source/'cef','rev-parse','HEAD'),
                chromium_revision=get('git','-C',source,'rev-parse','HEAD'),
                depot_tools=get('git','-C',work/'depot_tools','rev-parse','HEAD'),
                arch=get('uname','-m'),mode='Release',
                compiler_sha256=sha(source/'third_party/llvm-build/Release+Asserts/bin/clang'),
                gn_sha256=sha(source/output/'args.gn'),gn_defines=os.environ['GN_DEFINES'],
                source=str(source),output=str(output),
                ccache={k:get('ccache','-k',k) for k in ('base_dir','compiler_check','hash_dir')})

    if os.environ.get('FORGE_CEF_PATH_MAP')=='cwd-v1':
        wrapper=Path('/home/builder/scripts/cef-ccache.sh')
        if (not os.access(wrapper,os.X_OK) or sha(wrapper)!=mapping()['wrapper_sha256']
                or not re.search(r'^cc_wrapper\s*=\s*"/home/builder/scripts/cef-ccache.sh"\s*$',(source/output/'args.gn').read_text(),re.M)):
            raise SystemExit('Missing or mismatched CEF path mapping')
        info['ccache'].update(mapping())
    if packaged:
        header,=(source/'cef/binary_distrib').glob('cef_binary_*_linux64_minimal/include/cef_version.h')
        version=re.search(r'^#define CEF_VERSION "([^"]+)"',header.read_text(),re.M)[1]
        info.update(cef=version,chromium=version.split('+chromium-')[-1])
    return info

if __name__=='__main__':
    print(json.dumps(collect(Path.cwd())))
