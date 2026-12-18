{
  config,
  pkgs,
  ...
}: {
  programs = {
    # zsh
    zsh = {
      enable = true;
      enableCompletion = true;
      autosuggestion.enable = true;
      syntaxHighlighting.enable = true;
      initContent = ''
        if [ "$TERM" = "linux" ]; then
          export STARSHIP_CONFIG="${pkgs.writeText "starship-tty.toml" ''
          [gcloud]
          format = '${config.programs.starship.settings.gcloud.format}'

          [character]
          success_symbol = '[\$](fg:#5BCEFA)'
          error_symbol = '[Error \$](fg:red)'
        ''}"
        fi
        echo "Hello."
        if [[ -z "$SSH_AUTH_SOCK" || ! -S "$SSH_AUTH_SOCK" ]]; then
          eval "$(ssh-agent -s)" >/dev/null 2>&1
        fi
      '';
      shellAliases = {
        icat = "${pkgs.kitty}/bin/kitten icat";
        XTERM = "export TERM=xterm";
      };
      history = {
        size = 10000;
        path = "${config.xdg.dataHome}/zsh/history";
      };
      oh-my-zsh = {
        enable = true;
        plugins = ["git"];
        theme = "";
      };
    };

    starship = {
      enable = true;
      settings.gcloud.format = "on [$symbol($region)]($style) ";
      settings.character = {
        success_symbol = "[](fg:#1E1E2E bg:#5BCEFA)[](fg:#5BCEFA bg:#F5A9B8)[](fg:#F5A9B8 bg:#FFFFFF)[](fg:#FFFFFF bg:#F5A9B8)[](fg:#F5A9B8 bg:#5BCEFA)[](#5BCEFA)";
        error_symbol = "[](fg:#1E1E2E bg:red)[](fg:red bg:red)[](red)";
      };
      enableTransience = true;
    };

    hyfetch = {
      enable = true;
      settings = {
        preset = "transgender";
        mode = "rgb";
        light_dark = "dark";
        lightness = 0.65;
        color_align = {
          mode = "horizontal";
          # custom_colors = [];
          # fore_back = null;
        };
        backend = "fastfetch";
        # args = null;
        # distro = null;
        # pride_month_shown = [];
        pride_month_disable = false;
      };
    };
  };

  home = {
    packages = with pkgs; [
      (writeShellScriptBin "wff" ''
        if [ -z "$1" ]; then
          echo "usage: wff host [firefox-args...]" >&2
          exit 2
        fi

        host="$1"
        shift

        exec ${master.waypipe}/bin/waypipe --no-gpu --compress none ssh -o Compression=no "$host" \
          env MOZ_ENABLE_WAYLAND=1 \
              XDG_SESSION_TYPE=wayland \
              MOZ_GTK_TITLEBAR_DECORATION=client \
              GTK_THEME=Breeze \
          firefox --new-instance "$@"
      '')

      (writeShellScriptBin "rebuild" ''
        ${nh}/bin/nh os switch ~/nixos-config --ask &&
        ${systemd}/bin/systemctl --user restart plasma-plasmashell.service
      '')
    ];

    shellAliases = {
      proxy = ''
        export ALL_PROXY=socks5://127.0.0.1:2080;
        export HTTP_PROXY=http://127.0.0.1:2080;
        export HTTPS_PROXY=http://127.0.0.1:2080
      '';

      deproxy = ''
        unset ALL_PROXY;
        unset HTTP_PROXY;
        unset HTTPS_PROXY
      '';
    };
  };
}
