# Portable challenge evaluation alongside unchanged game builds

Design notes from the discussion following Diablo integration. This is a
proposed direction, not an implemented file format or a claim that Diablo's
gameplay fields have been located.

## Goal

Support challenges across many existing games without maintaining a custom
native build for every game. Distribute a small challenge package alongside the
original browser build: a build-specific observation profile and challenge
definitions, evaluated by a common host.

Focus initially on WASM builds. WASM provides bounded linear memory and common
ways to read typed values, but does not standardize gameplay state, event
semantics, simulation scheduling, or pause behavior. A compiled binary usually
does not retain names such as `enemies_killed`; discovering their locations is
still game-specific investigation. This resembles memory-based achievement
systems used with emulators.

## Separate observation, rules, and switching

1. **Original game build:** unchanged WASM, launcher and assets.
2. **Runtime adapter:** obtains the appropriate memory or callback interface,
   samples at a suitable boundary, and handles lifecycle control. It may run
   inside a worker rather than the host page.
3. **Build profile:** maps typed locations and existing callbacks to named
   observations, with build identity, validity checks and reset boundaries.
4. **Challenge definitions:** express objectives using those names, not raw
   addresses. Keep presentation text and rule parameters with the definitions.
5. **Common evaluator and host:** track progress, select challenges and switch
   games through the existing lifecycle API.

Changing a game binary should ideally require revalidating its profile, not
rewriting every challenge. The observation names must also have documented
meanings; a common name alone does not guarantee equivalent behavior across games.

Our Doom and Quake detectors already resemble profiles encoded as JavaScript.
Neverball supplies useful ordered events through existing audio callbacks.
Preserve that option: memory inspection should not replace a better existing
event interface merely to make every game look identical.

## Start with a small declarative format

JSON is a reasonable first format. The following is illustrative, not a final
schema. It uses the existing verified Doom address; it is not sufficient for
production evaluation without gameplay and reset guards.

```json
{
  "build": {
    "wasmSha256": "51f6677f5374dfb94fb630b9864a66e480a9fb1d23d24b5417d9a1d7c7d5c1db"
  },
  "signals": {
    "monstersKilled": {
      "memory": 0,
      "address": "0xec2f4",
      "type": "i32le"
    }
  },
  "challenges": [
    {
      "id": "three-monsters",
      "title": "Defeat three monsters",
      "progress": {
        "signal": "monstersKilled",
        "operation": "increaseSinceStart",
        "target": 3
      }
    }
  ]
}
```

Capabilities to introduce as real games require them:

- **Build identity:** verify the selected WASM and any other artifacts relevant
  to the profile. Unknown builds must disable observation rather than read
  plausible-looking values at incorrect addresses.
- **Typed locations:** fixed addresses first; then structure offsets, pointer
  chains, indexed arrays and scaling where needed. Validate bounds and pointers;
  account for WASM memory growth by refreshing views of the memory buffer.
- **Validity:** establish that gameplay and the intended player are active.
  Loading screens, menus and uninitialized player data must not award progress.
- **Reset boundaries:** distinguish assignment, death, a new level, a new game
  and a loaded save from genuine increases in counters or resources.
- **Stateful rules:** increases from a baseline, thresholds, ordered events,
  conjunctions, failure/reset conditions, and durations measured in active
  simulation time rather than wall-clock time.

Avoid arbitrary JavaScript expressions as the default rule format. A small set
of explicit operations is easier to validate, test and explain. Do not design a
large general-purpose language before a second game demonstrates the need.

## Correct meanings matter as much as correct addresses

- A gold increase measures net gold gained; it does not necessarily count gold
  pickups. Spending and collecting within one sample can cancel out.
- A monster-death counter may count deaths caused by other monsters or hazards,
  and may exclude particular enemy types. It is not automatically player kills.
- A transient value can change and revert between observations. Sampling faster
  reduces this risk but does not turn snapshots into a lossless event stream.
- A new life or loaded save can raise health, ammo or gold without earning them.
- Combo evaluation must preserve event order. A coin before a bounce cannot
  satisfy a bounce-then-coin objective.

Descriptions should match the evidence the detector actually provides. Prefer
an honestly named resource/XP objective over an unreliable approximation of a
specific kill or pickup event. Profile verification must test contradictory
cases and boundaries, not just find one address matching the current HUD.

## Revised Diablo approach: inspect memory before rebuilding

The earlier suggestion of a "native telemetry export plus worker messages"
meant adding a C/C++ function returning gameplay values, exposing that function
to JavaScript when rebuilding WASM, then forwarding its result from the worker
with `postMessage`. This remains a useful fallback, but requires a modified
native build and is not the preferred first experiment for the broader goal.

The downloaded Diablo shareware WASM imports its linear memory as `env.memory`.
Its generated launcher creates that memory in JavaScript before instantiation.
The existing worker wrapper can therefore be extended to capture the imported
memory reference while leaving the original WASM unchanged. There is no
`.debug_info` section in this binary, and the current public interface does not
expose live health, XP, gold or kill getters.

Proposed sequence:

1. Capture the correct memory reference during instantiation in the worker,
   matched to the verified binary. Preserve the original instantiation behavior.
2. Use the available Diablo source as a guide to structures and semantics,
   without modifying or recompiling it. Locate candidate fields in the shipped
   artifact rather than assuming source structure declarations reveal addresses.
3. Start with a minimal set: gameplay state, current player, health, XP, gold,
   and dungeon level. Account for player indexing and indirect pointers.
4. Read after a completed simulation update in the worker and publish a small
   observation message. Do not copy the whole heap to the host every frame.
5. Verify observations through actual combat, pickups, deaths, menus and level
   transitions, including counter resets and changes that must not count.
6. Save verified locations, types, guards and semantics in the build profile.
7. Add a few matching challenges: gain XP, increase carried gold, or reach a
   deeper dungeon floor. Investigate exact kill/item events separately.

Capturing memory appears straightforward for this build. Discovering and
validating the gameplay layout remains the uncertain work; those addresses
have not been established. Worker messaging is still appropriate with this
approach: it transports observations and does not imply a native-code change.

## Limits of generality

The target is one evaluator, reusable WASM observation machinery, and small
per-build profiles—not a guarantee of zero integration code per game.

Locating a module or worker, selecting a safe sampling boundary, freezing clocks
and simulation, and isolating input/audio still need compatible runtime adapters.
Threaded WASM needs additional care: another thread may write memory during a
read, so "after one callback" is not necessarily a consistent snapshot. Multiple
memories/modules also need explicit identification. Same-origin access and a
cooperative launcher remain assumptions of this prototype.

Profiles and runtime wrappers can be shipped next to the original game build;
they need not be compiled into it. Existing callbacks can supply ordered events
where memory snapshots are insufficient. A native telemetry patch remains a
fallback when reliable observations cannot practically be obtained otherwise.

## Smallest useful next proof

Keep Diablo's binary unchanged, discover a minimal memory profile, and migrate
one existing Doom challenge to the same declarative format and evaluator.
Verify that both games work without game-specific branches in that evaluator,
that wrong builds fail closed, and that menus/resets do not manufacture progress.

This tests the separation across two different runtimes before expanding the
format into a larger challenge language. Current implementation and integration
details remain in [challenge mode](challenge-mode.md),
[Diablo integration](diablo.md), and [event-trigger investigation](event-triggers.md).
