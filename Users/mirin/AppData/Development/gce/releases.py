"""Index immutable, content-addressed final manifests. Never index snapshots."""
import argparse
import fcntl
import json
from pathlib import Path
import re
import subprocess
import tempfile

from shards import FORMAT, NAME, VERSION, digest, encode

ROOT = Path.home()/'.local/state/gce-build'
BRANCH = re.compile(r'(?:master|[0-9]{4,5})')
BUILD = re.compile(r'(?:build-[a-f0-9]{16}|local-[a-f0-9]{64})')
# Pre-catalog releases. Only these verified manifest digests have known provenance.
LEGACY = {
    'dee0c5b7a7bc5ecef3c08ae1daa42a0344f21070924bcb72b6984cd27f4dca06': 'build-6752b9bf129c58fe',
    'd01514811cc1c7c5e2b541634f62a3c93c10c66c7433c1dc5b84cd8f3c209852': 'local-277279fe9351b51d398023119ff961e7abd12a0b261e335f5749b1dd183bc928',
}
FIELDS = ('cef','chromium','revision','chromium_revision','depot_tools','arch','mode',
          'compiler_sha256','gn_sha256','gn_defines','source','output','ccache')

def legacy(build):
    info = dict(build=build, cef='156.0.34+g69a489b+chromium-156.0.8078.129',
                chromium='156.0.8078.129', revision='69a489b1dd77e5af1f2523665120b4f882cd39d6',
                arch='x86_64', mode='Release')
    if build.startswith('build-'):
        info.update(chromium_revision='1a2e4e6fe632976b81792a677a258fff32de7c05',
                    depot_tools='132599ebbd8d22d1b1bd5ea703a6d3bc493edd71',
                    compiler_sha256='aca5917e4cd8a4d75abbc0da1b1453f70ed4ae07708efb66a8b923678c1a7897',
                    gn_sha256='51e3ed7dba591fd119c7abe1edfbb0f4021a4210753f8edbef52c3e6b08a1c3f',
                    source='/home/builder/work/src/chromium/src',output='out/Release_GN_x64',
                    ccache=dict(base_dir='/home/builder/work',compiler_check='content',hash_dir='true'))
    return info

def parse(path, branch):
    match = VERSION.fullmatch(path.name)
    if not match or not BRANCH.fullmatch(branch) or digest(path) != match[1]:
        raise ValueError('Invalid manifest digest or path: '+path.name)
    meta = json.loads(path.read_bytes())
    if meta['format'] != FORMAT or str(meta['created']) != path.name.split('-')[0]:
        raise ValueError('Invalid manifest format')
    sha = meta.get('artifact')
    if not sha or meta.get('kind') == 'snapshot':
        return None
    if not NAME.fullmatch(sha) or not meta['shards']:
        raise ValueError('Invalid SDK manifest')
    desc = meta.get('release', {})
    if match[1] in LEGACY:
        if branch != '8078': raise ValueError('Unexpected legacy branch')
        desc = legacy(LEGACY[match[1]])
    build = desc.get('build','local-'+sha)
    if not BUILD.fullmatch(build) or desc.get('branch',branch) != branch:
        raise ValueError('Invalid release identity')
    short = build[-8:] if build.startswith('build-') else sha[:8]
    return dict(build=build,id=short,branch=branch,sha256=sha,created=meta['created'],
                manifest=path.name,**{k:desc.get(k) for k in FIELDS})

def read(root=ROOT):
    p = root/'releases-v1.json'
    return json.loads(p.read_bytes()) if p.exists() else []

def merge(records,root=ROOT):
    root.mkdir(mode=0o700,parents=True,exist_ok=True)
    with (root/'releases.lock').open('a') as lock:
        fcntl.flock(lock,fcntl.LOCK_EX)
        data = {r['build']:r for r in read(root)}
        for r in records:
            if r is None: continue
            old = data.get(r['build'])
            if old and (old['sha256'],old['branch']) != (r['sha256'],r['branch']):
                raise ValueError('Conflicting published build: '+r['build'])
            if not old or r['created'] > old['created']: data[r['build']] = r
        result = sorted(data.values(),key=lambda r:r['created'],reverse=True)
        with tempfile.TemporaryDirectory(dir=root) as tmp:
            p=Path(tmp)/'index'
            p.write_bytes(encode(result))
            p.replace(root/'releases-v1.json')
        return result

def refresh(root=ROOT):
    # One immutable manifest is the publication record. No shared Drive pointer to overwrite.
    with tempfile.TemporaryDirectory() as tmp:
        subprocess.run(['rclone','copy','gdrive:gce-build/cef',tmp,
                        '--include','/*/v2/manifests/*.json','--max-depth','4',
                        '--retries','4','--transfers','4'],check=True)
        files=[p for p in Path(tmp).glob('*/v2/manifests/*.json')
               if BRANCH.fullmatch(p.parents[2].name)]
        if not files: raise ValueError('No published manifests found')
        return merge([parse(p,p.parents[2].name) for p in files],root)

def select(records,key,branch=None):
    key=key.removeprefix('#')
    hits=[r for r in records if (not branch or branch==r['branch']) and
          key in (r['build'],r['build'].removeprefix('build-'),r['id'],r['sha256'],
                  r['cef'],(r['cef'] or '').split('+')[0],r['chromium'])]
    if len(hits)>1 and not NAME.fullmatch(key):
        raise SystemExit('Ambiguous release. Choose a full ID: '+', '.join(r['build'] for r in hits))
    return hits[0] if hits else None

def main(args):
    parser=argparse.ArgumentParser(prog='gce-build releases')
    parser.add_argument('--refresh',action='store_true')
    parser.add_argument('--json',action='store_true')
    parser.add_argument('--branch')
    opts=parser.parse_args(args)
    rows=refresh() if opts.refresh or not read() else read()
    rows=[r for r in rows if not opts.branch or r['branch']==opts.branch]
    if opts.json: print(json.dumps(rows,indent=2))
    else:
        for r in rows:
            print(r['branch'],r['cef'] or '?',r['build'],r['sha256'])

def remember(path,branch):
    # The checked Drive manifest is authoritative. A local indexing failure must
    # not delay instance teardown or invalidate a completed transfer.
    try:
        merge([parse(path,branch)])
    except (OSError,KeyError,TypeError,ValueError) as error:
        import sys
        print('Index update failed, run gce-build releases --refresh:',error,file=sys.stderr)
