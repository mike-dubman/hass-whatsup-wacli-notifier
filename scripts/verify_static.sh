#!/bin/sh
set -eu

apk add --no-cache binutils file >/dev/null
file /artifact/wacli-linux-amd64
if readelf -l /artifact/wacli-linux-amd64 | grep -q INTERP; then
  echo 'wacli has a dynamic interpreter' >&2
  exit 1
fi
/artifact/wacli-linux-amd64 --version
