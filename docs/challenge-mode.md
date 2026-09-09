# Challenge relay

Currently only Doom and Quake participate (10 tasks). Neverball is disabled in
the collage; its four rules and notes below are retained for later reuse.
Diablo remains a manual free-play detour. Destinations therefore alternate
between Doom and Quake, while objectives remain random.

Enter the collage and play the objective above the game. Challenge mode starts
checked. Clearing a task adds one to the session tally, logs its name and
destination, and immediately switches to a uniformly random **different** game
with a fresh task. Task selection is random without immediate repeats per game.
There is no game reset, inventory grant, save/load, or engine rebuild.

- **F1 / game buttons:** take a detour; unfinished tasks and progress survive.
  An automatic challenge arrival replaces that destination's unfinished task.
- **Redraw:** replace the current objective for free. Use it if the room is
  cleared, no suitable pickups remain, or you'd rather try something else.
- **Checkbox off:** free play, no observation or automatic switches; the strip
  disappears. Re-enabling draws fresh tasks. The tally survives until reload.
- **Death / new level:** shooter task progress resets, without awarding respawn
  health, ammo or armor as pickups. Retry normally using the game's controls.
  Neverball's bank task keeps collected coins across retries; streaks don't.
- **Info / log:** controls, build-verification status and existing switch timings.
  `ChallengeMode.snapshot()` exposes task state and the last 50 completion records.

## Objectives

| Game | Task | Goal |
| --- | --- | --- |
| Doom | Untouchable | 2 monster deaths without losing health or armor |
| Doom | Special delivery | Travel 1,200 map units without spending ammo |
| Doom | Pocket-sized power | Collect 4 counted bonus items |
| Doom | Behind the wallpaper | Discover a secret |
| Doom | Raid & resupply | Defeat a monster and collect 2 bonus items, either order |
| Quake | The floor is optional | 4 moving jumps, not ledge falls or swimming |
| Quake | Unscathed | 2 monster deaths without losing health or armor |
| Quake | Dress for the occasion | Gain 25 armor from pickups |
| Quake | Architectural curiosity | Discover a secret |
| Quake | Quartermaster | Collect 20 ammo across any ammo types |
| Neverball | Don't break the bank | 4 coin objects without failing |
| Neverball | Loose change | 6 coin objects across any number of attempts |
| Neverball | Bounce back | A solid impact, then 2 coin objects without failing |
| Neverball | Stick the landing | Reach the goal |

Quake doesn't draw a secret task when all secrets are found, or a two-kill task
when fewer than two monsters remain. Other feasibility isn't inferred from the
whole level: Redraw is the escape hatch. Neverball starts the same Easy level as
before; click to start/retry. Coin value doesn't multiply the pickup count.

## No-rebuild detection

`web/challenge-telemetry.js` separates game-specific observation from the pure
rules in `challenge-rules.js` and the host controller in `challenge-mode.js`.
The controller samples only the active game, every 50 ms, outside native call
stacks, and doesn't sample while host activation is in progress. It uses the
existing `Collage.activate` lifecycle, with the existing latency logging.

Doom and Quake WASM hashes are checked before any memory observations. A mismatch
disables challenge mode with a message; manual switching remains available.
Offsets are only for these exact local artifacts:

| Build | SHA-256 |
| --- | --- |
| Doom | `51f6677f5374dfb94fb630b9864a66e480a9fb1d23d24b5417d9a1d7c7d5c1db` |
| Qwasm | `8406a96dfcf23894cfa45fe004c572752a984177c3ca9b6c46f1f83ffebc4885` |

**Doom:** retained DWARF identifies `players` at `0xec220`. Player fields: health
`+0x28`, armor `+0x2c`, ammo `+0xa4`, kills/items/secrets `+0xd4/+0xd8/+0xdc`.
`gamestate=0xec1b4`, `gamemap=0xec1f0`, `leveltime=0xeef6c`, `paused=0xec6b0`,
`menuactive=0xed288`. Position comes from the existing lifecycle exports, converted
from 16.16 fixed point. A movement jump of 256+ units in a sample is discarded as
a discontinuity rather than courier progress.

**Quake:** stripped binary, no debug symbols or new exports. The contiguous
client stat block was found at `0x3304c` in active E1M1 memory using the initial
health/ammo signature, and validated against the HUD and actual moving jumps.
The client base is `0x33030`; offsets match
[Qwasm client_state_t](https://github.com/GMH-Code/Qwasm/blob/master/WinQuake/client.h)
and [STAT_* indices](https://github.com/GMH-Code/Qwasm/blob/master/WinQuake/quakedef.h).
Stats 0/4/6–9/11–14 supply health, armor, ammo, secret totals, monster totals,
secrets and kills. Velocity `+0x1e0`, pause `+0x218`, onground `+0x21c`, water
`+0x220`, intermission `+0x224`, time `+0x230`. Moving jumps require a ground→air
edge, positive vertical velocity above 80, horizontal speed above 40, and no water.

**Neverball:** wrap the already-existing `Neverball.audioPlay` JS callback;
observe names *before* decoding, while preserving original audio playback.
`snd/coin.ogg`, `goal.ogg`, `fall.ogg`, `time.ogg`, and the `bump*.ogg` family
(volume ≥0.25) supply ordered events. No audio recognition or WASM memory reads.
The source's `game_server.c` confirms the goal sound means entering an open goal,
not merely unlocking it. Events within the same sample retain their order, so
coins collected before a bounce cannot satisfy the bounce combo.

## Limitations and checks

This is a playful local experiment, not anti-cheat or a universal event API.
Shooter counters include qualifying monster deaths caused by other monsters,
not necessarily player kills. Doom's item counter excludes ordinary medkits and
ammo; it counts the bonus/treasure category. Neverball's coin sound can also be
used for size-changing items in other packs, so this classification is intended
for the included Easy level. Native retries can let you recollect its coins.

Polling can miss a very brief transition, or net together damage/healing or
shooting/pickups within 50 ms. Heavy browser throttling can miss a jump. This is
not frame-perfect scoring. Native pauses don't accumulate timer-based rewards
(there are no wall-clock survival tasks). Modifying a build requires revalidating
its memory layout, not simply substituting its hash. Original console observers
should be removed or the page reloaded before using Challenge mode.

Verification commands (from repository root):

```sh
node --test scripts/challenges.test.cjs
go test ./...
go vet ./...
BROWSER_SESSION=collage-check scripts/check-browser.sh
```

Rules/controller tests cover all task types, event order, reset boundaries,
random selection, cancellation, and manual-switch preservation. The browser
regression disables challenge mode to test manual F1 deterministically. Live
gameplay also verified completion and automatic switching for Doom's courier,
Quake's four moving jumps, and Neverball's bounce-then-two-coins combo without
editing game memory. Neverball's rendering resolution was reduced in the test
browser only to make software-rendered gameplay practical in the orb.
