#!/bin/sh
set -eu

apk add --no-cache binutils file >/dev/null
binary="/artifact/wacli-linux-$WACLI_ARCH"
case "$WACLI_ARCH" in
  amd64) expected_machine='Advanced Micro Devices X86-64' ;;
  arm64) expected_machine='AArch64' ;;
  *) exit 1 ;;
esac
file "$binary"
readelf -h "$binary" | grep -Fq "$expected_machine"
if readelf -l "$binary" | grep -q INTERP; then
  echo 'wacli has a dynamic interpreter' >&2
  exit 1
fi
"$binary" --version
