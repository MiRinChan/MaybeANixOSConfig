{
  config,
  lib,
  pkgs,
  ...
}: {
  # 设置时区
  time.timeZone = "Asia/Tokyo";
  i18n = {
    # 语言和编码
    defaultLocale = "en_US.UTF-8";
    extraLocaleSettings = lib.genAttrs [
      "LC_ADDRESS"
      "LC_MEASUREMENT"
      "LC_MONETARY"
      "LC_NAME"
      "LC_NUMERIC"
      "LC_PAPER"
      "LC_TELEPHONE"
      "LC_TIME"
    ] (_: "ja_JP.UTF-8");
    supportedLocales = [
      "C.UTF-8/UTF-8"
      "en_US.UTF-8/UTF-8"
      "ja_JP.UTF-8/UTF-8"
      "zh_CN.UTF-8/UTF-8"
    ];
    # 你永远都是中国人！

    # 输入法
    inputMethod = {
      type = "fcitx5";
      enable = true;
      fcitx5.waylandFrontend = true;
      fcitx5.addons = with pkgs; [
        qt6Packages.fcitx5-chinese-addons
        fcitx5-pinyin-moegirl
        fcitx5-pinyin-zhwiki
        fcitx5-pinyin-minecraft
      ];
    };
  };

  environment.etc."xdg/plasma-localerc".text = lib.generators.toINI {} {
    Formats =
      config.i18n.extraLocaleSettings
      // {
        LANG = config.i18n.defaultLocale;
      };
  };

  environment.etc."xdg/kwinrc".text = ''
    [Wayland]
    InputMethod=/run/current-system/sw/share/applications/fcitx5-wayland-launcher.desktop
    VirtualKeyboardEnabled=true
  '';

  # chrony 对时：中国大陆、香港、美国时间源
  services.chrony = {
    enable = true;
    extraConfig = "bindacqdevice wlp0s20f3";
  };
  networking.timeServers = [
    "ntp.tencent.com" # 腾讯 NTP 服务器
    "cn.pool.ntp.org" # 中国大陆 NTP 服务器池
    "hk.pool.ntp.org" # 香港 NTP 服务器池
    "us.pool.ntp.org" # 美国 NTP 服务器池
  ];
}
