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
        sha=digest(artifact)
        if sha not in job['artifacts']:
            upload(artifact,sha,'artifacts',sha)
        return dict(format=FORMAT,created=time.time_ns(),shards=parent['shards'],
                    artifact=sha,stats=stats)


def main():
    os.umask(0o077)
    root = Path.home() / 'ccache'
    state = Path.home() / '.cef-transfer'
    state.mkdir(exist_ok=True)
    job = json.loads(input())
    lock = threading.RLock()
    window = Window()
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

    if job['mode'] == 'restore':
        chosen, metrics = restore(job['meta'], job['objects'], root, state,
                                  token, window, job['cap']*GIB)
        result = dict(chosen=list(chosen), stats=metrics)
    else:
        artifact = Path.home()/'libcef.tar.zst'
        result = publish_delta(root,state,job,upload,window,artifact)
    print(json.dumps(dict(op='done', result=result)), flush=True)

if __name__ == '__main__':
    main()
