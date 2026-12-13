{
  pkgs,
  cef8078,
}:
pkgs.callPackage ./cef-runtime.nix {
  sdk = cef8078;
  name = "cef8078-env";
}
