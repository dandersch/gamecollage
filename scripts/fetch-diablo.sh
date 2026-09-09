#!/usr/bin/env bash
set -euo pipefail
ROOT=$(cd "$(dirname "$0")/.." && pwd)
OUT="$ROOT/web/games/diablo"
mkdir -p "$OUT"
# Unmodified deployed DiabloWeb worker/WASM and its processed shareware archive.
fetch() {
  local remote=$1 name=$2 hash=$3
  if ! echo "$hash  $OUT/$name" | sha256sum -c --status 2>/dev/null; then
    curl -fL --retry 3 "https://d07riv.github.io/diabloweb/$remote" -o "$OUT/$name"
  fi
  echo "$hash  $OUT/$name" | sha256sum -c -
}
fetch d2271be9a67638d3642f.worker.js game.worker.js 0e544511781ac89d2f277d2733cbcf00ac70ddaa079ef536a135ec64b0932f1f
fetch static/media/DiabloSpawn.9c2373b2.wasm DiabloSpawn.wasm 2ccc7727552ab05385da15335c19ae561f4e4d7d3796d90ab104cb498b7530ba
fetch spawn.mpq spawn.mpq 21d125650291d6099a4a49e325374add8fbc3ac17f97d64fac83bbdd3364f28f
