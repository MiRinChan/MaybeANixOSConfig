"""Append-only ccache layers. The final publisher and timer share the same lock."""
import fcntl
import hashlib
import json
import os
from pathlib import Path
import shutil
import time

from drive import Drive, GIB, Window, check, command, digest, send
from shards import KEY, VERSION, commit, encode, latest, publish_data, verify

BASE='gdrive:gce-build/cef/8078/v2'
STATE=Path.home()/'.local/state/gce-build/cef-8078-v2'
ROOT=Path.home()/'.local/share/docker/volumes/cef-8078-src/_data/ccache'


class Snapshots(Drive):
    def __init__(self, base):
        super().__init__(base)
        command('rclone','mkdir',base+'/snapshots')
        rows=json.loads(command('rclone','lsjson',base,'--dirs-only'))
        ids=[x['ID'] for x in rows if x['Name']=='snapshots']
        check(len(ids)==1,'Snapshot folder ambiguous')
        self.folders['manifests']=ids[0]
        self.manifest_dir='snapshots'

    def index(self,kind):
        return super().index('snapshots' if kind=='manifests' else kind)


def atomic(path,data):
    tmp=path.with_suffix('.writing')
    tmp.write_bytes(encode(data))
    tmp.replace(path)


def stamp(st):
    return [st.st_ino,st.st_size,st.st_mtime_ns,st.st_ctime_ns]


def stage(root, dest, old, final):
    cutoff=time.time_ns()-(0 if final else 120_000_000_000)
    dest.mkdir(parents=True,exist_ok=True)
    changed={}
    for p in root.glob('[0-9a-f]/**/*'):
        key=p.relative_to(root).as_posix()
        if not KEY.fullmatch(key) or p.is_symlink():
            continue
        try:
            st=p.stat()
            if not p.is_file() or max(st.st_mtime_ns,st.st_ctime_ns)>cutoff:
                continue
            before=stamp(st)
            prev=old.get(key)
            if prev and prev[:4]==before:
                continue
            out=dest/key
            out.parent.mkdir(parents=True,exist_ok=True)
            shutil.copyfile(p,out)
            if stamp(p.stat())!=before or out.stat().st_size!=st.st_size:
                out.unlink()
                check(not final,'Cache changed during final copy')
                continue
            sha=digest(out)
            if prev and sha==prev[4]:
                old[key]=before+[sha]
                out.unlink()
                continue
            os.utime(out,ns=(st.st_mtime_ns,st.st_mtime_ns))
            changed[key]=before+[sha]
        except FileNotFoundError:
            (dest/key).unlink(missing_ok=True)
            if final:
                raise
    return changed


def run(root=ROOT,state=STATE,artifact=None,stats=None,*,base=BASE,release=None):
    final=artifact is not None
    branch=base.split('/')[-2]
    if base!=BASE:
        check(state.resolve()!=STATE.resolve() and root.resolve()!=ROOT.resolve(),'Refuse shared 8078 state')
        check(not final or (release and release.get('branch')==branch),'Missing matching release metadata')
    state.mkdir(parents=True,exist_ok=True)
    index=state/'live-index.json'
    pending=state/'batch.json'
    cache=state/'batch'
    if not final and (state/'complete.json').exists():
        return
    while True:
        old=json.loads(index.read_text()) if index.exists() else dict(entries={},shards=[],at=0)
        if pending.exists():
            batch=json.loads(pending.read_text())
        else:
            check(shutil.disk_usage(state).free > 60*GIB,'Local disk reserve')
            if cache.exists():
                shutil.rmtree(cache)
            changed=stage(root,cache,old['entries'],final)
            size=sum(x[1] for x in changed.values())
            print('scan',len(changed),size,'bytes',flush=True)
            if not final and (not changed or (size<512*1024**2 and time.time()-old['at']<1800)):
                atomic(index,old)
                shutil.rmtree(cache)
                return
            batch=dict(entries=changed,final=final,at=time.time(),size=size)
            atomic(pending,batch)
        finishing=batch['final']
        check(not finishing or final,'Final publication pending')
        drive=Drive(base) if finishing else Snapshots(base)
        window=Window(8 if finishing else 3)
        objects=drive.index('objects')
        artifacts=drive.index('artifacts')
        check(json.loads(command('rclone','about','gdrive:','--json'))['free']>150*GIB,'Drive reserve')
        def upload(*args):
            send(*args,drive.session,state,window)
        info=dict(stats or {}) if finishing else {}
        info.update(delta_files=len(batch['entries']),delta_bytes=batch['size'])
        if batch['entries']:
            meta=publish_data(cache,state,objects,artifacts,upload,window,
                              artifact if finishing else None,stats=info)
        else:
            sha=digest(artifact)
            if sha not in artifacts:
                upload(artifact,sha,'artifacts',sha)
            meta=dict(format=2,created=time.time_ns(),shards=[],artifact=sha,stats=info)
        additions=meta['shards']
        meta['stats']['uploaded_bytes']=sum(s['size'] for s in additions if s['sha'] not in objects)
        meta['stats']['new_shards']=sum(s['sha'] not in objects for s in additions)
        fresh={s['sha'] for s in additions}
        meta['shards']=[s for s in old['shards'] if s['sha'] not in fresh]+additions
        meta['kind']='complete' if finishing else 'snapshot'
        if finishing and release:
            meta['release']=dict(release,build='local-'+meta['artifact'])
        version=commit(drive,state,meta,window)
        old['entries'].update(batch['entries'])
        old.update(at=time.time(),shards=meta['shards'],version=version)
        atomic(index,old)
        if finishing:
            atomic(state/'complete.json',dict(version=version,artifact=meta['artifact']))
            from releases import remember
            remember(state/version,drive.base.split("/")[-2])
        pending.unlink()
        shutil.rmtree(cache)
        if not finishing:
            versions=sorted(k for k in drive.index('manifests') if VERSION.fullmatch(k) and (state/k).is_file())
            if len(versions)>3:
                from shards import load_manifest
                current=drive.index('objects')
                for k in versions[-3:]:
                    verify(load_manifest(drive,k),current,artifacts)
            for k in versions[:-3]:
                command('rclone','deletefile',base+'/snapshots/'+k,'--drive-use-trash=true')
        if finishing or not final:
            return


if __name__=='__main__':
    os.umask(0o077)
    STATE.mkdir(parents=True,exist_ok=True)
    with (STATE.parent/'lock').open('a') as lock:
        fcntl.flock(lock,fcntl.LOCK_EX)
        run()
