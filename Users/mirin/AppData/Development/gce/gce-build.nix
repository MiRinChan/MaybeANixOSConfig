{pkgs, ...}: let
  src = builtins.path {
    path = ./.;
    name = "gce-tools";
    filter = path: type: type == "regular" && (builtins.match ".*[.](py|sh)" path != null);
  };
  cli = pkgs.writeShellApplication {
    name = "gce-build";
    runtimeInputs = with pkgs; [google-cloud-sdk attic-client attic-server rclone openssh nix python3 gnutar zstd coreutils];
    text = ''
      exec python3 ${src}/builder.py "$@"
    '';
  };
in {
  home.packages = [cli pkgs.google-cloud-sdk pkgs.attic-client];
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
        "!%h/.config/systemd/user/cef-board-control.timer"
        "%h/.local/state/gce-build/board-policy.json"
      ];
    };
    Service = {
      Type = "oneshot";
      Environment = "PATH=${pkgs.lib.makeBinPath [pkgs.openssh pkgs.systemd pkgs.google-cloud-sdk pkgs.rclone pkgs.coreutils pkgs.gnutar pkgs.nix pkgs.zstd]}";
      ExecStart = "${pkgs.python3}/bin/python3 -B ${src}/control.py";
      TimeoutStartSec = 360;
      UMask = "0077";
    };
  };
  systemd.user.timers.cef-web-control = {
    Unit.Description = "Check private build commands";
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
      ConditionPathExists = "!%h/.config/systemd/user/cef-board-sync.timer";
    };
    Service = {
      Type = "oneshot";
      Environment = "PATH=${pkgs.lib.makeBinPath [pkgs.openssh pkgs.systemd]}";
      ExecStart = "${pkgs.python3}/bin/python3 -B ${src}/board_sync.py";
      TimeoutStartSec = 50;
      UMask = "0077";
    };
  };
  systemd.user.timers.cef-board-publish = {
    Unit.Description = "Update private CEF build statistics";
    Timer = {
      OnBootSec = "15s";
      OnUnitInactiveSec = "30s";
      AccuracySec = "2s";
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
