#!/usr/bin/env bash
set -euo pipefail
ROOT=$(cd "$(dirname "$0")/.." && pwd)
SESSION=${BROWSER_SESSION:-collage-check}
agent-browser --session "$SESSION" open "${1:-http://localhost:8080}"
agent-browser --session "$SESSION" wait --fn '!document.querySelector("#start").disabled'
agent-browser --session "$SESSION" click '#start'
agent-browser --session "$SESSION" uncheck '#challenge-mode'
agent-browser --session "$SESSION" wait --fn '!Collage.snapshot().busy'
agent-browser --session "$SESSION" eval 'Collage.activate("neverball")'
agent-browser --session "$SESSION" frame '#neverball'
agent-browser --session "$SESSION" click '#canvas'
agent-browser --session "$SESSION" press F1
agent-browser --session "$SESSION" frame main
agent-browser --session "$SESSION" wait --fn '!Collage.snapshot().busy'
agent-browser --session "$SESSION" eval "$(cat "$ROOT/scripts/browser-check.js")"
