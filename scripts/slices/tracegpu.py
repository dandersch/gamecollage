"""Trace OpenGL resource use or explicitly capture draws for WebGL replay."""

import argparse
import base64
from collections import Counter, defaultdict
import filecmp
import gzip
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile


KINDS = {
    'vertex': 'buffer', 'index': 'buffer', 'uniform': 'buffer', 'storage': 'buffer',
    'texel': 'buffer', 'pack': 'buffer', 'sample': 'texture', 'target': 'texture',
    'source': 'texture', 'readback': 'renderbuffer', 'renderbuffer': 'renderbuffer',
    'program': 'program', 'sampler': 'sampler',
}


def analyze(path, start=0, stop=None, boundary='swap'):
    # A shader can be detached, deleted and its name recycled long before
    # the first frame using its executable. Resolve edges at link time.
    generations = Counter()
    created = Counter()
    links = {}
    roles = defaultdict(set)
    uploads = []
    calls = Counter()
    gaps = Counter()
    clients = Counter()
    frame = 0

    def resource(kind, name):
        generation = generations[kind, name]
        if not generation:
            gaps['untracked-' + kind] += 1
        return f'{kind}:{name}@{generation}'

    with path.open() as trace:
        for line in trace:
            if not line.endswith('\n'):
                raise ValueError('Truncated GPU event')
            event, *args = line.split()
            if event == 'new':
                kind, *names = args
                for name in names:
                    generations[kind, name] += 1
                    created[kind] += 1
            elif event == 'link':
                program, *stages = args
                links[resource('program', program)] = [resource('shader', s) for s in stages]
            elif event == 'upload':
                name, size, unpack = args
                if int(size) < 0:
                    gaps['upload-size'] += 1
                uploads.append(dict(texture=resource('texture', name), bytes=max(0, int(size)),
                                    unpack=resource('buffer', unpack) if unpack != '0' else None))
            elif event == 'gap':
                gaps[args[0]] += 1
            elif event in ('draw', 'blit', 'read', 'swap', 'clear'):
                if frame >= start and (stop is None or frame < stop):
                    calls[args.pop(0) if event == 'draw' else event] += 1
                    for token in set(args):
                        role, name = token.split(':')
                        if role == 'client':
                            clients[name] += 1
                        elif role == 'gap':
                            gaps[name] += 1
                        else:
                            key = resource(KINDS[role], name)
                            roles[key].add(role)
                            if role == 'program':
                                if not links.get(key):
                                    gaps['missing-link'] += 1
                                for stage in links.get(key, []):
                                    roles[stage].add('stage')
                if event == boundary:
                    frame += 1
            else:
                raise ValueError(f'Unknown GPU event: {event}')

    draws = sum(n for fn, n in calls.items() if fn.startswith('glDraw'))
    if not draws:
        raise ValueError('No supported draws in the selected range')
    if stop is not None and stop > frame:
        raise ValueError(f'Only {frame} complete {boundary} intervals')
    # Conservative unit of selection: all transfers for a referenced
    # lifetime, including earlier mips, partial writes and later updates.
    for upload in uploads:
        upload['used'] = upload['texture'] in roles
        if upload['used'] and upload['unpack']:
            roles[upload['unpack']].add('unpack')
    used = Counter(key.split(':')[0] for key in roles)
    return dict(boundary=boundary, intervals=frame, start=start, stop=stop, draws=draws,
                calls=calls, created=created, used=used, clientArrays=clients, gaps=gaps,
                uploadBytes=sum(u['bytes'] for u in uploads),
                usedUploadBytes=sum(u['bytes'] for u in uploads if u['used']),
                resources={k: sorted(v) for k, v in sorted(roles.items())}, uploads=uploads)


