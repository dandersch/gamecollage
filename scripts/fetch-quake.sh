#!/usr/bin/env bash
set -euo pipefail
ROOT=$(cd "$(dirname "$0")/.." && pwd)
OUT="$ROOT/web/games/quake"
CACHE="$ROOT/.cache/quake"
mkdir -p "$OUT" "$CACHE"
command -v 7z >/dev/null || { echo 'Install p7zip-full (7z) to extract the original shareware archive.' >&2; exit 1; }
# Exact deployed Qwasm WebGL artifacts. URLs are mutable; hashes fail closed.
fetch() {
  local file=$1 hash=$2
  if ! echo "$hash  $OUT/$file" | sha256sum -c --status 2>/dev/null; then
    curl --compressed -fL --retry 3 "https://qwasm.m-h.org.uk/$file" -o "$OUT/$file"
  fi
  echo "$hash  $OUT/$file" | sha256sum -c -
}
fetch qwasm-gl.js 371b619dacfab52c3fb18b2d3f8c74f9c2f1c197bb07075c5efceb937c915ea9
fetch qwasm-gl.wasm 8406a96dfcf23894cfa45fe004c572752a984177c3ca9b6c46f1f83ffebc4885
fetch qwasm-gl.data a788835354b26ab2ee01b6f052580ebf1fbb2b5033a49970713e9218e42da602
PAK_HASH=35a9c55e5e5a284a159ad2a62e0e8def23d829561fe2f54eb402dbc0a9a946af
if ! echo "$PAK_HASH  $OUT/PAK0.PAK" | sha256sum -c --status 2>/dev/null; then
  curl -fL --retry 3 https://gmh-code.github.io/qwasm/quake106.zip -o "$CACHE/quake106.zip"
  echo "ec6c9d34b1ae0252ac0066045b6611a7919c2a0d78a3a66d9387a8f597553239  $CACHE/quake106.zip" | sha256sum -c -
  unzip -o "$CACHE/quake106.zip" resource.1 -d "$CACHE"
  7z e -y "$CACHE/resource.1" "-o$OUT" ID1/PAK0.PAK
fi
echo "$PAK_HASH  $OUT/PAK0.PAK" | sha256sum -c -
