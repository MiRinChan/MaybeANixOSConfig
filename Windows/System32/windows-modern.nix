# Declarative NixOS module for YohakuSama/Windows-11-KDE-Theme (Windows 11 26H2).
{
  config,
  inputs,
  lib,
  pkgs,
  repoRoot,
  ...
}: let
  cfg = config.windowsModern;
  themeRepo = inputs.windows-11-kde-theme;
  wmPkgs = import "${themeRepo}/nix/packages.nix" {
    inherit pkgs;
    repoRoot = themeRepo;
  };
  icontasksPkg = wmPkgs.icontasks.overrideAttrs (old: {
    patches = (old.patches or []) ++ [(repoRoot + "/Program Files/Packages/windows-modern/taskbar-icon-animation.patch")];
  });
  systemtrayPkg = wmPkgs.systemtray.overrideAttrs (old: {
    patches = (old.patches or []) ++ [(repoRoot + "/Program Files/Packages/windows-modern/tray-overflow-center.patch")];
  });
  roundedCornersPkg = wmPkgs.roundedcorners.overrideAttrs (old: {
    patches = (old.patches or []) ++ [(repoRoot + "/Program Files/Packages/windows-modern/rounded-corners-shadow.patch")];
  });
  glidePkg = pkgs.callPackage (repoRoot + "/Program Files/Packages/windows-modern/glide.nix") {};
  windowAnimationPkg = pkgs.runCommand "windows-modern-window-animations" {nativeBuildInputs = [pkgs.jq];} ''
    for effect in squash maximize; do
      source="${pkgs.kdePackages.kwin}/share/kwin/effects/$effect"
      id="windows-modern-$effect"
      destination="$out/share/kwin/effects/$id"
      install -Dm644 "$source/contents/code/main.js" "$destination/contents/code/main.js"
      substituteInPlace "$destination/contents/code/main.js" \
        --replace-fail 'animationTime(250)' 'animationTime(500)'
      jq --arg id "$id" '
        .KPlugin.Id = $id
        | .KPlugin.EnabledByDefault = false
        | .KPlugin.Name += " (Windows Modern)"
      ' "$source/metadata.json" > "$destination/metadata.json"
    done
  '';

  bundledAssets = themeRepo + "/native-assets";
  effectiveAssetSource =
    if cfg.privateAssets.source != null
    then cfg.privateAssets.source
    else if builtins.pathExists (bundledAssets + "/core/manifest.json")
    then bundledAssets
    else null;

  patchIconTheme = ''
    iconTheme="$out/share/icons/windows-modern"
    substituteInPlace "$iconTheme/index.theme" \
      --replace-fail 'Inherits=hicolor' 'Inherits=breeze,Adwaita,hicolor'

    # Dolphin looks up the directory MIME icon before the generic folder icon.
    if [ -f "$iconTheme/places/folder.svg" ] && [ ! -e "$iconTheme/mimetypes/inode-directory.svg" ]; then
      mkdir -p "$iconTheme/mimetypes"
      ln -s ../places/folder.svg "$iconTheme/mimetypes/inode-directory.svg"
    fi

    # Older System Monitor pages use the Homerun launcher icon.
    if [ -f "$iconTheme/actions/applications-all-symbolic.svg" ] && [ ! -e "$iconTheme/actions/homerun.svg" ]; then
      ln -s applications-all-symbolic.svg "$iconTheme/actions/homerun.svg"
    fi
  '';

  privateAssetsPkg =
    (wmPkgs.buildPrivateAssets {
      source = effectiveAssetSource;
      inherit (cfg.privateAssets) installFonts installCursors installSounds;
    }).overrideAttrs (old: {
      postInstall = (old.postInstall or "") + patchIconTheme;
    });

  giTypelibPath = "${lib.getLib pkgs.glib}/lib/girepository-1.0:${pkgs.gobject-introspection}/lib/girepository-1.0";

  runtimeBinPath = lib.makeBinPath [
    wmPkgs.pythonEnv
    pkgs.bash
    pkgs.coreutils
    pkgs.findutils
    pkgs.gnugrep
    pkgs.gnused
    pkgs.gawk
    pkgs.util-linux
    pkgs.systemd
    pkgs.dbus
    pkgs.fontconfig
    pkgs.jq
    pkgs.kdePackages.kconfig
    pkgs.kdePackages.kservice
    pkgs.kdePackages.plasma-workspace
  ];

  # Fix upstream nix/packages.nix issues:
  # - dereference symlinks in scripts/ and color-schemes/ so noBrokenSymlinks passes
  # - install only the 5 QML applets so compiled C++ applets (icontasks, systemtray) are not shadowed
  # - fix windowswitcher/layout-templates/lockscreen/screenshot paths
  # - omit stub icon themes when privateAssets provides the full 26H2 icon packs
  # - bind switch-mode.sh to the Nix pythonEnv + GI_TYPELIB_PATH + KDE CLI tools
  themePkg = wmPkgs.theme.overrideAttrs (old: {
    patchFlags = (old.patchFlags or ["-p1"]) ++ ["--no-backup-if-mismatch"];
    patches =
      (old.patches or [])
      ++ [
        (repoRoot + "/Program Files/Packages/windows-modern/aurorae-no-native-shadow.patch")
        (repoRoot + "/Program Files/Packages/windows-modern/window-background-blur.patch")
      ];

    installPhase = ''
            runHook preInstall
            stage="$(mktemp -d)"
            python3 scripts/theme/appearance-packages.py "$stage" --component runtime

            mkdir -p "$out/share/plasma/plasmoids" \
                     "$out/share/plasma/layout-templates" \
                     "$out/share/kwin/scripts" \
                     "$out/share/kwin/tabbox" \
                     "$out/share/aurorae" \
                     "$out/share/applications" \
                     "$out/share/icons" \
                     "$out/share/wallpapers" \
                     "$out/share/windows-modern"

            cp -r "$stage/desktoptheme" "$out/share/plasma/desktoptheme"
            cp -r "$stage/look-and-feel" "$out/share/plasma/look-and-feel"
            cp -r "$stage/aurorae" "$out/share/aurorae/themes"
            cp -r "$stage/color-schemes" "$out/share/color-schemes"
            cp -r "$stage/Kvantum" "$out/share/Kvantum"
            rm -rf "$stage"

            for applet in \
              org.kde.windowsmodern.startmenu \
              org.kde.windowsmodern.showdesktop \
              org.kde.windowsmodern.digitalclock \
              org.kde.windowsmodern.search \
              org.kde.windowsmodern.taskview; do
              cp -r "plasma/applets/$applet" "$out/share/plasma/plasmoids/$applet"
            done

            cp -r plasma/layout-templates/org.kde.windowsmodern.panel \
              "$out/share/plasma/layout-templates/org.kde.windowsmodern.panel"

            for kscript in plasma/kwinscripts/*; do
              [ -d "$kscript" ] || continue
              cp -r "$kscript" "$out/share/kwin/scripts/$(basename "$kscript")"
            done

            cp -r plasma/windowswitcher/org.kde.windowsmodern.alttab \
              "$out/share/kwin/tabbox/org.kde.windowsmodern.alttab"

            cp -r plasma/shells/org.kde.windowsmodern.lockscreen \
              "$out/share/windows-modern/lockscreen"

            cp config/applications/windowsmodern-screenshot.desktop \
              "$out/share/applications/windowsmodern-screenshot.desktop"

            ${lib.optionalString (!cfg.privateAssets.enable) ''
        cp -r icons/windows-modern "$out/share/icons/windows-modern"
        cp -r icons/windows-modern-light "$out/share/icons/windows-modern-light"
        ${patchIconTheme}
      ''}

            cp -rL scripts "$out/share/windows-modern/scripts"
            cp -rL color-schemes "$out/share/windows-modern/color-schemes"

            for sm in \
              "$out/share/plasma/look-and-feel/org.kde.windowsmodern.dark/contents/scripts/switch-mode.sh" \
              "$out/share/windows-modern/scripts/theme/switch-mode.sh"; do
              chmod u+w "$sm"
              substituteInPlace "$sm" \
                --replace-fail 'set -euo pipefail' 'set -euo pipefail
      export PATH="${runtimeBinPath}:$PATH"
      export GI_TYPELIB_PATH="${giTypelibPath}''${GI_TYPELIB_PATH:+:$GI_TYPELIB_PATH}"
      export XDG_DATA_DIRS="''${XDG_DATA_DIRS:-/run/current-system/sw/share}"
      case ":$XDG_DATA_DIRS:" in *":/run/current-system/sw/share:"*) ;; *) export XDG_DATA_DIRS="$XDG_DATA_DIRS:/run/current-system/sw/share" ;; esac' \
                --replace-fail '"''${XDG_STATE_HOME:-$HOME/.local/state}/windows-modern-nixos-test/runtime/bin/python3"' '"${wmPkgs.pythonEnv}/bin/python3"'
            done

            runHook postInstall
    '';
  });

  konsoleLauncher = lib.optional cfg.apps.konsole.enable (
    let
      konsolePkg = import "${themeRepo}/nix/konsole-chrome.nix" {
        nixpkgsPath = pkgs.path;
        konsoleVersion = pkgs.kdePackages.konsole.version;
      };
    in
      pkgs.writeShellScriptBin "windows-modern-konsole" ''
        export WM_KONSOLE_CHROME=1
        exec ${konsolePkg}/bin/konsole --separate --hide-menubar --hide-toolbars --show-tabbar "$@"
      ''
  );

  dolphinLauncher = lib.optional cfg.apps.dolphin.enable (
    let
      dolphinPkg = import "${themeRepo}/nix/dolphin-chrome.nix" {
        nixpkgsPath = pkgs.path;
        dolphinVersion = pkgs.kdePackages.dolphin.version;
      };
    in
      pkgs.writeShellScriptBin "windows-modern-dolphin" ''
        export WM_EXPLORER_CHROME=1
        exec ${dolphinPkg}/bin/dolphin --new-window "$@"
      ''
  );

  installFonts = cfg.privateAssets.enable && cfg.privateAssets.installFonts;
  installCursors = cfg.privateAssets.enable && cfg.privateAssets.installCursors;
  installSounds = cfg.privateAssets.enable && cfg.privateAssets.installSounds;

  configJson = builtins.toJSON {
    syncVersion = 5;
    inherit (cfg) flavor accent showAccentOnTitleBarsAndBorders showAccentOnStartAndTaskbar;
    transparency = cfg.transparency.enable;
    roundedCorners = cfg.roundedCorners.enable;
    shortcuts = cfg.shortcuts.enable;
    inherit installFonts installCursors installSounds;
  };
  configHash = builtins.hashString "sha256" configJson;

  typographyFontconfigPkg = pkgs.writeTextDir "etc/fonts/conf.d/25-windows-modern-typography.conf" ''
    <?xml version="1.0"?>
    <!DOCTYPE fontconfig SYSTEM "urn:fontconfig:fonts.dtd">
    <!-- Windows 11 Theme for KDE Plasma typography and CJK fallback rules -->
    <fontconfig>
      <match target="pattern">
        <test name="weight" compare="not_eq">
          <const>regular</const>
        </test>
        <test name="style" compare="eq">
          <string>Regular</string>
        </test>
        <edit name="style" mode="delete"/>
      </match>
      <match target="pattern">
        <test name="weight" compare="not_eq">
          <const>regular</const>
        </test>
        <test name="style" compare="eq">
          <string>Normal</string>
        </test>
        <edit name="style" mode="delete"/>
      </match>
      <match target="pattern">
        <test name="slant" compare="not_eq">
          <const>roman</const>
        </test>
        <test name="style" compare="eq">
          <string>Regular</string>
        </test>
        <edit name="style" mode="delete"/>
      </match>
      <match target="pattern">
        <test name="family"><string>Segoe UI</string></test>
        <test name="lang" compare="contains"><string>ja</string></test>
        <edit name="family" mode="append" binding="same">
          <string>Yu Gothic UI</string>
          <string>Noto Sans CJK JP</string>
        </edit>
      </match>
      <match target="pattern">
        <test name="family"><string>Segoe UI</string></test>
        <test name="lang" compare="contains"><string>ko</string></test>
        <edit name="family" mode="append" binding="same">
          <string>Malgun Gothic</string>
          <string>Noto Sans CJK KR</string>
        </edit>
      </match>
      <match target="pattern">
        <test name="family"><string>Segoe UI</string></test>
        <test name="lang" compare="contains"><string>zh-tw</string></test>
        <edit name="family" mode="append" binding="same">
          <string>Microsoft JhengHei UI</string>
          <string>Source Han Sans TC</string>
          <string>Noto Sans CJK TC</string>
        </edit>
      </match>
      <match target="pattern">
        <test name="family"><string>Segoe UI</string></test>
        <test name="lang" compare="contains"><string>zh-hk</string></test>
        <edit name="family" mode="append" binding="same">
          <string>Microsoft JhengHei UI</string>
          <string>Noto Sans CJK HK</string>
          <string>Source Han Sans TC</string>
          <string>Noto Sans CJK TC</string>
        </edit>
      </match>
      <match target="pattern">
        <test name="family"><string>Segoe UI</string></test>
        <test name="lang" compare="contains"><string>zh-cn</string></test>
        <edit name="family" mode="append" binding="same">
          <string>Microsoft YaHei UI</string>
          <string>Microsoft YaHei</string>
          <string>Source Han Sans SC</string>
          <string>Noto Sans CJK SC</string>
        </edit>
      </match>
      <match target="pattern">
        <test name="family"><string>Segoe UI</string></test>
        <edit name="family" mode="append" binding="same">
          <string>Microsoft YaHei UI</string>
          <string>Microsoft YaHei</string>
          <string>Source Han Sans SC</string>
          <string>Noto Sans CJK SC</string>
          <string>Noto Sans CJK TC</string>
          <string>Noto Sans CJK JP</string>
          <string>Noto Sans CJK KR</string>
        </edit>
      </match>
      <match target="pattern">
        <test name="family"><string>Segoe UI Variable</string></test>
        <edit name="family" mode="append" binding="same">
          <string>Microsoft YaHei UI</string>
          <string>Microsoft YaHei</string>
          <string>Source Han Sans SC</string>
          <string>Noto Sans CJK SC</string>
          <string>Noto Sans CJK TC</string>
          <string>Noto Sans CJK JP</string>
          <string>Noto Sans CJK KR</string>
        </edit>
      </match>
    </fontconfig>
  '';

  windowsModernApply = pkgs.writeShellScriptBin "windows-modern-apply" ''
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
    import json, shutil, sys
    from pathlib import Path

    cfg = Path(sys.argv[1])
    bak = Path(sys.argv[2])
    files_dir = bak / "files"
    files_dir.mkdir(parents=True, exist_ok=True)
    names = [
        "kdeglobals", "plasmarc", "kwinrc", "kcminputrc", "kscreenlockerrc",
        "ksplashrc", "plasmanotifyrc", "plasma-org.kde.plasma.desktop-appletsrc",
        "spectaclerc", "Kvantum/kvantum.kvconfig", "kcmicons", "kglobalshortcutsrc",
    ]
    entries = {}
    for idx, rel in enumerate(names):
        src = cfg / rel
        if src.is_symlink():
            continue
        if src.is_file():
            dst = files_dir / str(idx)
            shutil.copy2(src, dst)
            entries[rel] = str(idx)
        else:
            entries[rel] = None
    (bak / "manifest.json").write_text(json.dumps({"entries": entries}, indent=2) + "\n", encoding="utf-8")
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

    apply_window_animations() {
      local effect replacement loaded
      for effect in squash maximize glide; do
        replacement="windows-modern-$effect"
        kwriteconfig6 --file kwinrc --group Plugins --key "''${effect}Enabled" --type bool false
        kwriteconfig6 --file kwinrc --group Plugins --key "''${replacement}Enabled" --type bool true
        loaded="$(busctl --user get-property org.kde.KWin /Effects org.kde.kwin.Effects loadedEffects 2>/dev/null || true)"
        if [ "$(busctl --user call org.kde.KWin /Effects org.kde.kwin.Effects isEffectSupported s "$replacement")" = "b true" ]; then
          busctl --user call org.kde.KWin /Effects org.kde.kwin.Effects unloadEffect s "$effect" >/dev/null 2>&1 || true
          if ! printf '%s\n' "$loaded" | grep -Fq "\"$replacement\""; then
            if [ "$(busctl --user call org.kde.KWin /Effects org.kde.kwin.Effects loadEffect s "$replacement")" != "b true" ]; then
              if printf '%s\n' "$loaded" | grep -Fq "\"$effect\""; then
                busctl --user call org.kde.KWin /Effects org.kde.kwin.Effects loadEffect s "$effect" >/dev/null 2>&1 || true
              fi
              echo "windows-modern-apply: could not load $replacement" >&2
            fi
          fi
        fi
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
      apply_window_animations
      kwriteconfig6 --file kwinrc --group org.kde.kdecoration2 --key ButtonsOnLeft ""
      kwriteconfig6 --file kwinrc --group org.kde.kdecoration2 --key ButtonsOnRight IAX
      kwriteconfig6 --file kwinrc --group TabBox --key LayoutName org.kde.windowsmodern.alttab
      kwriteconfig6 --file kwinrc --group TabBox --key MultiScreenMode 1
      kwriteconfig6 --file kwinrc --group Plugins --key overviewEnabled --type bool true
      kwriteconfig6 --file kwinrc --group Plugins --key minimizeallEnabled --type bool true
      kwriteconfig6 --file kwinrc --group Plugins --key slidingpopupsEnabled --type bool true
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
      ${lib.optionalString installFonts ''
      if [ -n "$(fc-list 'Segoe UI' family 2>/dev/null || true)" ]; then
        kwriteconfig6 --notify --file kdeglobals --group General --key font "Segoe UI,10,-1,5,400,0,0,0,0,0,0,0,0,0,0,1"
      fi
      if [ -n "$(fc-list 'Cascadia Mono' family 2>/dev/null || true)" ]; then
        kwriteconfig6 --notify --file kdeglobals --group General --key fixed "Cascadia Mono,10,-1,5,400,0,0,0,0,0,0,0,0,0,0,1"
      fi
    ''}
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
        apply_window_animations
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
  '';

  windowsModernCleanup = pkgs.writeShellScriptBin "windows-modern-cleanup" ''
    set -euo pipefail
    export PATH="${
      lib.makeBinPath [
        pkgs.python3
        pkgs.bash
        pkgs.coreutils
        pkgs.gnugrep
        pkgs.systemd
        pkgs.dbus
        pkgs.jq
        pkgs.kdePackages.kconfig
        pkgs.kdePackages.kservice
      ]
    }:$PATH"

    if [ "$EUID" -eq 0 ] || [ -z "''${XDG_RUNTIME_DIR:-}" ]; then
      exit 0
    fi

    wm_config="''${XDG_CONFIG_HOME:-$HOME/.config}"
    wm_data="''${XDG_DATA_HOME:-$HOME/.local/share}"
    wm_state="''${XDG_STATE_HOME:-$HOME/.local/state}"
    state_dir="$wm_state/windows-modern-nixos"
    state_file="$state_dir/state.json"
    backup_dir="$state_dir/backup"
    shortcut_backup="$state_dir/shortcut-backup.json"

    [ -f "$state_file" ] || exit 0

    exec 9>"$XDG_RUNTIME_DIR/windows-modern-nixos-sync.lock"
    flock -w 30 9

    prev_theme_store="$(jq -r '.themeStore // ""' "$state_file" 2>/dev/null || true)"
    if [ -n "$prev_theme_store" ] && [ -f "$prev_theme_store/share/windows-modern/scripts/windows-shortcuts.py" ] && [ -f "$shortcut_backup" ]; then
      export WM_SHORTCUT_BACKUP="$shortcut_backup"
      ${wmPkgs.pythonEnv}/bin/python3 "$prev_theme_store/share/windows-modern/scripts/windows-shortcuts.py" restore --group apps >/dev/null 2>&1 || true
      ${wmPkgs.pythonEnv}/bin/python3 "$prev_theme_store/share/windows-modern/scripts/windows-shortcuts.py" restore --group shortcuts >/dev/null 2>&1 || true
    fi

    busctl --user call org.kde.KWin /Effects org.kde.kwin.Effects unloadEffect s kwin_effect_windowsmodern_corners >/dev/null 2>&1 || true
    for effect in windows-modern-squash windows-modern-maximize windows-modern-glide; do
      busctl --user call org.kde.KWin /Effects org.kde.kwin.Effects unloadEffect s "$effect" >/dev/null 2>&1 || true
    done
    for id in org.kde.windowsmodern.osd org.kde.windowsmodern.snapkeys org.kde.windowsmodern.snaplayouts; do
      busctl --user call org.kde.KWin /Scripting org.kde.kwin.Scripting unloadScript s "$id" >/dev/null 2>&1 || true
    done

    systemctl --user stop plasma-plasmashell.service >/dev/null 2>&1 || true

    if [ -n "$prev_theme_store" ] && [ -f "$prev_theme_store/share/windows-modern/scripts/windows-shortcuts.py" ] && [ -f "$shortcut_backup" ]; then
      export WM_SHORTCUT_BACKUP="$shortcut_backup"
      ${wmPkgs.pythonEnv}/bin/python3 "$prev_theme_store/share/windows-modern/scripts/windows-shortcuts.py" tray-restore >/dev/null 2>&1 || true
    fi

    if [ -f "$backup_dir/manifest.json" ]; then
      python3 - "$wm_config" "$backup_dir" <<'PY'
    import json, shutil, sys
    from pathlib import Path

    cfg = Path(sys.argv[1])
    bak = Path(sys.argv[2])
    manifest = json.loads((bak / "manifest.json").read_text(encoding="utf-8"))
    for rel, label in manifest.get("entries", {}).items():
        dst = cfg / rel
        if dst.is_symlink():
            continue
        if label is None:
            if dst.exists():
                dst.unlink()
        else:
            src = bak / "files" / label
            if src.is_file():
                dst.parent.mkdir(parents=True, exist_ok=True)
                shutil.copy2(src, dst)
    PY
    fi

    rm -rf "$wm_config/Kvantum/Windows-modern" \
           "$wm_data/color-schemes/WindowsModernDark.colors" \
           "$wm_data/color-schemes/WindowsModernLight.colors" \
           "$wm_data/aurorae/themes/windows-modern-dark-aurorae" \
           "$wm_data/aurorae/themes/windows-modern-light-aurorae" \
           "$wm_data/plasma/desktoptheme/Windows-modern-dark" \
           "$wm_data/plasma/desktoptheme/Windows-modern-light" \
           "$wm_data/wallpapers/Windows-modern" \
           "$wm_data/wallpapers/Windows-modern-lock" \
           "$wm_data/plasma/shells/org.kde.plasma.desktop" \
           "$wm_data/windows-modern/transparency-off"

    for name in windows-modern windows-modern-light; do
      icon_dir="$wm_data/icons/$name"
      index="$icon_dir/index.theme"
      if [ ! -L "$wm_data/icons" ] && [ ! -L "$icon_dir" ] && [ ! -L "$index" ] &&
        [ -f "$index" ] && grep -Fxq '# Managed by windows-modern-nixos' "$index"; then
        rm -f "$index"
        rmdir "$icon_dir" 2>/dev/null || true
      fi
    done

    kbuildsycoca6 --noincremental >/dev/null 2>&1 || true
    busctl --user call org.kde.KWin /KWin org.kde.KWin reconfigure >/dev/null 2>&1 || true
    systemctl --user start plasma-plasmashell.service >/dev/null 2>&1 || true

    rm -rf "$backup_dir" "$state_file" "$shortcut_backup"
  '';
in {
  options.windowsModern = let
    base = import "${themeRepo}/nix/options.nix" {
      inherit lib;
      isNixOS = true;
    };
  in
    base
    // {
      boot =
        base.boot
        // {
          plymouth =
            base.boot.plymouth
            // {
              enable = base.boot.plymouth.enable // {default = true;};
            };
        };
    };

  config = lib.mkMerge [
    (lib.mkIf cfg.enable {
      assertions = [
        {
          assertion = (!cfg.privateAssets.enable) || (effectiveAssetSource != null);
          message = "windowsModern.privateAssets.source must point to ./native-assets or an unpacked Windows 11 26H2 directory.";
        }
      ];

      environment.systemPackages =
        [
          themePkg
          icontasksPkg
          windowAnimationPkg
          glidePkg
          systemtrayPkg
          wmPkgs.contextmenu
          wmPkgs.kvantum
          wmPkgs.translations
          pkgs.kdePackages.bluez-qt
          pkgs.kdePackages.bluedevil
          windowsModernApply
        ]
        ++ lib.optional cfg.roundedCorners.enable roundedCornersPkg
        ++ lib.optional cfg.privateAssets.enable privateAssetsPkg
        ++ konsoleLauncher
        ++ dolphinLauncher;

      environment.pathsToLink = [
        "/share/plasma"
        "/share/kwin"
        "/share/aurorae"
        "/share/color-schemes"
        "/share/Kvantum"
        "/share/icons"
        "/share/wallpapers"
        "/share/locale"
        "/share/sounds"
        "/share/windows-modern"
      ];

      fonts.packages = lib.mkIf installFonts [privateAssetsPkg];

      fonts.fontconfig.confPackages = lib.mkIf installFonts [typographyFontconfigPkg];

      environment.sessionVariables = {
        QT_NO_SYNTHESIZED_BOLD = lib.mkDefault "1";
        QML_DISABLE_DISK_CACHE = lib.mkDefault "1";
      };

      services.displayManager.sddm.settings.Theme = lib.mkIf installCursors {
        CursorTheme = lib.mkDefault "Windows-Modern-26H2";
      };

      boot.plymouth = lib.mkIf cfg.boot.plymouth.enable {
        enable = lib.mkDefault true;
        theme = lib.mkDefault "windows-modern";
        themePackages = [wmPkgs.plymouth];
      };

      systemd.user.services.windows-modern-sync = {
        description = "Synchronize Windows 11 KDE theme in Plasma session";
        wantedBy = ["graphical-session.target"];
        after = ["plasma-plasmashell.service"];
        serviceConfig = {
          Type = "oneshot";
          RemainAfterExit = true;
          ExecStart = "${windowsModernApply}/bin/windows-modern-apply";
        };
      };
    })

    (lib.mkIf (!cfg.enable) {
      systemd.user.services.windows-modern-cleanup = {
        description = "Restore KDE desktop settings after disabling Windows 11 theme";
        wantedBy = ["graphical-session.target"];
        after = ["plasma-plasmashell.service"];
        unitConfig.ConditionPathExists = "%h/.local/state/windows-modern-nixos/state.json";
        serviceConfig = {
          Type = "oneshot";
          ExecStart = "${windowsModernCleanup}/bin/windows-modern-cleanup";
        };
      };
    })
  ];
}
