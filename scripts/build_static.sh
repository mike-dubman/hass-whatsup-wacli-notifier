#!/bin/sh
set -eu

SOURCE_COMMIT=9ea2306036d44679a6b5f7ebb9c0b832d2cb048d
WACLI_ARCH=${WACLI_ARCH:-amd64}
export WACLI_ARCH
case "$WACLI_ARCH" in
  amd64|arm64) ;;
  *) echo "Unsupported build architecture: $WACLI_ARCH" >&2; exit 1 ;;
esac
mkdir -p dist
if [ ! -d dist/wacli-src/.git ]; then
  git clone --filter=blob:none https://github.com/openclaw/wacli.git dist/wacli-src
fi
git -C dist/wacli-src checkout --detach "$SOURCE_COMMIT"
test "$(git -C dist/wacli-src rev-parse HEAD)" = "$SOURCE_COMMIT"

docker run --rm --platform "linux/$WACLI_ARCH" \
  -e WACLI_ARCH \
  -v "$(pwd)/dist/wacli-src:/src" \
  -v "$(pwd)/scripts/build_in_container.sh:/build_in_container.sh:ro" \
  -v "$(pwd)/dist:/dist" \
  -w /src \
  golang:1.27.5-alpine3.24 \
  sh /build_in_container.sh

docker run --rm --platform "linux/$WACLI_ARCH" \
  -e WACLI_ARCH \
  -v "$(pwd)/dist:/artifact:ro" \
  -v "$(pwd)/scripts/verify_static.sh:/verify_static.sh:ro" \
  alpine:3.24 sh /verify_static.sh
cp dist/wacli-src/LICENSE dist/LICENSE.wacli
