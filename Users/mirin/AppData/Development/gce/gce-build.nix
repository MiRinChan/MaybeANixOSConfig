{pkgs, ...}: let
  src = builtins.path {
    path = ./.;
    name = "gce-tools";
    filter = path: type: type == "regular" && (builtins.match ".*[.](py|sh)" path != null);
  };
  controlGuard = "!%h/.config/systemd/user/cef-board-control.timer";
  syncGuard = "!%h/.config/systemd/user/cef-board-sync.timer";
  snapshotGuard = "!%h/.config/systemd/user/cef-8078-snapshot.timer";
  cli = pkgs.writeShellApplication {
    name = "gce-build";
    runtimeInputs = with pkgs; [google-cloud-sdk attic-client attic-server rclone openssh nix python3 git gnutar zstd coreutils];
    text = ''
      exec python3 ${src}/builder.py "$@"
    '';
  };
in {
  home.packages = [cli pkgs.google-cloud-sdk pkgs.attic-client];
  systemd.user.services.forge-candidates = {
    Unit.Description = "Read GitHub Actions notifications for rins";
    Service = {
      Type = "oneshot";
      ExecStart = "${cli}/bin/gce-build prewarm sync";
      TimeoutStartSec = "infinity";
      Nice = 15;
      IOSchedulingClass = "idle";
      UMask = "0077";
    };
  };
  systemd.user.timers.forge-candidates = {
    Unit.Description = "Refresh candidate without building";
    Timer = {
      OnBootSec = "30s";
      OnUnitInactiveSec = "5min";
      AccuracySec = "5s";
    };
    Install.WantedBy = ["timers.target"];
  };
  systemd.user.services.forge-cef-watch = {
    Unit.Description = "Check stable CEF releases within the prewarm budget";
    Service = {
      Type = "oneshot";
      ExecStart = "${cli}/bin/gce-build prewarm daily";
      TimeoutStartSec = "infinity";
      UMask = "0077";
    };
  };
  systemd.user.timers.forge-cef-watch = {
    Unit.Description = "Check for a new stable CEF major release";
    Timer = {
      OnCalendar = "*-*-* 09:00:00";
      Persistent = true;
      RandomizedDelaySec = "10m";
    };
    Install.WantedBy = ["timers.target"];
  };
  systemd.user.services.gce-attic = {
    Unit = {
      Description = "Private Attic Nix binary cache";
      ConditionPathExists = [
        "%h/.local/state/gce-build/attic/server.toml"
        "!%h/.config/systemd/user/cef-attic.service"
      ];
    };
    Service = {
      ExecStart = "${pkgs.attic-server}/bin/atticd -f %h/.local/state/gce-build/attic/server.toml";
      Restart = "on-failure";
      RestartSec = 10;
      UMask = "0077";
    };
    Install.WantedBy = ["default.target"];
  };
  systemd.user.services.cef-web-control = {
    Unit = {
      Description = "Process private CEF controls";
      ConditionPathExists = [
        controlGuard
        "%h/.local/state/gce-build/board-policy.json"
      ];
    };
    Service = {
      Type = "oneshot";
      Environment = "PATH=${pkgs.lib.makeBinPath [pkgs.openssh pkgs.systemd pkgs.git pkgs.google-cloud-sdk pkgs.attic-client pkgs.attic-server pkgs.rclone pkgs.coreutils pkgs.gnutar pkgs.nix pkgs.zstd]}";
      ExecStart = "${pkgs.python3}/bin/python3 -B ${src}/control.py";
      TimeoutStartSec = 360;
      UMask = "0077";
    };
  };
  systemd.user.timers.cef-web-control = {
    Unit.Description = "Check private build commands";
    Unit.ConditionPathExists = controlGuard;
    Timer = {
      OnBootSec = "8s";
      OnUnitInactiveSec = "8s";
      AccuracySec = "1s";
    };
    Install.WantedBy = ["timers.target"];
  };
  systemd.user.services.cef-board-publish = {
    Unit = {
      Description = "Send CEF build statistics to the private dashboard";
      ConditionPathExists = syncGuard;
    };
    Service = {
      Type = "oneshot";
      Environment = "PATH=${pkgs.lib.makeBinPath [pkgs.openssh pkgs.systemd pkgs.docker-client]}";
      ExecStart = "${pkgs.python3}/bin/python3 -B ${src}/board_sync.py";
      TimeoutStartSec = 50;
      UMask = "0077";
    };
  };
  systemd.user.timers.cef-board-publish = {
    Unit.Description = "Update private CEF build statistics";
    Unit.ConditionPathExists = syncGuard;
    Timer = {
      OnBootSec = "15s";
      OnUnitInactiveSec = "30s";
      AccuracySec = "2s";
    };
    Install.WantedBy = ["timers.target"];
  };
  systemd.user.services.cef-cache-snapshot = {
    Unit = {
      Description = "Incremental CEF 8078 ccache snapshot to Drive";
      ConditionPathExists = [
        snapshotGuard
        "%h/.local/share/docker/volumes/cef-8078-src/_data/ccache"
        "!%h/.local/state/gce-build/cef-8078-v2/complete.json"
      ];
    };
    Service = {
      Type = "oneshot";
      Environment = "PATH=${pkgs.lib.makeBinPath [pkgs.rclone pkgs.gnutar pkgs.zstd pkgs.coreutils]}";
      ExecStart = "${pkgs.python3}/bin/python3 -B ${src}/live.py";
      Nice = 15;
      IOSchedulingClass = "idle";
      CPUWeight = 10;
      IOWeight = 10;
      UMask = "0077";
      TimeoutStartSec = "infinity";
    };
  };
  systemd.user.timers.cef-cache-snapshot = {
    Unit.Description = "Check CEF cache every ten minutes";
    Unit.ConditionPathExists = snapshotGuard;
    Timer = {
      OnCalendar = "*:0/10";
      Persistent = true;
      AccuracySec = "5s";
    };
    Install.WantedBy = ["timers.target"];
  };
  systemd.user.services.gce-cache = {
    Unit.Description = "Read signed Nix binaries from Google Drive";
    Service = {
      ExecStart = "${pkgs.rclone}/bin/rclone serve http gdrive:gce-build/nix --addr 127.0.0.1:17891 --read-only --dir-cache-time 30s --poll-interval 0";
      Restart = "on-failure";
      RestartSec = 30;
    };
    Install.WantedBy = ["default.target"];
  };
}
