#!/usr/bin/env bash
set -euo pipefail
ROOT=$(cd "$(dirname "$0")/.." && pwd)
OUT="$ROOT/web/games/neverball"
mkdir -p "$OUT"
# Official deployed artifacts captured 2026-09-07. Fail closed if upstream replaces them.
# Keep the fetched files for offline reproducibility; these URLs are not immutable.
fetch() {
  local remote=$1 localname=$2 hash=$3
  if ! echo "$hash  $OUT/$localname" | sha256sum -c --status 2>/dev/null; then
    curl -fL --retry 3 "https://play.neverball.org/$remote" -o "$OUT/$localname"
  fi
  echo "$hash  $OUT/$localname" | sha256sum -c -
}
fetch neverball.js neverball.js 1b4756ebff78861eb61032de11b7abdb798662baff113b119e41f4915e2fd937
fetch neverball.wasm neverball.wasm 23a8b80b6165e253a309e10329c6909a181e9cd7f7433ba89a6fb4b0eb42bd67
fetch neverball.data neverball.data cae0448a435d44cc9a98cdb9dda24e1b8ac5c1f77299b8764d7cfd2c406351cd
fetch packages/set-easy-951b1c615e3134c1343fad9d5f99bee2.zip set-easy.zip a5710ab50cdf1b8efc8d16c71253a80c00cf67abcc1fe071b1a7c15824a79d21
