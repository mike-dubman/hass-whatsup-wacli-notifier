#!/bin/sh
set -eu

apk add --no-cache build-base
CGO_ENABLED=1 GOOS=linux GOARCH="$WACLI_ARCH" CC=gcc \
  go build -trimpath -tags sqlite_fts5 \
  -ldflags='-linkmode external -extldflags -static -s -w' \
  -o "/dist/wacli-linux-$WACLI_ARCH" ./cmd/wacli
