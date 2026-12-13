{
  cfg,
  lib,
  pkgs,
  runtimeBinPath,
  giTypelibPath,
  themePkg,
  privateAssetsPkg,
  installFonts,
  installCursors,
  installSounds,
}: let
  configJson = builtins.toJSON {
    syncVersion = 6;
    inherit (cfg) flavor accent showAccentOnTitleBarsAndBorders showAccentOnStartAndTaskbar;
    transparency = cfg.transparency.enable;
    roundedCorners = cfg.roundedCorners.enable;
    shortcuts = cfg.shortcuts.enable;
    inherit installFonts installCursors installSounds;
  };
  configHash = builtins.hashString "sha256" configJson;
in
  pkgs.writeShellScriptBin "windows-modern-apply" ''
    set -euo pipefail
    export PATH="${runtimeBinPath}:$PATH"
    export GI_TYPELIB_PATH="${giTypelibPath}''${GI_TYPELIB_PATH:+:$GI_TYPELIB_PATH}"
    export XDG_DATA_DIRS="''${XDG_DATA_DIRS:-/run/current-system/sw/share}"
    case ":$XDG_DATA_DIRS:" in
      *":/run/current-system/sw/share:"*) ;;
      *) export XDG_DATA_DIRS="$XDG_DATA_DIRS:/run/current-system/sw/share" ;;
    esac

    if [ "$EUID" -eq 0 ] || [ -z "''${XDG_RUNTIME_DIR:-}" ]; then
      exit 0
    fi

    wm_config="''${XDG_CONFIG_HOME:-$HOME/.config}"
    wm_data="''${XDG_DATA_HOME:-$HOME/.local/share}"
    wm_state="''${XDG_STATE_HOME:-$HOME/.local/state}"
    wm_cache="''${XDG_CACHE_HOME:-$HOME/.cache}"
    state_dir="$wm_state/windows-modern-nixos"
    state_file="$state_dir/state.json"
    backup_dir="$state_dir/backup"
    shortcut_backup="$state_dir/shortcut-backup.json"
    theme_store="${themePkg}"
    config_hash="${configHash}"

    mkdir -p "$state_dir"
    exec 9>"$XDG_RUNTIME_DIR/windows-modern-nixos-sync.lock"
    flock -w 30 9

    if [ -f "$wm_state/windows-modern-nixos-test/original/manifest.json" ]; then
      echo "windows-modern-apply: active install-nixos.sh snapshot detected; skipping."
      exit 0
    fi

    wait_dbus() {
      local service="$1"
      for _ in $(seq 1 30); do
        if busctl --user status "$service" >/dev/null 2>&1; then
          return 0
        fi
        sleep 1
      done
      echo "windows-modern-apply: timed out waiting for $service" >&2
      return 1
    }

    wait_dbus org.kde.plasmashell
    wait_dbus org.kde.KWin

    # Flatpak exposes these user icon indexes through /run/host/user-share.
    icon_store="${
      if cfg.privateAssets.enable
      then privateAssetsPkg
      else themePkg
    }/share/icons"
    icon_index_changed=false
    for name in windows-modern windows-modern-light; do
      icon_dir="$wm_data/icons/$name"
      index="$icon_dir/index.theme"
      marker="# Managed by windows-modern-nixos"
      if [ -L "$wm_data/icons" ] || [ -L "$icon_dir" ] || [ -L "$index" ]; then
        continue
      fi
      if [ -e "$index" ] && ! grep -Fxq "$marker" "$index"; then
        continue
      fi
      if [ -f "$index" ] && grep -Fxq "# Source: $icon_store/$name" "$index"; then
        continue
      fi
      mkdir -p "$icon_dir"
      temp_index="$(mktemp "$icon_dir/.index.theme.XXXXXX")"
      cat "$icon_store/$name/index.theme" > "$temp_index"
      printf '\n%s\n# Source: %s\n' "$marker" "$icon_store/$name" >> "$temp_index"
      chmod 0644 "$temp_index"
      mv -fT "$temp_index" "$index"
      icon_index_changed=true
    done
    if [ "$icon_index_changed" = true ]; then
      rm -f "$wm_cache/icon-cache.kcache"
      busctl --user emit /KIconLoader org.kde.KIconLoader iconChanged i 0 || true
    fi

    prev_enabled=""
    prev_theme_store=""
    prev_config_hash=""
    if [ -f "$state_file" ]; then
      prev_enabled="$(jq -r '.enabled // ""' "$state_file" 2>/dev/null || true)"
      prev_theme_store="$(jq -r '.themeStore // ""' "$state_file" 2>/dev/null || true)"
      prev_config_hash="$(jq -r '.configHash // ""' "$state_file" 2>/dev/null || true)"
    fi

    backup_configs() {
      [ -f "$backup_dir/manifest.json" ] && return 0
      python3 - "$wm_config" "$backup_dir" <<'PY'
    ${lib.removeSuffix "\n" (builtins.readFile ./backup.py)}
    PY
    }

    stage_assets() {
      mkdir -p "$wm_config/Kvantum" \
               "$wm_data/color-schemes" \
               "$wm_data/aurorae/themes" \
               "$wm_data/plasma/desktoptheme" \
               "$wm_data/plasma/shells" \
               "$wm_data/wallpapers" \
               "$wm_data/windows-modern"

      rm -rf "$wm_config/Kvantum/Windows-modern"
      cp -rL "$theme_store/share/Kvantum/Windows-modern" "$wm_config/Kvantum/Windows-modern"
      chmod -R u+w "$wm_config/Kvantum/Windows-modern"

      for cs in WindowsModernDark.colors WindowsModernLight.colors; do
        cp -fL "$theme_store/share/color-schemes/$cs" "$wm_data/color-schemes/$cs"
        chmod 0644 "$wm_data/color-schemes/$cs"
      done

      for mode in dark light; do
        rm -rf "$wm_data/aurorae/themes/windows-modern-$mode-aurorae"
        cp -rL "$theme_store/share/aurorae/themes/windows-modern-$mode-aurorae" \
               "$wm_data/aurorae/themes/windows-modern-$mode-aurorae"
        chmod -R u+w "$wm_data/aurorae/themes/windows-modern-$mode-aurorae"

        rm -rf "$wm_data/plasma/desktoptheme/Windows-modern-$mode"
        cp -rL "$theme_store/share/plasma/desktoptheme/Windows-modern-$mode" \
               "$wm_data/plasma/desktoptheme/Windows-modern-$mode"
        chmod -R u+w "$wm_data/plasma/desktoptheme/Windows-modern-$mode"
      done

      ${lib.optionalString cfg.privateAssets.enable ''
      rm -rf "$wm_data/wallpapers/Windows-modern" "$wm_data/wallpapers/Windows-modern-lock"
      cp -rL "${privateAssetsPkg}/share/wallpapers/Windows-modern" "$wm_data/wallpapers/Windows-modern"
      cp -rL "${privateAssetsPkg}/share/wallpapers/Windows-modern-lock" "$wm_data/wallpapers/Windows-modern-lock"
      chmod -R u+w "$wm_data/wallpapers/Windows-modern" "$wm_data/wallpapers/Windows-modern-lock"
    ''}

      local stock_shell="/run/current-system/sw/share/plasma/shells/org.kde.plasma.desktop"
      local dst_shell="$wm_data/plasma/shells/org.kde.plasma.desktop"
      local staging_shell="$wm_data/plasma/shells/.org.kde.plasma.desktop.staging.$$"
      rm -rf "$staging_shell"
      mkdir -p "$staging_shell/contents"
      cp -fL "$stock_shell/metadata.json" "$staging_shell/metadata.json"
      for item in "$stock_shell/contents/"*; do
        local base
        base="$(basename "$item")"
        case "$base" in
          lockscreen) continue ;;
          defaults)
            python3 "$theme_store/share/windows-modern/scripts/desktop-contextmenu.py" \
              --patch-defaults "$item" "$staging_shell/contents/defaults"
            ;;
          logout)
            cp -rL "$item" "$staging_shell/contents/logout"
            chmod -R u+w "$staging_shell/contents/logout"
            ;;
          *)
            ln -s "$(readlink -f "$item")" "$staging_shell/contents/$base"
            ;;
        esac
      done
      cp -rL "$theme_store/share/windows-modern/lockscreen/contents/lockscreen" \
             "$staging_shell/contents/lockscreen"
      chmod -R u+w "$staging_shell/contents/lockscreen"
      for std_file in qmldir config.xml; do
        if [ -f "$stock_shell/contents/lockscreen/$std_file" ] &&
           [ ! -f "$staging_shell/contents/lockscreen/$std_file" ]; then
          cp -fL "$stock_shell/contents/lockscreen/$std_file" \
                 "$staging_shell/contents/lockscreen/$std_file"
        fi
      done
      rm -rf "$dst_shell"
      mv -T "$staging_shell" "$dst_shell"
    }

    apply_resize_borders() {
      kwriteconfig6 --file kwinrc --group org.kde.kdecoration2 --key BorderSize None
      kwriteconfig6 --file kwinrc --group org.kde.kdecoration2 --key BorderSizeAuto false
    }

    migrate_window_effects() {
      local effect replacement
      for effect in squash maximize glide slidingpopups; do
        replacement="windows-modern-$effect"
        if [ "$(kreadconfig6 --file kwinrc --group Plugins --key "''${replacement}Enabled" --default false)" = true ]; then
          kwriteconfig6 --file kwinrc --group Plugins --key "''${effect}Enabled" --type bool true
        fi
        kwriteconfig6 --file kwinrc --group Plugins --key "''${replacement}Enabled" --delete
        busctl --user call org.kde.KWin /Effects org.kde.kwin.Effects unloadEffect s "$replacement" >/dev/null 2>&1 || true
      done
    }

    apply_kwin_preferences() {
      kwriteconfig6 --file kdeglobals --group WindowsModernAccent --key ShowAccentOnTitleBarsAndBorders --type bool ${lib.boolToString cfg.showAccentOnTitleBarsAndBorders}
      kwriteconfig6 --file kdeglobals --group WindowsModernAccent --key ShowAccentOnStartAndTaskbar --type bool ${lib.boolToString cfg.showAccentOnStartAndTaskbar}

      # Disable conflicting third-party rounded-corner/shader KWin effects.
      for conflict in kwin4_effect_shapecorners kwin_effect_shapecorners shapecorners kwin4_effect_lightlyshaders; do
        kwriteconfig6 --file kwinrc --group Plugins --key "''${conflict}Enabled" --type bool false
        busctl --user call org.kde.KWin /Effects org.kde.kwin.Effects unloadEffect s "$conflict" >/dev/null 2>&1 || true
      done

      apply_resize_borders
      for effect in squash maximize glide slidingpopups; do
        kwriteconfig6 --file kwinrc --group Plugins --key "''${effect}Enabled" --type bool true
      done
      kwriteconfig6 --file kwinrc --group org.kde.kdecoration2 --key ButtonsOnLeft ""
      kwriteconfig6 --file kwinrc --group org.kde.kdecoration2 --key ButtonsOnRight IAX
      kwriteconfig6 --file kwinrc --group TabBox --key LayoutName org.kde.windowsmodern.alttab
      kwriteconfig6 --file kwinrc --group TabBox --key MultiScreenMode 1
      kwriteconfig6 --file kwinrc --group Plugins --key overviewEnabled --type bool true
      kwriteconfig6 --file kwinrc --group Plugins --key minimizeallEnabled --type bool true
      kwriteconfig6 --file kwinrc --group Plugins --key windowapertureEnabled --type bool false
      kwriteconfig6 --file kwinrc --group Plugins --key kwin_effect_windowsmodern_cornersEnabled --type bool ${lib.boolToString cfg.roundedCorners.enable}
      for kscript in "$theme_store"/share/kwin/scripts/*/; do
        kwriteconfig6 --file kwinrc --group Plugins --key "$(basename "$kscript")Enabled" --type bool true
      done

      kwriteconfig6 --file plasmanotifyrc --group Notifications --key PopupPosition BottomRight
      kwriteconfig6 --file plasmanotifyrc --group Notifications --key ShowPopupTimeout --type bool false
      kwriteconfig6 --file spectaclerc --group General --key useReleaseToCapture --type bool true
      kwriteconfig6 --file spectaclerc --group General --key autoSaveImage --type bool true
      kwriteconfig6 --file spectaclerc --group General --key clipboardGroup PostScreenshotCopyImage
    }

    apply_fonts() {
      ${
      if installFonts
      then ''
        if [ -n "$(fc-list 'Segoe UI' family 2>/dev/null || true)" ]; then
          kwriteconfig6 --notify --file kdeglobals --group General --key font "Segoe UI,10,-1,5,400,0,0,0,0,0,0,0,0,0,0,1"
        fi
        if [ -n "$(fc-list 'Cascadia Mono' family 2>/dev/null || true)" ]; then
          kwriteconfig6 --notify --file kdeglobals --group General --key fixed "Cascadia Mono,10,-1,5,400,0,0,0,0,0,0,0,0,0,0,1"
        fi
      ''
      else "return 0"
    }
    }

    restart_shell() {
      systemctl --user reset-failed plasma-plasmashell.service >/dev/null 2>&1 || true
      systemctl --user restart plasma-plasmashell.service
      wait_dbus org.kde.plasmashell
    }

    if [ "$prev_enabled" != "true" ]; then
      backup_configs
      stage_assets
      systemctl --user set-environment QML_DISABLE_DISK_CACHE=1 QT_NO_SYNTHESIZED_BOLD=1 || true
      rm -f "$wm_cache/icon-cache.kcache" \
            "$wm_cache"/plasma_theme_Windows-modern*.kcache \
            "$wm_cache"/plasma-svgelements-Windows-modern* 2>/dev/null || true
      kbuildsycoca6 --noincremental >/dev/null 2>&1 || true

      apply_kwin_preferences
      apply_fonts
      restart_shell

      plasma-apply-lookandfeel -a org.kde.windowsmodern.dark --resetLayout
      ${lib.optionalString installCursors ''
      kwriteconfig6 --notify --file kcminputrc --group Mouse --key cursorTheme Windows-Modern-26H2
    ''}
      ${lib.optionalString installSounds ''
      kwriteconfig6 --notify --file kdeglobals --group Sounds --key Theme "${
        if cfg.flavor == "light"
        then "windows-modern-light"
        else "windows-modern"
      }"
      if [ -z "$(kreadconfig6 --file plasma_workspace.notifyrc --group Event/startkde --key Action 2>/dev/null || true)" ]; then
        kwriteconfig6 --file plasma_workspace.notifyrc --group Event/startkde --key Action Sound
      fi
      if [ -z "$(kreadconfig6 --file plasma_workspace.notifyrc --group Event/notification --key Action 2>/dev/null || true)" ]; then
        kwriteconfig6 --file plasma_workspace.notifyrc --group Event/notification --key Action "Popup|Sound"
        kwriteconfig6 --file plasma_workspace.notifyrc --group Event/notification --key Sound "message-new-instant"
      fi
    ''}
      kwriteconfig6 --file kscreenlockerrc --group Greeter --key Theme --delete >/dev/null 2>&1 || true
      "$theme_store/share/windows-modern/scripts/theme/switch-mode.sh" "${cfg.flavor}"

      busctl --user call org.kde.KWin /KWin org.kde.KWin reconfigure >/dev/null 2>&1 || true
      sleep 2

      if [ "${lib.boolToString cfg.shortcuts.enable}" = "true" ]; then
        export WM_SHORTCUT_BACKUP="$shortcut_backup"
        python3 "$theme_store/share/windows-modern/scripts/windows-shortcuts.py" apply --group shortcuts || true
        python3 "$theme_store/share/windows-modern/scripts/windows-shortcuts.py" apply --group apps || true
      fi

      systemctl --user stop plasma-plasmashell.service
      if [ "${lib.boolToString cfg.shortcuts.enable}" = "true" ]; then
        export WM_SHORTCUT_BACKUP="$shortcut_backup"
        python3 "$theme_store/share/windows-modern/scripts/windows-shortcuts.py" tray-apply || true
      fi
      python3 "$theme_store/share/windows-modern/scripts/desktop-contextmenu.py" \
        --layout "$wm_config/plasma-org.kde.plasma.desktop-appletsrc" \
        --defaults "$wm_data/plasma/shells/org.kde.plasma.desktop/contents/defaults"
      systemctl --user start plasma-plasmashell.service
      wait_dbus org.kde.plasmashell

      for id in org.kde.windowsmodern.startmenu org.kde.windowsmodern.systemtray \
                org.kde.windowsmodern.icontasks org.kde.windowsmodern.digitalclock \
                org.kde.windowsmodern.showdesktop; do
        grep -Fxq "plugin=$id" "$wm_config/plasma-org.kde.plasma.desktop-appletsrc" || {
          echo "windows-modern-apply: missing expected applet $id in panel layout" >&2
          exit 1
        }
      done

      ${lib.optionalString cfg.privateAssets.enable ''
      for _ in 1 2 3 4 5; do
        if plasma-apply-wallpaperimage --fill-mode preserveAspectFit "$wm_data/wallpapers/Windows-modern"; then
          break
        fi
        sleep 1
      done
      kwriteconfig6 --file kscreenlockerrc --group Greeter --group Wallpaper --group org.kde.image --group General --key Image "file://$wm_data/wallpapers/Windows-modern-lock/"
      kwriteconfig6 --file kscreenlockerrc --group Greeter --group Wallpaper --group org.kde.image --group General --key PreviewImage "file://$wm_data/wallpapers/Windows-modern-lock/"
      kwriteconfig6 --file kscreenlockerrc --group Greeter --group Wallpaper --group org.kde.image --group General --key FillMode --type int 2
      kwriteconfig6 --file kscreenlockerrc --group Greeter --key WallpaperPlugin org.kde.image
    ''}

      "$theme_store/share/windows-modern/scripts/theme/switch-mode.sh" --transparency "${
      if cfg.transparency.enable
      then "on"
      else "off"
    }" || true
      busctl --user call org.kde.KWin /KWin org.kde.KWin reconfigure >/dev/null 2>&1 || true
      if [ "${lib.boolToString cfg.roundedCorners.enable}" = "true" ]; then
        busctl --user call org.kde.KWin /Effects org.kde.kwin.Effects loadEffect s kwin_effect_windowsmodern_corners >/dev/null 2>&1 || true
      fi

      if [ "${lib.boolToString cfg.shortcuts.enable}" = "true" ]; then
        export WM_SHORTCUT_BACKUP="$shortcut_backup"
        python3 "$theme_store/share/windows-modern/scripts/windows-shortcuts.py" clipboard-apply || true
        python3 "$theme_store/share/windows-modern/scripts/windows-shortcuts.py" run-apply || true
      fi

      if [ "${cfg.accent}" = "auto" ]; then
        "$theme_store/share/windows-modern/scripts/theme/switch-mode.sh" --initialize-accent || true
        "$theme_store/share/windows-modern/scripts/theme/switch-mode.sh" --sync-accent || true
      else
        "$theme_store/share/windows-modern/scripts/theme/switch-mode.sh" --manual-accent "${cfg.accent}" || true
      fi
    elif [ "$prev_theme_store" != "$theme_store" ] || [ "$prev_config_hash" != "$config_hash" ]; then
      if [ "$prev_theme_store" != "$theme_store" ]; then
        stage_assets
        rm -f "$wm_cache/icon-cache.kcache" \
              "$wm_cache"/plasma_theme_Windows-modern*.kcache \
              "$wm_cache"/plasma-svgelements-Windows-modern* 2>/dev/null || true
        kbuildsycoca6 --noincremental >/dev/null 2>&1 || true
      fi

      restart_shell

      kwriteconfig6 --file kdeglobals --group WindowsModernAccent --key ShowAccentOnTitleBarsAndBorders --type bool ${lib.boolToString cfg.showAccentOnTitleBarsAndBorders}
      kwriteconfig6 --file kdeglobals --group WindowsModernAccent --key ShowAccentOnStartAndTaskbar --type bool ${lib.boolToString cfg.showAccentOnStartAndTaskbar}
      kwriteconfig6 --file kwinrc --group Plugins --key kwin_effect_windowsmodern_cornersEnabled --type bool ${lib.boolToString cfg.roundedCorners.enable}

      "$theme_store/share/windows-modern/scripts/theme/switch-mode.sh" "${cfg.flavor}"
      "$theme_store/share/windows-modern/scripts/theme/switch-mode.sh" --transparency "${
      if cfg.transparency.enable
      then "on"
      else "off"
    }" || true

      if [ "$prev_config_hash" != "$config_hash" ]; then
        apply_resize_borders
        migrate_window_effects
        if [ "${cfg.accent}" = "auto" ]; then
          "$theme_store/share/windows-modern/scripts/theme/switch-mode.sh" --automatic-accent || true
        else
          "$theme_store/share/windows-modern/scripts/theme/switch-mode.sh" --manual-accent "${cfg.accent}" || true
        fi
      else
        "$theme_store/share/windows-modern/scripts/theme/switch-mode.sh" --sync-accent || true
      fi

      if [ "${lib.boolToString cfg.shortcuts.enable}" = "true" ]; then
        export WM_SHORTCUT_BACKUP="$shortcut_backup"
        python3 "$theme_store/share/windows-modern/scripts/windows-shortcuts.py" clipboard-apply || true
        python3 "$theme_store/share/windows-modern/scripts/windows-shortcuts.py" run-apply || true
      fi

      busctl --user call org.kde.KWin /KWin org.kde.KWin reconfigure >/dev/null 2>&1 || true
      if [ "${lib.boolToString cfg.roundedCorners.enable}" = "true" ]; then
        busctl --user call org.kde.KWin /Effects org.kde.kwin.Effects loadEffect s kwin_effect_windowsmodern_corners >/dev/null 2>&1 || true
      else
        busctl --user call org.kde.KWin /Effects org.kde.kwin.Effects unloadEffect s kwin_effect_windowsmodern_corners >/dev/null 2>&1 || true
      fi
    fi

    jq -n \
      --argjson enabled true \
      --arg themeStore "$theme_store" \
      --arg configHash "$config_hash" \
      --arg flavor "${cfg.flavor}" \
      --arg accent "${cfg.accent}" \
      '{enabled: $enabled, themeStore: $themeStore, configHash: $configHash, flavor: $flavor, accent: $accent}' \
      > "$state_file.tmp"
    mv -f "$state_file.tmp" "$state_file"
  ''
