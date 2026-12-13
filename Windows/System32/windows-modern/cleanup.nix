{
  lib,
  pkgs,
  wmPkgs,
}:
pkgs.writeShellScriptBin "windows-modern-cleanup" ''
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
  for effect in windows-modern-squash windows-modern-maximize windows-modern-glide windows-modern-slidingpopups; do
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
  ${lib.removeSuffix "\n" (builtins.readFile ./restore.py)}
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
''
