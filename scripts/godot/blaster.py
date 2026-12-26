"""Record mouse and button routes against the running FPS pack."""
import math
import random
import signal
import struct

from capture import checkpoint

FORWARD, JUMP, SHOOT, SWITCH = 4, 16, 32, 64


def mouse(x, y):
    return (x & 4095) << 8 | (y & 4095) << 20


def tour(source):
    # Produce an input tape on a separate desktop launch. Only the tape,
    # never this controller or a list of hits, goes into the browser.
    with checkpoint(source) as (player, _, _, _, stage):
        player.send_signal(signal.SIGCONT)
        frame = stage['frame']
        keys = []
        # Turn interval and landing point (world X/Z). Visit the other
        # platforms before the last two drones to exercise late takeovers.
        jumps = [(325, 480, 0, 0), (480, 645, -2, -6), (645, 810, 0, 0),
                 (810, 975, -6, 2.5), (975, 1130, 0, 0), (1130, 1295, 5, 5),
                 (1370, 1530, 7, -2), (1530, 1749, 12, -5)]
        for i in range(1800):
            key = 0
            if 4 <= i < 24:
                key = mouse(-18-i%2, -8 if i < 17 else -9)
            if 36 <= i < 57:
                key = SHOOT
            if 70 <= i < 100:
                key = mouse(-30, 4)
            if 100 <= i < 180:
                key = FORWARD
            if i in (119, 143):
                key |= JUMP
            if i >= 195:
                # Each drone has four live mesh poses, torso first.
                target = 1 if i < 325 else 2 if i < 1370 else 3
                at = 39 + 48*target + 9
                tx, ty, tz = frame[at:at+3]
                x, y, z, pitch, yaw = frame[9:14]
                walk = next((p for p in jumps if p[0] <= i < p[1]), None)
                if walk:
                    turn_at, _, tx, tz = walk
                    start, end = (395, 454) if turn_at == 325 else (turn_at+52, turn_at+141)
                    ty = y - (.8 if turn_at == 325 else 1.4)
                    if start <= i < end:
                        key |= FORWARD
                    if i in (start+6, start+31):
                        key |= JUMP
                distance = math.hypot(tx-x, tz-z)
                if (walk and distance > (1.15 if i < 480 else 1.25)) or (not walk and frame[15+3*target] > 0):
                    turn = math.remainder(yaw - math.atan2(x-tx, z-tz), math.tau)
                    tilt = pitch - math.atan2(ty-y, distance)
                    dx, dy = [min(40, max(-40, round(d * stage['sensitivity']))) for d in (turn, tilt)]
                    key |= mouse(dx, dy)
                    if not walk and i >= (0, 220, 1310, 1764)[target] and max(abs(dx), abs(dy)) < 40:
                        key |= SHOOT
                elif walk:
                    key = 0
            if i in (95, 350, 616, 743, 876, 1073):
                key |= SWITCH
            keys.append(key)
            player.stdin.write(struct.pack('<I', key))
            player.stdin.flush()
            frame = struct.unpack_from('<231f', player.stdout.read(4096), 4)
            if frame[3] <= 0 or frame[10] < -5:
                break
            if all(h < 0 for h in frame[15:27:3]):
                return keys
    raise ValueError('Desktop tour could not reach all four drones')


def probes(seed, count):
    rng = random.Random(seed)
    for j in range(count):
        keys = []
        while len(keys) < 240:
            key = rng.choice((0, 1, 2, 4, 5, 6, 8, 9, 10))
            if j % 4 == 0:
                key = 0
            if j % 5 and rng.random() < .7:
                key |= SHOOT
            if rng.random() < .3:
                key |= SWITCH
            if rng.random() < .55:
                key |= JUMP
            dx, dy = rng.randint(-50, 50), rng.randint(-25, 25)
            for _ in range(rng.randint(1, 50)):
                keys.append(key | (mouse(dx, dy) if j % 3 else 0))
                key &= ~(SWITCH | JUMP)
        yield keys[:240]


def routes(demo, quick):
    seeds = {'tour': demo, 'coast': [0]*180, 'edge': [4]*120,
             'ambush': demo[:196] + [0]*300,
             'duel': [mouse(-370, -167)] + [0]*15 + [32]*19 + [0]*55,
             'return-fire': [mouse(-230, -80)] + [0]*15 + [20]*73 + [0]*40,
             'burst': [64] + [0]*20 + [32]*95, 'recoil': [32]*160}
    seeds.update({f'spin{i}': route[:145] for i, route in enumerate(probes(77, 10))})
    checks = list(probes(2026, 24 if quick else 216))
    # Aim just inside and outside the first drone's collision shape.
    for x in range(-470, -239, 45 if quick else 15):
        for y in (-231, -171, -117):
            checks.append([mouse(x, y)] + [0]*4 + [SHOOT]*110)
    for at in range(30, len(demo), 180 if quick else 45):
        for key in (0, FORWARD, JUMP, SHOOT, SWITCH, 1, 2, 8, FORWARD | SHOOT | JUMP):
            checks.append(demo[:at] + [key] + [key & ~SWITCH]*min(119, 1799-at))
    return seeds, checks
