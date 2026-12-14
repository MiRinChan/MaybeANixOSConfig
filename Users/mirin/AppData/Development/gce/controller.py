import json
import subprocess as sp
from drive import Drive, GIB, Window, check
from shards import NAME, latest, commit
from viewer import read_token


def install(ssh, here):
    files = ['drive.py','shards.py','worker.py','env.sh','cef-ccache.sh','metrics.py','cef.sh','deps.sh','profile8078.sh','cef_profiles.py','timing.py','provenance.py','live.py','checkpoint.py']
    with sp.Popen(['tar','-C',here,'-cf','-',*files],stdout=sp.PIPE) as tar:
        sp.run([*ssh, 'mkdir -p ~/scripts && tar -xf - -C ~/scripts'],stdin=tar.stdout,check=True)
        check(tar.wait() == 0, 'Code transfer failed')


def transfer(ssh, job, drive, project):
    quota = 125*GIB
    retries = Window()
    issued = set()
    cmd='python3 ~/scripts/worker.py'
    if job.get('snapshot'):
        cmd='nice -n 15 ionice -c 3 '+cmd
    with sp.Popen([*ssh, cmd], stdin=sp.PIPE, stdout=sp.PIPE,
                  text=True, bufsize=1) as proc:
        def reply(obj):
            print(json.dumps(obj), file=proc.stdin, flush=True)
        reply(job)
        try:
            for line in proc.stdout:
                req = json.loads(line)
                if req['op'] == 'done':
                    check(proc.wait(timeout=30) == 0, 'Remote transfer failed')
                    return req['result']
                if req['op'] == 'token' and job['mode'] == 'restore':
                    reply(retries.call(read_token, project))
                elif req['op'] == 'session' and job['mode'] == 'publish':
                    name, size, kind = req['name'], req['size'], req['kind']
                    check(kind in ('objects','artifacts') and NAME.fullmatch(name) and
                          type(size) is int and 0 < size <= quota, 'Invalid upload request')
                    if (kind, name) in issued and drive.completed(kind, name, size, name):
                        reply(None)
                        continue
                    if (kind, name) not in issued:
                        quota -= size
                        issued.add((kind, name))
                    reply(retries.call(drive.session, kind, name, size))
                else:
                    raise RuntimeError('Unexpected worker request')
            raise RuntimeError('Worker disconnected')
        finally:
            if proc.poll() is None:
                proc.terminate()


def resume_meta(drive, branch, version, objects, artifacts):
    from types import SimpleNamespace
    from shards import VERSION, load_manifest, verify
    from cef_profiles import profile
    import re
    check(isinstance(version,str) and VERSION.fullmatch(version),'Invalid pinned snapshot')
    snap=load_manifest(SimpleNamespace(base=drive.base,manifest_dir='snapshots'),version)
    check(snap.get('kind')=='snapshot' and snap.get('branch')==branch and
          re.fullmatch('build-[0-9a-f]{16}',snap.get('build','')) and not snap.get('artifact')
          and str(snap['created'])==version.split('-')[0], 'Not a branch checkpoint')
    env=snap['environment']
    pins=profile(branch,'cef-e2')
    check(env['revision']==pins['cef'] and env['chromium_revision']==pins['commit'] and
          env['depot_tools']==pins['depot'] and env['output']=='out/Release_GN_x64' and
          env['source']=='/home/builder/work/src/chromium/src' and
          valid_cache_settings(branch,env['ccache'])
          and NAME.fullmatch(env['compiler_sha256']) and NAME.fullmatch(env['gn_sha256']),
          'Snapshot toolchain mismatch')
    verify(snap,objects,artifacts)
    # Only the worker receives this compatibility view. Never index snapshots as releases.
    return dict(snap,release=dict(env,branch=branch))


def prepare(branch, project, cold_start=False, snapshot=None):
    drive = Drive('gdrive:gce-build/cef/'+branch+'/v2')
    if cold_start:
        return drive, dict(meta=None, objects=drive.index('objects'),artifacts=drive.index('artifacts'))
    if snapshot:
        objects,artifacts=drive.index('objects'),drive.index('artifacts')
        meta=resume_meta(drive,branch,snapshot,objects,artifacts)
    else:
        meta, objects, artifacts = latest(drive)
    if meta:
        # Confirm the dedicated identity can read shards before provisioning.
        from drive import API, http
        def probe():
            access = read_token(project)
            obj = objects[meta['shards'][0]['sha']]
            http(API + '/drive/v3/files/' + obj['id'] + '?fields=id',
                 headers={'Authorization': 'Bearer ' + access})
        Window().call(probe)
    return drive, dict(meta=meta, objects=objects, artifacts=artifacts)


