"""Build the same allowlist for the board and the local queue consumer."""
import hashlib
import json
from types import SimpleNamespace
import cold
from cef_profiles import PROFILES
from builder import budget
from releases import read

def single(root,config,branch,profile,now):
    raw=(root/'budget.json').read_bytes()
    b=json.loads(raw)
    args=SimpleNamespace(project=config['project'],billing=config['billing'],job='cef',
                         target=branch,profile=profile,zone=cold.ZONE,web_id=None,
                         restore_gib=0 if profile==cold.COLD else 8)
    if b.get('branch')!=branch or b.get('authorized_pool') or b.get('web') is not True:
        raise ValueError('Unbound web budget')
    cold.validate(args,b)
    minutes=budget(b,args,now)
    if profile==cold.WARM and minutes!=180: raise ValueError('Unexpected warm time limit')
    return hashlib.sha256(raw).hexdigest(),min(b['checked']+900,b['expires']-25200)

def choices(root,config,now,remaining):
    cached={r['branch'] for r in read(root) if r['branch'] in PROFILES and
            r['revision']==PROFILES[r['branch']]['cef']}
    baseline=root/'cef-8078-v2/build.json'
    seconds=json.loads(baseline.read_text())['build_seconds'] if baseline.exists() else None
    estimates=cold.estimate(seconds)[:2] if seconds else []
    rows=[]
    for branch,p in PROFILES.items():
        for profile in cold.E2:
            if profile not in p['machines']: continue
            warm=profile==cold.WARM
            pool=warm and branch=='8078'
            reason=None
            until=None
            if warm and branch not in cached:
                reason='缺少匹配的缓存，请先冷构建。'
            elif pool:
                if not remaining: reason='8078 热构建额度已用完或过期。'
            else:
                try: _,until=single(root,config,branch,profile,now)
                except (OSError,KeyError,TypeError,ValueError,SystemExit):
                    reason='没有适用于此分支和模式的有效网页预算。'
            hours=3 if warm else 6
            jpy_rate=155
            est_jpy=[dict(e,jpy=round(e['usd']*jpy_rate)) for e in ([] if warm else estimates)]
            rows.append(dict(branch=branch,profile=profile,chromium=p['chromium'],
                             revision=p['cef'][:8],hours=hours,until=until,
                             limit=round(cold.HOURLY_USD*hours,2),
                             limit_jpy=round(cold.HOURLY_USD*hours*jpy_rate),
                             lock_jpy=300 if pool else None,
                             estimates=est_jpy,
                             remaining=remaining if pool else None,reason=reason))
    return rows
