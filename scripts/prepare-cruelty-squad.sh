#!/usr/bin/env bash
set -euo pipefail

ROOT=$(cd "$(dirname "$0")/.." && pwd)
PACK=${1:?Pass the path to crueltysquad.pck}
OUT=${2:-"$ROOT/.cache/cruelty-squad"}
LEVEL=${3:-Level1}
TEMPLATES="$ROOT/.cache/godot-3.5.2.tpz"
SHA=0271440ccfe141ddbc941d131d13e95dbfcb065defae3e107ff67a83d6285e7b

test -f "$PACK" || { echo "Missing game pack: $PACK" >&2; exit 1; }
[[ $LEVEL =~ ^[A-Za-z0-9_]+$ ]] || { echo 'Invalid level name' >&2; exit 1; }
mkdir -p "$OUT"
if ! echo "$SHA  $TEMPLATES" | sha256sum -c --status 2>/dev/null; then
  curl -fL --retry 3 https://github.com/godotengine/godot-builds/releases/download/3.5.2-stable/Godot_v3.5.2-stable_export_templates.tpz -o "$TEMPLATES"
fi
echo "$SHA  $TEMPLATES" | sha256sum -c -
unzip -p "$TEMPLATES" templates/webassembly_release.zip > "$ROOT/.cache/godot-web.zip"
unzip -oq "$ROOT/.cache/godot-web.zip" godot.js godot.wasm godot.audio.worklet.js -d "$OUT"
if ! [[ "$PACK" -ef "$OUT/godot.pck" ]]; then
  if [[ -f "$OUT/godot.pck" && ! -L "$OUT/godot.pck" ]]; then
    echo 'Refusing to replace an existing game pack' >&2
    exit 1
  fi
  ln -sfn "$(realpath "$PACK")" "$OUT/godot.pck"
fi
if [[ ${TRACE:-0} == 1 ]]; then
  # FileAccessPack seeks to each resource's absolute offset when opening it.
  grep -qF 'FS.llseek(stream,offset,whence);' "$OUT/godot.js"
  sed -i 's/FS.llseek(stream,offset,whence);/&if(stream.path.endsWith(".pck"))window.packSeeks.add(stream.position);/' "$OUT/godot.js"
  echo 'window.packSeeks = new Set();' >> "$OUT/godot.js"
  echo "window.packDigest = '$(sha256sum < "$PACK" | cut -d' ' -f1)';" >> "$OUT/godot.js"
fi

# Fill Godot's HTML export template. GLES3 renders the first level nearly black.
unzip -p "$ROOT/.cache/godot-web.zip" godot.html | sed \
  -e 's/\$GODOT_PROJECT_NAME/Cruelty Squad/g' \
  -e 's/\$GODOT_HEAD_INCLUDE//g' \
  -e 's/\$GODOT_URL/godot.js/g' \
  -e "s@\$GODOT_CONFIG@{executable:'godot', canvasResizePolicy:2, args:['--video-driver','GLES2','res://Levels/$LEVEL.tscn'], fileSizes:{'godot.pck':$(wc -c < "$PACK"),'godot.wasm':$(wc -c < "$OUT/godot.wasm")}}@" \
  -e "/var engine = new Engine/r $ROOT/scripts/cruelty-web.js" > "$OUT/index.html"
