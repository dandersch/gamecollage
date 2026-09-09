#!/usr/bin/env bash
set -euo pipefail
ROOT=$(cd "$(dirname "$0")/.." && pwd)
SESSION=${BROWSER_SESSION:-collage-check}
agent-browser --session "$SESSION" open "${1:-http://localhost:8080}"
agent-browser --session "$SESSION" wait --fn '!document.querySelector("#start").disabled'
agent-browser --session "$SESSION" click '#start'
agent-browser --session "$SESSION" uncheck '#challenge-mode'
agent-browser --session "$SESSION" wait --fn '!Collage.snapshot().busy'
agent-browser --session "$SESSION" eval "$(cat "$ROOT/scripts/browser-check.js")"
