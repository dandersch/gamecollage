#!/usr/bin/env bash
set -euo pipefail
ROOT=$(cd "$(dirname "$0")/../.." && pwd)
URL=${1:-http://127.0.0.1:8080}
export AGENT_BROWSER_DEFAULT_TIMEOUT=150000
ab() { agent-browser --session "slice-check-$$" "$@"; }
trap 'ab close >/dev/null || true' EXIT
ab open about:blank
ab set viewport 640 425 2
for pair in after-hours orientation; do
  ab open "${URL%/}/?play=$pair"
  ab wait --fn 'window.Collage && !document.querySelector("#start").disabled'
  ab eval 'if (document.querySelector("#start").textContent.includes("again")) throw Error(document.body.innerText)'
  ab click '#start'
  ab wait --fn 'Collage.snapshot().current && !Collage.snapshot().busy'
  ab eval "$(cat "$ROOT/scripts/slices/check.js")"
  ab wait --fn 'window.result !== undefined'
  ab eval 'if (result.error) throw Error(result.error); result'
done
