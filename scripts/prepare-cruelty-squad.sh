#!/usr/bin/env bash
set -euo pipefail

ROOT=$(cd "$(dirname "$0")/.." && pwd)
PACK=${1:?Pass the path to crueltysquad.pck}
OUT="$ROOT/.cache/cruelty-squad"
TEMPLATES="$ROOT/.cache/godot-3.5.2.tpz"
SHA=0271440ccfe141ddbc941d131d13e95dbfcb065defae3e107ff67a83d6285e7b

test -f "$PACK" || { echo "Missing game pack: $PACK" >&2; exit 1; }
mkdir -p "$OUT"
if ! echo "$SHA  $TEMPLATES" | sha256sum -c --status 2>/dev/null; then
  curl -fL --retry 3 https://github.com/godotengine/godot-builds/releases/download/3.5.2-stable/Godot_v3.5.2-stable_export_templates.tpz -o "$TEMPLATES"
fi
echo "$SHA  $TEMPLATES" | sha256sum -c -
unzip -p "$TEMPLATES" templates/webassembly_release.zip > "$ROOT/.cache/godot-web.zip"
unzip -oq "$ROOT/.cache/godot-web.zip" godot.js godot.wasm godot.audio.worklet.js -d "$OUT"
ln -sfn "$(realpath "$PACK")" "$OUT/godot.pck"

# Fill Godot's HTML export template. GLES3 renders the first level nearly black.
unzip -p "$ROOT/.cache/godot-web.zip" godot.html | sed \
  -e 's/\$GODOT_PROJECT_NAME/Cruelty Squad/g' \
  -e 's/\$GODOT_HEAD_INCLUDE//g' \
  -e 's/\$GODOT_URL/godot.js/g' \
  -e "s@\$GODOT_CONFIG@{executable:'godot', canvasResizePolicy:2, args:['--video-driver','GLES2','res://Levels/Level1.tscn'], fileSizes:{'godot.pck':$(wc -c < "$PACK"),'godot.wasm':$(wc -c < "$OUT/godot.wasm")}}@" \
  -e "/var engine = new Engine/r $ROOT/scripts/cruelty-web.js" > "$OUT/index.html"
