import json
import subprocess as sp
from drive import Drive, GIB, Window, check
from shards import NAME, latest, commit
from viewer import read_token


def install(ssh, here):
    files = ['drive.py','shards.py','worker.py','env.sh','metrics.py','cef.sh','deps.sh','profile8078.sh','cef_profiles.py','timing.py','provenance.py']
    with sp.Popen(['tar','-C',here,'-cf','-',*files],stdout=sp.PIPE) as tar:
        sp.run([*ssh, 'mkdir -p ~/scripts && tar -xf - -C ~/scripts'],stdin=tar.stdout,check=True)
        check(tar.wait() == 0, 'Code transfer failed')


def transfer(ssh, job, drive, project):
    quota = 125*GIB
    retries = Window()
    issued = set()
    with sp.Popen([*ssh, 'python3 ~/scripts/worker.py'], stdin=sp.PIPE, stdout=sp.PIPE,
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


def prepare(branch, project, cold_start=False):
    drive = Drive('gdrive:gce-build/cef/'+branch+'/v2')
    if cold_start:
        return drive, dict(meta=None, objects=drive.index('objects'),artifacts=drive.index('artifacts'))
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


def compatible(branch,previous,current):
    if not previous:
        # Only the old 8078 manifests have the independent profile8078.sh check.
        return branch=='8078'
    return previous.get('branch')==branch and all(
        key in previous and previous[key]==current[key] for key in current
    ) and all(key in current for key in ('compiler_sha256','gn_sha256','revision','ccache','output'))

def cef_job(ssh, here, project, branch, work, prepared, cap, profile="c4", resume=False):
    drive, job = prepared
    install(ssh, here)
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
    with (work/'progress.log').open('ab') as log:
        cmd=[*ssh,'bash ~/scripts/cef.sh build ' + branch + ' ' + profile]
        with sp.Popen(cmd,stdout=sp.PIPE,stderr=sp.STDOUT) as proc:
            import sys
            for line in proc.stdout:
                log.write(line)
                log.flush()
                sys.stdout.buffer.write(line)
            check(proc.wait()==0,'CEF build failed, see progress.log')
    restored['stats'].update(json.loads(sp.check_output([*ssh, 'cat ~/build.json'])))
    result = transfer(ssh,dict(job, mode='publish', **restored),drive,project)
    check(result.get('artifact') and result['shards'], 'Incomplete CEF output')
    from releases import FIELDS, remember
    details=json.loads(sp.check_output([*ssh, 'cat ~/release.json']))
    result['release']=dict(build=work.name,branch=branch,**{k:details[k] for k in FIELDS})
    version=commit(drive, work, result, Window())
    remember(work/version,branch)
