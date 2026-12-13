#!/usr/bin/env bash
# Compare with the successful local 8078 build before restoring Drive data.
set -euo pipefail
cd /home/builder/work
[[ $PWD == "$CCACHE_BASEDIR" && $GN_OUT_CONFIGS == Release_GN_x64 ]]
[[ $(ccache -k compiler_check) == content && $(ccache -k hash_dir) == true ]]
[[ $(ccache -k base_dir) == /home/builder/work ]]
[[ $(git -C depot_tools rev-parse HEAD) == 132599ebbd8d22d1b1bd5ea703a6d3bc493edd71 ]]
cd src/chromium/src
[[ $(pwd -P) == /home/builder/work/src/chromium/src ]]
[[ $(git rev-parse HEAD) == 1a2e4e6fe632976b81792a677a258fff32de7c05 ]]
[[ $(git -C cef rev-parse HEAD) == 69a489b1dd77e5af1f2523665120b4f882cd39d6 ]]
[[ $(command -v ccache) == /usr/bin/ccache ]]
sha256sum -c - <<'HASH'
3ce30c8fe66f2d2db45d1913871059557e2c04ddecd6cb389bbba17f2b77dd63  /usr/bin/ccache
aca5917e4cd8a4d75abbc0da1b1453f70ed4ae07708efb66a8b923678c1a7897  third_party/llvm-build/Release+Asserts/bin/clang
9140a2ee5e305979b5e6b4d8116d73cb2638f92ba962ac26a2bb0776dde46673  third_party/llvm-build/Release+Asserts/bin/ld.lld
51e3ed7dba591fd119c7abe1edfbb0f4021a4210753f8edbef52c3e6b08a1c3f  out/Release_GN_x64/args.gn
HASH
