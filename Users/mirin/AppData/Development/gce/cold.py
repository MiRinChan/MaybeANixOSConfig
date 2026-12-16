"""Offline cold-build estimates and guards. No billing or provisioning calls."""
import argparse
import json
from pathlib import Path

COLD = 'cef-e2-cold'
WARM = 'cef-e2'
E2 = (WARM,COLD)
MINUTES = 360
HOURLY_USD = 0.31
ZONE = 'us-central1-a'

def estimate(seconds):
    # Scenario bounds, not measured E2 cold performance. Reserve preparation,
    # archive transfer and deletion time separately from the inner build.
    return [dict(relative_time=factor, minutes=round(seconds*factor/60+45),
                 usd=round((seconds*factor/3600+.75)*HOURLY_USD,2),
                 within_deadline=seconds*factor+2700 <= MINUTES*60)
            for factor in (1,1.25,1.5,2)]

def plan(argv):
    from cef_profiles import profile
    parser=argparse.ArgumentParser(prog='gce-build plan')
    parser.add_argument('branch')
    args=parser.parse_args(argv)
    p=profile(args.branch,COLD)
    baseline=Path.home()/'.local/state/gce-build/cef-8078-v2/build.json'
    seconds=json.loads(baseline.read_text())['build_seconds'] if baseline.exists() else None
    print(json.dumps(dict(branch=args.branch,chromium=p['chromium'],profile=COLD,
        machine='e2-standard-8',zone=ZONE,disk_gib=250,memory_gib=32,jobs=6,
        timeout_minutes=MINUTES,restore_gib=0,local_8078_seconds=seconds,
        scenarios=estimate(seconds) if seconds else [],
        timeout_compute_disk_ip_usd=round(MINUTES/60*HOURLY_USD,2),
        excludes=['traffic','tax','credits'],creates_instance=False),indent=2))

def validate(args,b):
    if args.profile!=COLD: return
    if getattr(args,'web_id',None) and b.get('authorized_pool') is True:
        if (args.job!='cef' or args.zone!=ZONE or args.restore_gib!=0 or
                not (30<=int(b.get('minutes',0))<=MINUTES) or b.get('branch')!=args.target or
                b.get('profile')!=COLD or b.get('hourly',0)<70 or b.get('transfer',0)<60):
            raise SystemExit('Invalid pooled cold E2 parameters')
        return
    if (args.job!='cef' or args.web_id or args.zone!=ZONE or args.restore_gib!=0 or
            b.get('minutes')!=MINUTES or b.get('branch')!=args.target or
            b.get('profile')!=COLD or b.get('authorized_pool') or
            b.get('currency')!='JPY' or b.get('hourly',0)<70 or b.get('transfer',0)<60):
        raise SystemExit('Cold E2 requires a separate branch-specific 360-minute JPY budget and zero restore')

def warm_cache(meta,branch,cap,measured=None):
    if not meta or not meta.get('shards') or cap<=0: return False
    from shards import recommendation
    if sum(item['size'] for item in meta['shards'])>recommendation(meta,cap*2**30,measured): return False
    release=meta.get('release')
    if not release: return branch=='8078'
    from cef_profiles import profile
    p=profile(branch,WARM)
    return (release.get('branch')==branch and release.get('revision')==p['cef']
            and release.get('chromium_revision')==p['commit'] and release.get('depot_tools')==p['depot'])
