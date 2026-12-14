#!/usr/bin/env bash
set -euo pipefail
cd /home/builder
# shellcheck source=env.sh
source ~/scripts/env.sh
forge_cef_profile "$2"
mkdir -p work ccache
cd work
export PATH="$PWD/depot_tools:$PATH"
args=(--download-dir="$PWD/src" --depot-tools-dir="$PWD/depot_tools" --branch="$2" --no-chromium-history --x64-build --no-debug-build)
machine=${3:-c4}
pins=$(python3 ~/scripts/cef_profiles.py pins "$2" "$machine")
read -r revision depot automate_sha <<< "$pins"
args+=(--checkout="$revision" --no-depot-tools-update)
export DEPOT_TOOLS_UPDATE=0
initial=400
reserve=260
jobs=()
if [[ $machine == cef-e2 || $machine == cef-e2-cold ]]; then
  initial=205
  reserve=95
  jobs=(-j 6)
  (( $(awk '/^MemTotal:/ {print $2}' /proc/meminfo) >= 28*1024*1024 ))
  if [[ $machine == cef-e2-cold ]]; then
    reserve=110
    export CCACHE_MAXSIZE=16Gi
  fi
fi
if [[ $1 == prepare ]]; then
  (( $(df --output=avail -B1 . | tail -1) >= initial*1024*1024*1024 ))
  sudo apt-get update -qq
  sudo DEBIAN_FRONTEND=noninteractive apt-get install -y git curl python3 ccache zstd xz-utils file unzip ca-certificates lsb-release libpipewire-0.3-dev libx11-xcb-dev
  git config --global http.version HTTP/1.1
  git clone https://chromium.googlesource.com/chromium/tools/depot_tools.git
  curl --retry 4 -fsSL "https://raw.githubusercontent.com/chromiumembedded/cef/$revision/tools/automate/automate-git.py" -o automate.py
  echo "$automate_sha  automate.py" | sha256sum -c -
  git -C depot_tools checkout --detach "$depot"
  "$PWD/depot_tools/ensure_bootstrap"
  python3 automate.py "${args[@]}" --no-build --no-distrib
  sudo src/chromium/src/build/install-build-deps.sh --no-prompt
  sudo bash "$HOME/scripts/deps.sh" install
  (cd src/chromium/src/cef && python3 tools/gclient_hook.py)
  python3 ~/scripts/cef_profiles.py check "$2" "$machine" > ~/environment.json
  (( $(df --output=avail -B1 . | tail -1) >= reserve*1024*1024*1024 ))
  exit
fi
ccache -z
started=$SECONDS
python3 ~/scripts/cef_profiles.py check "$2" "$machine" > ~/environment.json
(
  cd src/chromium/src
  autoninja "${jobs[@]}" -C out/Release_GN_x64 cef_resources cef_make_headers
  test -s out/Release_GN_x64/gen/cef/include/cef_api_versions.h
  test -s out/Release_GN_x64/gen/cef/grit/cef_resources.h
  cp out/Release_GN_x64/siso_metrics.json "$HOME/headers.jsonl"
  autoninja "${jobs[@]}" -C out/Release_GN_x64 cefclient chrome_sandbox
  python3 ~/scripts/timing.py "$HOME/headers.jsonl" out/Release_GN_x64/siso_metrics.json > ~/timing.json
)
timing=("$HOME/timing.json")
mode=(--no-build --force-distrib)
python3 automate.py "${args[@]}" --no-update "${mode[@]}" --minimal-distrib-only --no-distrib-archive
ccache --print-stats | python3 ~/scripts/metrics.py "$((SECONDS-started))" "${timing[@]}" > ~/build.json
find src/chromium/src/cef/binary_distrib -name libcef.so -size +1M -print -quit | grep .
LC_ALL=C tar --sort=name --mtime=@0 --owner=0 --group=0 --numeric-owner \
  --mode='u+rwX,go+rX,go-w' -cf - -C src/chromium/src/cef binary_distrib | zstd -1 -T4 > ~/libcef.tar.zst
zstd -t ~/libcef.tar.zst
python3 ~/scripts/provenance.py > ~/release.json
