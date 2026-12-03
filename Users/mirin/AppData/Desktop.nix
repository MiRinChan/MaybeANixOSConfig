{pkgs, ...}: {
  home.packages = with pkgs; [
    plasma-overdose-kde-theme
    whitesur-cursors
  ];
}
