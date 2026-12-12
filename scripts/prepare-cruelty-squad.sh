#!/usr/bin/env bash
set -euo pipefail
ROOT=$(cd "$(dirname "$0")/.." && pwd)
LEVEL=${3:-Level1}
[[ $LEVEL =~ ^[A-Za-z0-9_]+$ ]] || { echo 'Invalid level name' >&2; exit 1; }
exec bash "$ROOT/scripts/prepare-godot.sh" "${1:?Pass the path to crueltysquad.pck}" \
  "${2:-$ROOT/.cache/cruelty-squad}" "res://Levels/$LEVEL.tscn" --cruelty-squad
