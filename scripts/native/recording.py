"""Lease read-only, frame-aligned desktop images to the local compiler."""
import os
from pathlib import Path
import signal
import socket
import struct

from sparse import parked_worker, SAVED


def recorder(stack, channel, player, images, start, worker_name, entry, worker, **metadata):
    if images is not None:
        stack.callback(images.clear)
    channel.settimeout(5)
    player.send_signal(signal.SIGCONT)

    def advance(index, data):
        if images is not None and (index == start or index % 120 == 0):
            # Freeze before input. The worker is asleep at this boundary;
            # its stack is copied by fork but its registers are not.
            r, w = os.pipe()
            stack.callback(os.close, w)
            with os.fdopen(r, 'rb'):
                socket.send_fds(channel, [b'C'], [r])
            pid, = struct.unpack('i', channel.recv(4))
            children = Path(f'/proc/{player.pid}/task/{player.pid}/children')
            if pid <= 0 or str(pid) not in children.read_text().split():
                raise ValueError('Could not freeze the recorded desktop')
            parked = worker
            if index != start:
                player.send_signal(signal.SIGSTOP)
                try:
                    os.waitpid(player.pid, os.WUNTRACED)
                    parked = parked_worker(player.pid, worker_name)
                finally:
                    player.send_signal(signal.SIGCONT)
            mem = stack.enter_context(open(f'/proc/{pid}/mem', 'rb'))
            images[index] = (w, mem.fileno(), dict(pid=pid, entry=entry, worker=parked, at=index, **metadata))
        channel.sendall(data)
        page = channel.recv(4096)
        if len(page) != 4096:
            raise ValueError(f'Incomplete desktop frame {index+1}')
        return page

    return advance


def restore(image, game, lead, observations, replay):
    # Only the studio supplies this descriptor and register file. Never
    # accept a process or a descriptor from the browser's input JSON.
    if not observations or image['game'] != game or not 0 <= image['at'] <= len(lead):
        raise ValueError('Expected a matching studio checkpoint and marked take')
    print(f"Restoring recorded frame {image['at']} for cut at {len(lead)}", flush=True)
    entry, worker = image['entry'], image['worker']
    gap = lead[image['at']:]
    initial = {}
    if gap:
        # Rebase on the mark without importing any executed blocks, read
        # masks or scratch stack from the fast-forward into the new clip.
        frame, mark = replay(image['fd'], entry, worker, gap)
        pose = image['stage']['frame']
        if mark is None or frame != struct.pack(f'<{len(pose)}f', *pose):
            raise ValueError('Desktop image diverged before the selected interval')
        active, parked, _, initial = mark
        worker.update(zip(SAVED, parked))
        regs = dict(zip(SAVED, active))
        entry = [entry[0], regs['fs'], regs['mxcsr']]
    return entry, worker, initial