def pack(folder, output, selected):
    # Build a fresh payload by following draw references. The original
    # address space also contains comparison pixels and unused shaders.
    links, blobs = {}, {}
    frames = []
    current = None

    def read(ref):
        offset, size = ref['blob']
        source.seek(offset)
        data = source.read(size)
        if len(data) != size:
            raise ValueError('Truncated frame payload')
        return data

    def intern(obj):
        if isinstance(obj, list):
            # A shader input called "blob" isn't a reference. The optional
            # uniform blocks after the ordinary uniforms do contain blobs.
            names = 7 if obj and obj[0] == 'draw' else 3 if obj and obj[0] == 'link' else -1
            return [v if i == names else intern(v) for i, v in enumerate(obj)]
        if isinstance(obj, dict) and 'blob' in obj:
            return blobs.setdefault(read(obj), len(blobs))
        return obj

    output.mkdir()
    with (folder / 'bytes').open('rb') as source, (folder / 'commands').open() as commands:
        for line in commands:
            cmd = json.loads(line)
            op, key = cmd[:2]
            if op == 'link':
                links[key] = cmd
                if current is not None:
                    installed.discard(key)
            elif op == 'begin':
                current = dict(number=key, draws=0, commands=[])
                installed = set()
            elif op == 'end':
                _, target, width, height, reference = cmd
                pixels = read(reference)
                if not current['draws'] or len(pixels) != width * height * 4:
                    raise ValueError('Incomplete frame or no supported draws')
                (output / f"{current['number']}.rgba").write_bytes(pixels)
                current.update(target=target, width=width, height=height)
                if not frames:
                    opening_blobs = len(blobs)
                frames.append(current)
                current = None
            else:
                if op == 'draw':
                    current['draws'] += 1
                    if key and key not in installed:
                        if key not in links:
                            raise ValueError(f'No link for program {key}')
                        current['commands'].append(intern(links[key]))
                        installed.add(key)
                current['commands'].append(intern(cmd))
    if [f['number'] for f in frames] != selected:
        raise ValueError(f'Expected intervals {selected}, captured {[f["number"] for f in frames]}')
    payload = dict(frames=frames, openingBlobs=opening_blobs, blobs=[base64.b64encode(b).decode() for b in blobs])
    data = gzip.compress(json.dumps(payload, separators=(',', ':')).encode(), compresslevel=6, mtime=0)
    (output / 'draws.json.gz').write_bytes(data)
    print(f'tracegpu: {len(frames)} frames, {len(blobs)} unique buffers/images/stages, {len(data)} bytes', file=sys.stderr)
    return frames, opening_blobs


