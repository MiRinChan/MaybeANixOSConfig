{pkgs, ...}: {
  environment.systemPackages = with pkgs; [
    msedit # MS-DOS Editor
    screen # Screen
    kdePackages.ksvg # Require by SDDM
    alejandra
    eza # Prettier ls
    kdePackages.kgpg # kGpg
    kdePackages.kleopatra # kleopatra
    flatpak-builder # Flatpak builder
    appstream
    # Upstream already supplies the LV2 plugin paths.
    easyeffects
    qpwgraph # PipeWire patchbay
    alsa-utils # provide CLI
    kdePackages.filelight # Quickly visualize your disk space usage
    # Plasma already supplies Qt Virtual Keyboard, Orca and Speech Dispatcher.
    maliit-keyboard # Wayland virtual keyboard
    espeak # Speech synthesizer
    kdePackages.kmag # Screen magnifier
    kdePackages.kmouth # Type-and-say front end for speech synthesizers
    kdePackages.kmousetool # Automatic mouse click helper
    kdePackages.kcharselect # Special character selector
    gparted # provide a gui for parted
    sbctl # For debugging and troubleshooting Secure Boot.
    libarchive # provide bsdcat bsdcpio bsdtar bsdunzip
    jq
    qemu
    klassy # KWin decoration/style plugin must be visible to the Plasma session.
    kde-rounded-corners # Rounded
    ntfs3g # NTFS
    ffmpeg
    gphoto2
    mpv
    kdePackages.kdecoration
    cmake
    gcc
    gdb
    lpac
    android-tools
    papirus-icon-theme
    adwaita-icon-theme
    iloader
    # Waypipe 0.11.0 fails to build against the FFmpeg 9 Vulkan API.
    master.waypipe
    tmux
    bun
    nodejs # Required by the local Data Analytics MCP server used by Codex.
    # Keep the common agent/runtime CLI surface available outside user profiles.
    # documentation.doc.enable makes buildEnv pull python3.doc (passthru), whose
    # Sphinx build fails on 3.14.11 + Sphinx 9.2 (missing tools/static/search_scorer.js).
    # Drop removeAttrs once python3.doc builds again.
    (builtins.removeAttrs python3 ["doc"])
    ripgrep
    fd
    yq-go
    wget
    git-lfs
    just
    shellcheck
    shfmt
    ast-grep # Syntax-aware search and rewrite for code agents.
    actionlint # Validate GitHub Actions workflows.
    yamllint
    codespell
    deadnix # Find unused Nix bindings.
    statix # Lint Nix expressions.
    gnumake
    pkg-config
    sqlite
    libnotify
    git # ComfyUI and custom node source updates
    aria2 # Resumable model downloads
    uv # Isolated Python environment management for ComfyUI
    fet-sh # Fetch written in posix shell without any external commands
  ];

  programs = {
    zsh.enable = true;
    ssh.startAgent = true;

    gnupg.agent = {
      enable = true;
      enableSSHSupport = false; # 关掉这里的 SSH 支持
    };

    nh = {
      enable = true;
      clean.enable = true;
      clean.extraArgs = "--keep-since 30d --keep 10";
      flake = "/home/mirin/nixos-config"; # sets NH_OS_FLAKE variable for you
    };
  };

  # Note: https://www.tomoliver.net/posts/using-an-slr-as-a-webcam-nixos
}
