"""Fetch one immutable CEF SDK from Drive. stdout is the resulting path."""
import argparse, fcntl, hashlib, subprocess, tempfile, tarfile
from pathlib import Path

def digest(path):
    with path.open('rb') as f:
        return hashlib.file_digest(f,'sha256').hexdigest()

def resolve(key,branch=None,refresh=False):
    import releases
    if branch and not releases.BRANCH.fullmatch(branch):
        raise SystemExit('Invalid branch')
    if branch and releases.NAME.fullmatch(key):
        return branch,key
    records=releases.refresh() if refresh else releases.read()
    row=releases.select(records,key,branch)
    if not row and not refresh:
        row=releases.select(releases.refresh(),key,branch)
    if not row:
        raise SystemExit('Unknown release. Run gce-build releases --refresh')
    return row['branch'],row['sha256']


def download(archive,branch,sha):
    import time
    partial=archive.with_suffix('.partial')
    remote=f'gdrive:gce-build/cef/{branch}/v2/artifacts/{sha}'
    for attempt in range(4):
        offset=partial.stat().st_size if partial.exists() else 0
        if offset and digest(partial)==sha:
            partial.replace(archive)
            return
        with partial.open('ab') as out:
            proc=subprocess.run(['rclone','cat',remote,'--offset',str(offset),'--retries','1'],stdout=out)
        if proc.returncode==0:
            if digest(partial)!=sha:
                partial.unlink()
                if offset and attempt<3: continue
                raise SystemExit('SHA-256 mismatch')
            partial.replace(archive)
            return
        if attempt<3: time.sleep(2**attempt)
    raise SystemExit('Transfer interrupted. Repeat fetch to resume.')


def main(args):
    parser=argparse.ArgumentParser(prog='gce-build fetch')
    parser.add_argument('id',help='Build ID, CEF version, Chromium version or SHA-256')
    parser.add_argument('--branch')
    parser.add_argument('--refresh',action='store_true')
    group=parser.add_mutually_exclusive_group()
    group.add_argument('--archive',action='store_true')
    group.add_argument('--nix',action='store_true')
    opts=parser.parse_args(args)
    branch,sha=resolve(opts.id,opts.branch,opts.refresh)
    base=Path.home()/'.cache/forge'
    base.mkdir(parents=True,exist_ok=True)
    archive=base/(sha+'.tar.zst')
    with (base/(sha+'.lock')).open('a') as lock:
        fcntl.flock(lock,fcntl.LOCK_EX)
        if not archive.exists() or digest(archive)!=sha:
            download(archive,branch,sha)
        if opts.archive: return print(archive)
        if opts.nix:
            subprocess.run(['nix-store','--add-fixed','sha256',archive],check=True)
            return
        dest=base/sha
        if not dest.exists():
            with tempfile.TemporaryDirectory(dir=base) as tmp:
                with subprocess.Popen(['zstd','-dc',archive],stdout=subprocess.PIPE) as proc:
                    with tarfile.open(fileobj=proc.stdout,mode='r|') as tar:
                        tar.extractall(tmp,filter='data')
                    proc.stdout.read()
                    if proc.wait(): raise SystemExit('Corrupt zstd stream')
                sdk,=(Path(tmp)/'binary_distrib').glob('cef_binary_*_linux64_minimal')
                for rel in ['include/cef_app.h','Release/libcef.so','Resources/icudtl.dat','CMakeLists.txt']:
                    if not (sdk/rel).is_file(): raise SystemExit('Missing '+rel)
                sdk.rename(dest)
        print(dest)
