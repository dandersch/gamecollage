"""Produce the compiled fixtures. Capture needs only the resulting PCK."""
import argparse
from hashlib import sha256
from pathlib import Path
import subprocess
from tempfile import TemporaryDirectory
from zipfile import ZipFile

from capture import ENGINE, OUT, engine, fetch

KITS = {
    'blaster': ('FPS', '185fd2326d74a5cf858cffc616f87cf9696f9cc0',
                '6f2a8cb34261a07a922de665bb86a750cc6c6191f9c37ebf4fda98b93252aa89'),
    'racing': ('Racing', '2f2e5f2646dda89cb21d4e8539bab60c6e955dc8',
               'f51fcbe845c391d041f94b561455c2d947e77ebbc62bdf0b426b037c5be16c63'),
    'platformer': ('3D-Platformer', '3fa8a04b1c01ab23db43123d4ce814a34c3fc7f0',
                   'aae74237d4fe047aa6074e209c7bb7eec2ddfbfc110547818230a2da4cb924b9'),
}


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('game', nargs='?', choices=KITS, default='blaster')
    game = parser.parse_args().game
    kit, revision, sha = KITS[game]
    OUT.mkdir(mode=0o700, parents=True, exist_ok=True)
    archive = fetch(OUT / f'{game}.zip', f'https://codeload.github.com/KenneyNL/Starter-Kit-{kit}/zip/{revision}', sha)
    with TemporaryDirectory(dir=OUT) as tmp:
        root = Path(tmp)
        godot = engine(root, OUT / ENGINE)
        with ZipFile(archive) as z:
            z.extractall(root)
        project = root / f'Starter-Kit-{kit}-{revision}'
        (project / 'export_presets.cfg').write_text('''[preset.0]
name="Linux"
platform="Linux"
runnable=true
export_filter="all_resources"
include_filter=""
exclude_filter="screenshots/*"
script_export_mode=2

[preset.0.options]
binary_format/architecture="x86_64"
texture_format/s3tc_bptc=true
''')
        pack = root / f'{game}.pck'
        for args in (['--import'], ['--export-pack', 'Linux', pack]):
            subprocess.run([godot, '--headless', '--path', project, *args], cwd=root,
                           env=dict(HOME=root, PATH='/usr/bin:/bin'), check=True)
        digest = sha256(pack.read_bytes()).hexdigest()
        pack.replace(OUT / pack.name)
        (OUT / f'{game}.sha256').write_text(digest + '\n')
        print(OUT / pack.name, digest)
