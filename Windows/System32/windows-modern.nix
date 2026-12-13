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
    patches = (old.patches or []) ++ [(repoRoot + "/Program Files/Packages/windows-modern/taskbar-multiwindow-backplate.patch")];
  });
  systemtrayPkg = wmPkgs.systemtray.overrideAttrs (old: {
    patches = (old.patches or []) ++ [(repoRoot + "/Program Files/Packages/windows-modern/tray-overflow-center.patch")];
  });
  roundedCornersPkg = wmPkgs.roundedcorners.overrideAttrs (old: {
    patches = (old.patches or []) ++ [(repoRoot + "/Program Files/Packages/windows-modern/rounded-corners-shadow.patch")];
  });
  bundledAssets = themeRepo + "/native-assets";
  effectiveAssetSource =
    if cfg.privateAssets.source != null
    then cfg.privateAssets.source
    else if builtins.pathExists (bundledAssets + "/core/manifest.json")
    then bundledAssets
    else null;

  patchIconTheme = ''
    for iconTheme in "$out/share/icons/windows-modern" "$out/share/icons/windows-modern-light"; do
      substituteInPlace "$iconTheme/index.theme" \
        --replace-fail 'breeze,hicolor' 'breeze,Adwaita,hicolor'

      # Dolphin looks up the directory MIME icon before the generic folder icon.
      if [ -f "$iconTheme/places/folder.svg" ] && [ ! -e "$iconTheme/mimetypes/inode-directory.svg" ]; then
        mkdir -p "$iconTheme/mimetypes"
        ln -s ../places/folder.svg "$iconTheme/mimetypes/inode-directory.svg"
      fi

      # Older System Monitor pages use the Homerun launcher icon.
      if [ -f "$iconTheme/actions/applications-all-symbolic.svg" ] && [ ! -e "$iconTheme/actions/homerun.svg" ]; then
        ln -s applications-all-symbolic.svg "$iconTheme/actions/homerun.svg"
      fi
    done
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

  themePkg = wmPkgs.theme.overrideAttrs (old: {
    patchFlags = (old.patchFlags or ["-p1"]) ++ ["--no-backup-if-mismatch"];
    patches = (old.patches or []) ++ [(repoRoot + "/Program Files/Packages/windows-modern/aurorae-no-native-shadow.patch")];
    postInstall =
      (old.postInstall or "")
      + ''
        install -Dm644 config/applications/windowsmodern-screenshot.desktop \
          "$out/share/applications/windowsmodern-screenshot.desktop"
        mv "$out/share/plasma/shells/org.kde.windowsmodern.lockscreen" \
          "$out/share/windows-modern/lockscreen"

        ${lib.optionalString cfg.privateAssets.enable ''
          rm -r "$out/share/icons/windows-modern" "$out/share/icons/windows-modern-light"
        ''}
        ${lib.optionalString (!cfg.privateAssets.enable) patchIconTheme}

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
      '';
  });

  installFonts = cfg.privateAssets.enable && cfg.privateAssets.installFonts;
  installCursors = cfg.privateAssets.enable && cfg.privateAssets.installCursors;
  installSounds = cfg.privateAssets.enable && cfg.privateAssets.installSounds;

  typographyFontconfigPkg =
    pkgs.writeTextDir "etc/fonts/conf.d/25-windows-modern-typography.conf"
    (builtins.readFile ./windows-modern/typography.conf);

  windowsModernApply = import ./windows-modern/apply.nix {
    inherit cfg lib pkgs runtimeBinPath giTypelibPath themePkg privateAssetsPkg;
    inherit installFonts installCursors installSounds;
  };
  windowsModernCleanup = import ./windows-modern/cleanup.nix {inherit lib pkgs wmPkgs;};
in {
  options.windowsModern = import "${themeRepo}/nix/options.nix" {inherit lib;};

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
          systemtrayPkg
          wmPkgs.contextmenu
          wmPkgs.kvantum
          wmPkgs.translations
          pkgs.kdePackages.bluez-qt
          pkgs.kdePackages.bluedevil
          windowsModernApply
        ]
        ++ lib.optional cfg.roundedCorners.enable roundedCornersPkg
        ++ lib.optional cfg.privateAssets.enable privateAssetsPkg;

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
