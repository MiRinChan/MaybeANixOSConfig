"""Run in a disposable container with read-only source and a trusted Ninja command list."""
import hashlib, os, shlex, subprocess as sp, tempfile, time
from pathlib import Path
src=Path('/home/builder/work/src/chromium/src')
commands=[shlex.split(line)[1:] for line in Path('/commands').read_text().splitlines() if line.startswith('ccache ')]
assert commands
def stat():
    return {k:int(v) for k,v in (line.split() for line in sp.check_output(['ccache','--print-stats'],text=True).splitlines())}
def digest(p):
    return hashlib.sha256(p.read_bytes()).hexdigest()
with tempfile.TemporaryDirectory() as tmp:
    root=Path(tmp)
    for name in ['a','b']:
        tree=root/name/'src/chromium/src'
        tree.mkdir(parents=True)
        for f in src.iterdir():
            if f.name!='out': (tree/f.name).symlink_to(f)
    baseline={}
    for mode in ['legacy','mapped']:
        os.environ.update(CCACHE_DIR=str(root/mode),CCACHE_COMPILERCHECK='content',CCACHE_HASHDIR='true')
        for name,out in [('a','Release_GN_x64'),('a','CacheTest'),('b','Other')]:
            os.environ['CCACHE_BASEDIR']=str(root/name)
            cwd=root/name/'src/chromium/src/out'/out
            cwd.mkdir(parents=True,exist_ok=True)
            os.chdir(cwd)
            if not Path('gen').exists(): Path('gen').symlink_to(src/'out/Release_GN_x64/gen')
            before=stat()
            elapsed=0
            for args in commands:
                obj=Path(args[args.index('-o')+1])
                dep=Path(args[args.index('-MF')+1])
                obj.parent.mkdir(parents=True,exist_ok=True)
                start=time.monotonic()
                sp.run(['ccache' if mode=='legacy' else '/wrapper',*args],check=True)
                elapsed+=time.monotonic()-start
                cached=digest(obj),digest(dep)
                obj.unlink()
                dep.unlink()
                sp.run(args,check=True)
                assert cached==(digest(obj),digest(dep))==baseline.setdefault(obj,cached),obj
            after=stat()
            counts=[after[k]-before[k] for k in ('direct_cache_hit','preprocessed_cache_hit','cache_miss')]
            print(mode,name,out,*counts,round(elapsed,3),'objects and dependencies identical',flush=True)
            if mode=='mapped' and out!='Release_GN_x64': assert counts[0]==len(commands)
    os.chdir('/')
