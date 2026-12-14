"""Runs on the temporary machine; SSH carries metadata, never shard bytes."""
import json
import os
from pathlib import Path
import threading
import time

from drive import GIB, Window, send, digest, check
from shards import restore, publish_data, KEY, FORMAT
import tempfile


def publish_delta(root, state, job, upload, window, artifact):
    parent=job.get('meta') or {}
    chosen=set(job['chosen'])
    previous={}
    if (not parent or parent.get('kind')=='snapshot') and (state/'checkpoint.json').exists():
        import checkpoint
        saved=checkpoint.previous(state)
        previous={key:entry[4] for key,entry in saved['entries'].items()}
        parent=dict(shards=saved['shards'])
        chosen.clear()
        job['stats']['checkpoint_shards']=len(parent['shards'])
    for item in parent.get('shards',[]):
        if item['sha'] in chosen:
            previous.update(json.loads((state/(item['sha']+'.installed')).read_text()))
    with tempfile.TemporaryDirectory(dir=state) as tmp:
        delta=Path(tmp)
        count=0
        for path in root.glob('[0-9a-f]/**/*'):
            key=path.relative_to(root).as_posix()
            if not KEY.fullmatch(key) or path.is_symlink() or not path.is_file():
                continue
            if key in previous and digest(path)==previous[key]:
                continue
            target=delta/key
            target.parent.mkdir(parents=True,exist_ok=True)
            os.link(path,target)
            count+=1
        stats=dict(job['stats'],delta_files=count)
        if count:
            return publish_data(delta,state,job['objects'],job['artifacts'],upload,
                                window,artifact=artifact,parent=parent,restored=set(),stats=stats)
        check(parent.get('shards'),'No cache entries to publish')
        started=time.monotonic()
        sha=digest(artifact)
        if sha not in job['artifacts']:
            upload(artifact,sha,'artifacts',sha)
        stats.update(upload_seconds=round(time.monotonic()-started,3),new=0,
                     reused=len(parent['shards']),retries=window.retries,transfers=window.limit)
        return dict(format=FORMAT,created=time.time_ns(),shards=parent['shards'],
                    artifact=sha,stats=stats)


def main():
    os.umask(0o077)
    root = Path.home() / 'ccache'
    state = Path.home() / '.cef-transfer'
    state.mkdir(exist_ok=True)
    job = json.loads(input())
    lock = threading.RLock()
    window = Window(3 if job.get("snapshot") else 8)
    auth = {}

    def ask(**kw):
        with lock:
            print(json.dumps(kw), flush=True)
            return json.loads(input())

    def token():
        with lock:
            if auth.get('until', 0) < time.monotonic():
                auth.update(token=ask(op='token'), until=time.monotonic()+720)
            return auth['token']

    def session(kind, name, size):
        return ask(op='session', kind=kind, name=name, size=size)

    def upload(*args):
        send(*args, session, state, window)

    import fcntl
    guard=(state/'publication.lock').open('a')
    fcntl.flock(guard,fcntl.LOCK_EX)
    if job.get('snapshot'):
        from checkpoint import snapshot
        result=snapshot(root,state,job,upload,window)
    elif job['mode'] == 'restore':
        chosen, metrics = restore(job['meta'], job['objects'], root, state,
                                  token, window, job['cap']*GIB, measured=job.get('measured'))
        if job['meta'].get('kind')=='snapshot':
            from live import stamp, atomic
            items=job['meta']['shards']
            check(len(chosen)==len(items),'Partial checkpoint restore')
            hashes={}
            for item in items:
                hashes.update(json.loads((state/(item['sha']+'.installed')).read_text()))
            entries={k:stamp((root/k).stat())+[sha] for k,sha in hashes.items()}
            atomic(state/'checkpoint.json',dict(shards=items,entries=entries,at=time.time()))
        result = dict(chosen=list(chosen), stats=metrics)
    else:
        artifact = Path.home()/'libcef.tar.zst'
        result = publish_delta(root,state,job,upload,window,artifact)
    print(json.dumps(dict(op='done', result=result)), flush=True)

if __name__ == '__main__':
    main()
