"""Find persistent float transforms by predicting draws from pre-render memory."""
from collections import defaultdict
from contextlib import closing
import errno
import json
import math
import os
from pathlib import Path
import signal
import struct
import subprocess

import camera


# Indices into a column-major GL mat4 in order of increasing CPU address.
# A translation alone is only evidence for a draw with a constant basis.
LAYOUTS = {
    'mat4': tuple(range(16)),
    'rows4': (0, 4, 8, 12, 1, 5, 9, 13, 2, 6, 10, 14),
    'columns3': (0, 1, 2, 4, 5, 6, 8, 9, 10, 12, 13, 14),
    'rows3+xyz': (0, 4, 8, 1, 5, 9, 2, 6, 10, 12, 13, 14),
    'xyz': (12, 13, 14),
}


def matrices(draw):
    for name, m in draw[7].items():
        if len(m) != 16 or m[3::4] != [0, 0, 0, 1] or not all(isinstance(x, (float, int)) for x in m):
            continue
        if any(not math.hypot(*m[i:i+3]) for i in (0, 4, 8)):
            continue
        # The recorder prints nine significant digits. Round trip to f32
        # before comparing, so a decimal approximation is never a match.
        yield name, struct.unpack('<16f', struct.pack('<16f', *m))


def resident(pid, fd):
    # Do not fault in reserved arenas or scan files and the main stack.
    # Only one sample lives in the author process. Never dump it to disk.
    proc = Path(f'/proc/{pid}')
    page = os.sysconf('SC_PAGE_SIZE')
    total = 0
    with (proc / 'pagemap').open('rb') as pages:
        for line in (proc / 'maps').read_text().splitlines():
            region, mode, _, _, _, *name = line.split()
            if mode != 'rw-p' or name and name != ['[heap]'] and not name[0].startswith('[anon:'):
                continue
            start, end = (int(x, 16) for x in region.split('-'))
            pages.seek(start // page * 8)
            first = None
            for at in range(start, end + page, page):
                if at < end and pages.read(8)[7] & 128:
                    if first is None:
                        first = at
                    total += page
                    if total > 512 << 20:
                        raise ValueError('Pose discovery needs a smaller working set (512 MiB limit)')
                elif first is not None:
                    yield first, os.pread(fd, at-first, first)
                    first = None


def locate(memory, targets):
    for matrix in targets:
        for layout, indices in LAYOUTS.items():
            if layout == 'xyz' and not any(matrix[12:15]):
                continue
            pattern = struct.pack(f'<{len(indices)}f', *(matrix[j] for j in indices))
            for base, data in memory:
                pos = data.find(pattern)
                while pos >= 0:
                    if not pos % 4:
                        yield base + pos, layout, matrix
                    pos = data.find(pattern, pos+1)


def submissions(env):
    # The recorder flushes both streams at each end marker. Stop reading
    # there so a paused player can append the next sample later.
    with open(env['TRACE_GPU_COMMANDS']) as stream, open(env['TRACE_GPU_BYTES'], 'rb') as binary:
        def read(ref):
            offset, size = ref['blob']
            return os.pread(binary.fileno(), size, offset)

        for line in stream:
            cmd = json.loads(line)
            if cmd[0] == 'begin':
                number, commands = cmd[1], []
            elif cmd[0] in ('state', 'draw'):
                commands.append(cmd)
            elif cmd[0] == 'end':
                models = {m for c in commands if c[0] == 'draw' for _, m in matrices(c)}
                yield number, models, camera.discover(commands, cmd[2], cmd[3], read)


def sample(command, env, selected):
    # At the third stop the first two submissions have been flushed. Find
    # newly seen poses in the *second* pre-render snapshot. For subsequent
    # frames read only those candidates, before seeing the new GPU values.
    history = {}
    with closing(submissions(env)) as frames, subprocess.Popen(command, env=dict(env, TRACE_GPU_POSES=str(os.getpid()))) as child:
        try:
            for i, number in enumerate(selected):
                _, status = os.waitpid(child.pid, os.WUNTRACED)
                if not os.WIFSTOPPED(status):
                    child.returncode = os.waitstatus_to_exitcode(status)
                    raise ValueError(f'Player exited before pose sample {number}: {child.returncode}')
                if os.WSTOPSIG(status) != signal.SIGSTOP:
                    raise ValueError('Unexpected player stop')
                with open(f'/proc/{child.pid}/mem', 'rb') as mem:
                    fd = mem.fileno()
                    if i == 1:
                        memory = list(resident(child.pid, fd))
                    if i == 2:
                        first, still, opening = next(frames)
                        second, current, view = next(frames)
                        if [first, second] != selected[:2]:
                            raise ValueError('Unexpected pose sample boundary')
                        targets = current - still
                        if opening and view and opening != view:
                            targets.add(view['matrix'])
                        history = {k: [k[2]] for k in locate(memory, targets)}
                        del memory
                    for key, track in list(history.items()):
                        addr, layout, initial = key
                        indices = LAYOUTS[layout]
                        size = len(indices)*4
                        try:
                            data = os.pread(fd, size, addr)
                        except OSError as error:
                            if error.errno != errno.EIO:
                                raise
                            data = b''
                        if len(data) != size:
                            del history[key]
                            continue
                        m = list(initial)
                        for j, x in zip(indices, struct.unpack(f'<{len(indices)}f', data)):
                            m[j] = x
                        track.append(tuple(m))
                child.send_signal(signal.SIGCONT)
            if child.wait():
                raise subprocess.CalledProcessError(child.returncode, command)
            views = [opening, view, *(v for _, _, v in frames)]
        finally:
            if child.returncode is None:
                child.kill()
    return history, views


def correlate(frames, history, views):
    # Match geometry, not draw order. A single mesh may be drawn several
    # times, with different shaders for depth, shadows and final color.
    samples = []
    for frame in frames[1:]:
        draws = defaultdict(lambda: defaultdict(list))
        for i, cmd in enumerate(c for c in frame['commands'] if c[0] == 'draw'):
            mesh = json.dumps(cmd[2:7])
            for name, m in matrices(cmd):
                draws[m][name, mesh].append(i)
        samples.append(draws)
    groups = defaultdict(list)
    for (addr, layout, _), track in history.items():
        groups[tuple(track)].append(dict(address=hex(addr), layout=layout))
    tracks = []
    rejected = 0
    for track, sources in groups.items():
        if len(set(track[:-1])) < 3:
            continue
        keys = set.intersection(*(set(s.get(m, {})) for s, m in zip(samples[:-1], track[:-1])))
        if not keys:
            continue
        # The last sample is blind. A stale copy or returning to a pose
        # used during training isn't evidence of a fresh prediction.
        if track[-1] in track[:-1] or not keys.issubset(samples[-1].get(track[-1], {})):
            rejected += 1
            continue
        bindings = [dict(uniform=name, draws=[s[m][name, mesh] for s, m in zip(samples, track)])
                    for name, mesh in sorted(keys)]
        tracks.append(dict(sources=sources, bindings=bindings))
    result = dict(frames=[f['number'] for f in frames[1:]], rejected=rejected, tracks=tracks)
    if len(views) == len(frames) and all(views):
        path = tuple(view['matrix'] for view in views[1:])
        sources = groups.get(path, []) if len(set(path[:-1])) >= 3 and path[-1] not in path[:-1] else []
        result['camera'] = dict(samples=views, sources=sources)
    return result
