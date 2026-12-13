{
  services.flatpak = {
    enable = true;
    remotes = [
      {
        name = "flathub-beta";
        location = "https://dl.flathub.org/beta-repo/flathub-beta.flatpakrepo";
      }
      {
        name = "flathub";
        location = "https://dl.flathub.org/repo/flathub.flatpakrepo";
      }
    ];
    overrides = {
      global = {
        # Force Wayland by default
        Context.sockets = ["wayland" "!x11" "!fallback-x11"];

        Context.filesystems = [
          "$HOME/.local/share/fonts:ro"
          "$HOME/.icons:ro"
          "/nix/store:ro"
          "xdg-config/fontconfig:ro"
        ];

        Environment = {
          # Fix un-themed cursor in some Wayland apps
          XCURSOR_PATH = "/run/host/user-share/icons:/run/host/share/icons";

          # Force correct theme for some GTK apps
          GTK_THEME = "Adwaita:dark";
        };
      };
    };
  };

  systemd.services.flatpak-managed-install = {
    # DNS can still be unavailable when network-online.target is reached.
    after = ["NetworkManager.service" "network-online.target"];
    wants = ["network-online.target"];
    startLimitIntervalSec = 300;
    startLimitBurst = 4;
    serviceConfig = {
      Restart = "on-failure";
      RestartSec = "20s";
    };
  };
}
