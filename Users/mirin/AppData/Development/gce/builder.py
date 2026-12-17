import argparse
import sys
import atexit
import socket
import base64
import fcntl
import json
import os
from pathlib import Path
from attic_cache import options
import nix_publish
import cold
import re
import secrets
import subprocess as sp
import time

ROOT = Path.home() / ".local/state/gce-build"
DRIVE = "gdrive:gce-build"
HTTP = "http://127.0.0.1:17891"
PROFILES = {"c4": ("c4-standard-48", 48, "hyperdisk-balanced", 500),
            cold.COLD: ("e2-standard-8", 8, "pd-balanced", 250),
            "cef-e2": ("e2-standard-8", 8, "pd-balanced", 250),
            "small": ("e2-standard-8", 8, "pd-balanced", 150)}


def require(ok, message):
    if not ok:
        raise SystemExit(message)


def run(*args, **kwargs):
    return sp.run(args, check=True, **kwargs)


def read(*args):
    return run(*args, stdout=sp.PIPE).stdout.decode().strip()


def quota(data, names, need):
    for item in data["quotas"]:
        if item["metric"].replace("-", "_") in names:
            free = item["limit"] - item["usage"]
            require(free >= need, f"{names}: {free} available, need {need}")
            return
    raise SystemExit(f"Cannot verify quota {names}")


def prewarm_machine(global_q, regional):
    for cores in (8, 4):
        try:
            quota(global_q, ['CPUS_ALL_REGIONS'], cores)
            quota(regional, ['CPUS'], cores)
        except SystemExit:
            if cores == 4:
                raise
            continue
        return f'e2-standard-{cores}', cores


