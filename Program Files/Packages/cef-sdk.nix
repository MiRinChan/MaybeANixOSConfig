{
  requireFile,
  runCommand,
  zstd,
  version,
  sha256,
}:
assert builtins.match "[0-9a-f]{64}" sha256 != null;
assert builtins.match "[0-9]+[.][0-9]+[.][0-9]+" version != null; let
  archive = requireFile {
    inherit sha256;
    name = "${sha256}.tar.zst";
    message = "Run gce-build fetch ${sha256} --nix to import the private CEF SDK.";
  };
in
  runCommand "cef-sdk-${version}-linux64-minimal" {nativeBuildInputs = [zstd];} ''
    tar --zstd -xf ${archive}
    mv binary_distrib/cef_binary_*_linux64_minimal "$out"
    test -s "$out/Release/libcef.so"
    test -s "$out/include/cef_app.h"
  ''
