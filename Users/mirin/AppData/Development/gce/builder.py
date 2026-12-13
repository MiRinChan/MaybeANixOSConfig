import argparse
import sys
import atexit
import socket
import base64
import fcntl
import json
import os
from pathlib import Path
from attic_cache import options, push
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


def publish(src, dst, *filters):
    run("rclone", "copy", src, dst, "--checksum", "--immutable", *filters)
    run("rclone", "check", src, dst, "--one-way", "--download", *filters)


def main(integration=None):
    os.umask(0o077)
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
    p.add_argument("job", choices=["check", "cef", "nix", "status"])
    p.add_argument("target", nargs="?")
    p.add_argument("--profile", choices=PROFILES, default="c4")
    p.add_argument("--zone", default="us-central1-a")
    p.add_argument("--create", action="store_true")
    p.add_argument("--restore-gib", type=int)
    p.add_argument('--web-id',help=argparse.SUPPRESS)
    p.add_argument('--budget-digest',help=argparse.SUPPRESS)
    args = p.parse_args()
    if args.job == 'status':
        from status import show
        return show(ROOT)
    if args.restore_gib is None:
        args.restore_gib = 0 if args.profile == cold.COLD else 8 if args.profile == cold.WARM else 32
    ROOT.mkdir(parents=True, exist_ok=True)
    lock = (ROOT / "lock").open("a")
    fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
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
    quota(global_q, ["CPUS_ALL_REGIONS"], cores)
    if cores == 8:
        quota(regional, ["CPUS"], cores)
    else:
        # Compute regions.describe omits the vm_family dimension.
        print("Check CPUS_PER_VM_FAMILY (C4) in Cloud Quotas before launch")
    quota(regional, ["SSD_TOTAL_GB"] if cores == 8 else ["HDB_TOTAL_GB"], size)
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
        run("nix", "derivation", "show", args.target, stdout=sp.DEVNULL)
    token = ROOT / "budget.json"
    if args.web_id:
        from control import allowance
        require(args.job=='cef' and args.target=='8078' and args.profile=='cef-e2'
                and re.fullmatch('[a-f0-9]{24}',args.web_id),'Invalid web job')
        require((ROOT/('action-'+args.web_id)).is_file(),'Missing local job')
        b=allowance(config,time.time())
        require(not info(*c,'instances','list','--filter=labels.temporary-builder:*'),'Builder already running')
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
    cold.validate(args,b)
    minutes = budget(b, args, time.time())
    if cores == 48:
        require(type(b.get("c4_free")) is int and b["c4_free"] >= cores,
                "Confirm current free C4 quota in the selected region")
    if args.job == "cef":
        from controller import prepare, cef_job
        require(0 <= args.restore_gib <= 100, "Invalid restore cap")
        require(json.loads(read("rclone", "about", "gdrive:", "--json"))["free"] >= 150 * 2**30,
                "Require 150 GiB of Drive headroom")
        if args.profile==cold.COLD:
            require(not info(*c,'instances','list','--filter=labels.temporary-builder:*'),'Builder already running')
        prepared = prepare(args.target, args.project, cold_start=args.profile==cold.COLD)
        if args.profile == "cef-e2":
            require(minutes <= 180 and args.restore_gib <= 8 and cold.warm_cache(prepared[1]["meta"],args.target,args.restore_gib),
                    "E2 requires an existing cache, at most 8 GiB restore and 180 min")
        budget(b, args, time.time())
    name = "build-" + secrets.token_hex(8)
    work = ROOT / name
    work.mkdir()
    if args.job == 'cef':
        (work/'branch').write_text(args.target)
    key = work / "id"
    run("ssh-keygen", "-q", "-t", "ed25519", "-N", "", "-f", key)
    meta = work / "ssh"
    meta.write_text("builder:" + key.with_suffix(".pub").read_text())
    if args.web_id:
        with (ROOT/('web-'+args.web_id+'.reserved')).open('x') as receipt:
            receipt.write(name)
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
        "--metadata-from-file=ssh-keys=" + str(meta), "--labels=temporary-builder=" + name,
        f"--max-run-duration={minutes}m", "--instance-termination-action=DELETE",
        "--no-restart-on-failure")
    desc = info(*vm, "describe", name, zone)
    (work/'instance-id').write_text(str(desc['id']))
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
    tunnel = sp.Popen([*c, "start-iap-tunnel", name, "22", zone,
                       f"--local-host-port=127.0.0.1:{port}",
                       "--iap-tunnel-disable-connection-check"])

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
    for _ in range(12):
        require(tunnel.poll() is None, "IAP tunnel exited")
        time.sleep(3)
        if sp.run([*ssh, "true"]).returncode == 0:
            break
    else:
        raise SystemExit("SSH not ready before timeout")
    import datetime as dt
    from status import register
    register(work,ip,port,dt.datetime.fromisoformat(desc["creationTimestamp"]).timestamp(),args.profile,minutes)
    if args.job == "cef":
        cef_job(ssh, here, args.project, args.target, work, prepared, args.restore_gib, args.profile)
    else:
        run(*ssh, "sudo apt-get update -qq && sudo DEBIAN_FRONTEND=noninteractive apt-get install -y nix-bin && sudo usermod -aG nix-users builder && "
            "echo 'trusted-users = root builder' | sudo tee -a /etc/nix/nix.conf && "
            "sudo systemctl restart nix-daemon")
        pin = base64.b64encode(line.encode()).decode()
        builder = f"ssh-ng://{host} x86_64-linux {key} 1 1 big-parallel - {pin}"
        outputs = read("nix", "build", "--no-substitute" if integration else "--fallback", "--no-link", "--print-out-paths", "--max-jobs", "0",
                       "--builders", builder, "--builders-use-substitutes",
                       *options(), args.target).splitlines()
        require(outputs, "No outputs")
        cache = work / "cache"
        run("nix", "copy", "--to", cache.as_uri() + "?secret-key=" + str(ROOT / "cache.key"), *outputs)
        require(any(cache.glob("*.narinfo")) and all("Sig: mirin-gce-1:" in x.read_text()
                for x in cache.glob("*.narinfo")), "Missing signature")
        push(outputs)
        publish(cache / "nar", DRIVE + "/nix/nar")
        publish(cache, DRIVE + "/nix", "--exclude", "/nar/**")
    if integration:
        integration(ssh, here, args.project, work)
    close_tunnel()
    current = info(*vm, "describe", name, zone)
    require(current["id"] == desc["id"] and current["labels"]["temporary-builder"] == name
            and len(current["disks"]) == 1 and current["disks"][0]["autoDelete"], "VM changed")
    run(*vm, "delete", name, zone, "--delete-disks=boot")
    disk = current["disks"][0]["source"].split("/")[-1]
    require(not info(*c, "disks", "list", "--filter=name=" + disk + " AND zone:(" + args.zone + ")"),
            "Boot disk still present")
    end=time.time()
    result=dict(end=end)
    if args.profile in cold.E2:
        start=dt.datetime.fromisoformat(desc['creationTimestamp']).timestamp()
        result.update(instance_seconds=round(end-start,2),
                      estimated_usd=round((end-start)*cold.HOURLY_USD/3600,4))
    (work/'finished.json').write_text(json.dumps(result))
    key.unlink()
    print("Verified upload and deleted", name)


if __name__ == "__main__":
    main()
