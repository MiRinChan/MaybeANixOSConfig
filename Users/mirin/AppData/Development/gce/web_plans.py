"""Build the same allowlist for the board and the local queue consumer."""
import hashlib
import json
from types import SimpleNamespace
import cold
from cef_profiles import all_profiles
from builder import budget
from nix_prewarm import calc_lock_jpy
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

def choices(root,config,now,avail_jpy):
    profiles=all_profiles(root)
    cef_cand=root/'prewarm/cef.json'
    cand_info={}
    if cef_cand.is_file():
        try: cand_info=json.loads(cef_cand.read_text())
        except ValueError: cand_info={}
    cached={r['branch'] for r in read(root) if r.get('branch') in profiles and
            r.get('revision')==profiles[r['branch']]['cef']}
    rows=[]
    for branch,p in sorted(profiles.items(),reverse=True):
        for profile in cold.E2:
            if profile not in p.get('machines',cold.E2): continue
            warm=profile==cold.WARM
            default_min=180 if warm else 360
            default_lock=calc_lock_jpy(default_min)
            reason=None
            until=None
            try: _,until=single(root,config,branch,profile,now)
            except (OSError,KeyError,TypeError,ValueError,SystemExit):
                if warm and branch not in cached:
                    reason='该分支尚无匹配的 Drive 缓存，请先选择冷构建。'
                elif avail_jpy<calc_lock_jpy(30):
                    reason='LibCEF 池可用额度不足或已过期。'
            hours=default_min//60
            rows.append(dict(branch=branch,profile=profile,chromium=p['chromium'],
                             revision=p['cef'][:8],version=p.get('version',''),
                             cached=branch in cached,hours=hours,minutes=default_min,until=until,
                             limit=round(cold.HOURLY_USD*hours,2),
                             limit_jpy=round(cold.HOURLY_USD*hours*155),
                             lock_jpy=default_lock,
                             avail_jpy=avail_jpy,reason=reason))
    if cand_info.get('branch') and cand_info['branch'] not in profiles:
        cb=str(cand_info['branch'])
        ver=str(cand_info.get('version',''))
        cver=ver.split('chromium-')[-1] if 'chromium-' in ver else cb
        rev=ver.split('+g')[1].split('+')[0][:8] if '+g' in ver else ''
        rows.insert(0,dict(branch=cb,profile=cold.COLD,chromium=cver,revision=rev,version=ver,
                           cached=False,hours=6,minutes=360,until=None,
                           limit=round(cold.HOURLY_USD*6,2),limit_jpy=round(cold.HOURLY_USD*6*155),
                           lock_jpy=calc_lock_jpy(360),avail_jpy=avail_jpy,
                           reason='LibCEF 池可用额度不足或已过期。' if avail_jpy<calc_lock_jpy(30) else None))
    return rows
