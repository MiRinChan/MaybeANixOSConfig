import io, sys, json, re, tarfile, time, subprocess
from pathlib import Path
base=Path.home()/'.forge'
from status import remote
from log_extract import extract_cef_log, extract_nix_log, prioritize, summarize_counts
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
    st.update(machine='e2-standard-8',hourly=cold.HOURLY_USD,hourly_jpy=round(cold.HOURLY_USD*155))
st['usd_jpy']=155
st['remaining']=0
cef_total_jpy=900
cef_used_files=list(root.glob('web-*.reserved'))
cef_used_count=len(cef_used_files)
cef_used_jpy=0
cef_limit_count=3
cef_trial_active=False
try:
    from control import allowance, cef_spent_jpy
    cef_used_jpy=cef_spent_jpy(root)
    policy_cef=json.loads((root/'board-policy.json').read_text())
    cef_total_jpy=policy_cef.get('limit',900)
    cef_limit_count=max(1,cef_total_jpy//300)
    cef_trial_active=bool(policy_cef.get('trial_confirmed') is True and now<policy_cef.get('expires',0))
    allowance(json.loads((root/'project.json').read_text()),now,minutes=30,root=root)
    st['remaining']=max(0,(cef_total_jpy-cef_used_jpy)//300 or int(cef_total_jpy-cef_used_jpy>=113))
except (OSError,ValueError): pass
from web_plans import choices
cef_avail_jpy=max(0,cef_total_jpy-cef_used_jpy) if cef_trial_active else 0
st['plans']=choices(root,json.loads((root/'project.json').read_text()),now,cef_avail_jpy)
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
    if (work/'prior.log').exists() and 'step' in st:
        with (work/'prior.log').open('rb') as f:
            f.seek(max(0,(work/'prior.log').stat().st_size-65536))
            old=re.findall(rb'\[(\d+)/\d+\]',f.read())
            if old:
                prior=work/'prior-steps'
                offset=int(prior.read_text()) if prior.exists() else int(old[-1])
                st['step']+=offset
                st['total']+=offset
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
live_cef_log=extract_cef_log(work,limit=450)
st['log']=live_cef_log['log']
st['log_counts']=live_cef_log['counts']
st['log_total']=live_cef_log['total_raw']
follow=work/'follow.json'
if follow.exists() and not st.get('end'):
    point=json.loads(follow.read_text())
    if point['steps']>st.get('step',0) and st.get('total'):
        st['step']=point['steps']
        st['log'].append([str(int(point['time']-c['started']))+'s','F','SISO',point['target'][:165],''])
        # The pre-disconnect activity graph no longer describes live throughput.
        st.pop('series',None)
runs=[]
def manifest_info(info):
    return [len(info['shards']),sum(x['size'] for x in info['shards']),info['artifact']]
def record(key,title,platform,ts,seconds,details,status='已完成'):
    runs.append(dict(id=key,title=title,platform=platform,ts=ts,duration=seconds,details=details,status=status))
def secs(v): return f'{v:,.1f} 秒'
catalog={row['build']:row for row in releases.read()}
def artifact_rows(cache,branch,release=None):
    rows=[['缓存分片',f'{cache[0]} 个，{cache[1]/2**30:.2f} GiB'],['LibCEF SHA-256',cache[2]]]
    if branch: rows.append(['产物存储',f'Google Drive / CEF {branch}'])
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
    snapshot=folder/'snapshots/latest.json'
    if (not end or result.get('stopped')) and snapshot.exists():
        snap=json.loads(snapshot.read_text())
        if current: st['cache']=[snap['count'],snap['size'],None]
        rows.append(['最近快照',time.strftime('%Y-%m-%d %H:%M:%S',time.localtime(snap['created']/1e9))])
        rows.append(['已验证快照',f"{snap['count']} 个分片，{snap['size']/2**20:.1f} MiB"])
    if result.get('reason')=='timeout':
        rows.append(['停止原因','已达到实例运行时限，实例与启动盘已清理'])
    if 'estimated_usd' in result: rows.append(['估算费用',f"{round(result['estimated_usd']*155):,} 日元"])
    rows.insert(0,['启动时间',time.strftime('%Y-%m-%d %H:%M:%S',time.localtime(info['started']))+' UTC+8'] if time.timezone==-28800 else ['启动时间',time.strftime('%Y-%m-%d %H:%M:%S UTC',time.gmtime(info['started']))])
    machine_label='e2-standard-8' if info['profile'] in cold.E2 else ('c4-standard-48' if info['profile']=='c4' else info['profile'])
    record(folder.name[-8:],'CEF '+branch if branch else 'CEF 构建',machine_label,end or info['started'],end-info['started'] if end else None,rows,'已停止' if result.get('stopped') else '已完成' if end else '状态未知')
for p in root.glob('build-*/connection.json'):
    cloud(p.parent)
for p in root.glob('build-*/cache/*.narinfo'):
    fields=dict(line.split(': ',1) for line in p.read_text().splitlines() if ': ' in line)
    if not fields.get('StorePath','').startswith('/nix/store/') or not fields.get('Sig'): continue
    store=Path(fields['StorePath']).name
    title=store.split('-',1)[-1]
    if title.startswith('gce-proof-'):
        title='构建机验证 '+title[10:].replace('-locale',' 语言环境')
        identity=['Store 哈希',store[:32]]
    else:
        identity=['Store 路径','/nix/store/'+store]
    record(p.parents[1].name[-8:],title,'e2-standard-8',p.stat().st_mtime,None,
           [identity,['NAR 大小',fields['NarSize']+' B'],['签名','缓存签名器']],'已签名')
for path in root.glob('cef-*-v2/local-run.json'):
    branch=path.parent.name[4:-3]
    if not releases.BRANCH.fullmatch(branch) or (path.parent/'complete.json').exists(): continue
    local=json.loads(path.read_text())
    if not re.fullmatch('build-[0-9a-f]{16}',local.get('parent','')): continue
    rows=[['来源构建','#'+local['parent'][-8:]],['恢复分片',str(local['shards'])],
          ['已恢复缓存',f"{local['bytes']/2**30:.2f} GiB"]]
    progress=base/'recovery'/branch/'local-build.log'
    if progress.is_file():
        with progress.open('rb') as stream:
            stream.seek(max(0,progress.stat().st_size-65536))
            steps=re.findall(rb'\[(\d+)/(\d+)\]',stream.read())
        if steps: rows.append(['容器进度',b' / '.join(steps[-1]).decode()])
    active=subprocess.run(['systemctl','--user','is-active','--quiet','forge-'+branch+'-local.service']).returncode==0
    if active:
        try:
            counters=subprocess.check_output(['docker','exec','-u','builder','cef-'+branch+'-local',
                'env','CCACHE_DIR=/home/builder/ccache','ccache','--print-stats'],
                text=True,timeout=4,stderr=subprocess.DEVNULL)
            numbers=dict(re.findall(r'^(\w+)\s+(\d+)$',counters,re.M))
            hits=sum(int(numbers.get(key,0)) for key in ('direct_cache_hit','preprocessed_cache_hit'))
            total=hits+int(numbers['cache_miss'])
            if total: rows.append(['缓存命中',f'{hits:,} / {total:,} ({hits/total:.2%})'])
        except (OSError,subprocess.SubprocessError,KeyError):
            pass
    localMetrics=path.parent/'metrics.jsonl'
    if localMetrics.exists():
        recent=localMetrics.read_text().splitlines()
        if recent:
            try:
                last=json.loads(recent[-1])
                if last.get('event')=='commit':
                    rows.append(['最近备份',time.strftime('%Y-%m-%d %H:%M:%S',time.localtime(last['time']))])
            except ValueError:
                pass
    record('local-'+local['parent'][-8:],f'CEF {branch} 快照续编','docker',local['start'],
           now-local['start'] if active else None,rows,'构建中' if active else '待确认')
for complete in root.glob('cef-*-v2/complete.json'):
    branch=complete.parent.name[4:-3]
    if not releases.BRANCH.fullmatch(branch): continue
    version=json.loads(complete.read_text())['version']
    if not releases.VERSION.fullmatch(version): continue
    info=json.loads((complete.parent/version).read_text())
    cache=manifest_info(info)
    release=catalog.get('local-'+cache[2])
    stats=info['stats']
    key=cache[2][:8]
    rows=[]
    parent=stats.get('resume_parent','')
    if re.fullmatch('build-[0-9a-f]{16}',parent):
        key='local-'+parent[-8:]
        rows.append(['来源构建','#'+parent[-8:]])
    total=stats['hits']+stats['misses']
    rows.append(['缓存命中',f"{stats['hits']:,} / {total:,} ({stats['hits']/max(total,1):.2%})"])
    if 'restore_seconds' in stats: rows.append(['恢复缓存',secs(stats['restore_seconds'])])
    timing=stats.get('timing',{})
    for field,label in [('compile_wall','编译'),('link_wall','链接'),('overlap','编译与链接重叠')]:
        if field in timing: rows.append([label,secs(timing[field])])
    if 'libcef.so' in timing.get('main_links',{}):
        rows.append(['libcef.so 链接',secs(timing['main_links']['libcef.so'])])
    record(key,f'CEF {branch} 源码编译','docker',info['created']/1e9,stats.get('build_seconds'),
           rows+artifact_rows(cache,branch,release))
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
    record(json.loads(meta.read_text())['build_id'][:8],'CEF 8078 缓存复用测试','docker',timing.stat().st_mtime,t['siso_seconds'],[['编译',secs(t['compile_wall'])],['链接',secs(t['link_wall'])],['编译与链接重叠',secs(t['overlap'])],['其他步骤',secs(t['other_wall'])]])
# Send only public output metadata, never command lines, credentials or budget files.
artifacts=[]
seen=set()
for entry in sorted((root/'nix-outputs').glob('*.json')):
    data=json.loads(entry.read_text())
    store='/nix/store/'+entry.stem
    digest=data['outputs'].get(store)
    if not digest or not re.fullmatch(r'sha256-[A-Za-z0-9+/]{43}=',digest): continue
    if not re.fullmatch(r'[a-z0-9]{32}-[a-zA-Z0-9+._?=-]+',entry.stem): continue
    seen.add(store)
    src_kind=data['source']['kind']
    art_runner='e2-standard-8' if src_kind=='gce-job' else 'rins'
    details=[['Store 路径',store],['NAR SHA-256',digest],['发布任务',data['job']],
             ['缓存存储','Google Drive']]
    for cache in data['caches']:
        label={'forge':'Attic','mirin-gce-1':'Drive'}.get(cache['key'])
        if cache.get('mode')=='metadata': details.append(['Drive 按需下载','分片摘要及签名已确认'])
        elif label: details.append([label+' 恢复',f"{cache['seconds']:.3f} 秒，已验证签名"])
    artifacts.append(dict(id='nix-'+entry.stem[:32],title=entry.stem[33:],platform=art_runner,
                          ts=data['verified'],details=details,status='已验证',kind='Nix',digest=digest))
for r in runs:
    fields=dict(r['details'])
    store=fields.get('Store 路径')
    sha=fields.get('LibCEF SHA-256')
    if fields.get('Store 哈希'):
        artifacts.append(dict(r,kind='Nix',digest=fields['Store 哈希'],buildRef=r['id']))
    elif store and store not in seen:
        artifacts.append(dict(r,kind='Nix',digest=Path(store).name[:32],buildRef=r['id']))
    elif sha and fields.get('完整构建编号'):
        artifacts.append(dict(r,kind='CEF',digest=sha,buildRef=r['id'],status='已发布',
                              title=fields.get('CEF 版本',r['title'])))
for target in root.glob('build-*/nix-target.json'):
    folder=target.parent
    if not re.fullmatch(r'build-[0-9a-f]{16}',folder.name): continue
    receipt=folder/'spent.json'
    revision=json.loads(receipt.read_text()).get('revision') if receipt.exists() else None
    pending=root/'prewarm/pending.json'
    if revision and pending.exists() and revision==json.loads(pending.read_text()).get('rev'):
        for item in artifacts:
            if dict(item['details']).get('发布任务')==folder.name:
                item['buildRef']='rins-'+revision[:12]
        continue
    finish=folder/'finished.json'
    summary=json.loads(finish.read_text()) if finish.exists() else {}
    published=folder/'verified-cache.json'
    labels=[['任务编号',folder.name]]
    if published.exists():
        for path in json.loads(published.read_text())['outputs']:
            labels.append(['Store 路径',path])
        for item in artifacts:
            if dict(item['details']).get('发布任务')==folder.name:
                item['buildRef']=folder.name
    stopped=summary.get('stopped')
    status='已停止' if stopped else '已完成' if published.exists() and summary.get('end') else '待确认'
    record(folder.name,'Nix 包构建','e2-standard-8',summary.get('end',target.stat().st_mtime),
           None,labels,status)
queue=root/'prewarm'
pending=queue/'pending.json'
from nix_prewarm import allowance as nix_allowance, calc_lock_jpy, quota_summary as nix_quota_summary, parse_nix_log, build_progress, next_reset_date
try:
    proj_cfg=json.loads((root/'project.json').read_text())
except (OSError,ValueError):
    proj_cfg={}
nix_q=nix_quota_summary(root,proj_cfg,now)
nix_locked_jpy=0
cef_locked_jpy=0
if not done.exists() and (work/'spent.json').is_file():
    try: cef_locked_jpy=int(json.loads((work/'spent.json').read_text()).get('cap',300))
    except (OSError,ValueError,TypeError): cef_locked_jpy=300
if pending.exists():
    task=json.loads(pending.read_text())
    rev=task.get('rev','')
    if re.fullmatch('[a-f0-9]{40}',rev):
        report=queue/'runs'/(rev+'.json')
        job=json.loads(report.read_text()) if report.exists() else {}
        state=job.get('status','candidate' if task.get('run_id') else 'waiting')
        is_local=bool(job.get('local_job')) and not job.get('cloud_job')
        if state=='ready' and not (job.get('cloud_job') or job.get('local_job')): state='candidate'
        try: left=nix_allowance(root,proj_cfg,now,minutes=30)['remaining']
        except (KeyError,ValueError,OSError): left=0
        job_mins=int(job.get('minutes') or 180)
        job_lock=0 if is_local else calc_lock_jpy(max(30,min(360,job_mins)))
        if job.get('cloud_job') and (root/job['cloud_job']/'spent.json').is_file():
            try: job_lock=int(json.loads((root/job['cloud_job']/'spent.json').read_text()).get('cap',job_lock))
            except (OSError,ValueError,TypeError): pass
        if state in ('building','publishing') and not is_local:
            nix_locked_jpy=job_lock
        st['candidate']=dict(rev=rev,run=task.get('run_id'),state=state,remaining=left,profile='small',
                             avail_jpy=nix_q['avail_jpy'],
                             used_count=nix_q['used_count'],limit_count=nix_q['limit_count'],
                             used_jpy=nix_q['used_jpy'],total_jpy=nix_q['total_jpy'],
                             lock_jpy=nix_q['unit_jpy'],locked_jpy=nix_locked_jpy,
                             reset_date=nix_q['reset_date'])
        status={'candidate':'待手动构建','waiting':'等待 GitHub Actions','building':'预构建中',
                'publishing':'正在验证缓存','failed':'预构建失败','stopped':'已停止','ready':'缓存已验证'}.get(state,'待手动构建')
        runner_machine='rins' if is_local else 'e2-standard-8'
        details=[['配置提交',rev],['目标主机','rins'],['构建机',runner_machine],['调度器','Forge'],['缓存发布器','rins'],['系统切换','手动执行 rebuild']]
        if task.get('run_id'): details.append(['GitHub Actions',str(task['run_id'])])
        details.extend([
            ['使用额度',f"{nix_q['used_jpy']:,} / {nix_q['total_jpy']:,} 日元"],
            ['锁定额度','0 日元' if is_local else f"{job_lock:,} 日元"],
            ['已锁定额度',f"{nix_locked_jpy:,} 日元"],
            ['额度重置日期',nix_q['reset_date']],
        ])
        active_job_id=job.get('cloud_job') or job.get('local_job')
        if active_job_id: details.append(['构建任务',active_job_id])
        if state=='ready':
            details.extend([['系统输出',job['output']],['签名缓存','Google Drive，按需下载']])
        if state=='failed': details.append(['日志','journalctl --user -u forge-manual-rins.service'])
        record('rins-'+rev[:12],'NixOS rins 预构建',runner_machine,task['queued'],
               job.get('end',now)-job['start'] if 'start' in job else None,details,status)
        # Live Nix progress & log stream (from nix-progress.json or active IAP tunnel fallback)
        nix_job_name=active_job_id
        if not nix_job_name and (root/'latest-nix-job').exists():
            cand_job=(root/'latest-nix-job').read_text().strip()
            if re.fullmatch(r'build-[0-9a-f]{16}',cand_job):
                nt=root/cand_job/'nix-target.json'
                if nt.exists() and rev in nt.read_text():
                    nix_job_name=cand_job
        if nix_job_name and re.fullmatch(r'(?:build|local)-[0-9a-f]{16}',nix_job_name):
            nwork=root/nix_job_name
            prog_file=nwork/'nix-progress.json'
            nprog=json.loads(prog_file.read_text()) if prog_file.exists() else None
            live_raw=''
            if (not nprog or (state=='building' and now-nprog.get('updated',0)>25)) and state=='building':
                try:
                    ps_out=subprocess.check_output(['pgrep','-af',f'start-iap-tunnel {nix_job_name}'],text=True,timeout=3)
                    pm=re.search(r'--local-host-port=127\.0\.0\.1:(\d+)',ps_out)
                    if pm and (nwork/'id').exists() and (nwork/'known').exists():
                        alias=(nwork/'known').read_text().split()[0]
                        raw_probe=subprocess.check_output(
                            ['ssh','-oBatchMode=yes','-oConnectTimeout=5','-oStrictHostKeyChecking=yes',
                             '-oHostKeyAlias='+alias,'-oUserKnownHostsFile='+str(nwork/'known'),
                             '-i',str(nwork/'id'),'-p',pm[1],'builder@127.0.0.1',
                             'echo "EXIT=$(cat ~/rins/exit 2>/dev/null || echo running)"; '
                             'echo "NARS=$(ls ~/forge-nar/cache/nar 2>/dev/null | wc -l)"; '
                             'echo "UPLOAD=$(pgrep -fc nar_guest.py 2>/dev/null || echo 0)"; '
                             'echo "---LOG---"; tail -c 262144 ~/rins/log 2>/dev/null || true'],
                            text=True,errors='replace',timeout=10)
                        meta_part,_,live_raw=raw_probe.partition('---LOG---\n')
                        meta_kv=dict(line.split('=',1) for line in meta_part.splitlines() if '=' in line)
                        nars=int(meta_kv.get('NARS','0') or 0)
                        nprog=parse_nix_log(live_raw,started=job.get('start',task['queued']),now=now,total_closure=nars)
                        if meta_kv.get('EXIT')=='0' or int(meta_kv.get('UPLOAD','0') or 0)>0:
                            nprog['phase']='publishing'
                            nprog['exported']=max(nprog.get('exported',0),nars)
                            nprog['step']=nars
                            nprog['total']=nars
                            nprog['percent']=96.0
                            nprog['eta_seconds']=None
                            nprog['log']=prioritize(nprog.get('log',[])+[['','S','UPLOAD',f'正在上传并验证签名 {nars:,} 个 NAR 到 Google Drive','']],400)
                        nprog['updated']=now
                except (OSError,subprocess.SubprocessError,IndexError):
                    pass
            rich_nix=extract_nix_log(root,rev,job,nwork,live_raw=live_raw,limit=450)
            progress_log=(nprog or {}).get('log',[])
            if state in ('building','publishing') and progress_log:
                merged_log=progress_log
            else:
                merged_log=max((rich_nix['log'],progress_log),key=len)
            # Also normalize snapshots produced by an already running worker.
            if nprog and state=='building' and nprog.get('phase')=='building':
                counts=[nprog.get(k,0) for k in ('derivations','fetches','built','fetched')]
                nprog.update(percent=build_progress(*counts),step=counts[2],total=counts[0],eta_seconds=None)
            started_nix=int(job.get('start',task['queued']))
            end_nix=job.get('end')
            st['nix_live']=dict(
                id='rins-'+rev[:12],
                job=nix_job_name,
                rev=rev,
                state=state,
                started=started_nix,
                deadline=started_nix+int(job.get('minutes') or 180)*60,
                minutes=int(job.get('minutes') or 180),
                end=end_nix,
                updated=(nprog or {}).get('updated',now),
                machine=runner_machine,
                hourly_jpy=0 if is_local else round(cold.HOURLY_USD*155),
                phase='done' if state=='ready' else 'stopped' if state=='stopped' else 'failed' if state=='failed' else 'publishing' if state=='publishing' else (nprog or {}).get('phase','preparing'),
                step=(nprog or {}).get('step',0),
                total=(nprog or {}).get('total',0),
                percent=100.0 if state=='ready' else (nprog or {}).get('percent',0.0),
                eta_seconds=0 if state=='ready' else (nprog or {}).get('eta_seconds'),
                derivations=(nprog or {}).get('derivations',0),
                fetches=(nprog or {}).get('fetches',0),
                built=(nprog or {}).get('built',0),
                fetched=(nprog or {}).get('fetched',0),
                exported=(nprog or {}).get('exported',0),
                log=merged_log,
                log_counts=summarize_counts(merged_log),
                log_total=rich_nix['total_raw'],
            )
pending_rev=(json.loads(pending.read_text()).get('rev','') if pending.exists() else '')
if (queue/'runs').is_dir():
    for hist in sorted((queue/'runs').glob('*.json')):
        hrev=hist.stem
        if hrev==pending_rev or not re.fullmatch('[a-f0-9]{40}',hrev): continue
        hjob=json.loads(hist.read_text())
        hid=hjob.get('cloud_job') or hjob.get('local_job')
        if not hid: continue
        his_local=bool(hjob.get('local_job')) and not hjob.get('cloud_job')
        hst=hjob.get('status','failed')
        hstatus={'ready':'缓存已验证','failed':'预构建失败','stopped':'已停止','building':'预构建中','publishing':'正在验证缓存'}.get(hst,'已完成')
        hrunner='rins' if his_local else 'e2-standard-8'
        hdetails=[['配置提交',hrev],['目标主机','rins'],['构建机',hrunner],
                  ['构建任务',hid],['调度器','Forge']]
        if hjob.get('output'): hdetails.append(['系统输出',hjob['output']])
        if hjob.get('error'): hdetails.append(['错误原因',hjob['error']])
        record('rins-'+hrev[:12],'NixOS rins 预构建',hrunner,
               hjob.get('end') or hjob.get('start') or hjob.get('queued',0),
               (hjob['end']-hjob['start']) if hjob.get('end') and hjob.get('start') else None,hdetails,hstatus)

log_sources={}
for p in root.glob('build-*/connection.json'):
    folder=p.parent
    rid=next((r['id'] for r in runs if r['id']==folder.name or r['id']==folder.name[-8:]),folder.name[-8:])
    files=[folder/x for x in ('connection.json','prior.log','progress.log','metrics.jsonl','finished.json','snapshots/latest.json')]
    stamp=[[f.name,f.stat().st_mtime_ns,f.stat().st_size] for f in files if f.exists()]
    log_sources[rid]=('cef',folder,stamp)
if (queue/'runs').is_dir():
    for hist in (queue/'runs').glob('*.json'):
        hrev=hist.stem
        if not re.fullmatch('[a-f0-9]{40}',hrev): continue
        hjob=json.loads(hist.read_text())
        hid=hjob.get('cloud_job') or hjob.get('local_job')
        if not hid: continue
        nfolder=root/hid
        rid='rins-'+hrev[:12]
        files=[hist,*([nfolder/x for x in ('events.jsonl','nix.log','transfer.json','cleaned.json','verified-cache.json','metadata')] if nfolder.is_dir() else [])]
        stamp=[[f.name,f.stat().st_mtime_ns,f.stat().st_size if f.is_file() else len(list(f.glob('*.narinfo')))] for f in files if f.exists()]
        log_sources[rid]=('nix',(hrev,hjob,nfolder),stamp)

stamp_file=root/'board-log-stamps-v1.json'
try: prev_stamps=json.loads(stamp_file.read_text()) if stamp_file.is_file() else {}
except ValueError: prev_stamps={}
meta_cache_file=root/'board-log-meta-v1.json'
try: log_meta=json.loads(meta_cache_file.read_text()) if meta_cache_file.is_file() else {}
except ValueError: log_meta={}

changed_payloads={}
next_stamps={}
for rid,(kind,src,stamp) in log_sources.items():
    if not re.fullmatch(r'[A-Za-z0-9_-]{4,64}',rid): continue
    next_stamps[rid]=stamp
    if prev_stamps.get(rid)!=stamp or rid not in log_meta:
        payload=(extract_cef_log(src,limit=2400) if kind=='cef'
                 else extract_nix_log(root,src[0],src[1],src[2],limit=2400))
        payload['id']=rid
        payload['updated']=now
        changed_payloads[rid]=json.dumps(payload,ensure_ascii=False,separators=(',',':')).encode()
        log_meta[rid]=dict(total=payload['total_raw'],shown=len(payload['log']),
                           issues=payload['counts']['issue'],rev=now)

for r in runs:
    m=log_meta.get(r['id'])
    if m and m.get('shown'):
        r['hasLog']=True
        r['logCount']=m['shown']
        r['logTotal']=m['total']
        r['issueCount']=m['issues']
        r['logRev']=m['rev']

if changed_payloads:
    buf=io.BytesIO()
    with tarfile.open(fileobj=buf,mode='w') as tf:
        for rid,raw_bytes in changed_payloads.items():
            ti=tarfile.TarInfo(name=rid+'.json')
            ti.size=len(raw_bytes)
            ti.mode=0o600
            ti.mtime=now
            tf.addfile(ti,io.BytesIO(raw_bytes))
    subprocess.run(['ssh','-oBatchMode=yes','-oConnectTimeout=8','lightsail',
                    'cd ~/.local/share/cef-board && umask 077 && mkdir -p logs && tar -xf - -C logs'],
                   input=buf.getvalue(),check=True,timeout=30)
    stamp_file.write_text(json.dumps(next_stamps))
    meta_cache_file.write_text(json.dumps(log_meta))
st['quota']=dict(
    reset_date=next_reset_date(now),
    trial_active=bool(nix_q.get('trial_active') or cef_trial_active),
    total_jpy=nix_q['total_jpy']+cef_total_jpy,
    used_jpy=nix_q['used_jpy']+cef_used_jpy,
    locked_jpy=nix_locked_jpy+cef_locked_jpy,
    nix=dict(total_jpy=nix_q['total_jpy'],used_jpy=nix_q['used_jpy'],avail_jpy=nix_q['avail_jpy'],
             locked_jpy=nix_locked_jpy,unit_jpy=nix_q['unit_jpy'],
             used_count=nix_q['used_count'],limit_count=nix_q['limit_count']),
    cef=dict(total_jpy=cef_total_jpy,used_jpy=cef_used_jpy,avail_jpy=cef_avail_jpy,
             locked_jpy=cef_locked_jpy,unit_jpy=300,
             used_count=cef_used_count,limit_count=cef_limit_count),
)
st['artifacts']=sorted(artifacts,key=lambda row:row['ts'],reverse=True)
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
