{
  pkgs,
  sdk,
  name ? "cef-env",
}: let
  libs = with pkgs; [
    glib
    nspr
    nss
    at-spi2-core
    dbus
    cups
    libx11
    libxcomposite
    libxdamage
    libxext
    libxfixes
    libxrandr
    expat
    libxcb
    libxkbcommon
    libgbm
    cairo
    pango
    systemd
    alsa-lib
  ];
  runtime = pkgs.runCommand "cef-runtime" {} ''
    mkdir -p "$out"
    cp ${sdk}/Release/libcef.so "$out/"
    for item in ${sdk}/Release/* ${sdk}/Resources/*; do
      if [ "$(basename "$item")" != libcef.so ]; then
        ln -s "$item" "$out/"
      fi
    done
    for file in icudtl.dat resources.pak locales/en-US.pak locales/zh-CN.pak v8_context_snapshot.bin; do
      test -s "$out/$file"
    done
  '';
in
  pkgs.writeShellScriptBin name ''
    export CEF_ROOT=${sdk}
    export CEF_RUNTIME=${runtime}
    export LD_LIBRARY_PATH="${runtime}:${pkgs.lib.makeLibraryPath libs}''${LD_LIBRARY_PATH:+:$LD_LIBRARY_PATH}"
    exec "$@"
  ''
