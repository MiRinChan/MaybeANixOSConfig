"""Check Linux CEF stable releases, never infer a release from a Chromium push."""
import ast
import datetime as dt
import hashlib
import json
import re
import sys
import time
import urllib.request
import releases
from prewarm import STATE,read,save
from cef_profiles import fetch,verify_upstream

INDEX='https://cef-builds.spotifycdn.com/index.json'
VERSION=re.compile(r'(\d{2,3}\.\d+\.\d+)\+g([0-9a-f]{7,40})\+chromium-(\d+\.\d+\.(\d{4,5})\.\d+)')
TZ=dt.timezone(dt.timedelta(hours=8))

def candidates(data):
    result={}
    for row in data['linux64']['versions']:
        m=VERSION.fullmatch(row['cef_version'])
        if (not m or row['channel']!='stable' or row['chromium_version']!=m[3]
                or m[1].split('.')[0]!=m[3].split('.')[0]
                or not any(f['type']=='minimal' for f in row['files'])): continue
        key=tuple(map(int,m[1].split('.')+m[3].split('.')))
        if key in result and result[key]!=m[0]: raise ValueError('Ambiguous version')
        result[key]=m[0]
    if not result: raise ValueError('Empty stable index')
    return result

def versions():
    with urllib.request.urlopen(INDEX,timeout=60) as r:
        return candidates(json.loads(r.read(32*2**20)))

def resolve(version):
    m=VERSION.fullmatch(version)
    revision=json.loads(fetch('https://api.github.com/repos/chromiumembedded/cef/commits/'+m[2]))['sha']
    if not re.fullmatch('[0-9a-f]{40}',revision) or not revision.startswith(m[2]):
        raise ValueError('CEF revision mismatch')
    base='https://raw.githubusercontent.com/chromiumembedded/cef/'+revision+'/'
    compat=ast.literal_eval(fetch(base+'CHROMIUM_BUILD_COMPATIBILITY.txt').decode())
    depot=compat['depot_tools_checkout']
    if not re.fullmatch('[a-f0-9]{40}',depot): raise ValueError('Missing depot pin')
    raw=fetch('https://chromium.googlesource.com/chromium/src/+/refs/tags/'+m[3]+'?format=JSON')
    commit=json.loads(raw.split(b'\n',1)[1])['commit']
    if not re.fullmatch('[a-f0-9]{40}',commit): raise ValueError('Missing Chromium pin')
    p=dict(cef=revision,chromium=m[3],commit=commit,depot=depot,
           automate=hashlib.sha256(fetch(base+'tools/automate/automate-git.py')).hexdigest(),
           machines=['cef-e2','cef-e2-cold'],version=version)
    verify_upstream(p)
    return p

def month(now):
    return dt.datetime.fromtimestamp(now,TZ).strftime('%Y-%m')

def allowed(root,major,now):
    receipts=list(root.glob('????-??-*.reserved'))
    return (not any(x.name.endswith('-'+str(major)+'.reserved') for x in receipts)
            and sum(x.name.startswith(month(now)+'-') for x in receipts)<2)

def reserve(root,major,now,name):
    root.mkdir(parents=True,exist_ok=True)
    if not allowed(root,major,now): raise SystemExit('Major already attempted or monthly limit reached')
    with (root/f'{month(now)}-{major}.reserved').open('x') as f:
        json.dump(dict(build=name,reserved_jpy=750,at=now),f)

def check_budget(b,p):
    if (not b.get('prewarm') or b.get('prewarm')!=p['version'] or b.get('branch')!=p['chromium'].split('.')[2]
            or b.get('web') or b.get('authorized_pool') or b.get('resume_snapshot')
            or b.get('currency')!='JPY' or b.get('profile')!='cef-e2-cold'
            or b.get('minutes')!=360 or b.get('zone')!='us-central1-a'
            or not 0<b['cap']<=750 or b['hourly']<80 or b['transfer']<250):
        raise ValueError('Need a dedicated, matching prewarm budget')

def scan(launch=False):
    index=versions()
    key=max(index)
    version=index[key]
    branch=VERSION.fullmatch(version)[4]
    row=dict(version=version,branch=branch,checked=time.time(),monthly_limit_jpy=1500,max_runs=2)
    def report(status):
        save(STATE/'cef.json',dict(row,status=status))
        print(version,status,flush=True)
    def ready(items):
        return any(int(x['chromium'].split('.')[0])>=key[0] for x in items if x.get('chromium'))
    if ready(releases.read()): return report('covered')
    if not allowed(STATE/'receipts',key[0],time.time()): return report('reserved')
    if not launch: return report('candidate')
    if ready(releases.refresh()): return report('covered')
    p=resolve(version)
    save(STATE/'candidate.json',p)
    b=read(STATE/'budget.json')
    try: check_budget(b,p)
    except (KeyError,ValueError,TypeError): return report('waiting-budget')
    report('checking')
    import builder,cef_profiles
    cef_profiles.PROFILES[branch]=p
    sys.argv=['gce-build','cef',branch,'--profile','cef-e2-cold','--create']
    try:
        builder.main(scheduled=p)
    except BaseException:
        report('blocked-or-failed')
        raise
    report('published')


def requested(argv):
    import argparse,builder,cef_profiles
    parser=argparse.ArgumentParser(prog='gce-build cef-version')
    parser.add_argument('version')
    parser.add_argument('--profile',choices=['cef-e2-cold','cef-e2'],default='cef-e2')
    parser.add_argument('--create',action='store_true')
    opts=parser.parse_args(argv)
    matches=[v for v in versions().values() if opts.version in (v,v.split('+')[0])]
    if len(matches)!=1: raise SystemExit('Choose one exact Linux64 stable version: '+str(matches))
    pin=resolve(matches[0])
    branch=pin['chromium'].split('.')[2]
    cached=[x['build'] for x in releases.read() if x.get('cef')==matches[0]]
    print(json.dumps(dict(branch=branch,pins=pin,available=cached),indent=2),flush=True)
    if not opts.create: return
    cef_profiles.PROFILES[branch]=pin
    sys.argv=['gce-build','cef',branch,'--profile',opts.profile,'--create']
    builder.main()
