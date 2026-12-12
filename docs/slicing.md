# Building playable slices

Keep generated directories private. They contain your game data, including
compiled scripts. The repo contains only the tools. Use a separate output
directory for each scene, outside the input tree. For asset-free tests run
`python3 -B -m unittest discover -s scripts/slices` (Python 3.11+).

## Godot 3: observe file seeks, follow references, rebuild the pack

To record Cruelty Squad's first mission, run:

```sh
PACK='/path/to/Cruelty Squad/crueltysquad.pck'
TRACE=1 bash scripts/prepare-cruelty-squad.sh "$PACK" .cache/profile Level1
go run . -addr 127.0.0.1:8081 -dir .cache/profile
```

Open the local server in Chrome, play the scene, then use DevTools
`copy(JSON.stringify(packTrace()))` and paste into `.cache/run.json`.
The profile launcher records unique Godot seek offsets, the live scene name
and the source pack's SHA-256. `sceneState` reports physics ticks, player
position and health from the game. Stop this server before testing the slice.

```sh
OUT=.cache/slices/cruelty
mkdir -p "$OUT"
python3 scripts/slices/godot.py "$PACK" "$OUT/godot.pck" .cache/run.json \
  --boundary 'res://Levels/*.tscn' --boundary 'res://Cutscenes/*.tscn'
bash scripts/prepare-cruelty-squad.sh "$OUT/godot.pck" "$OUT" Level1
go run . -addr 127.0.0.1:8082 -dir "$OUT"
```

Pass additional trace files after the first to combine playthroughs of the
same scene. The extractor matches seeks to PCK directory offsets, then follows
literal `res://` references, including `.import` and `.remap` indirection.
The game manager lists the whole campaign. The two boundary globs keep only
observed scenes in those branches, without cutting off dependencies elsewhere.
`godot.pck.json` lists retained resources: `via: null` means an observed offset;
other entries name the first parent that brought them in. The new PCK has
its own directory and checksummed payloads. It doesn't fetch missing entries.

This is a conservative scene slice, not proof of minimality. Preloaded data
counts as touched even if never displayed. Compressed references and computed
paths can escape the scan. Check `sceneState` and the console while trying
different routes in the output. Transitions to omitted maps aren't supported.
The pack reader targets standalone format-1 Godot 3 exports. The browser
template, Steam shim and player observer are specific to this game build.
