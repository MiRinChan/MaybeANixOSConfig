#!/usr/bin/env bash
set -euo pipefail
# GN invokes the wrapper from the output directory. Map only that exact prefix.
cwd=$(pwd -P)
case "$cwd" in
  */out/*) ;;
  *) echo "Expected Chromium output directory" >&2; exit 1 ;;
esac
exec ccache "$@" "-ffile-prefix-map=$cwd=/build" "-fdebug-prefix-map=$cwd=/build"
