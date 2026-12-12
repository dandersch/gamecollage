#!/usr/bin/env bash
set -euo pipefail

ROOT=$(cd "$(dirname "$0")/.." && pwd)
PACK=${1:?Pass a Godot 3 pack}
OUT=${2:?Pass a build directory}
SCENE=${3:?Pass a res:// scene path or --discover}
TEMPLATES="$ROOT/.cache/godot-3.5.2.tpz"
SHA=0271440ccfe141ddbc941d131d13e95dbfcb065defae3e107ff67a83d6285e7b

test -f "$PACK" || { echo "Missing game pack: $PACK" >&2; exit 1; }
TITLE='Godot scene'
ARGS="'--video-driver','GLES2'"
ADAPTER=godot-web.js
if [[ $SCENE == --discover ]]; then
  ACTOR=''
  BUTTON=${4:-}
else
  [[ $SCENE =~ ^res://[A-Za-z0-9_./\ -]+\.(tscn|scn)$ ]] || { echo 'Invalid scene path' >&2; exit 1; }
  BUTTON=${5:-}
  if [[ -z $BUTTON ]]; then ARGS+=",'$SCENE'"; fi
  ACTOR=${4:?Pass the player node path relative to the scene root}
  if [[ $ACTOR == --cruelty-squad ]]; then
    [[ -z $BUTTON ]] || { echo 'Cruelty Squad launches levels directly' >&2; exit 1; }
    ADAPTER=cruelty-web.js
    TITLE='Cruelty Squad'
  else
    [[ $ACTOR =~ ^[A-Za-z0-9_./\ -]+$ ]] || { echo 'Invalid player path' >&2; exit 1; }
  fi
fi
[[ $BUTTON =~ ^[A-Za-z0-9_./\ -]*$ ]] || { echo 'Invalid button path' >&2; exit 1; }
mkdir -p "$OUT" "$ROOT/.cache"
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
  -e "s/\$GODOT_PROJECT_NAME/$TITLE/g" \
  -e 's/\$GODOT_HEAD_INCLUDE//g' \
  -e 's/\$GODOT_URL/godot.js/g' \
  -e "s@\$GODOT_CONFIG@{executable:'godot', canvasResizePolicy:2, args:[$ARGS], fileSizes:{'godot.pck':$(wc -c < "$PACK"),'godot.wasm':$(wc -c < "$OUT/godot.wasm")}}@" \
  -e "/var engine = new Engine/r $ROOT/scripts/$ADAPTER" | \
  sed "s@__PLAYER_PATH__@$ACTOR@g;s@__START_BUTTON__@$BUTTON@g" > "$OUT/index.html"
