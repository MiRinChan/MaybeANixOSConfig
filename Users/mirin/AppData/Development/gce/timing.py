"""Read a Siso JSONL stream. Measure unions of execution intervals, not CPU sums."""
import json
from pathlib import Path
import sys


def union(intervals):
    total=end=0
    for start,stop in sorted(intervals):
        total+=max(0,stop-max(end,start))
        end=max(end,stop)
    return total/1e9


def summarize(path):
    compile_times=[]
    links=[]
    duration=0
    mains={}
    failed=0
    with Path(path).open() as stream:
        for line in stream:
            row=json.loads(line)
            if 'build_id' in row:
                duration=row.get('duration_nanos',0)
                continue
            if not row.get('is_local'):
                continue
            action=row.get('action')
            if action not in ('cc','cxx','link','solink','solink_module'):
                continue
            execution=next((s for s in row.get('spans',[]) if s['name']=='exec-local-run'),None)
            if not execution:
                continue
            start=execution['start_ns']
            length=execution['duration_ns']
            if action in ('cc','cxx'):
                compile_times.append((start,start+length))
                failed+=int(bool(row.get('err')))
            else:
                links.append((start,start+length))
                for name in row['outputs']:
                    if name in ('libcef.so','cefclient','chrome_sandbox'):
                        mains[name]=length/1e9
    return dict(siso_seconds=duration/1e9,compile_steps=len(compile_times),
                failed_compile_steps=failed,compile_wall=union(compile_times),
                link_steps=len(links),link_wall=union(links),
                overlap=round(union(compile_times)+union(links)-union(compile_times+links),6),
                main_links=mains)


def sequential(paths):
    # The header prerequisite and the main build run in separate Siso processes.
    parts=[summarize(path) for path in paths]
    result={k:sum(part[k] for part in parts) for k in parts[0] if k!='main_links'}
    result['main_links']={k:v for part in parts for k,v in part['main_links'].items()}
    return result


if __name__=='__main__':
    print(json.dumps(sequential(sys.argv[1:])))
