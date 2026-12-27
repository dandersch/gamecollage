"""Run Godot under the private desktop recorder."""
from pathlib import Path
import socket
import struct
import sys


def desktop(stack, source, prefix, trusted, images=None):
    from godot.capture import checkpoint, finished
    from recording import recorder

    channel, child = socket.socketpair(type=socket.SOCK_SEQPACKET)
    stack.enter_context(channel)
    with child:
        player, _, entry, worker, stage = stack.enter_context(checkpoint(source, prefix, trusted, record=child))
    exchange = recorder(stack, channel, player, images, len(prefix), 'WorkerThread 0', entry, worker,
                        game=stage['game'], stage=stage)

    def advance(key, index):
        page = exchange(index, struct.pack('<I', key))
        ended = finished(page, index)
        tag, _, size, count = struct.unpack_from('<4f', page, 4)
        words = 6 + 15*int(count) if tag == 1234567 else int(size)
        return page[4:4+words*4], ended

    return dict(game=stage['game'], stage=stage, ticks=5400, snapshot=dict(tick=0, dt=1/60)), advance


if __name__ == '__main__':
    sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
    from studio import main
    main()
