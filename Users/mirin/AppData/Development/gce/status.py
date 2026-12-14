"""Read-only progress over the controller's already authenticated IAP tunnel."""
import datetime as dt
import json
import re
import subprocess as sp
from pathlib import Path
import time


def register(work,ip,port,started,profile,minutes):
    state=dict(ip=ip,port=port,started=started,profile=profile,minutes=minutes)
    (work/'connection.json').write_text(json.dumps(state))
    (work.parent/'latest-job').write_text(work.name)


def remote(work,c):
    ssh=['ssh','-i',str(work/'id'),'-oIdentitiesOnly=yes','-oBatchMode=yes',
         '-oConnectTimeout=8','-oHostKeyAlias='+c['ip'],'-p',str(c['port']),
         '-oStrictHostKeyChecking=yes','-oUserKnownHostsFile='+str(work/'known'),'builder@127.0.0.1']
    script="""cd /home/builder
if test -s build.json; then echo packaging
elif pgrep -u builder -x siso >/dev/null; then echo building
elif test -d .cef-transfer; then echo restoring
else echo preparing; fi
if test -s scripts/env.sh && command -v ccache >/dev/null; then
  . scripts/env.sh
  ccache --print-stats | grep -E '^(direct_cache_hit|preprocessed_cache_hit|cache_miss|bad_input_file)[[:space:]]'
fi
p=work/src/chromium/src/out/Release_GN_x64
if test -s "$p/siso_metrics.json"; then
  tail -c 65536 "$p/siso_metrics.json" | grep -oE '"action":"[a-zA-Z0-9_]{1,48}"' | tail -1
fi
if pgrep -u builder -x ld.lld >/dev/null; then echo linking; fi"""
    return sp.check_output([*ssh,script],text=True,timeout=18,stderr=sp.DEVNULL)


def show(root):
    pointer=root/'latest-job'
    if not pointer.exists():
        print('暂无任务记录')
        return
    name=pointer.read_text().strip()
    if not re.fullmatch('build-[a-f0-9]{16}',name):
        raise SystemExit('Invalid job name')
    work=root/name
    c=json.loads((work/'connection.json').read_text())
    print(name,c['profile'])
    done=work/'finished.json'
    end=json.loads(done.read_text())['end'] if done.exists() else time.time()
    elapsed=max(0,end-c['started'])
    deadline=c['started']+60*c['minutes']
    print(f'已用 {elapsed/60:.1f} 分钟')
    import cold
    if c['profile'] in cold.E2:
        print(f'估算费用 USD {elapsed/3600*cold.HOURLY_USD:.3f}（未扣赠金，未含额外流量）')
    if done.exists():
        print('已停止，实例和启动盘已删除' if json.loads(done.read_text()).get('stopped') else '已校验上传，实例及启动盘已删除')
        return
    latest=work/'snapshots/latest.json'
    if latest.exists():
        snap=json.loads(latest.read_text())
        print('最近快照',dt.datetime.fromtimestamp(snap['created']/1e9).strftime('%F %T'),
              snap['count'],'分片，',round(snap['size']/2**20,1),'MiB')
    print('预计自动删除时间',dt.datetime.fromtimestamp(deadline).strftime('%F %T'))
    try:
        data=remote(work,c)
    except (OSError,sp.SubprocessError):
        print('无法连接当前隧道，实例状态需向 GCP 复核')
        return
    phase=data.splitlines()[0]
    print('阶段',{'preparing':'准备源码和依赖','building':'构建','restoring':'缓存传输','packaging':'打包或上传'}.get(phase,phase))
    if 'linking' in data.splitlines():
        print('链接器正在运行')
    rows=dict(re.findall(r'^(\w+)\s+(\d+)$',data,re.M))
    hits=sum(int(rows.get(k,0)) for k in ('direct_cache_hit','preprocessed_cache_hit'))
    total=hits+int(rows.get('cache_miss',0))
    if total:
        print(f'ccache 命中 {hits:,}/{total:,} ({hits/total:.2%})，输入文件错误 {rows.get("bad_input_file","0")}')
    log=work/'progress.log'
    if log.exists():
        with log.open('rb') as f:
            f.seek(max(0,log.stat().st_size-65536))
            steps=re.findall(rb'\[(\d+)/(\d+)\]',f.read())
        if steps:
            step,total=map(int,steps[-1])
            follow=work/'follow.json'
            if follow.exists(): step=max(step,json.loads(follow.read_text())['steps'])
            offset=work/'prior-steps'
            if offset.exists():
                prior=int(offset.read_text())
                step+=prior
                total+=prior
            print('最近记录',f'{step}/{total}')
