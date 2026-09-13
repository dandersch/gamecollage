#!/usr/bin/env bash
set -euo pipefail
ROOT=$(cd "$(dirname "$0")/.." && pwd)
OUT="$ROOT/web/games/emulatorjs"
fetch() {
  local file=$1 hash=$2
  mkdir -p "$OUT/$(dirname "$file")"
  if ! echo "$hash  $OUT/$file" | sha256sum -c --status 2>/dev/null; then
    curl -fL --retry 3 "https://cdn.emulatorjs.org/4.2.3/data/$file" -o "$OUT/$file"
  fi
  echo "$hash  $OUT/$file" | sha256sum -c -
}
fetch loader.js 69e0903bf1e2f62ced78895e7e511fa26e11316f7eb734925c35e919ba1287b2
fetch emulator.min.js 6aec3fd7bb2721255801b0a6af02e47e78b05e28a1822b1f213aacbd348abaee
fetch emulator.min.css 16406c60b2dc3b04ae9b115e308613e6f567a0cc7068e21d9d0c1e5030fb395e
fetch compression/extract7z.js 4ac9933b995a516cb6b3ca4027db860278372a20c21c405d93ceb1998498853a
fetch compression/extractzip.js 3cc825428724213acd43d30552a78008e0869b2326de17dee240dbff9ee2f629
fetch localization/en-US.json b0c9a9bb92ecd2d03614ee2b0eeda160e883ee79ea94d9e8131addb92c5803f9
fetch cores/mupen64plus_next-wasm.data 2da1cbce9fda395e3ae83ca5787353baa159142d45ef3ea90f108b92524f76cc
fetch cores/reports/mupen64plus_next.json 270105553cec57fd1058c50e0541b8b89dbd30b2323fd70682036f6919b805cc
mkdir -p "$ROOT/web/games/n64"
for file in main.z64 LICENSE; do
  if [ "$file" = main.z64 ]; then
    name=controller-test.z64
    hash=6b042a945797401b2fb4f6dea11ace65ea07ebf6557830b7bda665826a0a2b2b
  else
    name=LICENSE-controller-test
    hash=02fcba279e92227e85166c9333f83d8b2bed9783c523a7a2b7696d622b3f1f9d
  fi
  target="$ROOT/web/games/n64/$name"
  if ! echo "$hash  $target" | sha256sum -c --status 2>/dev/null; then
    curl -fL --retry 3 "https://github.com/Ryzee119/n64_controller_test/releases/download/build-202008190836/$file" -o "$target"
  fi
  echo "$hash  $target" | sha256sum -c -
done
echo 'Add your ROM under web/games/n64/ and configure web/n64-games.js.'
