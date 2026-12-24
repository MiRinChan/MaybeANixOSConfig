{
  config,
  lib,
  pkgs,
  ...
}: let
  maintenanceWithoutStoreVM = pkgs.writeShellScript "maintenance-without-store-vm" ''
    # GC removes store paths. Optimisation replaces inodes used by guest overlays.
    if ${pkgs.procps}/bin/pgrep -f '^([^ ]*/)?virtiofsd .*--shared-dir(=| )/nix/store/?( |$)' >/dev/null \
      || ${pkgs.procps}/bin/pgrep -f '^[^ ]*qemu-system[^ ]* .*path=/nix/store([, ]|$)' >/dev/null; then
      echo "Skip store maintenance: a VM shares the host /nix/store."
      exit 1
    fi
  '';
in {
  # Bound the file indexer and its extractors without changing KDE settings.
  # Use a raw unit drop-in so NixOS's systemd.user.services builder does not
  # override the graphical session PATH / LOCALE_ARCHIVE / TZDIR.
  systemd.user.units."kde-baloo.service" = {
    overrideStrategy = "asDropin";
    text = ''
      [Service]
      CPUWeight=10
      CPUQuota=25%
      IOWeight=10
      IOReadBandwidthMax=/dev/mapper/cryptroot 25M
      IOWriteBandwidthMax=/dev/mapper/cryptroot 5M
      # Leave room for the extractor to finish a batch before reclaim kicks in.
      MemoryHigh=1536M
      MemoryMax=2G
      MemorySwapMax=1G
      OOMScoreAdjust=500
    '';
  };

  systemd.services = {
    nh-clean = lib.mkIf config.programs.nh.clean.enable {
      serviceConfig.ExecCondition = maintenanceWithoutStoreVM;
    };
    nix-gc = lib.mkIf config.nix.gc.automatic {
      serviceConfig.ExecCondition = maintenanceWithoutStoreVM;
    };
    nix-optimise = lib.mkIf config.nix.optimise.automatic {
      serviceConfig.ExecCondition = maintenanceWithoutStoreVM;
    };

    # Supply the hard limit used by the VM's transient user service after login.
    # Apply to the current manager with prlimit, without restarting the session.
    "user@1000" = {
      overrideStrategy = "asDropin";
      enableDefaultPath = false;
      restartIfChanged = false;
      stopIfChanged = false;
      serviceConfig.LimitNOFILE = 2097152;
    };
  };

  services.udev.extraRules = ''
    # WebHID / hidraw
    SUBSYSTEM=="hidraw", MODE="0660", TAG+="uaccess"
  '';
}
