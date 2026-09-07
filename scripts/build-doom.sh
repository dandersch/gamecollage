#!/usr/bin/env bash
set -euo pipefail

ROOT=$(cd "$(dirname "$0")/.." && pwd)
CACHE=${DOOM_BUILD_CACHE:-"$ROOT/.cache/doom-build"}
SRC="$CACHE/doom-wasm"
EMSDK="$CACHE/emsdk"
OUT="$ROOT/web/games/doom"
DOOM_REV=65e0d3ae2ffa604155eebd96ed40da6567bd08f4
EMSDK_REV=4e2496141eda15040c44e9bbf237a1326368e34c # emsdk 3.1.51 tag
WAD_URL='https://archive.org/download/doom-wads/Doom%20%28v1.9%29%20%28Demo%29.zip'
WAD_ZIP_SHA256=5f33d2307507da7f0085edc8c7e5c0595c9e8be696cda518a339eaea851a9621
WAD_SHA256=1d7d43be501e67d927e415e0b8f3e29c3bf33075e859721816f652a526cac771

for tool in git curl sha256sum unzip autoreconf make; do
  command -v "$tool" >/dev/null || { echo "missing build tool: $tool" >&2; exit 1; }
done
mkdir -p "$CACHE" "$OUT"

if [[ ! -d "$SRC/.git" ]]; then
  git clone https://github.com/cloudflare/doom-wasm.git "$SRC"
fi
git -C "$SRC" fetch --quiet origin "$DOOM_REV"
git -C "$SRC" reset --hard "$DOOM_REV"
git -C "$SRC" clean -fdx
git -C "$SRC" apply "$ROOT/patches/doom-lifecycle.patch"

if [[ ! -d "$EMSDK/.git" ]]; then
  git clone https://github.com/emscripten-core/emsdk.git "$EMSDK"
fi
git -C "$EMSDK" fetch --quiet origin "$EMSDK_REV"
git -C "$EMSDK" reset --hard "$EMSDK_REV"
"$EMSDK/emsdk" install 3.1.51
"$EMSDK/emsdk" activate 3.1.51
# shellcheck disable=SC1091
source "$EMSDK/emsdk_env.sh" >/dev/null

WAD_ZIP="$CACHE/doom-v1.9-demo.zip"
curl -fL --retry 3 "$WAD_URL" -o "$WAD_ZIP"
echo "$WAD_ZIP_SHA256  $WAD_ZIP" | sha256sum -c -
unzip -p "$WAD_ZIP" DOOM1.WAD > "$OUT/doom1.wad"
echo "$WAD_SHA256  $OUT/doom1.wad" | sha256sum -c -

(cd "$SRC" &&
  emconfigure autoreconf -fiv &&
  ac_cv_exeext=.html emconfigure ./configure --host=none-none-none &&
  emmake make -j"${JOBS:-$(getconf _NPROCESSORS_ONLN)}")

cp "$SRC/src/websockets-doom.js" "$OUT/doom.js"
cp "$SRC/src/websockets-doom.wasm" "$OUT/doom.wasm"
cp "$SRC/src/default.cfg" "$OUT/default.cfg"
printf 'Built Doom %s with emsdk 3.1.51\n' "$DOOM_REV"
du -h "$OUT"/*
