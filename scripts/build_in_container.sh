#!/bin/sh
set -eu

apk add --no-cache build-base
CGO_ENABLED=1 GOOS=linux GOARCH=amd64 CC=gcc \
  go build -trimpath -tags sqlite_fts5 \
  -ldflags='-linkmode external -extldflags -static -s -w' \
  -o /dist/wacli-linux-amd64 ./cmd/wacli
