"""Produce the compiled FPS fixture. Capture needs only the resulting PCK."""
from hashlib import sha256
from pathlib import Path
import subprocess
from tempfile import TemporaryDirectory
from zipfile import ZipFile

from capture import ENGINE, OUT, engine, fetch

REV = '185fd2326d74a5cf858cffc616f87cf9696f9cc0'


if __name__ == '__main__':
    OUT.mkdir(mode=0o700, parents=True, exist_ok=True)
    archive = fetch(OUT / 'starter-kit-fps.zip', f'https://codeload.github.com/KenneyNL/Starter-Kit-FPS/zip/{REV}',
                    '6f2a8cb34261a07a922de665bb86a750cc6c6191f9c37ebf4fda98b93252aa89')
    with TemporaryDirectory(dir=OUT) as tmp:
        root = Path(tmp)
        godot = engine(root, OUT / ENGINE)
        with ZipFile(archive) as z:
            z.extractall(root)
        project = root / f'Starter-Kit-FPS-{REV}'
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
        pack = root / 'blaster.pck'
        for args in (['--import'], ['--export-pack', 'Linux', pack]):
            subprocess.run([godot, '--headless', '--path', project, *args], cwd=root,
                           env=dict(HOME=root, PATH='/usr/bin:/bin'), check=True)
        digest = sha256(pack.read_bytes()).hexdigest()
        pack.replace(OUT / pack.name)
        (OUT / 'blaster.sha256').write_text(digest + '\n')
        print(OUT / pack.name, digest)
