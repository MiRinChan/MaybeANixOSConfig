{pkgs, ...}: {
  # 图形化
  services = {
    xserver.enable = true;
    desktopManager.plasma6.enable = true;
    displayManager.sddm = {
      enable = true;
      theme = "catppuccin-mocha-flamingo";
      wayland.enable = true;
    };
  };

  environment.systemPackages = [
    (pkgs.catppuccin-sddm.override {
      flavor = "mocha";
      accent = "flamingo";
    })
  ];

  # Make electron and Chrome happy.
  environment.sessionVariables.NIXOS_OZONE_WL = "1";
  programs.dconf.enable = true;
  xdg.portal.enable = true;
}
