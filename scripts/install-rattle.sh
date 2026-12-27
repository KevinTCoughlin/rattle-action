#!/usr/bin/env bash
# Install the unofficial rattleup prebuilt toolchain. No compiler bootstrap.
set -euo pipefail

RATTLEUP_TAG=${RATTLEUP_TAG:-rattle-3237c1496}
ARCHIVE_NAME=${ARCHIVE_NAME:-rattle-x86_64-linux.tar.zst}
ARCHIVE_SHA256=${ARCHIVE_SHA256:-71fce15c5c67b74e81a5236d9e5d1a3018adb6ad7244cd82bafa6cd810b3d78f}
COMPILER_SHA256=${COMPILER_SHA256:-f33002fbf311d44a0c1d4df229dbcbed5bdb06e401a992fb12f615fdc35747e0}
# mikamika06/rattleup, the original host, was deleted. This repository mirrors
# the same archive byte for byte; ARCHIVE_SHA256 below still guards it.
DOWNLOAD_URL=${DOWNLOAD_URL:-https://github.com/KevinTCoughlin/rattle-action/releases/download/rattleup-${RATTLEUP_TAG}/${ARCHIVE_NAME}}
RATTLE_HOME=${RATTLE_HOME:-$HOME/.rattle}
CACHE_DIR=${RATTLE_ARCHIVE_CACHE:-$HOME/.cache/rattle-dual-build}

need() {
  command -v "$1" >/dev/null 2>&1 || {
    echo "missing required tool: $1" >&2
    exit 1
  }
}

compiler_ok() {
  [ -x "$RATTLE_HOME/bin/rattle" ] && [ -x "$RATTLE_HOME/bin/rattle-run" ] || return 1
  local got
  got=$(sha256sum "$RATTLE_HOME/bin/rattle" | awk '{print $1}')
  [ "$got" = "$COMPILER_SHA256" ]
}

if compiler_ok; then
  echo "rattleup already installed at $RATTLE_HOME"
  exit 0
fi

need curl
need tar
need sha256sum
need zstd

mkdir -p "$CACHE_DIR" "$RATTLE_HOME"
archive="$CACHE_DIR/$ARCHIVE_NAME"
partial=""
tmp=""
cleanup() {
  rm -f "${partial:-}"
  rm -rf "${tmp:-}"
}
trap cleanup EXIT

if [ ! -f "$archive" ] || [ "$(sha256sum "$archive" | awk '{print $1}')" != "$ARCHIVE_SHA256" ]; then
  echo "downloading $DOWNLOAD_URL"
  partial="$archive.partial"
  curl --proto '=https' --tlsv1.2 -fL --retry 4 --retry-delay 4 -o "$partial" "$DOWNLOAD_URL"
  mv "$partial" "$archive"
  partial=""
fi

got=$(sha256sum "$archive" | awk '{print $1}')
if [ "$got" != "$ARCHIVE_SHA256" ]; then
  echo "archive checksum mismatch: got $got expected $ARCHIVE_SHA256" >&2
  exit 1
fi

tmp=$(mktemp -d)
zstd -dc "$archive" | tar -x -C "$tmp"
root=$(find "$tmp" -maxdepth 3 -type f -path '*/bin/rattle' | head -1)
if [ -z "$root" ]; then
  echo "archive did not contain bin/rattle" >&2
  exit 1
fi
home=$(dirname "$(dirname "$root")")
rm -rf "$RATTLE_HOME"
mkdir -p "$(dirname "$RATTLE_HOME")"
mv "$home" "$RATTLE_HOME"

if ! compiler_ok; then
  echo "installed compiler hash does not match $COMPILER_SHA256" >&2
  exit 1
fi

echo "installed rattleup $RATTLEUP_TAG at $RATTLE_HOME"
