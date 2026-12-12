"""Cruelty Squad's optional preload policy. The game bytecode stays intact."""

from io import BytesIO
import re


def basic_plane(font):
    # The English UI uses a font with 47k supplementary-plane glyphs. Keep
    # every mapped BMP character, including the original hints and metrics.
    from fontTools import subset
    from fontTools.ttLib import TTFont

    source = TTFont(BytesIO(font), recalcTimestamp=False)
    options = subset.Options()
    options.drop_tables.append('FFTM')
    subsetter = subset.Subsetter(options)
    subsetter.populate(unicodes=range(65536))
    subsetter.subset(source)
    output = BytesIO()
    source.save(output)
    return output.getvalue()


def compact_media(pack, selected, traces, replacements):
    if any(not trace.get('music') for trace in traces):
        raise ValueError('record music assignments before trimming preloads')
    used = {path for trace in traces for path in trace['music']}
    manager = 'res://Entities/Game_Manager.gdc'
    songs = {path for path in pack.dependencies(manager) if path.startswith('res://Sfx/Music/')
             and path.endswith('.ogg.import') and path.removesuffix('.import') not in used}
    # The manager preloads the campaign. Other references (e.g. in-world
    # radios) can still play on a different route through the same scene.
    for path in selected:
        if path != manager and path.endswith(('.tscn', '.tres', '.scn', '.gdc')):
            songs.difference_update(pack.dependencies(path))

    omitted = []
    for path in sorted(songs.intersection(selected)):
        metadata = pack.read(path)
        track = re.search(rb'(?m)^path="([^"]+\.oggstr)"', metadata)[1].decode()
        if track not in selected:
            raise ValueError(f'missing preload: {track}')
        # A preload needs a typed object even for missions that cannot start.
        # Mark it so the live observer reports any unexpected assignment.
        stub = track + '.tres'
        del selected[track]
        selected[stub] = path
        # An empty Vorbis resource gets discarded before the observer sees
        # the assignment. A single silent PCM sample survives that check.
        replacements[stub] = (b'[gd_resource type="AudioStreamSample" format=2]\n\n'
                              b'[resource]\nresource_name = "collage:omitted"\n'
                              b'data = PoolByteArray( 0 )\n')
        replacements[path] = metadata.replace(track.encode(), stub.encode())
        omitted.append(track)

    font = 'res://Fonts/MingLiU-ExtB-01.ttf'
    if font in selected:
        replacements[font] = basic_plane(pack.read(font))
    return {'omittedTracks': omitted, 'observedStreams': sorted(used), 'font': font}
