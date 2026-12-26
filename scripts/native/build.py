"""Compile a running RV64 executable into a playable, self-contained browser scene."""

import argparse
from datetime import date
from hashlib import sha256
import json
from pathlib import Path
import re
import shutil
import struct
import subprocess
import tarfile

from record import HERE, build_recorder, masks, record
import rv64


def slice_image(image, tags, text_start, text_end):
    """Keep accessed pages and one neighbor on each side within the same mapping."""
    page = rv64.PAGE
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
        mask = bytes(2 in hits[max(i - 1, 0):i + 2] for i in range(len(hits)))
        for run in re.finditer(b'\x01+', mask):
            first, last = run.span()
            kept += last - first
            lo, hi = addr + first * page, addr + last * page
            result.extend(struct.pack('<II', lo, hi - lo))
            data = bytearray(image[pos + first * page:pos + last * page])
            # Constants can share a page with instructions. The browser
            # executes only the translated code, never the original text.
            a, b = max(lo, text_start), min(hi, text_end)
            if a < b:
                data[a - lo:b - lo] = bytes(b - a)
            result.extend(data)
        pos += size
    return result, touched, kept, total


def compile_slice(program, base, regs, state, image, work, out):
    code, blocks, _, _ = program
    tags = (work / 'coverage.bin').read_bytes()
    start, end = min(code), code[max(code)][2]
    hits = {pc for pc in blocks if tags[rv64.COVER + (pc - start) // 2]}
    keep = rv64.closure(program, hits)
    packed, touched, pages, total = slice_image(image, tags, base + start, base + end)
    data = out / 'data'
    data.mkdir(parents=True, exist_ok=True)
    rv64.lift(program, base, regs, data / 'game.wasm', keep)
    (data / 'state.bin').write_bytes(packed)
    state['slice'] = dict(hit=len(hits), kept=len(keep), blocks=len(blocks),
                          touched=touched, pages=pages, mapped=total)
    (out / 'scene.json').write_text(json.dumps(state))
    print(f'{len(hits)} observed blocks → {len(keep)}/{len(blocks)} retained, {pages}/{total} pages', flush=True)


def scene_build(linux, dest, game, scene, arch):
    name = scene['id']
    if not re.fullmatch('[a-z0-9-]+', name) or not game['train'] or not game['test']:
        raise ValueError('Expected a scene id, training routes and independent tests')
    print(f'{name}: recording {game["binary"]}', flush=True)
    work, out = dest / 'private' / name, dest / 'scenes' / name
    (work / 'data').mkdir(parents=True)
    plan = dict(game, args=game['args'] + scene['args'], approach=scene['approach'])
    binary, base, regs, state, image = record(linux / 'root', dest / 'private/capture.so', plan, work, arch)
    (work / 'snapshot.bin').unlink()
    program = rv64.read(binary)
    state.update(scene=name, game=scene['game'], title=scene['title'], hint=game['hint'] + ' · P pause · R retry',
                 playing=game.get('playing'), metric=scene['metric'],
                 cut=len(masks(scene['approach'], list(game['keys']))),
                 binary=sha256(binary.read_bytes()).hexdigest())
    (work / 'scene.json').write_text(json.dumps(dict(state, profile=True)))
    (work / 'data/state.bin').write_bytes(image)
    rv64.lift(program, base, regs, work / 'data/game.wasm')
    check = ['node', HERE / 'check.mjs']
    subprocess.run([*check, work, work, 'profile', str(len(game['train']))], check=True, timeout=120)

    # A full replay adds every missing dependency on each failed probe.
    # Rebuild once and demand a clean rerun, then open the native holdouts.
    compile_slice(program, base, regs, state, image, work, out)
    subprocess.run([*check, out, work, 'explore'], check=True, timeout=240)
    gaps = work / 'gaps.json'
    if gaps.exists():
        gaps.rename(work / 'repaired.json')
        compile_slice(program, base, regs, state, image, work, out)
        subprocess.run([*check, out, work, 'explore'], check=True, timeout=240)
        if gaps.exists():
            raise ValueError(f'{name}: incomplete repair, see {gaps}')
    subprocess.run([*check, out, work], check=True, timeout=120)
    subprocess.run(['magick', '-depth', '8', '-size', f'{state["width"]}x{state["height"]}',
                    f'bgra:{work}/cut.bgra', '-alpha', 'off', '-quality', '90', out / 'cover.webp'], check=True)
    for file in ['index.html', 'play.mjs', 'runtime.mjs']:
        shutil.copyfile(HERE / file, out / file)
    notices = [f'Game collage: extracted and translated to WebAssembly on {date.today()}.\n'
               'See Source & licenses in the collection for corresponding source and build scripts.']
    for package in game['packages']:
        notices.append((linux / 'root/usr/share/doc' / package / 'copyright').read_text())
    notices.append(Path('/usr/share/common-licenses/GPL-2').read_text())
    (out / 'data/licenses.txt').write_text('\n\n'.join(notices))
    return dict(id=name, title=scene['title'], game=scene['game'], entry=name, hint=state['hint'], portable=True,
                goal=scene['goal'], axis=0, target=scene['target'],
                route=[dict(keys=scene['action'], axis=0, target=scene['target'])])


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('destination', type=Path, help='new directory, outside any web root')
    parser.add_argument('--linux', type=Path, default=Path('.cache/linux'), help='output of fetch.sh')
    parser.add_argument('--recipe', type=Path, default=HERE / 'scenes.json')
    args = parser.parse_args()
    linux, dest = args.linux.resolve(), args.destination.resolve()
    config = json.loads(args.recipe.read_text())
    dest.mkdir(parents=True)
    (dest / 'private').mkdir(mode=0o700)
    arch = (linux / 'arch').read_text().strip()
    build_recorder(linux / 'root', dest / 'private/capture.so', arch)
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
        for name in ['build.py', 'capture.c', 'check.mjs', 'fetch.sh', 'index.html', 'play.mjs',
                     'present.S', 'record.py', 'runtime.mjs', 'rv64.py']:
            archive.add(HERE / name, f'scripts/native/{name}')
        archive.add(args.recipe, 'scripts/native/scenes.json')
        for name in ['scripts/slices/blocks.mjs', 'scripts/slices/compose.mjs', 'web/bridge.js', 'web/slices',
                     'docs/native.md']:
            archive.add(root / name, name)
        for file in sorted((linux / 'source').iterdir()):
            if file.is_file() and not file.is_symlink() and file.name.endswith(('.tar.gz', '.tar.xz', '.dsc')):
                archive.add(file, f'debian/{file.name}')
        for pair in config['pairs']:
            for scene in pair['scenes']:
                archive.add(dest / 'scenes' / scene['id'] / 'data/licenses.txt', f'licenses/{scene["id"]}.txt')
    print(f'Serve only {site}')


if __name__ == '__main__':
    main()
