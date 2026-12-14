"""Independently recheck a finished E2 job using Drive and Compute read APIs."""
import argparse
import json
from pathlib import Path
import re
import subprocess as sp
import sys

sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
from cef_profiles import profile
from drive import check, Drive
from shards import load_manifest, verify, VERSION
from releases import ROOT, BRANCH
from control import cloud

def report(name):
    check(re.fullmatch('build-[a-f0-9]{16}',name),'Invalid job')
    work=ROOT/name
    branch=(work/'branch').read_text().strip()
    check(BRANCH.fullmatch(branch),'Invalid branch')
    finished=json.loads((work/'finished.json').read_text())
    check(finished.get('end') and not finished.get('stopped'),'Not a completed build')
    spent=json.loads((work/'spent.json').read_text())
    config=json.loads((ROOT/'project.json').read_text())
    check(config['project']==spent['project'],'Project changed')
    for kind in ('instances','disks'):
        check(not cloud(config,kind,'list','--filter=name='+name),'Remaining '+kind)
    check(not (work/'id').exists(),'Ephemeral SSH key still present')
    entries=[json.loads(line) for line in (work/'metrics.jsonl').read_text().splitlines()]
    version=next(item['version'] for item in reversed(entries) if item.get('event')=='commit')
    check(VERSION.fullmatch(version),'Invalid manifest name')
    class Reader:
        base='gdrive:gce-build/cef/'+branch+'/v2'
        index=Drive.index
    reader=Reader()
    meta=load_manifest(reader,version)
    check(meta==json.loads((work/version).read_text()),'Local manifest differs')
    release=meta['release']
    pins=json.loads((work/'pins.json').read_text()) if (work/'pins.json').exists() else profile(branch,spent['profile'])
    check(release['build']==name and release['branch']==branch and meta['artifact'] and
          release['revision']==pins['cef'] and release['chromium']==pins['chromium'] and
          release['chromium_revision']==pins['commit'] and release['depot_tools']==pins['depot'],
          'Wrong release identity')
    artifacts=reader.index('artifacts')
    verify(meta,reader.index('objects'),artifacts)
    sdk=Path(sp.check_output([str(Path.home()/'.forge/gce-build'),'fetch',meta['artifact'],
                              '--branch',branch],text=True).strip())
    header=(sdk/'include/cef_version.h').read_text()
    check(f'#define CEF_VERSION "{release["cef"]}"' in header,'Wrong SDK version')
    check((sdk/'Release/libcef.so').stat().st_size>2**20,'Missing libcef')
    return dict(build=name,branch=branch,cef=release['cef'],manifest=version,
                sdk=str(sdk),sha256=meta['artifact'],archive_bytes=artifacts[meta['artifact']]['size'],
                shard_count=len(meta['shards']),shard_bytes=sum(x['size'] for x in meta['shards']),
                stats=meta['stats'],cleanup_verified=True,instance_seconds=finished['instance_seconds'],
                estimated_usd=finished['estimated_usd'])

if __name__=='__main__':
    parser=argparse.ArgumentParser()
    parser.add_argument('job')
    print(json.dumps(report(parser.parse_args().job),indent=2))
