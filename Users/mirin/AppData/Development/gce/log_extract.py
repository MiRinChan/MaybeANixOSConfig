"""Comprehensive, filter-ready build log extraction for CEF and Nix runs."""
import datetime as dt
import json
from pathlib import Path
import re
from urllib.parse import urlsplit

TZ = dt.timezone(dt.timedelta(hours=8))
ANSI = re.compile(r'\x1b\[[0-9;]*[A-Za-z]')
SISO_STEP = re.compile(r'^\[(\d+)/(\d+)\] ([0-9.hms]+) ([SF]) ([A-Z0-9_]+) (.+)$')

def clock_str(ts):
    if not ts:
        return ''
    return dt.datetime.fromtimestamp(float(ts), TZ).strftime('%H:%M:%S')

def rel_str(seconds):
    seconds = max(0, int(round(seconds)))
    if seconds < 60:
        return f'{seconds}s'
    m, s = divmod(seconds, 60)
    if m < 60:
        return f'{m}m{s:02d}s'
    h, m = divmod(m, 60)
    return f'{h}h{m:02d}m'

def cache_label(url):
    host = urlsplit(url).netloc or url
    if '17891' in host:
        return 'Google Drive 缓存'
    if '17892' in host:
        return '本机 Attic 缓存'
    return host or url

def append_event(work, state, op, target, detail='', ts=None):
    if not work:
        return
    work = Path(work)
    work.mkdir(parents=True, exist_ok=True)
    now = ts if ts is not None else dt.datetime.now(TZ).timestamp()
    row = [clock_str(now), state, op, str(target)[:240], str(detail)[:1500]]
    with (work / 'events.jsonl').open('a', encoding='utf-8') as f:
        f.write(json.dumps(row, ensure_ascii=False) + '\n')

def read_events(work):
    path = Path(work) / 'events.jsonl'
    if not path.is_file():
        return []
    rows = []
    for line in path.read_text(encoding='utf-8', errors='replace').splitlines():
        if not line.strip():
            continue
        try:
            row = json.loads(line)
            if isinstance(row, list) and len(row) >= 4:
                rows.append((row + [''])[:5])
        except ValueError:
            continue
    return rows

def summarize_counts(rows):
    cats = dict(all=len(rows), issue=0, build=0, log=0, link=0, cache=0, publish=0, stage=0)
    for row in rows:
        k, op = row[1], row[2]
        if k in ('E', 'W') or op in ('ERROR', 'WARN'):
            cats['issue'] += 1
        if op in ('CXX', 'CC', 'RUST', 'ASM', 'BUILD', 'ACTION', 'COPY'):
            cats['build'] += 1
        elif op == 'LOG':
            cats['log'] += 1
        elif op in ('LINK', 'SOLINK', 'AR', 'PACK'):
            cats['link'] += 1
        elif op in ('FETCH', 'CACHE', 'SKIP'):
            cats['cache'] += 1
        elif op in ('EXPORT', 'SIGN', 'UPLOAD', 'VERIFY'):
            cats['publish'] += 1
        elif op in ('EVAL', 'ENV', 'SNAP', 'CLEAN'):
            cats['stage'] += 1
    return cats

