{
  lib,
  pkgs,
  ...
}: let
  font = "gallant Terminal Nerd";
  foreground = "cdd6f4";
  background = "1e1e2e";
  cursor = "f5e0dc";

  # ANSI 0–7 followed by bright colors 8–15.
  palette = [
    "45475a"
    "f38ba8"
    "a6e3a1"
    "f9e2af"
    "89b4fa"
    "f5c2e7"
    "94e2d5"
    "bac2de"
    "585b70"
    "f38ba8"
    "a6e3a1"
    "f9e2af"
    "89b4fa"
    "f5c2e7"
    "94e2d5"
    "a6adc8"
  ];
in {
  programs = {
    ghostty = {
      enable = true;
      enableZshIntegration = true;
      settings = {
        font-family = font;
        font-style = "Regular";
        confirm-close-surface = false;
        bell-features = "no-audio,no-system";
        mouse-hide-while-typing = true;
        window-padding-x = 10;
        window-padding-y = 10;
        theme = "kitty";
        keybind = "shift+enter=csi:13;2u";
      };
      themes.kitty = {
        inherit foreground background;
        selection-foreground = background;
        selection-background = cursor;
        cursor-color = cursor;
        cursor-text = background;
        palette = lib.imap0 (i: color: "${toString i}=#${color}") palette;
      };
    };

    kitty = {
      enable = true;
      font = {
        name = font;
        package = pkgs.gallant-terminal-nerd;
        size = 14;
      };
      keybindings."shift+enter" = "send_text all \\x1b[13;2u";
      settings = {
        confirm_os_window_close = 0;
        dynamic_background_opacity = true;
        enable_audio_bell = false;
        allow_remote_control = "socket-only";
        listen_on = "unix:$XDG_RUNTIME_DIR/kitty-remote-control.sock";
        pixel_scroll = true;
        momentum_scroll = 0.96;
        mouse_hide_wait = "-1.0";
        window_padding_width = 10;
        # background_opacity = "0.95";
        # background_blur = 20;
      };
      extraConfig = ''

        # The basic colors
        foreground              #${foreground}
        background              #${background}
        selection_foreground    #${background}
        selection_background    #${cursor}

        # Cursor colors
        cursor                  #${cursor}
        cursor_text_color       #${background}

        # URL underline color when hovering with mouse
        url_color               #${cursor}

        # Kitty window border colors
        active_border_color     #b4befe
        inactive_border_color   #6c7086
        bell_border_color       #f9e2af

        # OS Window titlebar colors
        wayland_titlebar_color system
        macos_titlebar_color system

        # Tab bar colors
        active_tab_foreground   #11111b
        active_tab_background   #cba6f7
        inactive_tab_foreground #${foreground}
        inactive_tab_background #181825
        tab_bar_background      #11111b

        # Colors for marks (marked text in the terminal)
        mark1_foreground #${background}
        mark1_background #b4befe
        mark2_foreground #${background}
        mark2_background #cba6f7
        mark3_foreground #${background}
        mark3_background #74c7ec

        # The 16 terminal colors
        ${lib.concatStringsSep "\n" (lib.imap0 (i: color: "color${toString i} #${color}") palette)}
      '';
    };
  };
}
