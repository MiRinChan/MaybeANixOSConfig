#!/usr/bin/env bash
# Ubuntu 24.04 x86_64, CEF with use_sysroot=false.
set -euo pipefail
cd /home/builder/work/src/chromium/src
if [[ ${1:-} == install ]]; then
  export DEBIAN_FRONTEND=noninteractive
  apt-get -o Acquire::Retries=5 --no-remove --no-upgrade install -y \
    lib32gcc-s1 lib32stdc++6 libpipewire-0.3-dev libx11-xcb-dev \
    libva-dev libdrm-dev libgbm-dev libegl-dev libgles-dev libvulkan-dev \
    libwayland-dev libxkbcommon-dev libxshmfence-dev libgtk-3-dev \
    libasound2-dev libpulse-dev libnss3-dev libdbus-1-dev libudev-dev \
    libffi-dev libpci-dev libcups2-dev libxss-dev libxtst-dev \
    pkg-config binutils ccache zstd
fi
build/install-build-deps.sh --quick-check
for cmd in git python3 pkg-config ccache objcopy strip tar zstd; do
  command -v "$cmd" >/dev/null || { echo "Missing tool: $cmd" >&2; exit 1; }
done
modules=(x11-xcb xkbcommon x11 xcomposite xdamage xfixes xrandr xtst xscrnsaver
         xshmfence xi xrender xcb xcb-shm wayland-client wayland-cursor wayland-egl
         libpipewire-0.3 libspa-0.2 libdrm gbm egl glesv2 vulkan libva libva-drm
         libudev gtk+-3.0 alsa libpulse nss nspr dbus-1 atspi-2 libffi libpci
         fontconfig freetype2 pango pangocairo harfbuzz cairo)
pkg-config --print-errors --exists "${modules[@]}"
tmp=$(mktemp -d)
trap 'rm -f "$tmp/check"; rmdir "$tmp"' EXIT
clang="$PWD/third_party/llvm-build/Release+Asserts/bin/clang"
read -ra flags <<< "$(pkg-config --cflags --libs "${modules[@]}")"
"$clang" -fuse-ld=lld -x c - "${flags[@]}" -lcups -lffi_pic -latomic -o "$tmp/check" <<'PROBE'
#include <X11/Xlib-xcb.h>
#include <pipewire/pipewire.h>
#include <gtk/gtk.h>
#include <va/va_drm.h>
#include <gbm.h>
#include <cups/cups.h>
#include <vulkan/vulkan.h>
int main(void) { return 0; }
PROBE
"$tmp/check"
echo "CEF dependency check passed (${#modules[@]} pkg-config modules)"