def run(args):
    if not args.command:
        raise ValueError('Expected a foreground command')
    path = args.trace.resolve()
    probe = args.mode == 'probe'
    if not probe and path.exists():
        raise ValueError('Choose a new trace file')
    with tempfile.TemporaryDirectory(dir=path.parent) as tmp:
        folder = Path(tmp)
        library = folder / 'tracegpu.so'
        trace = folder / 'events'
        env = {k: v for k, v in os.environ.items() if not k.startswith('TRACE_GPU')}
        env['TRACE_GPU'] = str(trace)
        if args.mode == 'capture':
            selected = sorted(set(map(int, args.frames.split(','))))
            if not selected or selected[0] < 0 or selected[-1] > 2147483647:
                raise ValueError('Expected nonnegative frame numbers')
            if args.poses and len(selected) < 5:
                raise ValueError('Pose discovery needs at least five frames')
            env.update(TRACE_GPU_FRAMES=','.join(map(str, selected)), TRACE_GPU_COMMANDS=str(folder / 'commands'),
                       TRACE_GPU_BYTES=str(folder / 'bytes'))
            if args.boundary == 'read':
                env['TRACE_GPU_READ'] = '1'
            if args.uniform_samples:
                env['TRACE_GPU_UNIFORM_SAMPLES'] = '1'
        if probe:
            report = analyze(path)
            if report['gaps'] or any(u['unpack'] for u in report['uploads']):
                raise ValueError('Cannot probe a trace with gaps or pixel unpack buffers')
            mask = folder / 'mask'
            with mask.open('w') as f:
                for u in report['uploads']:
                    name = u['texture'].split(':')[1].split('@')[0]
                    print(name, u['bytes'], int(u['used']), file=f)
            env['TRACE_GPU_MASK'] = str(mask)
        subprocess.run(['cc', *(['-m32'] if args.i386 else []), '-O2', '-Wall', '-Wextra',
                        '-shared', '-fPIC', Path(__file__).with_suffix('.c'), '-o', library,
                        '-lGL', '-lEGL', '-ldl'], check=True)
        env['LD_PRELOAD'] = ':'.join(filter(None, [env.get('LD_PRELOAD'), str(library)]))
        if args.mode == 'capture' and args.poses:
            import poses
            history, views = poses.sample(args.command, env, selected)
        else:
            subprocess.run(args.command, env=env, check=True)
        if not trace.exists():
            raise ValueError('No GPU events. Check the graphics API and executable architecture.')
        if args.mode == 'capture':
            report = analyze(trace, boundary=args.boundary)
            if report['gaps']:
                raise ValueError(f"Incomplete GPU trace: {report['gaps']}")
            frames, opening_blobs = pack(folder, folder / 'capture', selected)
            if args.poses:
                result = poses.correlate(frames, history, views)
                result.update(layouts=poses.LAYOUTS, openingBlobs=opening_blobs)
                if 'camera' in result:
                    view = result['camera']
                    print(f"tracegpu: {view['samples'][0]['fov']:.2f}° vertical FoV, "
                          f"{len(view['sources'])} predictive camera sources", file=sys.stderr)
                (folder / 'capture/poses.json').write_text(json.dumps(result, indent=2))
                print(f"tracegpu: {len(result['tracks'])} moving poses predicted, {result['rejected']} failed holdout",
                      file=sys.stderr)
            (folder / 'capture').rename(path)
        elif probe:
            if not filecmp.cmp(trace, path, shallow=False):
                raise ValueError('GPU event stream changed during probe')
            skipped = report['uploadBytes'] - report['usedUploadBytes']
            print(f'tracegpu: withheld {skipped} bytes; events match. Compare pixels separately.', file=sys.stderr)
        else:
            report = analyze(trace)
            os.link(trace, path)
            print(f"tracegpu: {report['draws']} draws, {report['usedUploadBytes']}/{report['uploadBytes']} "
                  f"texture upload bytes on referenced objects, {sum(report['gaps'].values())} gaps", file=sys.stderr)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    modes = parser.add_subparsers(dest='mode', required=True)
    for mode in ('record', 'probe', 'capture'):
        p = modes.add_parser(mode)
        if mode == 'capture':
            p.add_argument('--frames', required=True, help='zero-based intervals, e.g. 0,30,60')
            p.add_argument('--poses', action='store_true', help='correlate draws with private pre-render memory')
            p.add_argument('--uniform-samples', action='store_true', help='omit textures and geometry after the first capture')
            p.add_argument('--boundary', choices=['swap', 'read'], default='swap')
        p.add_argument('--i386', action='store_true', help='build the tracer for a 32-bit x86 executable')
        p.add_argument('trace', type=Path)
        p.add_argument('command', nargs=argparse.REMAINDER)
    p = modes.add_parser('report')
    p.add_argument('--boundary', choices=['swap', 'read'], default='swap')
    p.add_argument('--start', type=int, default=0, help='first interval, zero based')
    p.add_argument('--stop', type=int, help='exclusive end interval')
    p.add_argument('trace', type=Path)
    args = parser.parse_args()
    try:
        if args.mode == 'report':
            if args.start < 0 or (args.stop is not None and args.start >= args.stop):
                parser.error('Expected a nonempty range starting at zero or later')
            print(json.dumps(analyze(args.trace, args.start, args.stop, args.boundary), indent=2))
        else:
            run(args)
    except (OSError, ValueError, subprocess.CalledProcessError) as error:
        parser.error(str(error))


if __name__ == '__main__':
    main()
