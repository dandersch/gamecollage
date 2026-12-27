"""Capture a running Linux Godot player without importing the project."""
from contextlib import contextmanager
from hashlib import sha256
import json
import os
from pathlib import Path
import signal
import struct
import subprocess
import sys
from tempfile import TemporaryDirectory
import time
from zipfile import ZipFile

SRC = Path(__file__).resolve().parent
OUT = SRC.parents[1] / '.cache/godot4'
sys.path.insert(0, str(SRC.parent / 'native'))
from sparse import Trace, parked_worker, reader
from window import preroll

ENGINE = 'Godot_v4.7.1-stable_linux.x86_64'
PACK_SHA256 = '237776e11713d4b4c18ffef48e4d0d3ce291be4382f5279b440d54749e98452b'


def fetch(path, url, digest):
    if not path.exists():
        subprocess.run(['curl', '-fsSL', '--retry', '2', url, '-o', path], check=True)
    if sha256(path.read_bytes()).hexdigest() != digest:
        raise ValueError(f'Unexpected build: {path}')
    return path


def engine(root, local):
    if local.is_file():
        binary = local.read_bytes()
        if sha256(binary).hexdigest() != '32f8d7596c4b41185512b1c49d69f2da3be018fd784a53e349fa92a98a97bcde':
            raise ValueError(f'Unexpected engine build: {local}')
        (root / ENGINE).write_bytes(binary)
    else:
        archive = fetch(OUT / 'linux.zip', f'https://github.com/godotengine/godot-builds/releases/download/4.7.1-stable/{ENGINE}.zip',
                        'c7ff14fd28472c8d4f193043de30278dcf7e5241a1dcf7566b02e27addaa33ba')
        with ZipFile(archive) as z:
            z.extract(ENGINE, root)
    (root / ENGINE).chmod(0o700)
    return root / ENGINE


def identify(data, trusted=()):
    digest = sha256(data).hexdigest()
    if digest == PACK_SHA256:
        return 'squash'
    # A clean Godot import assigns new resource IDs to embedded meshes.
    # Trust the digest recorded by our pinned export, never a sidecar
    # supplied alongside a third-party installation.
    for name in ('blaster', 'racing', 'platformer'):
        pin = OUT / f'{name}.sha256'
        if pin.exists() and digest == pin.read_text().strip():
            return name
    if digest in trusted:
        return f'world-{digest}'
    raise ValueError('Unrecognized PCK. Only for trusted games, pass --trust-pck with the exact SHA-256 digest. '
                     'A pack runs code with your account permissions.')


def finished(page, index):
    tag, tick, _, count, _, _, first, _, _, _, height = struct.unpack_from('<11f', page, 4)
    if tag not in (1234567, 1234568, 1234569) or tick != (36 + index) * (2 if tag == 1234567 else 1):
        raise ValueError(f'Missing observation at frame {index}')
    if tag == 1234569:
        return bool(struct.unpack_from('<f', page, 36)[0])
    if tag == 1234568:
        return count <= 0 or height < -5 or all(h < 0 for h in struct.unpack_from('<10f', page, 64)[::3])
    return not count or first


