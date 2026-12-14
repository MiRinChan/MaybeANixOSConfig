#!/usr/bin/env bash
set -euo pipefail
umask 077
tool=${1:-$HOME/.forge/gce-build}
cfg=${RCLONE_CONFIG:-$HOME/.config/rclone/rclone.conf}
base=$(mktemp -d)
trap 'rm -rf -- "$base"' EXIT
clean(){ env -i HOME="$base" PATH="$PATH" RCLONE_CONFIG="$cfg" SSL_CERT_FILE=/etc/ssl/certs/ca-bundle.crt "$tool" "$@"; }
cd "$base"
test ! -e .local && test ! -e .cache
start=$SECONDS
sdk=$(clean fetch build-6752b9bf129c58fe --branch 8078)
sha=a57d0f945ba2d6bbd858bf9436a7ed405dcf72d8f98e322be11388a4c2e16d24
test "$sdk" = "$base/.cache/forge/$sha"
echo "$sha  $sdk.tar.zst" | sha256sum -c -
for item in include/cef_app.h Release/libcef.so Resources/icudtl.dat CMakeLists.txt; do test -s "$sdk/$item"; done
grep -F '156.0.34+g69a489b+chromium-156.0.8078.129' "$sdk/include/cef_version.h"
stat -c '%s bytes' "$sdk.tar.zst"
echo "Verified in $((SECONDS-start)) seconds"