def prioritize(rows, limit):
    if len(rows) <= limit:
        return rows
    keep_ops = {'ERROR', 'WARN', 'EVAL', 'ENV', 'CACHE', 'SKIP', 'SNAP', 'CLEAN',
                'LINK', 'SOLINK', 'PACK', 'SIGN', 'UPLOAD', 'VERIFY', 'BUILD'}
    pinned_idx = {i for i, r in enumerate(rows) if r[1] in ('E', 'W') or r[2] in keep_ops}
    if len(pinned_idx) >= limit // 2:
        must = {i for i, r in enumerate(rows) if r[1] in ('E', 'W') or r[2] in {'ERROR', 'WARN', 'EVAL', 'ENV', 'CACHE', 'SKIP', 'SNAP', 'CLEAN', 'SOLINK', 'UPLOAD', 'VERIFY'}}
        rest = sorted(pinned_idx - must)[-(max(0, limit // 2 - len(must))):]
        pinned_idx = set(sorted(must)[-limit // 2:]) | set(rest)
    budget = limit - len(pinned_idx)
    other_idx = [i for i in range(len(rows)) if i not in pinned_idx]
    tail_n = min(len(other_idx), max(budget * 3 // 4, 1))
    tail_set = set(other_idx[-tail_n:])
    early_pool = other_idx[:-tail_n]
    early_n = min(len(early_pool), budget - len(tail_set))
    early_set = set()
    if early_n > 0:
        step = max(1, len(early_pool) // early_n)
        early_set = set(early_pool[::step][:early_n])
    chosen = sorted(pinned_idx | early_set | tail_set)
    return [rows[i] for i in chosen]

def parse_nix_lines(text):
    events = []
    for raw in text.splitlines():
        clean = ANSI.sub('', raw).strip()
        if not clean:
            continue
        m = re.match(r"^building '(/nix/store/[a-z0-9]{32}-([^']+))'", clean)
        if m:
            full, name = m[1], m[2].removesuffix('.drv')
            events.append(['', 'S', 'BUILD', name[:200], f'编译派生: {full}'])
            continue
        m = re.match(r"^copying path '(/nix/store/[a-z0-9]{32}-([^']+))' from '([^']+)'", clean)
        if m:
            full, name, src = m[1], m[2], m[3]
            events.append(['', 'F', 'FETCH', name[:200], f'来源: {cache_label(src)}\n路径: {full}'])
            continue
        m = re.match(r"^copying path '(/nix/store/[a-z0-9]{32}-([^']+))' to 'file:///home/builder/forge-nar/cache'", clean)
        if m:
            full, name = m[1], m[2]
            events.append(['', 'F', 'EXPORT', name[:200], f'导出 zstd NAR: {full}'])
            continue
        m = re.match(r'^([A-Za-z0-9+._?=-]{2,80})>\s?(.*)$', clean)
        if m:
            pkg, body = m[1], m[2].strip()
            if not body:
                continue
            low = body.lower()
            if re.search(r'\b(error:|failed:|undefined reference|cmake error|fatal error:)', low):
                events.append(['', 'E', 'ERROR', f'{pkg}> {body}'[:220], clean])
            elif 'warning:' in low:
                events.append(['', 'W', 'WARN', f'{pkg}> {body}'[:220], clean])
            else:
                events.append(['', 'I', 'LOG', f'{pkg}> {body}'[:220], clean])
            continue
        if re.match(r'^(evaluation warning:|warning:)', clean, re.I):
            events.append(['', 'W', 'WARN', clean[:220], clean])
            continue
        if re.match(r'^(error:|builder for .* failed|cannot build derivation)', clean, re.I):
            events.append(['', 'E', 'ERROR', clean[:220], clean])
            continue
    return events

def extract_cef_log(folder, limit=2400):
    folder = Path(folder)
    conn = json.loads((folder / 'connection.json').read_text()) if (folder / 'connection.json').is_file() else {}
    started = conn.get('started', 0)
    rows = []
    if started:
        rows.append([clock_str(started), 'I', 'ENV',
                     f"启动构建环境 {folder.name} ({conn.get('profile', 'cef')})",
                     f"限时 {conn.get('minutes', 0)} 分钟 · 区域 us-central1-a"])
    offset = int((folder / 'prior-steps').read_text()) if (folder / 'prior-steps').is_file() else 0
    sources = []
    if (folder / 'prior.log').is_file():
        sources.append(('续编前阶段', folder / 'prior.log', 0))
    if (folder / 'progress.log').is_file():
        sources.append(('当前阶段', folder / 'progress.log', offset))
    pending_err = None
    for stage_name, path, base_step in sources:
        with path.open('rb') as f:
            lines = f.read().decode('utf-8', errors='replace').splitlines()
        if sources and len(sources) > 1:
            rows.append(['', 'I', 'ENV', f'载入日志段：{stage_name}', f'{path.name} ({len(lines):,} 行)'])
        for line in lines:
            s = line.strip()
            if not s:
                continue
            m = SISO_STEP.match(s)
            if m:
                if pending_err:
                    rows.append(pending_err)
                    pending_err = None
                cur, tot = int(m[1]) + base_step, int(m[2]) + base_step
                t_str, state, op, raw_target = m[3], m[4], m[5], m[6].strip()
                short = raw_target.split('(')[0].removeprefix('obj/').removeprefix('//')
                rows.append([t_str, state, op, short[:200], f'[{cur:,}/{tot:,}] {op} {raw_target}'])
                continue
            if s.startswith('FAILED:') or re.match(r'^(\S+:\d+:\d+:\s*)?(fatal )?error:', s, re.I):
                if pending_err:
                    pending_err[4] = (pending_err[4] + '\n' + s)[:1500]
                else:
                    pending_err = ['', 'E', 'ERROR', s[:220], s]
                continue
            if pending_err:
                if len(pending_err[4]) < 1400 and not s.startswith('['):
                    pending_err[4] += '\n' + s
                    continue
                rows.append(pending_err)
                pending_err = None
            if re.match(r'^\S+:\d+:\d+:\s*warning:', s):
                rows.append(['', 'W', 'WARN', s[:220], s])
            elif s.startswith(('build start:', 'loading build.ninja', 'rebuild manifest finished')):
                rows.append(['', 'I', 'ENV', s[:200], f'{stage_name}: {s}'])
            elif s.startswith(('--> ', '-------- Running ', 'Creating ', '/home/builder/libcef.tar.zst:')) or s.endswith('/Release/libcef.so'):
                rows.append(['', 'F', 'PACK', s.removeprefix('--> ').removeprefix('-------- ')[:220], s])
    if pending_err:
        rows.append(pending_err)
    metrics = folder / 'metrics.jsonl'
    if metrics.is_file():
        for raw in metrics.read_text(encoding='utf-8', errors='replace').splitlines():
            if not raw.strip():
                continue
            try:
                m = json.loads(raw)
            except ValueError:
                continue
            ts = clock_str(m.get('time'))
            if m.get('restore_seconds') is not None:
                gib = m.get('restore_bytes', 0) / 2**30
                rows.append([ts, 'F', 'CACHE',
                             f"恢复 Drive ccache 分片 {m.get('selected', 0)} 个 ({gib:.2f} GiB)",
                             f"耗时 {m['restore_seconds']:.1f}s · 基线 {m.get('restore_version', '—')}"])
            if m.get('recovered_error'):
                rows.append([ts, 'W', 'WARN', f"自动恢复预生成头文件缺口: {m['recovered_error']}", json.dumps(m, ensure_ascii=False)[:800]])
            if m.get('event') == 'commit':
                hits, misses = m.get('hits', 0), m.get('misses', 0)
                rate = (hits * 100 / (hits + misses)) if (hits + misses) else 0
                links = m.get('timing', {}).get('main_links', {})
                link_desc = ' · '.join(f'{k} {v:.1f}s' for k, v in links.items())
                rows.append([ts, 'F', 'UPLOAD',
                             f"已发布快照与产物清单 {str(m.get('version', ''))[:24]}",
                             f"ccache 命中 {hits:,}/{hits+misses:,} ({rate:.2f}%)" + (f" · 主链接: {link_desc}" if link_desc else '')])
    snaps = folder / 'snapshots/latest.json'
    if snaps.is_file():
        snap = json.loads(snaps.read_text())
        rows.append([clock_str(snap['created'] / 1e9), 'F', 'SNAP',
                     f"增量快照已提交 ({snap['count']} 个分片，{snap['size']/2**20:.1f} MiB)",
                     f"构建任务 {folder.name}"])
    done = folder / 'finished.json'
    if done.is_file():
        fin = json.loads(done.read_text())
        end_ts = clock_str(fin.get('end'))
        if fin.get('stopped'):
            reason = fin.get('reason', '手动或策略中止')
            rows.append([end_ts, 'W', 'CLEAN', f'构建中止并已销毁 e2-standard-8 实例 ({reason})', json.dumps(fin, ensure_ascii=False)])
        else:
            dur = rel_str(fin['end'] - started) if started and fin.get('end') else ''
            rows.append([end_ts, 'F', 'CLEAN', f'产物校验通过，已清理云端实例与启动盘 {dur}'.strip(), json.dumps(fin, ensure_ascii=False)])
    trimmed = prioritize(rows, limit)
    return dict(id=folder.name[-8:], job=folder.name, kind='cef', total_raw=len(rows),
                counts=summarize_counts(trimmed), log=trimmed)

def extract_nix_log(root, rev, job, work=None, live_raw='', limit=2400):
    root = Path(root)
    timed = []
    def push(ts, state, op, target, detail=''):
        t_val = float(ts) if ts else 0.0
        timed.append((t_val, len(timed), [clock_str(t_val) if t_val else '', state, op, target, detail]))
    if job.get('queued'):
        push(job['queued'], 'F', 'EVAL',
             f"GitHub Actions 候选登记 #{job.get('run_id') or '等待中'}", f'提交 {rev}')
    if job.get('start'):
        mode_desc = 'rins' if job.get('local_job') else f"e2-standard-8 ({job.get('cloud_job', '分配中')})"
        push(job['start'], 'I', 'ENV', f'启动 NixOS rins 预构建：{mode_desc}', f'目标提交 {rev}')
    base_ts = float(job.get('start') or job.get('queued') or 0.0)
    if work and Path(work).is_dir():
        work = Path(work)
        for ev in read_events(work):
            timed.append((base_ts + 0.1, len(timed), ev))
        raw_text = live_raw
        if not raw_text and (work / 'nix.log').is_file():
            raw_text = (work / 'nix.log').read_text(encoding='utf-8', errors='replace')
        if raw_text:
            log_ts = (work / 'nix.log').stat().st_mtime if (work / 'nix.log').is_file() else base_ts + 1.0
            for ev in parse_nix_lines(raw_text):
                timed.append((log_ts, len(timed), ev))
        trans_file = work / 'transfer.json'
        if trans_file.is_file():
            tr = json.loads(trans_file.read_text())
            mib = tr.get('bytes', 0) / 2**20
            push(trans_file.stat().st_mtime, 'F', 'UPLOAD',
                 f"NAR 增量传输完成：新增 {tr.get('new', 0)} 个 ({mib:.1f} MiB)，复用 {tr.get('reused', 0)} 个"
                 + (f"，跳过公网/已有 {tr['skipped']} 个" if 'skipped' in tr else ''),
                 json.dumps(tr, ensure_ascii=False))
        cleaned = work / 'cleaned.json'
        if cleaned.is_file():
            cl = json.loads(cleaned.read_text())
            label = '本机装配环境清理完毕' if cl.get('mode') == 'local' else f"已销毁 e2-standard-8 实例 {cl.get('instance_id', '')} 及启动盘"
            push(cl.get('end') or cleaned.stat().st_mtime, 'F', 'CLEAN', label.strip(), json.dumps(cl, ensure_ascii=False))
        meta_dir = work / 'metadata'
        if meta_dir.is_dir():
            narinfos = sorted(meta_dir.glob('*.narinfo'))
            if len(narinfos) <= 120:
                for nf in narinfos:
                    fields = dict(l.split(': ', 1) for l in nf.read_text(errors='replace').splitlines() if ': ' in l)
                    sp_path = fields.get('StorePath', nf.name)
                    short = Path(sp_path).name[33:] or Path(sp_path).name
                    nsize = int(fields.get('NarSize', '0') or 0) / 1024
                    push(nf.stat().st_mtime, 'F', 'SIGN',
                         short[:200], f'已签名元数据: {sp_path} (解压 {nsize:,.1f} KiB)')
            else:
                push(meta_dir.stat().st_mtime, 'F', 'SIGN',
                     f'本机密钥已签发 {len(narinfos):,} 条 .narinfo 元数据', f'目录 {meta_dir}')
        ver = work / 'verified-cache.json'
        if ver.is_file():
            vd = json.loads(ver.read_text())
            out_path = next(iter(vd.get('outputs', {})), '')
            push(vd.get('verified') or ver.stat().st_mtime, 'F', 'VERIFY',
                 f"Drive 二进制缓存签名回读验证通过 ({vd.get('paths', 0):,} 条闭包路径)",
                 f"系统输出: {out_path}\n摘要: {vd.get('outputs', {}).get(out_path, '')}")
    if job.get('status') == 'failed' and job.get('error'):
        push(job.get('end') or base_ts + 2.0, 'E', 'ERROR',
             f"构建或发布失败: {job['error']}",
             f"提交: {rev}\n任务: {job.get('cloud_job') or job.get('local_job') or '—'}\n错误: {job['error']}")
    timed.sort(key=lambda x: (x[0], x[1]))
    rows = [x[2] for x in timed]
    trimmed = prioritize(rows, limit)
    rid = 'rins-' + rev[:12]
    return dict(id=rid, job=(work.name if work else rid), rev=rev, kind='nix',
                total_raw=len(rows), counts=summarize_counts(trimmed), log=trimmed)
