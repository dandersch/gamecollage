# One-time startup saves

Presets are optional native save files served by the same Go server as the games.
There is no challenge format, reset button, upload API, or game-memory snapshot.
Place a compatible file at one of these paths, then reload the collage:

| Game | File in this repository | Native loading |
| --- | --- | --- |
| Doom | `web/presets/doom/doomsav0.dsg` | Inject `/presets/doomsav0.dsg`; launch with `-savedir /presets -loadgame 0` instead of `-warp` |
| Quake | `web/presets/quake/collage.sav` | Inject `/qwasm/id1/collage.sav` after IndexedDB restoration; launch with `+load collage` instead of `+map` |
| Diablo | `web/presets/diablo/spawn0.sv` | Include `spawn0.sv` in the worker's initial file map; attempt native menu continuation on first activation |

Create the directories as needed. These save files are ignored by Git, are not
uploaded by the game, and are never overwritten on the server. No rebuild or Go
restart is necessary. A missing file (HTTP 404) preserves normal fresh startup.
Other fetch errors and empty files are reported rather than silently ignored.
Only use trusted save files: native engines parse them, and these old formats
are not hardened against malicious input.

Doom and Quake attempt loading during iframe startup, before the collage becomes
ready. They then remain frozen until selected. F1 and challenge transitions do
not load the saves again; only a page reload starts another attempt. There may
be a few warm-up simulation frames before the lifecycle adapter freezes a game.

## Compatibility and Diablo's limitation

- **Doom:** use a vanilla/Chocolate Doom-compatible save for Doom 1.9 shareware
  and its episode-one maps. GZDoom saves, Doom II saves, and saves requiring
  different WADs are not interchangeable.
- **Quake:** use a version-5 original Quake save using the shareware episode and
  stock game logic. Other episodes/mods require assets we do not ship. This
  Qwasm build redirects writable game files to `/qwasm/id1`; injecting into
  `/id1` alone would not reach its native load command. The supplied preset wins
  over any older browser-persisted file with the same name.
- **Diablo:** use a save from the DiabloWeb **shareware** build containing a
  saved single-player warrior game, not just a created character. Retail
  `single_0.sv`, multiplayer characters, and modern DevilutionX formats are not
  assumed compatible merely by renaming them.

DiabloWeb has no public load-game export or init argument. Its menu labels are
rendered as pixels, not inspectable DOM/text. For this experiment the adapter
sends at most five Enter press/release pairs, 500 ms of active simulation time
apart: intro/title → Single Player → first/only hero → Load Game. It only does this
when `spawn0.sv` was supplied. Inactive time does not advance the sequence;
manual key/mouse-button input cancels it. It never retries on later visits.

This is **best-effort menu automation**, not a reliable state detector. A corrupt
save, character without a saved game, or unexpected screen may leave it in a
menu. Finish selection manually if needed. Loading was verified with a supplied
shareware save; this does not guarantee other saves or menu flows. A robust follow-up would
need a menu-state observer or a small native load entry point; blind repeated
keys are deliberately capped here.

## Diagnostics and verification

`Collage.snapshot().games` includes `preset`: `none` or `load-requested` for the
shooters, and a `{state, presses}` object for Diablo. `continue-requested` means
the five-key attempt finished, **not** that restoration was confirmed.
The console logs `[collage preset]` fetches and Quake file installation.

No compatible real save was bundled during this change; no gameplay was used
to create one. Tests cover missing/error responses, byte preservation, native
startup arguments, Quake restore ordering, and the bounded Diablo sequence.
An actual Qwasm browser probe with a deliberately invalid version header reached
`Loading game from /qwasm/id1/collage.sav...` and rejected version 999 instead of
the supported version 5. This verifies the native file/command path, not a save.
Subsequently supplied saves were verified in the browser for all three games.
The Diablo save exposed an extra startup confirmation: four presses stopped at
Load Game; five entered the saved world. Saves remain orb-local and Git-ignored.

```sh
node --test scripts/*.test.cjs
go test ./...
bash scripts/check-browser.sh   # fresh-start lifecycle regression (no presets)
```

Source references: [Doom savedir](https://github.com/cloudflare/doom-wasm/blob/master/src/m_config.c),
[Quake writable game directory](https://github.com/GMH-Code/Qwasm/blob/master/WinQuake/common.c),
[Diablo worker init](https://github.com/d07RiV/diabloweb/blob/master/src/api/game.worker.js),
and [Diablo menu workflow](https://github.com/d07RiV/devilution/blob/master/Source/ui/workflow.cpp).
