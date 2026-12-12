#!/usr/bin/env bash
set -euo pipefail

ROOT=$(cd "$(dirname "$0")/.." && pwd)
ENGINE="$ROOT/.cache/deus-ex-web"
REV=8ce96b398852ca28359934ae725ac0ddf0c9c678
if [[ ! -d "$ENGINE/.git" ]]; then
  git clone https://github.com/Rydgel/deus_ex_web.git "$ENGINE"
fi
git -C "$ENGINE" checkout --detach "$REV"
git -C "$ENGINE" diff --quiet HEAD || { echo 'Dirty engine checkout' >&2; exit 1; }
rustup target add wasm32-unknown-unknown
npm --prefix "$ENGINE" ci --ignore-scripts
PATCH="$ROOT/patches/deus-slice.patch"
git -C "$ENGINE" apply "$PATCH"
trap 'git -C "$ENGINE" apply -R "$PATCH"' EXIT
npm --prefix "$ENGINE" run build -- --base=./
git -C "$ENGINE" archive -o "$ENGINE/dist/upstream.tar.gz" "$REV"
cp "$PATCH" "$0" "$ENGINE/dist/"
