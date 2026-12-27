{
  host,
  repoRoot,
}: let
  inherit (host) pkgs lib config;
  theme = repoRoot + "/Windows/System32/windows-modern";
  cloud = import (repoRoot + "/Users/mirin/AppData/cloud-mount-scripts.nix") {
    inherit pkgs lib;
    cacheState = "/unused";
    cacheMount = "/unused";
    cacheBytes = "32000000000";
  };
  # Exercise the optional branch where an empty apply_fonts body broke Bash.
  withoutAssets = import (theme + "/apply.nix") {
    inherit pkgs lib;
    cfg = config.windowsModern // {privateAssets.enable = false;};
    runtimeBinPath = "/bin";
    giTypelibPath = "/lib";
    themePkg = "/unused";
    privateAssetsPkg = throw "Disabled theme assets must not be evaluated";
    installFonts = false;
    installSounds = false;
    installCursors = false;
  };
  cleanup = import (theme + "/cleanup.nix") {
    inherit pkgs lib;
    wmPkgs.pythonEnv = pkgs.python3;
  };
  loopback = config.systemd.services.tailscale-loopback;
  rulesSvc = config.systemd.services.throne-tailscale-rules;
in
  assert builtins.elem "tailscaled.service" loopback.after;
  assert builtins.elem "tailscaled.service" loopback.wantedBy;
  assert builtins.elem "tailscale-priority.service" loopback.before;
  assert builtins.elem "tailscaled-set.service" loopback.before;
  assert !(builtins.elem "multi-user.target" loopback.wantedBy);
  assert lib.hasInfix "ts-priority-bpf.o" rulesSvc.script;
  assert lib.hasInfix "cgroup_inet4_connect" rulesSvc.script;
  assert lib.hasInfix "cgroup_inet6_connect" rulesSvc.script;
    pkgs.runCommand "rins-configuration-tests" {
      nativeBuildInputs = [pkgs.python3];
    } ''
      python3 -B "${./.}/test-vm-cgroup-nft-sync.py"
      bash -n ${withoutAssets}/bin/windows-modern-apply
      bash -n ${cleanup}/bin/windows-modern-cleanup

      # All mutations stay inside the build sandbox.
      mkdir -p config/Kvantum
      echo original >config/Kvantum/kvantum.kvconfig
      ln -s Kvantum/kvantum.kvconfig config/kwinrc
      python3 ${theme}/backup.py config backup
      echo changed >config/Kvantum/kvantum.kvconfig
      echo generated >config/plasmarc
      python3 ${theme}/restore.py config backup
      grep -qx original config/Kvantum/kvantum.kvconfig
      test -L config/kwinrc
      test ! -e config/plasmarc

      # Never hide local files (including dotfiles) behind a cloud mount.
      ${cloud.prepareMount} "empty mount"
      test "$(stat -c %a "empty mount")" = 700
      echo local >"empty mount/.pending"
      if ${cloud.prepareMount} "empty mount"; then
        echo "prepareMount accepted a nonempty directory" >&2
        exit 1
      fi
      grep -qx local "empty mount/.pending"
      touch "$out"
    ''
