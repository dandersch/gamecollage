"""Select a half-open interval of desktop inputs before tracing starts."""
import json
from pathlib import Path
import random


def select(window, game, routes):
    name, start, end = window
    start, end = int(start), int(end)
    observations = None
    moves = []
    if name in routes:
        keys = routes[name]
    elif name.endswith('.json'):
        recording = json.loads(Path(name).read_bytes())
        if recording['game'] != game:
            raise ValueError(f'Expected a {game} recording')
        keys = recording['keys']
        if (start, end) == (recording.get('from'), recording.get('to')):
            observations = recording.get('observations')
        for move in recording.get('moves', []):
            if not observations or (move.get('game'), move.get('origin'), move.get('recording')) != (game, start, observations):
                raise ValueError('Missed move belongs to a different recording or interval')
            route = move.get('keys')
            if not isinstance(route, list) or not 0 < len(route) <= end-start:
                raise ValueError('Missed move outside the selected interval')
            validate(game, route)
            if route not in moves:
                moves.append(route)
    else:
        raise ValueError(f'Choose a recording file or one of: {", ".join(routes)}')
    if not isinstance(keys, list) or not 0 <= start < end <= min(len(keys), 5400):
        raise ValueError('Select a nonempty interval inside the recording (maximum 5400 frames)')
    validate(game, keys[:end])
    return keys[:start], keys[start:end], observations, moves


def validate(game, keys):
    allowed = {'blaster': 0xffffff7f, 'native': 15, 'bowling': 3, 'rocket': 4}.get(game, 31)
    if game.startswith('world-'):
        allowed = 0xffffff3f
    if any(type(key) is not int or key & ~allowed for key in keys):
        raise ValueError(f'Invalid {game} input')


def preroll(root, count):
    data = (root / 'prefix-frames.bin').read_bytes()
    if len(data) != count * 4096:
        raise ValueError('Incomplete desktop lead-in')
    for at in range(0, len(data), 4096):
        yield data[at:at+4096]


def branches(game, demo, quick=False, *, action=True, moves=()):
    # Probe from the new checkpoint, including switches partway through
    # the clip. Do not carry over opening-only probes or training states.
    buttons = {'bowling': [0, 1, 2], 'rocket': [0, 4]}.get(game, [0, 1, 2, 4, 5, 6, 8, 9, 10])
    if action and game not in ('native', 'bowling', 'rocket'):
        if game.startswith('unity-'):
            buttons += [k | 16 for k in buttons]
        else:
            buttons.extend([16, 17, 18, 20, 24])
    if game == 'blaster':
        buttons.extend([32, 36, 48, 64, 96])
    elif game.startswith('world-'):
        buttons.extend([36, 52, 4 | (12 << 8), 4 | (4084 << 8)])
    ticks = len(demo)
    seeds = {'clip': demo}
    for i, route in enumerate(moves):
        if not action and any(k & 16 for k in route):
            raise ValueError('No action button detected in this game')
        # Re-execute the exact input on x86, including the missed tick.
        # The player never supplies observations or guest memory.
        seeds[f'move-{i}'] = route
    for key in buttons:
        seeds[f'hold-{key}'] = [key] * min(90, ticks)
    checks = []
    for at in range(0, ticks, 90 if quick else 30):
        # A change can matter long after releasing the key. Include the
        # end of short clips even when taking over from the very start.
        span = min(120 if quick else 300, ticks-at)
        for key in buttons:
            checks.append(demo[:at] + [key] * span)
            checks.append(demo[:at] + [key] + demo[at+1:at+span])
    if quick:
        # Keep long opening holds even when cutting the takeover budget.
        checks.extend([key] * min(300, ticks) for key in (1, 2, 4, 8) if key in buttons)
    if game.startswith('unity-'):
        # Contact can hit a different physics buffer one tick later. Sweep
        # the first second, allowing a key-up between opposite directions.
        opposite = {1: 2, 2: 1, 4: 8, 8: 4}
        for at, key in enumerate(demo[:50], 1):
            reverse = opposite.get(key & 15)
            if reverse and at < ticks:
                span = min(180, ticks-at)
                checks.append(demo[:at] + [reverse] * span)
                if not quick and span > 1:
                    checks.append(demo[:at] + [0] + [reverse] * (span-1))
    rng = random.Random(135)
    # Even on identical code paths, different contacts can read different
    # elements of the simulation's data structures. Keep the short probes
    # and sample longer holds when a quick preview can outlast them.
    brief, total = 192, 960
    if quick:
        brief = 24
        total = 96 if ticks > 180 else brief
    for i in range(total):
        sustained = i >= brief
        branch = i % 3 if sustained else i % 2
        keys = demo[:rng.randrange(ticks)] if branch else []
        end = min(ticks, len(keys) + (180 if quick and not sustained else 300))
        while len(keys) < end:
            key = rng.choice(buttons)
            if (game == 'blaster' or game.startswith('world-')) and i % 3:
                key |= (rng.randint(-50, 50) & 4095) << 8 | (rng.randint(-25, 25) & 4095) << 20
            if sustained:
                keys.append(key)
                held = key if game.startswith('unity-') else key & ~(16 | 64)
                keys.extend([held] * rng.randint(2, 47))
            else:
                keys.extend([key] * rng.randint(1, 4 if i % 4 == 0 else 35))
        checks.append(keys[:end])
    return seeds, [list(k) for k in dict.fromkeys(map(tuple, checks))]
