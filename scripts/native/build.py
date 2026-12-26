"""Compile a running Linux executable into a playable, self-contained browser scene."""

import argparse
import base64
from datetime import date
import gzip
from hashlib import sha256
import json
import mmap
from pathlib import Path
import re
import shutil
import struct
import subprocess
import tarfile

from lift import PAGE, Program
from record import HERE, build_recorder, masks, record


def slice_image(image, tags, text_start, text_end, regions):
    """Keep observed pages, neighbors and short index lists within each mapping."""
    page = PAGE
    vector = struct.Struct('<QQQI')
    result = bytearray()
    pos = total = touched = kept = 0
    while pos < len(image):
        addr, size = struct.unpack_from('<II', image, pos)
        pos += 8
        if (addr | size) % page or pos + size > len(image):
            raise ValueError('Bad snapshot mapping')
        total += size // page
        hits = tags[addr // page:(addr + size) // page]
        touched += hits.count(2)
        # Untested poses, animation frames and table indices often need the
        # page adjacent to the one sampled. Never cross a mapping boundary.
        near = bytes(2 in hits[max(i - 1, 0):i + 2] for i in range(len(hits)))
        mask = bytearray(near)
        # A spatial grid can put each cell's list on a separate heap page.
        # Recognize a vector of pointers followed by its element count on a
        # touched page. Keep only lists pointing back into the original cut,
        # never recurse from a newly included page or follow arbitrary links.
        raw = next((lo + addr - dst for lo, hi, dst in regions if 0 <= addr - dst < hi - lo), addr)
        if 0 in near:
            for i, hit in enumerate(hits):
                if hit != 2:
                    continue
                stop = min((i + 1) * page, size - vector.size + 1)
                for offset in range(i * page, stop, 8):
                    start, end, limit, count = vector.unpack_from(image, pos + offset)
                    if not (raw <= start < end <= limit <= raw + size and limit - start <= page
                            and (start | limit) % 8 == 0 and end - start == 8 * count):
                        continue
                    items = struct.unpack_from(f'<{count}Q', image, pos + start - raw)
                    if all(raw <= p < raw + size and p % 8 == 0 and near[(p - raw) // page] for p in items):
                        mask[(start - raw) // page] = mask[(end - 1 - raw) // page] = 1
        for run in re.finditer(b'\x01+', mask):
            first, last = run.span()
            kept += last - first
            lo, hi = addr + first * page, addr + last * page
            result.extend(struct.pack('<II', lo, hi - lo))
            data = bytearray(image[pos + first * page:pos + last * page])
            # Constants can share a page with instructions. The browser
            # executes only the translated code, never the original text.
            # Compare in guest space: skipped executable mappings can
            # span a gap between two unrelated linear windows.
            start = raw + first * page
            a, b = max(start, text_start), min(raw + last * page, text_end)
            if a < b:
                data[a - start:b - start] = bytes(b - a)
            result.extend(data)
        pos += size
    return result, touched, kept, total


def compile_slice(program, state, work, out, sound_root):
    tags = (work / 'coverage.bin').read_bytes()
    hits, keep = program.closure(tags, set(json.loads((work / 'traps.json').read_text())))
    base = program.base
    # A driver can add hundreds of MiB to a capture. Read only the chosen
    # ranges here and leave room for independent full replays in Node.
    with (work / 'data/state.bin').open('rb') as f, mmap.mmap(f.fileno(), 0, access=mmap.ACCESS_READ) as image:
        packed, touched, pages, total = slice_image(image, tags, base + program.start, base + program.end, program.regions)
    if (work / 'labels.json').exists():
        state['labels'] = json.loads((work / 'labels.json').read_text())
        for label in state['labels']:
            addr, size = label['src'], label['size']
            pixels = (work / f'{addr}.bitmap').read_bytes()
            packed.extend(struct.pack('<II', addr, size))
            packed.extend(pixels.ljust(size, b'\0'))
    data = out / 'data'
    data.mkdir(parents=True, exist_ok=True)
    if (work / 'effects.json').exists():
        # Resolve only files requested by the simulation. Never let a guest
        # filename escape the recipe's data directory or become a web URL.
        state['effects'] = {}
        audio = bytearray()
        for name in sorted(json.loads((work / 'effects.json').read_text())):
            clip = (sound_root / name).resolve()
            if not clip.is_relative_to(sound_root) or clip.suffix != '.ogg' or not clip.is_file():
                raise ValueError(f'Invalid sound effect: {name}')
            begin = len(audio)
            audio.extend(clip.read_bytes())
            state['effects'][name] = [begin, len(audio)]
        (data / 'effects.bin').write_bytes(audio)
    program.lift(data / 'game.wasm', keep)
    (data / 'state.bin').write_bytes(packed)
    state['slice'] = dict(hit=hits, kept=len(keep), blocks=len(program.blocks),
                          touched=touched, pages=pages, mapped=total)
    (out / 'scene.json').write_text(json.dumps(state))
    print(f'{hits} observed blocks → {len(keep)}/{len(program.blocks)} retained, {pages}/{total} pages', flush=True)


def bind_draws(work, out, state):
    """Link an independent GL capture by content, not addresses or draw order."""
    folder = work / 'draws'
    with gzip.open(folder / 'draws.json.gz') as stream:
        package = json.load(stream)
    frame, = package['frames']
    rgba = (folder / f"{frame['number']}.rgba").read_bytes()
    bgra = (work / 'cut.bgra').read_bytes()
    pitch = state['width'] * 4
    top = b''.join(rgba[i:i+pitch] for i in reversed(range(0, len(rgba), pitch)))
    if any(top[k::4] != bgra[2-k::4] for k in range(3)):
        raise ValueError('GPU and CPU captures disagree at the cut')

    gpu = state['gpu']
    blobs = [base64.b64decode(b) for b in package['blobs']]
    # The CPU snapshot already owns the full-resolution images and stages.
    # Keep one copy and point the desktop commands at the same guest bytes.
    # Untouched mappings may have been dropped by the memory slicer.
    path = out / 'data/state.bin'
    image = path.read_bytes()
    spans, pos = [], 0
    while pos < len(image):
        addr, size = struct.unpack_from('<II', image, pos)
        spans.append((addr, addr + size, pos + 8))
        pos += size + 8
    refs = [None] * len(blobs)

    def share(index, ptr, length):
        addr = next(dst + ptr - lo for lo, hi, dst in state['regions'] if lo <= ptr < hi)
        offset = next((start + addr - a for a, b, start in spans if a <= addr and addr + length <= b), None)
        if offset is None or image[offset:offset+length] != blobs[index]:
            raise ValueError('Draw resource differs from checkpoint')
        refs[index] = [ptr, length]

    commands, meshes, images = [['target', 0]], set(), {}
    for cmd in frame['commands']:
        if cmd[0] == 'texture' and cmd[5]:
            _, _, name, target, _, levels = cmd
            ptr, w, h, *_, kind = gpu['textures'][str(name)]
            if [w, h, 1, 0] != levels[0][:4] or target != kind:
                raise ValueError('Unexpected texture layout')
            share(levels[0][-1], ptr, w * h * 4 * (6 if target == 34067 else 1))
            images[name] = ptr
            commands.append(cmd)
        elif cmd[0] == 'link':
            program = gpu['programs'][str(cmd[1])]
            if program['inputs'] != cmd[3]:
                raise ValueError('Shader input locations changed')
            for stage, ptr, length in program['stages']:
                share(dict(cmd[2])[stage], ptr, length)
            commands.append(cmd)
        elif cmd[0] == 'draw':
            # Constants, uniforms, culling and draw order come exclusively
            # from the running executable. Keep only unique vertex layouts.
            layout = [*cmd[:6], [a for a in cmd[6] if len(a) > 2], {}]
            key = json.dumps(layout)
            if key not in meshes:
                meshes.add(key)
                commands.append(layout)
    # Grow down from the label cache in the low, directly addressed gap.
    # The runtime limits its allocator at the first such mapping and keeps
    # it intact across subsequent offline saves.
    size = sum(len(blob) for i, blob in enumerate(blobs) if refs[i] is None)
    size = (size + PAGE - 1) // PAGE * PAGE
    start = (12 << 20) - size
    if start <= 1 << 20:
        raise ValueError('Draw resources exceed the native scene heap')
    extra = bytearray()
    for i, blob in enumerate(blobs):
        if refs[i] is None:
            refs[i] = [start + len(extra), len(blob)]
            extra.extend(blob)
    if size:
        with path.open('ab') as stream:
            stream.write(struct.pack('<II', start, size))
            stream.write(extra.ljust(size, b'\0'))
    gpu['library'] = dict(commands=commands, blobs=refs, images=images)
    (out / 'scene.json').write_text(json.dumps(state))
    print(f'{len(meshes)} mesh templates, {size} additional bytes for geometry and mipmaps', flush=True)


def scene_build(linux, dest, game, scene, arch):
    name = scene['id']
    plan = dict(game, args=game['args'] + scene['args'], approach=scene['approach'],
                settings=scene.get('settings', game.get('settings', {})),
                train=game['train'] + scene.get('train', []), test=game['test'] + scene.get('test', []))
    if not re.fullmatch('[a-z0-9-]+', name) or not plan['train'] or not plan['test']:
        raise ValueError('Expected a scene id, training routes and independent tests')
    print(f'{name}: recording {game["binary"]}', flush=True)
    work, out = dest / 'private' / name, dest / 'scenes' / name
    (work / 'data').mkdir(parents=True)
    gl = game.get('opengl', False)
    openal = game.get('openal', False)
    threads = game.get('threads')
    recorder = work.parent / (('opengl' if gl else 'capture') + ('-threads' if threads else '') + ('-al.so' if openal else '.so'))
    if not recorder.exists():
        build_recorder(linux / 'root', recorder, arch, gl, openal, threads)
    binary, base, regs, state, image = record(linux / 'root', recorder, plan, work, arch)
    (work / 'snapshot.bin').unlink()
    if arch == 'amd64':
        import amd64 as isa
    else:
        import rv64 as isa
    program = Program(isa, binary, base, regs, state['regions'], state.pop('procedures', None),
                      state.pop('replacements', None), sorted(work.glob('calls-*')))
    sound_root = (linux / 'root' / game['effects']['root']).resolve() if 'effects' in game else None
    if sound_root and not sound_root.is_relative_to(linux / 'root'):
        raise ValueError('Sound effects must be inside the installation')
    state.update(scene=name, game=scene['game'], title=scene['title'], hint=game['hint'] + ' · P pause · R retry',
                 playing=game.get('playing'), ended=game.get('ended'), metric=scene['metric'],
                 cut=len(masks(scene['approach'], list(game['keys']))),
                 binary=sha256(binary.read_bytes()).hexdigest())
    (work / 'scene.json').write_text(json.dumps(dict(state, profile=True)))
    (work / 'data/state.bin').write_bytes(image)
    del image
    program.lift(work / 'data/game.wasm')
    check = ['node', HERE / 'check.mjs']
    subprocess.run([*check, work, work, 'profile', str(len(plan['train']))], check=True, timeout=120)

    # A full replay adds every missing dependency on each failed probe.
    # Rebuild once and demand a clean rerun, then open the native holdouts.
    compile_slice(program, state, work, out, sound_root)
    subprocess.run([*check, out, work, 'explore'], check=True, timeout=240)
    gaps = work / 'gaps.json'
    if gaps.exists():
        gaps.rename(work / 'repaired.json')
        compile_slice(program, state, work, out, sound_root)
        subprocess.run([*check, out, work, 'explore'], check=True, timeout=240)
        if gaps.exists():
            raise ValueError(f'{name}: incomplete repair, see {gaps}')
    if plan.get('captureDraws') and gl:
        bind_draws(work, out, state)
    subprocess.run([*check, out, work], check=True, timeout=120)
    subprocess.run(['magick', '-depth', '8', '-size', f'{state["width"]}x{state["height"]}',
                    f'bgra:{work}/cut.bgra', '-alpha', 'off', '-quality', '90', out / 'cover.webp'], check=True)
    for file in ['index.html', 'play.mjs', 'runtime.mjs', 'gl.mjs', 'openal.mjs', 'replay.mjs']:
        shutil.copyfile(HERE / file, out / file)
    notices = [f'Game collage: extracted and translated to WebAssembly on {date.today()}.\n'
               'See Source & licenses in the collection for corresponding source and build scripts.']
    for package in game['packages']:
        notices.append((linux / 'root/usr/share/doc' / package / 'copyright').read_text())
    for path in sorted(set(re.findall(r'/usr/share/common-licenses/[\w-]+(?:\.\d+)*', '\n'.join(notices)))):
        notices.append(Path(path).read_text())
    (out / 'data/licenses.txt').write_text('\n\n'.join(notices))
    return dict(id=name, title=scene['title'], game=scene['game'], entry=name, hint=state['hint'], portable=True,
                sound=openal or bool(state.get('effects')), goal=scene['goal'], axis=0, target=scene['target'],
                route=scene['route'] if 'route' in scene else [dict(keys=scene['action'], axis=0, target=scene['target'])])


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('destination', type=Path, help='new directory, outside any web root')
    parser.add_argument('--linux', type=Path, default=Path('.cache/linux'), help='output of fetch.sh')
    parser.add_argument('--recipe', type=Path, default=HERE / 'scenes.json')
    parser.add_argument('--gpu', action='store_true', help='bind desktop draw resources to live OpenGL cuts')
    args = parser.parse_args()
    linux, dest = args.linux.resolve(), args.destination.resolve()
    config = json.loads(args.recipe.read_text())
    dest.mkdir(parents=True)
    (dest / 'private').mkdir(mode=0o700)
    arch = (linux / 'arch').read_text().strip()
    # Reuse a cut and its game's capture contract together. Save a resolved
    # recipe so the source download doesn't depend on sibling recipes.
    for pair in config['pairs']:
        for i, scene in enumerate(pair['scenes']):
            if 'from' not in scene:
                continue
            other = json.loads((args.recipe.parent / scene['from']).read_text())
            cut, = (s for p in other['pairs'] for s in p['scenes'] if s['id'] == scene['id'])
            name = cut['game']
            game = other['games'][name]
            if config['games'].setdefault(name, game) != game:
                raise ValueError(f'Conflicting recipes for {name}')
            pair['scenes'][i] = cut
    if args.gpu:
        for game in config['games'].values():
            if game.get('opengl'):
                game['captureDraws'] = True
    (dest / 'recipe.json').write_text(json.dumps(config, indent=2) + '\n')
    for pair in config['pairs']:
        pair['scenes'] = [scene_build(linux, dest, config['games'][scene['game']], scene, arch)
                          for scene in pair['scenes']]
    (dest / 'pairs.json').write_text(json.dumps(config['pairs']))
    site = dest / 'site'
    subprocess.run(['node', HERE.parent / 'slices/compose.mjs', dest / 'scenes', site, dest / 'pairs.json'], check=True)

    # The optional source download is separate from all playable payloads.
    # Never serve the working directory, guest sysroot or full memory images.
    root = HERE.parents[1]
    with tarfile.open(site / 'native-source.tar', 'w') as archive:
        for name in ['amd64.py', 'build.py', 'capture.c', 'check.mjs', 'fetch.sh', 'gl.mjs', 'gpu.c',
                     'index.html', 'label.c', 'play.mjs', 'lift.py', 'openal.c', 'openal.mjs', 'present.S',
                     'record.py', 'replay.mjs', 'runtime.mjs', 'rv64.py', 'test_build.py', 'threads.c', 'verify-gl.mjs']:
            archive.add(HERE / name, f'scripts/native/{name}')
        archive.add(dest / 'recipe.json', 'scripts/native/scenes.json')
        for name in ['scripts/slices/tracegpu.py', 'scripts/slices/tracegpu.c', 'scripts/slices/frame.h',
                     'scripts/slices/blocks.mjs', 'scripts/slices/compose.mjs', 'scripts/slices/check.sh',
                     'scripts/slices/probe.js', 'scripts/slices/check.js', 'web/bridge.js', 'web/slices', 'docs/native.md']:
            archive.add(root / name, name)
        # The shared sysroot contains other games too. A single source
        # package can build multiple executables (Neverball and Neverputt).
        packages = {pkg for pair in config['pairs'] for scene in pair['scenes']
                    for pkg in config['games'][scene['game']]['packages']}
        for dsc in sorted((linux / 'source').glob('*.dsc')):
            if dsc.is_symlink():
                continue
            desc = dsc.read_text()
            binaries = re.search(r'^Binary: (.+)$', desc, re.M)[1].split(', ')
            if not packages.intersection(binaries):
                continue
            packages.difference_update(binaries)
            archive.add(dsc, f'debian/{dsc.name}')
            for name in re.findall(r'^ [0-9a-f]{64} \d+ (\S+)$', desc, re.M):
                file = dsc.with_name(name)
                if file.is_symlink() or not file.is_file():
                    raise ValueError(f'Missing source file: {name}')
                archive.add(file, f'debian/{file.name}')
        if packages:
            raise ValueError(f'Missing source packages: {sorted(packages)}')
        for pair in config['pairs']:
            for scene in pair['scenes']:
                archive.add(dest / 'scenes' / scene['id'] / 'data/licenses.txt', f'licenses/{scene["id"]}.txt')
    print(f'Serve only {site}')


if __name__ == '__main__':
    main()
