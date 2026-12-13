{
  pkgs,
  lib,
  cacheState,
  cacheMount,
  cacheBytes,
}: {
  prepareMount = pkgs.writeShellScript "prepare-cloud-mount" ''
    set -eu
    ${pkgs.coreutils}/bin/mkdir -p "$1"
    if ${pkgs.util-linux}/bin/mountpoint -q "$1"; then
      echo "Mountpoint is already mounted: $1" >&2
      exit 1
    fi
    if [ -n "$(${pkgs.coreutils}/bin/ls -A "$1")" ]; then
      echo "Mountpoint contains local files: $1" >&2
      exit 1
    fi
    ${pkgs.coreutils}/bin/chmod 0700 "$1"
  '';

  holdMount = pkgs.writeShellScript "hold-cloud-mountpoint" ''
    set -eu
    # Keep the underlying directory accessible after mounting over it.
    exec 9< "$1"
    shift
    exec "$@"
  '';

  waitMount = pkgs.writeShellScript "wait-cloud-mount" ''
    set -eu
    for attempt in $(${pkgs.coreutils}/bin/seq 1 120); do
      if ${pkgs.util-linux}/bin/mountpoint -q "$1"; then
        # A disconnected mount must not become an unlimited local directory.
        ${pkgs.coreutils}/bin/chmod 0500 "/proc/$2/fd/9"
        exit 0
      fi
      if ! kill -0 "$2" 2>/dev/null; then
        echo "Mount process ($2) exited before $1 became ready" >&2
        exit 1
      fi
      ${pkgs.coreutils}/bin/sleep 1
    done
    echo "Mount did not become ready: $1" >&2
    exit 1
  '';

  probeBacking = pkgs.writeShellScript "probe-cloud-backing" ''
    set -eu
    ${pkgs.coreutils}/bin/timeout 15 ${pkgs.coreutils}/bin/ls -A "$1" >/dev/null
  '';

  cleanupMount = pkgs.writeShellScript "cleanup-cloud-mount" ''
    set -eu
    if ${pkgs.util-linux}/bin/findmnt -rn --nocanonicalize --mountpoint "$1" >/dev/null; then
      /run/wrappers/bin/fusermount3 -u "$1"
    fi
    ${pkgs.coreutils}/bin/chmod 0500 "$1"
  '';

  stopMount = pkgs.writeShellScript "stop-cloud-mount" ''
    set -eu
    /run/wrappers/bin/fusermount3 -u "$1"
    # Wait for open backing files and cache writes to close before stopping dependencies.
    if [ -n "''${2:-}" ]; then
      for attempt in $(${pkgs.coreutils}/bin/seq 1 900); do
        if ! kill -0 "$2" 2>/dev/null; then
          exit 0
        fi
        ${pkgs.coreutils}/bin/sleep 0.1
      done
      echo "Mount process did not exit after unmounting: $1" >&2
      exit 1
    fi
  '';

  startCache = pkgs.writeShellScript "start-rclone-cache" ''
    set -eu
    umask 077
    state=${lib.escapeShellArg cacheState}
    image="$state/cache.ext4"
    ${pkgs.coreutils}/bin/mkdir -p "$state"
    if [ ! -e "$image" ]; then
      ${pkgs.coreutils}/bin/truncate -s ${cacheBytes} "$image.new"
      ${pkgs.e2fsprogs}/bin/mkfs.ext4 -q -F -m 0 \
        -E "root_owner=$(${pkgs.coreutils}/bin/id -u):$(${pkgs.coreutils}/bin/id -g)" \
        "$image.new"
      ${pkgs.coreutils}/bin/mv "$image.new" "$image"
    fi
    if [ "$(${pkgs.coreutils}/bin/stat -c %s "$image")" != ${cacheBytes} ]; then
      echo "Cache image must be exactly ${cacheBytes} bytes" >&2
      exit 1
    fi
    # Repair an interrupted cache filesystem without discarding pending uploads.
    status=0
    ${pkgs.e2fsprogs}/bin/e2fsck -p "$image" || status=$?
    if [ "$status" -gt 1 ]; then
      echo "Cache filesystem needs repair (e2fsck status $status)" >&2
      exit "$status"
    fi
    exec ${pkgs.fuse2fs}/bin/fuse2fs -f "$image" ${lib.escapeShellArg cacheMount}
  '';
}
