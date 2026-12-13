import sys, json, re, time, subprocess
from pathlib import Path
base=Path.home()/'.forge'
from status import remote
import releases
import cold
root=Path.home()/'.local/state/gce-build'
if not (root/'latest-job').exists(): raise SystemExit(0)
name=(root/'latest-job').read_text().strip()
if not re.fullmatch(r'build-[0-9a-f]{16}',name): raise SystemExit(1)
work=root/name
c=json.loads((work/'connection.json').read_text())
now=int(time.time())
done=work/'finished.json'
st=dict(job=name,updated=now,started=c['started'],deadline=c['started']+60*c['minutes'],profile=c['profile'],phase='offline',log=[])
if c['profile'] in cold.E2:
    st.update(machine='e2-standard-8',hourly=cold.HOURLY_USD)
st['remaining']=0
try:
    from control import allowance
    allowance(json.loads((root/'project.json').read_text()),now)
    st['remaining']=(json.loads((root/'board-policy.json').read_text())['limit']//300)-len(list(root.glob('web-*.reserved')))
except (OSError,ValueError): pass
from web_plans import choices
st['plans']=choices(root,json.loads((root/'project.json').read_text()),now,st['remaining'])
if done.exists():
    summary=json.loads(done.read_text())
    st.update(phase='stopped' if summary.get('stopped') else 'done',end=summary['end'])
elif not c.get('port'):
    st.update(phase='preparing')
else:
    try:
        data=remote(work,c)
        st['phase']='linking' if 'linking' in data.splitlines() else data.splitlines()[0]
        rows=dict(re.findall(r'^(\w+)\s+(\d+)$',data,re.M))
        st.update(hits=sum(int(rows.get(k,0)) for k in ('direct_cache_hit','preprocessed_cache_hit')),
                  misses=int(rows.get('cache_miss',0)),errors=int(rows.get('bad_input_file',0)))
        (work/'board-counts.json').write_text(json.dumps({k:st[k] for k in ('hits','misses','errors')}))
    except (OSError,subprocess.SubprocessError): pass
if 'hits' not in st and (work/'board-counts.json').exists(): st.update(json.loads((work/'board-counts.json').read_text()))
log=work/'progress.log'
if log.exists():
    with log.open('rb') as f:

        for line in f.read().decode(errors='replace').splitlines():
            m=re.match(r'^\[(\d+)/(\d+)\] ([0-9.hms]+) ([SF]) ([A-Z0-9_]+) ([A-Za-z0-9_.:/+()@-]+)',line)
            if m:
                st.update(step=int(m[1]),total=int(m[2]))
                st['log'].append([m[3],m[4],m[5],m[6][:165]])
    st['log']=st['log'][-80:]
    if (work/'prior.log').exists() and 'step' in st:
        with (work/'prior.log').open('rb') as f:
            f.seek(max(0,(work/'prior.log').stat().st_size-65536))
            old=re.findall(rb'\[(\d+)/\d+\]',f.read())
            if old:
                st['step']+=int(old[-1])
                st['total']+=int(old[-1])
                st['resumed']=True
    # Siso elapsed time is relative to each invocation.
    series={}
    for line in log.read_bytes().splitlines():
        m=re.match(rb'^\[(\d+)/\d+\] (?:(\d+)h)?(?:(\d+)m)?([0-9.]+)s ',line)
        if m:
            sec=int(m[2] or 0)*3600+int(m[3] or 0)*60+int(float(m[4]))
            series[sec//30]=int(m[1])
    if series:
        last=max(series)
        st['series']=[round(max(0,series.get(i,0)-series.get(i-1,0))/30,1) if i in series and i-1 in series else 0 for i in range(max(1,last-39),last)]
runs=[]
def manifest_info(info):
    return [len(info['shards']),sum(x['size'] for x in info['shards']),info['artifact']]
def record(key,title,platform,ts,seconds,details,status='已完成'):
    runs.append(dict(id=key,title=title,platform=platform,ts=ts,duration=seconds,details=details,status=status))
def secs(v): return f'{v:,.1f} 秒'
catalog={row['build']:row for row in releases.read()}
def artifact_rows(cache,branch,release=None):
    rows=[['缓存分片',f'{cache[0]} 个，{cache[1]/2**30:.2f} GiB'],['LibCEF SHA-256',cache[2]]]
    if branch: rows.append(['Google Drive',f'gdrive:gce-build/cef/{branch}/v2'])
    if release and release['sha256']==cache[2]:
        rows.extend([[label,release[k]] for k,label in [('cef','CEF 版本'),('chromium','Chromium 版本'),('revision','CEF 提交'),('build','完整构建编号')] if release.get(k)])
    return rows
def cloud(folder):
    info=json.loads((folder/'connection.json').read_text())
    release=catalog.get(folder.name)
    branch=release['branch'] if release else (folder/'branch').read_text().strip() if (folder/'branch').exists() else None
    if not branch and (folder/'cache').exists(): return
    finish=folder/'finished.json'
    result=json.loads(finish.read_text()) if finish.exists() else {}
    end=result.get('end')
    current=folder==work
    rows=[]
    metrics=folder/'metrics.jsonl'
    if end and metrics.exists():
        for raw in reversed(metrics.read_text().splitlines()):
            item=json.loads(raw)
            version=item.get('version','')
            if not re.fullmatch(r'\d+-[a-f0-9]{64}\.json',version) or not (folder/version).exists(): continue
            cache=manifest_info(json.loads((folder/version).read_text()))
            if current: st['cache']=cache
            for key,label in [('build_seconds','构建与打包'),('restore_seconds','恢复缓存'),('upload_seconds','上传')]:
                if key in item: rows.append([label,secs(item[key])])
            if item.get('cache_mode'):
                rows.append(['缓存模式','冷构建' if item['cache_mode']=='cold' else '缓存复用'])
                for field,label in [('compile_wall','编译'),('link_wall','链接')]:
                    if field in item.get('timing',{}): rows.append([label,secs(item['timing'][field])])
            link=item.get('timing',{}).get('main_links',{}).get('libcef.so')
            if link: rows.append(['libcef.so 链接',secs(link)])
            if 'hits' in item: rows.append(['缓存命中',f"{item['hits']:,} / {item['hits']+item['misses']:,}"])
            rows.extend(artifact_rows(cache,branch,release))
            break
    if 'estimated_usd' in result: rows.append(['估算费用',f"${result['estimated_usd']:.3f}"])
    rows.insert(0,['启动时间',time.strftime('%Y-%m-%d %H:%M:%S',time.localtime(info['started']))+' UTC+8'] if time.timezone==-28800 else ['启动时间',time.strftime('%Y-%m-%d %H:%M:%S UTC',time.gmtime(info['started']))])
    record(folder.name[-8:],'CEF '+branch if branch else '远程构建','GCE / e2-standard-8' if info['profile'] in cold.E2 else info['profile'],end or info['started'],end-info['started'] if end else None,rows,'已停止' if result.get('stopped') else '已完成' if end else '状态未知')
for p in root.glob('build-*/connection.json'):
    cloud(p.parent)
for p in root.glob('build-*/cache/*.narinfo'):
    fields=dict(line.split(': ',1) for line in p.read_text().splitlines() if ': ' in line)
    if not fields.get('StorePath','').startswith('/nix/store/') or not fields.get('Sig'): continue
    store=Path(fields['StorePath']).name
    record(p.parents[1].name[-8:],store.split('-',1)[-1],'Nix Remote Builder',p.stat().st_mtime,None,[['Store 路径','/nix/store/'+store],['NAR 大小',fields['NarSize']+' B'],['签名密钥',fields['Sig'].split(':')[0]]],'已签名')
for complete in root.glob('cef-*-v2/complete.json'):
    branch=complete.parent.name[4:-3]
    if not releases.BRANCH.fullmatch(branch): continue
    version=json.loads(complete.read_text())['version']
    if not releases.VERSION.fullmatch(version): continue
    info=json.loads((complete.parent/version).read_text())
    cache=manifest_info(info)
    release=catalog.get('local-'+cache[2])
    stats=info['stats']
    record(cache[2][:8],f'CEF {branch} 源码编译','本地 Docker',info['created']/1e9,stats.get('build_seconds'),[['缓存命中',f"{stats['hits']:,} / {stats['hits']+stats['misses']:,}"]]+artifact_rows(cache,branch,release))
for release in catalog.values():
    if any(['完整构建编号',release['build']] in run['details'] for run in runs): continue
    record(release['id'],'CEF '+release['branch'],'Google Drive',release['created']/1e9,None,
           artifact_rows([0,0,release['sha256']],release['branch'],release)[1:],'已发布')
from collections import Counter
counts=Counter(run['id'] for run in runs)
for run in runs:
    if counts[run['id']]>1:
        run['id']=dict(run['details']).get('完整构建编号',run['id'])
timing=base/'timing/result.json'
meta=base/'timing/resumed/siso_metadata.json'
if timing.exists() and meta.exists():
    t=json.loads(timing.read_text())['total']
    record(json.loads(meta.read_text())['build_id'][:8],'CEF 8078 缓存复用测试','本地 Docker',timing.stat().st_mtime,t['siso_seconds'],[['编译',secs(t['compile_wall'])],['链接',secs(t['link_wall'])],['编译与链接重叠',secs(t['overlap'])],['其他步骤',secs(t['other_wall'])]])
st['runs']=sorted(runs,key=lambda run:run['ts'],reverse=True)
inventory=root/'nix-inventory.json'
if inventory.exists():
    st['nix']=json.loads(inventory.read_text())
    from urllib.request import urlopen
    try:
        with urlopen('http://127.0.0.1:17892/forge/nix-cache-info',timeout=2) as response:
            st['nix']['attic']=b'StoreDir: /nix/store' in response.read(1024)
    except OSError:
        st['nix']['attic']=False
    st['nix']['online']=subprocess.run(['systemctl','--user','is-active','--quiet','gce-cache.service']).returncode==0
subprocess.run(['ssh','-oBatchMode=yes','-oConnectTimeout=8','lightsail','cd ~/.local/share/cef-board && umask 077 && cat > state.next && mv state.next state.json'],input=json.dumps(st).encode(),check=True,timeout=20)