@contextmanager
def checkpoint(source=None, prefix=(), trusted=(), *, gpu=None, record=None):
    OUT.mkdir(mode=0o700, parents=True, exist_ok=True)
    pack = source or fetch(OUT / 'squash.pck',
                           'https://godotengine.github.io/godot-demo-projects/3d/squash_the_creeps/index.pck', PACK_SHA256)
    with TemporaryDirectory(dir=OUT) as tmp:
        root = Path(tmp)
        data = pack.read_bytes()
        game = identify(data, trusted)
        if prefix:
            (root / 'prefix.bin').write_bytes(struct.pack(f'<{len(prefix)}I', *prefix))
        observer = SRC / {'blaster': 'blaster.gd', 'squash': 'observe.gd'}.get(game, 'world.gd')
        (root / 'game.pck').write_bytes(data)
        engine(root, pack.with_name(ENGINE))
        (root / 'override.cfg').write_text('[threading]\nworker_pool/max_threads=1\n')
        shim = root / 'checkpoint.so'
        x11 = game.startswith('world-')
        flags = ['-DCAPTURE_X11'] if x11 else []
        subprocess.run(['gcc', '-O2', '-Wall', '-fno-builtin', '-fPIC', '-shared', *flags, SRC / 'checkpoint.c',
                        '-o', shim, '-ldl'], check=True)
        # Resolve PLT entries before the cut and select portable libc/libm paths.
        env = dict(PATH='/usr/bin:/bin', HOME=root, LD_PRELOAD=shim, LD_BIND_NOW='1',
                   GLIBC_TUNABLES='glibc.cpu.hwcaps=-AVX512F,-AVX512VL,-AVX2,-AVX,-ERMS,-SSSE3,'
                                  '-AVX_Fast_Unaligned_Load,-SSE4_2,-FMA,-FMA4,-SSE4_1')
        if gpu:
            if observer.name != 'world.gd':
                raise ValueError('GPU binding requires the world observer')
            env['CUT_GPU'] = gpu
        display = ['--headless']
        if x11:
            if 'DISPLAY' not in os.environ:
                raise ValueError('Run the capture under xvfb-run -a to support mouse input')
            # The virtual display has no desktop session. Don't autostart
            # a bus or accessibility helpers with the game's preload shim.
            env.update(DISPLAY=os.environ['DISPLAY'], GSETTINGS_BACKEND='memory',
                       DBUS_SESSION_BUS_ADDRESS='disabled:', NO_AT_BRIDGE='1')
            if 'XAUTHORITY' in os.environ:
                env['XAUTHORITY'] = os.environ['XAUTHORITY']
            display = ['--display-driver', 'x11', '--rendering-driver', 'dummy', '--audio-driver', 'Dummy',
                       '--accessibility-driver', 'dummy', '--disable-render-loop']
        cmd = [root / ENGINE, '--quiet', *display, '--fixed-fps', '60', '--single-threaded-scene',
               '--main-pack', root / 'game.pck', '--script', observer]
        if record:
            env['CUT_RECORD'] = '1'
        with subprocess.Popen(cmd, cwd=root, env=env, stdin=record or subprocess.PIPE,
                              stdout=subprocess.DEVNULL if record else subprocess.PIPE) as player:
            try:
                deadline = time.monotonic() + 15
                while time.monotonic() < deadline:
                    pid, status = os.waitpid(player.pid, os.WNOHANG | os.WUNTRACED)
                    if os.WIFSTOPPED(status):
                        break
                    if pid:
                        raise RuntimeError(f'Godot exited before the cut: {os.waitstatus_to_exitcode(status)}')
                    time.sleep(.015)
                else:
                    raise TimeoutError('Godot checkpoint')
                *entry, gate = [int(x, 16) for x in (root / 'entry').read_text().split()]
                worker = parked_worker(pid, 'WorkerThread 0')
                if worker['futex'] != gate:
                    raise ValueError('Godot worker is not waiting for the next job')
                stage = json.loads((root / 'stage.json').read_text())
                stage['game'] = game
                if prefix:
                    for index, page in enumerate(preroll(root, len(prefix))):
                        if finished(page, index):
                            raise ValueError(f'Game ended before the cut at frame {index+1}')
                    tag, tick, length, count = struct.unpack_from('<4f', page, 4)
                    words = 6 + 15*int(count) if tag == 1234567 else int(length)
                    stage['frame'] = struct.unpack_from(f'<{words}f', page, 4)
                    stage['tick'] = int(tick)
                with open(f'/proc/{pid}/mem', 'rb') as mem:
                    yield player, mem.fileno(), entry, worker, stage
            finally:
                player.kill()


def desktop(player, route):
    player.send_signal(signal.SIGCONT)
    raw = player.communicate(struct.pack(f'<{len(route)}I', *route), timeout=30)[0]
    if player.returncode or len(raw) != 4096 * len(route):
        raise ValueError(f'Incomplete desktop run: {player.returncode}, {len(raw)} bytes')
    return [raw[i:i+4096] for i in range(0, len(raw), 4096)]


def train(fd, entry, worker, route, offset=0, resume=None, save=(), *, origin=0, initial=None):
    trace = Trace(*entry, reader(fd, initial), worker)
    states = []
    marks = dict.fromkeys(save)
    inputs = (struct.pack('<I4092x', key) for key in route[offset:])
    for page in trace.train(inputs, resume=resume, bookmarks=marks):
        states.append(page)
        if finished(page, origin + offset + len(states) - 1):
            break  # Stop before a scene reload on death.
    return trace.pages, trace.reads, trace.sizes, states, marks
