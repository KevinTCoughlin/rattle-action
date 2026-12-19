#!/usr/bin/env bash
set -euo pipefail

os=$(uname -s)
arch=$(uname -m)

if [ "$os" != Linux ] || [ "$arch" != x86_64 ]; then
  echo "dual-build rattle CI runs on Linux x86-64 only (got ${os} ${arch})" >&2
  exit 1
fi

if ! grep -qw avx2 /proc/cpuinfo; then
  echo "Rattle requires an x86-64 CPU with AVX2" >&2
  exit 1
fi

echo "platform ok: Linux x86-64 with AVX2"
