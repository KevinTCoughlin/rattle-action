#!/usr/bin/env bash
set -euo pipefail

ROOT=$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)
RATTLE_HOME=${RATTLE_HOME:-$HOME/.rattle}
export RATTLE_HOME
export PATH="$RATTLE_HOME/bin:$PATH"

crate=${CRATE:-}
harness=${HARNESS:-}
args=${ARGS:-}
axioms=${AXIOMS:-}
rustc_crate=${RUSTC_CRATE:-}
work_dir=${WORK_DIR:-.dual-build}

if [ -z "$crate" ]; then
  echo "usage: CRATE=path [HARNESS=file] [ARGS=...] scripts/dual-build.sh" >&2
  exit 2
fi

cmd=(python3 "$ROOT/scripts/dual_build.py" "--crate=$crate" "--work-dir=$work_dir" "--rattle-home=$RATTLE_HOME")
if [ -n "$harness" ]; then
  cmd+=("--harness=$harness")
fi
if [ -n "$args" ]; then
  cmd+=("--args=$args")
fi
if [ -n "$axioms" ]; then
  cmd+=("--axioms=$axioms")
fi
if [ -n "$rustc_crate" ]; then
  cmd+=("--rustc-crate=$rustc_crate")
fi

exec "${cmd[@]}"
