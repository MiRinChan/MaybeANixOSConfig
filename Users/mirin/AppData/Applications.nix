{pkgs, ...}: let
  firefoxClientTitlebar = pkgs.symlinkJoin {
    name = "firefox-client-titlebar";
    paths = [pkgs.firefox];
    nativeBuildInputs = [pkgs.makeWrapper];
    postBuild = ''
      wrapProgram "$out/bin/firefox" \
        --set MOZ_GTK_TITLEBAR_DECORATION client
    '';
  };

  dsh =
    pkgs.runCommand "dsh-${pkgs.llm-agents.dsh.version}" {
      inherit (pkgs.llm-agents.dsh) version meta;
    } ''
      cp -r ${pkgs.llm-agents.dsh} $out
      chmod -R u+w $out

      # Use exposed Node internals before the native probe, which fails on Nix builds.
      substituteInPlace \
        $out/lib/node_modules/@deepseek-ai/dsh/node_modules/node-addon-require-builtin/lib/index.js \
        --replace-fail 'return api.requireBuiltin(moduleId);' \
        'try { return require(moduleId); } catch { return api.requireBuiltin(moduleId); }'
      substituteInPlace $out/bin/dsh \
        --replace-fail '${pkgs.llm-agents.dsh}/lib/' "$out/lib/"
    '';
in {
  imports = [./cloud-drives.nix];

  services.udiskie = {
    enable = true;
    settings = {
      # workaround for
      # https://github.com/nix-community/home-manager/issues/632
      program_options = {
        file_manager = "${pkgs.kdePackages.dolphin}";
      };
    };
  };

  home.packages = with pkgs; [
    # GUI 生产力
    llm-agents.antigravity-hub
    kdePackages.kcolorchooser # 颜色选择器
    furmark # 图形性能检测器
    d209.veracrypt # 磁盘加密
    stable.qgis # 地理信息系统
    scrcpy3 # Android 屏传
    tsuyaku # Wayland 实时音频翻译
    tsukimi # emby
    tail-tray # Tailscale 的 Plasma 托盘客户端
    graalvmPackages.graalvm-ce
    xleak
    csvkit
    tailcat # Tailcat 临时共享

    # 浏览器
    firefoxClientTitlebar
    librewolf
    ungoogled-chromium

    # 解压
    zip
    unzip
    p7zip
    # rar 自带 unrar，避免与独立 unrar 冲突
    rar
    par2cmdline

    # 工具
    fzf # fuzzy finder
    btop
    nnn # terminal file manager
    fastfetch
    dsh
    pnpm
    llm-agents.fx # Tiny, open, embeddable, native coding agent
    llm-agents.antigravity-cli
    llm-agents.command-code
    texliveTeTeX
    sqlitebrowser

    # 杂项
    file
    tree
    ffmpeg_7-full # provide ffmpeg
    ripgrep

    # 网络工具
    rclone
    mtr # A network diagnostic tool
    iperf3
    dnsutils # `dig` + `nslookup`
    ldns # replacement of `dig`, it provide the command `drill`
    socat # replacement of openbsd-netcat
    nmap # A utility for network discovery and security auditing
    ipcalc # it is a calculator for the IPv4/v6 addresses

    nix-output-monitor # nom

    # 性能与系统诊断
    iotop # I/O 监视
    iftop # 网络监视

    ltrace # library call monitoring
    lsof # list open files

    sysstat
    lm_sensors # provide `sensors` command
    ethtool
    pciutils # provide lspci
    usbutils # provide lsusb
  ];

  xdg.configFile."tsuyaku/config.toml" = {
    force = true;
    text = builtins.readFile ./Media/tsuyaku.toml;
  };

  # Autostart Throne minimized in the Plasma tray without auto-enabling TUN/proxy.
  # Lowercase `throne.desktop` generates `app-throne@autostart.service` under
  # `app.slice`, matching both `@throne_cgroups` and `nohang` Tier 0 rules while
  # avoiding collisions with Throne's own `Throne.desktop` toggle.
  xdg.configFile."autostart/throne.desktop".text = ''
    [Desktop Entry]
    Type=Application
    Version=1.5
    Name=Throne
    Comment=Qt based cross-platform GUI proxy configuration manager
    Icon=Throne
    Exec=/run/current-system/sw/bin/Throne -tray
    Terminal=false
    StartupNotify=false
    Categories=Network;
  '';
}
