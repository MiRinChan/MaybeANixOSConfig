{
  config,
  lib,
  pkgs,
  repoRoot,
  ...
}: let
  fusequota = pkgs.callPackage (repoRoot + "/Program Files/Packages/fusequota.nix") {};
  cacheMount = "${config.xdg.cacheHome}/rclone-bounded";
  cacheState = "${config.xdg.stateHome}/rclone-cache";
  backingRoot = "${config.xdg.dataHome}/rclone-mounts";
  fuseEnvironment = "PATH=/run/wrappers/bin:${lib.makeBinPath [pkgs.fuse3]}";
  cacheGB = 32;
  scripts = import ./cloud-mount-scripts.nix {
    inherit pkgs lib cacheState cacheMount;
    cacheBytes = toString (cacheGB * 1000000000);
  };

  drives = {
    gdrive = {
      remote = "gdrive:";
      mount = "${config.home.homeDirectory}/GoogleDrive";
      quota = 2048000000000;
      description = "Google Drive";
    };
    icloud = {
      remote = "icloud:rclone";
      mount = "${config.home.homeDirectory}/.iCloud";
      quota = 256000000000;
      description = "iCloud Drive";
    };
  };

  # Both the private rclone backend and the public quota mount follow this policy.
  driveService = {
    Environment = fuseEnvironment;
    Restart = "on-failure";
    RestartSec = 30;
    TimeoutStopSec = 120;
    UMask = "0077";
  };

  mkDrive = name: drive: let
    backendName = "rclone-${name}-backend";
    backing = "${backingRoot}/${name}";
  in {
    "${backendName}" = {
      Unit = {
        Description = "Private ${drive.description} backend";
        After = ["rclone-cache.service"];
        Requires = ["rclone-cache.service"];
        BindsTo = ["rclone-cache.service"];
        StartLimitIntervalSec = 0;
      };
      Service =
        driveService
        // {
          Type = "notify";
          ExecStartPre = "${scripts.prepareMount} ${lib.escapeShellArg backing}";
          ExecStart = lib.escapeShellArgs [
            "${pkgs.rclone}/bin/rclone"
            "mount"
            drive.remote
            backing
            "--config=${config.xdg.configHome}/rclone/rclone.conf"
            "--cache-dir=${cacheMount}/${name}"
            "--vfs-cache-mode=writes"
            # Eviction is a soft target; the shared ext4 image is the hard limit.
            "--vfs-cache-max-size=12G"
            "--vfs-cache-max-age=1h"
            "--dir-cache-time=1m"
            "--umask=077"
          ];
          ExecStop = "${scripts.stopMount} ${lib.escapeShellArg backing} $MAINPID";
          ExecStopPost = "${scripts.cleanupMount} ${lib.escapeShellArg backing}";
          TimeoutStartSec = 120;
        };
    };
    "rclone-${name}" = {
      Unit = {
        Description = "${drive.description} with ${toString (drive.quota / 1000000000)} GB write quota";
        After = ["${backendName}.service"];
        Requires = ["${backendName}.service"];
        BindsTo = ["${backendName}.service"];
        PartOf = ["${backendName}.service"];
        StartLimitIntervalSec = 0;
      };
      Service =
        driveService
        // {
          Type = "exec";
          ExecStartPre = [
            "${scripts.prepareMount} ${lib.escapeShellArg drive.mount}"
            "${scripts.probeBacking} ${lib.escapeShellArg backing}"
          ];
          # Disable writeback caching so quota failures reach the writing process.
          ExecStart = lib.escapeShellArgs [
            "${scripts.holdMount}"
            drive.mount
            "${fusequota}/bin/fusequota"
            "--foreground"
            "--nocache"
            "--quota"
            (toString drive.quota)
            backing
            drive.mount
          ];
          ExecStartPost = "${scripts.waitMount} ${lib.escapeShellArg drive.mount} $MAINPID";
          ExecStop = "${scripts.stopMount} ${lib.escapeShellArg drive.mount} $MAINPID";
          ExecStopPost = "${scripts.cleanupMount} ${lib.escapeShellArg drive.mount}";
          LimitCORE = 0;
          TimeoutStartSec = 900;
        };
    };
  };
in {
  # Trigger cloud mounts asynchronously via a user timer so offline/unproxied
  # boots never block default.target, KDE Plasma startup, or XDG autostart apps.
  systemd.user.targets.rclone-mounts = {
    Unit = {
      Description = "Cloud drive mounts";
      Wants = map (name: "rclone-${name}.service") (builtins.attrNames drives);
    };
  };
  systemd.user.timers.rclone-mounts = {
    Unit.Description = "Start cloud drive mounts asynchronously after login";
    Timer = {
      OnStartupSec = "2s";
      OnActiveSec = "2s";
      Unit = "rclone-mounts.target";
    };
    Install.WantedBy = ["timers.target"];
  };
  systemd.user.services =
    {
      rclone-cache = {
        Unit.Description = "Shared rclone cache with a ${toString cacheGB} GB hard limit";
        Service = {
          Type = "exec";
          Environment = fuseEnvironment;
          ExecStartPre = "${scripts.prepareMount} ${lib.escapeShellArg cacheMount}";
          ExecStart = "${scripts.holdMount} ${lib.escapeShellArg cacheMount} ${scripts.startCache}";
          ExecStartPost = "${scripts.waitMount} ${lib.escapeShellArg cacheMount} $MAINPID";
          ExecStop = "${scripts.stopMount} ${lib.escapeShellArg cacheMount} $MAINPID";
          ExecStopPost = "${scripts.cleanupMount} ${lib.escapeShellArg cacheMount}";
          TimeoutStartSec = 180;
          TimeoutStopSec = 120;
          UMask = "0077";
        };
      };
    }
    // lib.foldl' lib.recursiveUpdate {} (lib.mapAttrsToList mkDrive drives);
}