def valid_cache_settings(branch,settings):
    from provenance import mapping
    expected=dict(hash_dir='true',compiler_check='content',base_dir='/home/builder/work')
    if branch not in ('8078','8127'):
        expected.update(mapping())
    return settings==expected

def normalized(env):
    # Only compare equivalent work trees for the tested, versioned wrapper.
    import re
    from provenance import mapping
    cc=env.get('ccache')
    if not isinstance(cc,dict) or cc.get('path_map')!='cwd-v1': return env
    root=cc.get('base_dir','')
    if (not root.startswith('/') or '..' in root.split('/') or
            env.get('source')!=root+'/src/chromium/src' or
            not re.fullmatch(r'out/[a-zA-Z0-9_-]+',env.get('output','')) or
            cc!=dict(base_dir=root,compiler_check='content',hash_dir='true',**mapping())):
        return env
    return dict(env,source='@work/src/chromium/src',output='out/@config',ccache=dict(cc,base_dir='@work'))

def compatible(branch,previous,current):
    if not previous:
        # Only the old 8078 manifests have the independent profile8078.sh check.
        return branch=='8078'
    if branch not in ('8078','8127'):
        if not valid_cache_settings(branch,current.get('ccache')): return False
        previous,current=normalized(previous),normalized(current)
    return previous.get('branch')==branch and all(
        key in previous and previous[key]==current[key] for key in current
    ) and all(key in current for key in ('compiler_sha256','gn_sha256','revision','ccache','output'))

def cef_job(ssh, here, project, branch, work, prepared, cap, profile="c4", resume=False, reconnect=None):
    drive, job = prepared
    install(ssh, here)
    from cef_profiles import profile as lookup
    pins=lookup(branch,profile)
    if pins.get('version'):
        sp.run([*ssh,'umask 077 && cat > ~/scripts/release-pin.json'],check=True,
               input=json.dumps(pins),text=True)
    if not resume:
        sp.run([*ssh, 'bash ~/scripts/cef.sh prepare ' + branch + ' ' + profile], check=True)
    restored = dict(chosen=[], stats=dict(restore_bytes=0,restore_seconds=0))
    if job['meta']:
        current=json.loads(sp.check_output([*ssh, 'cat ~/environment.json']))
        if not compatible(branch,job['meta'].get('release'),current):
            check(profile!='cef-e2','E2 requires a compatible warm cache')
            job=dict(job,meta=None)
            print('Toolchain changed. Skipping incompatible shards.',flush=True)
    if job['meta']:
        restored = transfer(ssh, dict(job,mode='restore',cap=cap),drive,project)
    if profile=='cef-e2':
        check(restored['chosen'] and len(restored['chosen'])==len(job['meta']['shards']),
              'E2 warm restore incomplete')
    restored['stats']['cache_mode']='warm' if restored['chosen'] else 'cold'
    from checkpoint import during_build
    from cold import E2
    if profile in E2 and not resume:
        from detached import follow
        c=json.loads((work/'connection.json').read_text())
        with during_build(work,profile=='cef-e2-cold' or (job['meta'] or {}).get('kind')=='snapshot'):
            follow(ssh,work,branch,profile,reconnect,c['started']+60*c['minutes'])
    else:
        with (work/'progress.log').open('ab') as log:
            cmd=[*ssh,'bash ~/scripts/cef.sh build ' + branch + ' ' + profile]
            with sp.Popen(cmd,stdout=sp.PIPE,stderr=sp.STDOUT) as proc:
                import sys
                for line in proc.stdout:
                    log.write(line)
                    log.flush()
                    sys.stdout.buffer.write(line)
                check(proc.wait()==0,'CEF build failed, see progress.log')
    finalize(ssh,project,branch,work,drive,job,restored)


def finalize(ssh,project,branch,work,drive,job,restored):
    restored['stats'].update(json.loads(sp.check_output([*ssh, 'cat ~/build.json'])))
    result = transfer(ssh,dict(job, mode='publish', **restored),drive,project)
    check(result.get('artifact') and result['shards'], 'Incomplete CEF output')
    from releases import FIELDS, remember
    details=json.loads(sp.check_output([*ssh, 'cat ~/release.json']))
    if (work/'pins.json').exists():
        pin=json.loads((work/'pins.json').read_text())
        check(details['revision']==pin['cef'] and details['chromium_revision']==pin['commit']
              and details['chromium']==pin['chromium'] and details['depot_tools']==pin['depot']
              and details['cef']==pin.get('version',details['cef']),'Packaged release differs from pin')
    result['release']=dict(build=work.name,branch=branch,**{k:details[k] for k in FIELDS})
    version=commit(drive, work, result, Window())
    remember(work/version,branch)
