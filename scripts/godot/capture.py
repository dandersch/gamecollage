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
from sparse import Trace, parked_worker

ENGINE = 'Godot_v4.7.1-stable_linux.x86_64'
PACK_SHA256 = '237776e11713d4b4c18ffef48e4d0d3ce291be4382f5279b440d54749e98452b'


def fetch(path, url, digest):
    if not path.exists():
        subprocess.run(['curl', '-fsSL', '--retry', '2', url, '-o', path], check=True)
    if sha256(path.read_bytes()).hexdigest() != digest:
        raise ValueError(f'Unexpected build: {path}')
    return path


@contextmanager
def checkpoint(source=None, observer=SRC / 'observe.gd'):
    OUT.mkdir(mode=0o700, parents=True, exist_ok=True)
    pack = source or fetch(OUT / 'squash.pck',
                           'https://godotengine.github.io/godot-demo-projects/3d/squash_the_creeps/index.pck', PACK_SHA256)
    with TemporaryDirectory(dir=OUT) as tmp:
        root = Path(tmp)
        data = pack.read_bytes()
        if sha256(data).hexdigest() != PACK_SHA256:
            raise ValueError(f'Unexpected game pack: {pack}')
        (root / 'game.pck').write_bytes(data)
        local = pack.with_name(ENGINE)
        if local.is_file():
            binary = local.read_bytes()
            if sha256(binary).hexdigest() != '32f8d7596c4b41185512b1c49d69f2da3be018fd784a53e349fa92a98a97bcde':
                raise ValueError(f'Unexpected engine build: {local}')
            (root / ENGINE).write_bytes(binary)
            del binary
        else:
            archive = fetch(OUT / 'linux.zip', f'https://github.com/godotengine/godot-builds/releases/download/4.7.1-stable/{ENGINE}.zip',
                            'c7ff14fd28472c8d4f193043de30278dcf7e5241a1dcf7566b02e27addaa33ba')
            with ZipFile(archive) as z:
                z.extract(ENGINE, root)
        (root / ENGINE).chmod(0o700)
        (root / 'override.cfg').write_text('[threading]\nworker_pool/max_threads=1\n')
        shim = root / 'checkpoint.so'
        subprocess.run(['gcc', '-O2', '-Wall', '-fno-builtin', '-fPIC', '-shared', SRC / 'checkpoint.c',
                        '-o', shim, '-ldl'], check=True)
        # Resolve PLT entries before the cut and select portable libc/libm paths.
        env = dict(PATH='/usr/bin:/bin', HOME=root, LD_PRELOAD=shim, LD_BIND_NOW='1',
                   GLIBC_TUNABLES='glibc.cpu.hwcaps=-AVX512F,-AVX512VL,-AVX2,-AVX,-ERMS,-SSSE3,'
                                  '-AVX_Fast_Unaligned_Load,-SSE4_2,-FMA,-FMA4,-SSE4_1')
        cmd = [root / ENGINE, '--quiet', '--headless', '--fixed-fps', '60', '--single-threaded-scene',
               '--main-pack', root / 'game.pck', '--script', observer]
        with subprocess.Popen(cmd, cwd=root, env=env, stdin=subprocess.PIPE, stdout=subprocess.PIPE) as player:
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


def train(fd, entry, worker, route, offset=0, resume=None, save=()):
    trace = Trace(*entry, lambda addr: os.pread(fd, 4096, addr), worker)
    states = []
    marks = dict.fromkeys(save)
    inputs = (struct.pack('<I4092x', key) for key in route[offset:])
    for page in trace.train(inputs, resume=resume, bookmarks=marks):
        tag, tick, score, count, total, _, first = struct.unpack_from('<7f', page, 4)
        if tag != 1234567 or tick != 72 + (offset+len(states))*2:
            raise ValueError(f'Missing observation at frame {offset+len(states)}')
        states.append(page)
        if not count or first:
            break  # The player was removed from the scene.
    return trace.pages, trace.data, trace.sizes, states, marks
