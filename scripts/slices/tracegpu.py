"""Trace the OpenGL resources a game submits, without copying their contents."""

import argparse
from collections import Counter, defaultdict
import filecmp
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
            elif event in ('draw', 'blit', 'read', 'swap'):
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
        env = dict(os.environ, TRACE_GPU=str(trace))
        env.pop('TRACE_GPU_MASK', None)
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
        subprocess.run(args.command, env=env, check=True)
        if not trace.exists():
            raise ValueError('No GPU events. Check the graphics API and executable architecture.')
        if probe:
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
    for mode in ('record', 'probe'):
        p = modes.add_parser(mode)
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
