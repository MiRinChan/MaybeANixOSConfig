{
  config,
  lib,
  pkgs,
  ...
}: let
  # Place CLI-launched Throne instances into app.slice/app-throne-cli-*.service so
  # both nftables (@throne_cgroups) and nohang Tier 0 match Throne/ThroneCore
  # regardless of whether Throne was started from KDE Launcher or a terminal.
  throneLauncher = lib.hiPrio (pkgs.writeShellScriptBin "Throne" ''
    for arg in "$@"; do
      case "$arg" in
        -h|--help|-v|--version|--print-connection)
          exec ${config.programs.throne.package}/bin/Throne "$@"
          ;;
      esac
    done
    uid=$(${pkgs.coreutils}/bin/id -u)
    if [ "''${THRONE_IN_UNIT:-}" != 1 ] \
      && ! ${pkgs.gnugrep}/bin/grep -Eq '/app-[Tt]hrone(@|-)' /proc/self/cgroup 2>/dev/null \
      && [ -S "/run/user/$uid/bus" ]; then
      exec ${pkgs.systemd}/bin/systemd-run --user --quiet --collect --same-dir \
        --setenv=THRONE_IN_UNIT=1 \
        --property=Slice=app.slice \
        --unit="app-throne-cli-$$" \
        ${config.programs.throne.package}/bin/Throne "$@"
    fi
    exec ${config.programs.throne.package}/bin/Throne "$@"
  '');
in {
  programs.throne = {
    enable = true;
    tunMode.enable = true;
  };
  environment.systemPackages = [
    pkgs.thronectl
    throneLauncher
  ];
}
