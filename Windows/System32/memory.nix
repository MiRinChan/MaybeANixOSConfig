{
  lib,
  pkgs,
  ...
}: let
  nohangConfigRaw = pkgs.writeText "nohang-rins-raw.conf" (builtins.readFile ./nohang.conf);

  nohangConfig = pkgs.runCommand "nohang-rins.conf" {} ''
    cp ${nohangConfigRaw} "$out"
    ${lib.getExe pkgs.nohang} --check --config "$out" >/dev/null
  '';

  # Use raw systemd.user.units drop-ins for Plasma session services so NixOS's
  # systemd.user.services builder does not inject a minimal Environment="PATH=..."
  # that overrides the graphical session PATH (breaking app launches from Plasma).
  mkUserOomDropin = oomScoreAdjust: {
    overrideStrategy = "asDropin";
    text = ''
      [Service]
      OOMScoreAdjust=${toString oomScoreAdjust}
    '';
  };

  # Keep the session PATH and the audio plugin paths supplied by upstream units.
  sessionOomDropin = oomScoreAdjust: {
    overrideStrategy = "asDropin";
    enableDefaultPath = false;
    serviceConfig.OOMScoreAdjust = oomScoreAdjust;
  };
in {
  # High-priority zstd ZRAM in front of the existing NVMe disk swap partition (prio -1).
  # Reduced from 50% to 30% to lower compression overhead and leave more room for
  # active working sets in physical RAM. 32GB * 30% = ~10GB ZRAM (compressed storage).
  zramSwap = {
    enable = true;
    algorithm = "zstd";
    memoryPercent = 30;
    priority = 100;
  };

  boot.kernel.sysctl = {
    # Lowered from 100 to 60: balance between keeping frequently-accessed pages in RAM
    # and using compressed swap for cold pages. This reduces thrashing when multiple
    # heavy workloads (VM + Android emulator + browser) compete for memory.
    "vm.swappiness" = 60;
    # Single-page swap-in avoids wasted read-ahead overhead on RAM-backed ZRAM.
    "vm.page-cluster" = 0;
    "vm.watermark_boost_factor" = 0;
    "vm.watermark_scale_factor" = 125;

    # Dirty page write-back tuning: prevent I/O storms that freeze the desktop.
    # Start background writeback earlier (10% vs default 20%) and force sync earlier
    # (20% vs default 40%) to maintain I/O headroom for interactive workloads.
    "vm.dirty_background_ratio" = 10;
    "vm.dirty_ratio" = 20;
    # Reduce dirty page lifetime from 30s to 15s: flush writes sooner to avoid
    # large bursts that block interactive I/O (opening apps, switching windows).
    "vm.dirty_writeback_centisecs" = 1500; # 15 seconds
    "vm.dirty_expire_centisecs" = 1500; # 15 seconds
  };

  # Use nohang as the sole userspace OOM handler (avoid conflicting with systemd-oomd).
  systemd.oomd.enable = false;

  services.nohang = {
    enable = true;
    configPath = nohangConfig;
  };

  # Align kernel OOMScoreAdjust on core services so even an instantaneous spike
  # that reaches the kernel OOM killer respects the same protection hierarchy.
  systemd.services = {
    nohang.serviceConfig.OOMScoreAdjust = -1000;
    tailscaled.serviceConfig.OOMScoreAdjust = lib.mkDefault (-900);
    vm-cgroup-nft-sync.serviceConfig.OOMScoreAdjust = lib.mkDefault (-900);
    sshd.serviceConfig.OOMScoreAdjust = lib.mkDefault (-900);
    sddm.serviceConfig.OOMScoreAdjust = lib.mkDefault (-800);
    NetworkManager.serviceConfig.OOMScoreAdjust = lib.mkDefault (-800);
  };

  # `user@.service` runs unprivileged with OOMScoreAdjust = 100 (and default user
  # services inherit +100 -> 200, Chromium renderers 300, kde-baloo 500). Values
  # below 100 are silently clamped to 100 by the kernel without CAP_SYS_RESOURCE,
  # so keep the desktop/audio hierarchy in [100, 200) to get real tiering without
  # lowering user@1000's floor or leaking negative oom_score_adj into app scopes.
  systemd.user.units = {
    "plasma-plasmashell.service" = mkUserOomDropin 120;
    "plasma-ksmserver.service" = mkUserOomDropin 120;
    "plasma-kded6.service" = mkUserOomDropin 150;
  };

  systemd.user.services = {
    plasma-kwin_wayland = sessionOomDropin 100;
    dbus-broker = sessionOomDropin 100;
    pipewire = sessionOomDropin 150;
    pipewire-pulse = sessionOomDropin 150;
    wireplumber = sessionOomDropin 150;
  };
}