def budget(b, args, now):
    require(b["project"] == args.project and b["billing"] == args.billing
            and b["zone"] == args.zone and b["profile"] == args.profile
            and b["trial_confirmed"] is True, "Check trial status and target")
    require((0 <= now - b["checked"] < 900 or (getattr(args,"web_id",None) and b.get("authorized_pool") is True)) and b["expires"] > now + 3600 * 7,
            "Check credit balance and expiry again")
    fields = ["credit", "hourly", "transfer", "cap", "minutes"]
    require(all(type(b[k]) is int and b[k] > 0 for k in fields), "Positive integers required")
    require(10 <= b["minutes"] <= 360, "Runtime outside 10..360 minutes")
    cost = (b["hourly"] * (b["minutes"] + 10) + 59) // 60 + b["transfer"]
    require(cost <= b["cap"] <= b["credit"] // 2, "Cost exceeds safety limit")
    return b["minutes"]


def main(integration=None,scheduled=None):
    os.umask(0o077)
    if sys.argv[1:2]==['cef-version']:
        from cef_watch import requested
        return requested(sys.argv[2:])
    if sys.argv[1:2]==['prewarm']:
        import prewarm
        return prewarm.main(sys.argv[2:])
    if sys.argv[1:2]==['plan']:
        return cold.plan(sys.argv[2:])
    if sys.argv[1:2]==['profiles']:
        from cef_profiles import inspect
        return inspect(sys.argv[2:])
    if sys.argv[1:2]==["releases"]:
        import releases
        return releases.main(sys.argv[2:])
    if sys.argv[1:2]==["fetch"]:
        import artifact
        return artifact.main(sys.argv[2:])
    if sys.argv[1:2]==['cached']:
        require(len(sys.argv)>2,'Specify a Nix build target')
        return run('nix','build',*options(),*sys.argv[2:])
    here = Path(__file__).parent
    p = argparse.ArgumentParser(prog="gce-build",epilog="Local Nix build with Attic: gce-build cached .#package")
    p.add_argument("job", choices=["check", "cef", "nix", "auto", "status", "cache-publish", "cache-info"])
    p.add_argument("target", nargs="?")
    p.add_argument("--profile", choices=PROFILES)
    p.add_argument("--zone", default="us-central1-a")
    p.add_argument("--create", action="store_true")
    p.add_argument("--restore-gib", type=int)
    p.add_argument('--web-id',help=argparse.SUPPRESS)
    p.add_argument('--budget-digest',help=argparse.SUPPRESS)
    p.add_argument('--minutes',type=int,help=argparse.SUPPRESS)
    p.add_argument('--gce',action='store_true',help='auto: permit a budgeted small E2 builder on cache miss')
    p.add_argument('--plan',action='store_true',help='auto: show the route without starting a build')
    args = p.parse_args()
    if args.job in ('cache-publish','cache-info'):
        require(args.target and nix_publish.STORE.fullmatch(args.target), 'Specify one absolute store output')
        require(not (args.gce or args.plan or args.create or args.profile or args.web_id or args.budget_digest
                     or args.minutes is not None or args.restore_gib is not None), 'Only a store output is accepted')
        if args.job=='cache-info':
            entry=ROOT/'nix-outputs'/(Path(args.target).name+'.json')
            require(entry.is_file(),'No verified publication for this path')
            print(entry.read_text(),end='')
            return
    if args.job=='auto':
        require(args.profile in (None, "small"), "auto supports only the small profile")
        import nix_schedule
        require(not (args.create or args.web_id or args.budget_digest or args.restore_gib is not None)
                and args.zone==cold.ZONE, 'auto accepts only a target, --plan and --gce')
        if not nix_schedule.dispatch(args): return
        require((ROOT/'budget.json').is_file(),'Cache miss. No budget.json available. No VM created.')
    elif args.gce or args.plan:
        p.error('--gce and --plan require auto')
    args.profile = args.profile or "c4"
    if args.job == 'status':
        from status import show
        return show(ROOT)
    if args.restore_gib is None:
        args.restore_gib = 0 if args.profile == cold.COLD else 8 if args.profile == cold.WARM else 32
    ROOT.mkdir(parents=True, exist_ok=True)
    with (ROOT / ('nix-build.lock' if args.job in ('nix','cache-publish') else 'lock')).open("a") as lock:
        try:
            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            raise SystemExit("Another Forge job holds the build lock")
        if args.job=='cache-publish':
            work=ROOT/('publish-'+secrets.token_hex(8))
            work.mkdir()
            record=nix_publish.publish(ROOT,work,[args.target],DRIVE,dict(kind='local-store'))
            print(json.dumps(record,indent=2))
            return
        args.scheduled=scheduled
        return provision(args,here,integration)


def builder_available(root,instances,kind):
    # Only a single, identifiable builder of the other kind may coexist.
    if not instances: return True
    if len(instances)!=1: return False
    vm=instances[0]
    name=vm.get('name','')
    labels=vm.get('labels',{})
    if not re.fullmatch('build-[0-9a-f]{16}',name) or labels.get('temporary-builder')!=name:
        return False
    other=labels.get('forge-kind')
    if other is None:
        # Legacy CEF instances already running during the upgrade.
        work=root/name
        identity=work/'instance-id'
        if (work/'branch').is_file() and identity.is_file() and identity.read_text().strip()==str(vm.get('id')):
            other='cef'
    return (kind,other) in (('cef','nix'),('nix','cef'))


def provision(args,here,integration):
    import nix_schedule
    config = json.loads((ROOT / "project.json").read_text())
    args.project, args.billing = config["project"], config["billing"]
    machine, cores, disk, size = PROFILES[args.profile]
    g = ["gcloud", "--quiet", "--project", args.project]
    c = [*g, "compute"]
    zone = "--zone=" + args.zone

    def info(*cmd):
        for attempt in range(4):
            try:
                return json.loads(read(*cmd, "--format=json"))
            except sp.CalledProcessError:
                if attempt == 3:
                    raise
                time.sleep(2 ** attempt)

    bill = info(*g, "billing", "projects", "describe", args.project)
    require(bill["billingEnabled"] and bill["billingAccountName"] ==
            "billingAccounts/" + args.billing, "Billing mismatch")
    global_q = info(*c, "project-info", "describe")
    regional = info(*c, "regions", "describe", args.zone.rsplit("-", 1)[0])
    if args.job == 'nix' and args.profile == 'small' and getattr(args, 'rins_revision', None):
        machine, cores = prewarm_machine(global_q, regional)
    quota(global_q, ["CPUS_ALL_REGIONS"], cores)
    if cores in (4, 8):
        quota(regional, ["CPUS"], cores)
    else:
        # Compute regions.describe omits the vm_family dimension.
        print("Check CPUS_PER_VM_FAMILY (C4) in Cloud Quotas before launch")
    quota(regional, ["SSD_TOTAL_GB"] if cores in (4, 8) else ["HDB_TOTAL_GB"], size)
    quota(regional, ["IN_USE_ADDRESSES"], 1)
    spec=info(*c, "machine-types", "describe", machine, zone)
    if args.profile in cold.E2:
        require(spec['memoryMb']>=32768 and spec['guestCpus']==8, 'Unexpected E2 resources')
    info(*c, "disk-types", "describe", disk, zone)
    require(json.loads(read("rclone", "about", "gdrive:", "--json"))["free"] > 100 * 2**30,
            "Drive space low")
    print(machine, disk, size, args.zone, flush=True)
    if args.job == "check":
        return
    require(args.create and args.target and not args.target.startswith("-"), "Explicit --create and target required")
    if args.job == "cef":
        from cef_profiles import profile, verify_upstream
        verify_upstream(profile(args.target,args.profile))
    else:
        require(args.profile not in cold.E2, "Use small for E2 Nix jobs")
        require((ROOT / "cache.key").is_file(), "Missing local signing key")
        if not getattr(args,'rins_revision',None):
            run("nix", "derivation", "show", args.target, stdout=sp.DEVNULL)
    revision=getattr(args,"rins_revision",None)
    scheduled=getattr(args,"scheduled",None)
    token = (ROOT/"prewarm" if scheduled else ROOT) / "budget.json"
    if args.job in ('cef','nix'):
        instances=info(*c,'instances','list','--filter=labels.temporary-builder:*')
        require(builder_available(ROOT,instances,args.job),'Conflicting or unknown builder already running')
    if revision:
        import nix_prewarm
        require(args.job=='nix' and args.profile=='small' and args.zone==cold.ZONE and not args.web_id
                and args.target==nix_prewarm.target(revision), 'Invalid rins request')
        b=nix_prewarm.allowance(ROOT,config,time.time(),minutes=getattr(args,'minutes',None))
    elif args.web_id:
        from control import allowance
        from cef_profiles import all_profiles
        require(args.job=='cef' and args.target in all_profiles(ROOT) and args.profile in cold.E2
                and re.fullmatch('[a-f0-9]{24}',args.web_id),'Invalid web job')
        require((ROOT/('action-'+args.web_id)).is_file(),'Missing local job')
        b=allowance(config,time.time(),profile=args.profile,branch=args.target,
                    minutes=getattr(args,'minutes',None),root=ROOT)
        b['authorized_pool']=True
    else:
        require(token.is_file(), "No fresh budget.json. No instance created.")
        raw=token.read_bytes()
        b = json.loads(raw)
        if args.budget_digest:
            import hashlib
            require(hashlib.sha256(raw).hexdigest()==args.budget_digest and b.get('web') is True
                    and args.job=='cef' and args.profile in cold.E2 and args.target==b.get('branch')
                    and args.zone==cold.ZONE, 'Web budget changed')
    if scheduled:
        import cef_watch
        cef_watch.check_budget(b,scheduled)
        require(args.job=='cef' and args.target==b['branch'] and args.profile==cold.COLD
                and profile(args.target)==scheduled, 'Mismatched scheduled build')
    elif 'prewarm' in b:
        raise SystemExit('Scheduled budget reserved for the release watcher')
    elif args.job=='cef' and profile(args.target).get('version') and not args.web_id:
        require(b.get('version')==profile(args.target)['version'] and b.get('branch')==args.target,
                'A version-specific budget is required')
    cold.validate(args,b)
    minutes = b["minutes"] if revision else budget(b, args, time.time())
    if cores == 48:
        require(type(b.get("c4_free")) is int and b["c4_free"] >= cores,
                "Confirm current free C4 quota in the selected region")
    if args.job == "cef":
        from controller import prepare, cef_job
        require(0 <= args.restore_gib <= 100, "Invalid restore cap")
        require(json.loads(read("rclone", "about", "gdrive:", "--json"))["free"] >= 150 * 2**30,
                "Require 150 GiB of Drive headroom")
        snapshot=b.get('resume_snapshot')
        if 'resume_snapshot' in b:
            from shards import VERSION
            require(args.profile==cold.WARM and not args.web_id and not args.budget_digest
                    and args.zone==cold.ZONE and b.get('branch')==args.target and not b.get('web')
                    and isinstance(snapshot,str) and VERSION.fullmatch(snapshot)
                    and b.get('currency')=='JPY' and b['hourly']>=70 and b['transfer']>=60,
                    'Resume requires a pinned, branch-specific E2 budget')
        prepared = prepare(args.target, args.project, cold_start=args.profile==cold.COLD,snapshot=snapshot)
        if args.profile==cold.COLD:
            from viewer import grant
            grant(prepared[0],args.project)
        if args.profile == "cef-e2":
            from shards import measurement_path
            job=prepared[1]
            path=measurement_path(ROOT,job["meta"])
            if path.is_file():
                job["measured"]=json.loads(path.read_text())
            max_warm_min=360 if args.web_id else 180
            require(minutes <= max_warm_min and args.restore_gib <= 8 and cold.warm_cache(job["meta"],args.target,args.restore_gib,job.get("measured")),
                    "E2 requires an existing cache, at most 8 GiB restore and valid runtime limit")
        budget(b, args, time.time())
    if args.gce and not nix_schedule.confirm(args,info,c): return
    name = "build-" + secrets.token_hex(8)
    if scheduled:
        cef_watch.reserve(ROOT/'prewarm/receipts',int(scheduled['chromium'].split('.')[0]),time.time(),name)
    work = ROOT / name
    work.mkdir()
    if args.job=='cef':
        (work/'pins.json').write_text(json.dumps(profile(args.target)))
    if args.job == 'cef':
        (work/'branch').write_text(args.target)
    key = work / "id"
    run("ssh-keygen", "-q", "-t", "ed25519", "-N", "", "-f", key)
    meta = work / "ssh"
    meta.write_text("builder:" + key.with_suffix(".pub").read_text())
    if revision:
        try:
            b=nix_prewarm.reserve(ROOT,config,revision,name,time.time(),minutes=getattr(args,'minutes',None))
        except BaseException:
            key.unlink(missing_ok=True)
            raise
        (work/'spent.json').write_text(json.dumps(b))
        args.work=work
    elif args.web_id:
        with (ROOT/('web-'+args.web_id+'.reserved')).open('x') as receipt:
            json.dump(dict(job=name,cap=b['cap'],minutes=minutes,branch=args.target,profile=args.profile,at=int(time.time())),receipt)
        (work/'spent.json').write_text(json.dumps(b))
    else:
        token.rename(work / "spent.json")
        require((work/'spent.json').read_bytes()==raw,'Budget changed before launch')
        budget(b,args,time.time())
    print(name, "hard deletion after", minutes, "minutes", flush=True)
    vm = [*c, "instances"]
    run(*vm, "create", name, zone, "--machine-type=" + machine,
        "--image-family=ubuntu-2404-lts-amd64", "--image-project=ubuntu-os-cloud",
        "--boot-disk-type=" + disk, f"--boot-disk-size={size}GB",
        "--boot-disk-auto-delete", "--no-service-account", "--no-scopes",
        "--metadata=block-project-ssh-keys=TRUE,enable-guest-attributes=TRUE,enable-oslogin=FALSE",
        "--metadata-from-file=ssh-keys=" + str(meta), "--labels=temporary-builder=" + name + ",forge-kind=" + args.job,
        f"--max-run-duration={minutes}m", "--instance-termination-action=DELETE",
        "--no-restart-on-failure")
    desc = info(*vm, "describe", name, zone)
    (work/'instance-id').write_text(str(desc['id']))
    import nix_remote
    import signal
    def cancel(signum,frame):
        raise KeyboardInterrupt
    previous=signal.getsignal(signal.SIGTERM)
    if args.job=='nix':
        signal.signal(signal.SIGTERM,cancel)
    try:
        if args.profile in cold.E2:
            import datetime as dt
            from status import register
            register(work,'',0,dt.datetime.fromisoformat(desc['creationTimestamp']).timestamp(),args.profile,minutes)
        ip = desc["networkInterfaces"][0]["accessConfigs"][0]["natIP"]
        known = work / "known"
        for _ in range(36):
            time.sleep(5)
            try:
                keys = info(*vm, "get-guest-attributes", name, zone, "--query-path=hostkeys/")
                rows = keys if isinstance(keys, list) else keys["queryValue"]["items"]
                pub = next(x.get("value", x.get("VALUE")) for x in rows
                           if x.get("key", x.get("KEY")) == "ssh-ed25519")
                break
            except (sp.CalledProcessError, StopIteration):
                continue
        else:
            raise SystemExit("Guest key unavailable, waiting for automatic expiry")
        line = "ssh-ed25519 " + pub.removeprefix("ssh-ed25519 ").split()[0]
        known.write_text(ip + " " + line + "\n")
        # IAP carries SSH over HTTPS when the local egress blocks port 22.
        with socket.socket() as sock:
            sock.bind(("127.0.0.1", 0))
            port = sock.getsockname()[1]
        tunnel_cmd=[*c, "start-iap-tunnel", name, "22", zone,
                           f"--local-host-port=127.0.0.1:{port}",
                           "--iap-tunnel-disable-connection-check"]
        tunnel=sp.Popen(tunnel_cmd)

        def close_tunnel():
            if tunnel.poll() is None:
                tunnel.terminate()
                try:
                    tunnel.wait(timeout=5)
                except sp.TimeoutExpired:
                    tunnel.kill()
                    tunnel.wait()

        atexit.register(close_tunnel)
        host = f"builder@127.0.0.1:{port}"
        ssh = ["ssh", "-i", key, "-oIdentitiesOnly=yes", "-oBatchMode=yes",
               "-oConnectTimeout=20", "-oHostKeyAlias=" + ip, "-p", str(port),
               "-oStrictHostKeyChecking=yes", "-oUserKnownHostsFile=" + str(known),
               "builder@127.0.0.1"]
        def connect(restart=False):
            nonlocal tunnel
            for attempt in range(12):
                if restart or tunnel.poll() is not None:
                    close_tunnel()
                    tunnel=sp.Popen(tunnel_cmd)
                    restart=False
                time.sleep(3)
                if nix_remote.connected(ssh): return
                restart=attempt in (3,7)
            raise SystemExit("SSH not ready before timeout")
        connect()
        import datetime as dt
        from status import register
        if args.job=='cef':
            register(work,ip,port,dt.datetime.fromisoformat(desc["creationTimestamp"]).timestamp(),args.profile,minutes)
        else:
            (work/'nix-target.json').write_text(json.dumps(dict(target=args.target,profile=args.profile)))
            (ROOT/'latest-nix-job').write_text(name)
        if args.job == "cef":
            cef_job(ssh, here, args.project, args.target, work, prepared, args.restore_gib, args.profile, reconnect=lambda:connect(True))
        else:
            pin = base64.b64encode(line.encode()).decode()
            builder = f"ssh-ng://{host} x86_64-linux {key} 1 1 big-parallel - {pin}"
            build = ["nix", "build", "--no-substitute" if integration else "--fallback", "--no-link", "--print-out-paths", "--max-jobs", "0",
                           "--builders", builder, "--builders-use-substitutes",
                           *options(), args.target]
            start=dt.datetime.fromisoformat(desc['creationTimestamp']).timestamp()
            deadline=time.monotonic()+start+60*minutes-time.time()-90
            if revision:
                outputs=nix_prewarm.build(ssh,host,key,pin,revision,args.output,work,lambda:connect(True),deadline,vcpu=cores)
            else:
                outputs=nix_remote.execute(ssh,build,lambda:connect(True),deadline)
            require(outputs, "No outputs")
            (work/'outputs.json').write_text(json.dumps(outputs))
            if not revision: nix_publish.publish(ROOT,work,outputs,DRIVE,
                dict(kind='gce-job',target=args.target,profile=args.profile,instance_id=str(desc['id'])))
        if integration:
            integration(ssh, here, args.project, work)
        close_tunnel()
    except BaseException as exc:
        if args.job=='nix':
            signal.signal(signal.SIGTERM,previous)
            nix_remote.delete_owned(info,run,c,name,zone,desc['id'])
            key.unlink(missing_ok=True)
            reason='cancelled' if isinstance(exc,KeyboardInterrupt) else 'timeout' if isinstance(exc,(sp.TimeoutExpired,TimeoutError)) else 'failed'
            (work/'finished.json').write_text(json.dumps(dict(end=time.time(),stopped=True,reason=reason)))
        raise
    finally:
        if args.job=='nix': signal.signal(signal.SIGTERM,previous)
    nix_remote.delete_owned(info,run,c,name,zone,desc['id'])
    end=time.time()
    result=dict(end=end)
    if args.profile in cold.E2:
        start=dt.datetime.fromisoformat(desc['creationTimestamp']).timestamp()
        result.update(instance_seconds=round(end-start,2),
                      estimated_usd=round((end-start)*cold.HOURLY_USD/3600,4))
    key.unlink()
    if revision:
        args.instance_id=str(desc['id'])
        (work/'cleaned.json').write_text(json.dumps(dict(end=end,instance_id=args.instance_id)))
        return
    (work/'finished.json').write_text(json.dumps(result))
    print("Verified upload and deleted", name)
    if args.job=="nix": print(*outputs,sep="\n")


if __name__ == "__main__":
    main()
