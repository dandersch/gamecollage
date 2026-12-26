"""Run Godot under the private desktop recorder."""
import os
from pathlib import Path
import select
import signal
import struct
import sys


def desktop(stack, source, prefix, trusted):
    from godot.capture import checkpoint, finished

    player, *_, stage = stack.enter_context(checkpoint(source, prefix, trusted))
    player.send_signal(signal.SIGCONT)

    def advance(key, index):
        player.stdin.write(struct.pack('<I', key))
        player.stdin.flush()
        if not select.select([player.stdout], [], [], 5)[0]:
            raise TimeoutError('Desktop frame')
        page = os.read(player.stdout.fileno(), 4096)
        if len(page) != 4096:
            raise ValueError('Incomplete desktop frame')
        ended = finished(page, index)
        tag, _, size, count = struct.unpack_from('<4f', page, 4)
        words = 6 + 15*int(count) if tag == 1234567 else int(size)
        return page[4:4+words*4], ended

    return dict(game=stage['game'], stage=stage, ticks=5400, snapshot=dict(tick=0, dt=1/60)), advance


if __name__ == '__main__':
    sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
    from studio import main
    main()
