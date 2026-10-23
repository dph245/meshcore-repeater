"""Explicit offline image checks: python tests/container_smoke.py IMAGE.

Uses only throwaway dummy identity/configuration and containers with --network none.
"""
import os
from pathlib import Path
import subprocess
import sys
import tempfile

image = sys.argv[1]

def docker(*args, ok=True):
    result = subprocess.run(['docker', *args], text=True, capture_output=True)
    if ok:
        assert result.returncode == 0, result.stderr
    else:
        assert result.returncode != 0, 'Expected controlled failure'
    return result

base = ['run', '--rm', '--network', 'none', '--read-only', '--cap-drop', 'ALL',
        '--security-opt', 'no-new-privileges:true',
        '--tmpfs', '/run/meshcore-repeater:uid=10001,gid=10001,mode=0700']
with tempfile.TemporaryDirectory(prefix='meshcore-dummy-') as directory:
    root = Path(directory)
    config = (Path(__file__).resolve().parents[1] / 'config.example.toml').read_text()
    config = config.replace('mode = "observe" # observe', 'mode = "repeater" # observe')
    config = config.replace('identity_path = "~/.local/share/meshcore-repeater/identity.key"',
                            'identity_path = "/etc/meshcore-repeater/identity.key"')
    config = config.replace('allow_unverified_hardware = false', 'allow_unverified_hardware = true')
    (root / 'config.local.toml').write_text(config)
    setup = ['run', '--rm', '--network', 'none', '--user', '0:0',
             '--mount', f'type=bind,src={root},dst=/fixture', '--entrypoint', 'python', image]
    try:
        docker(*setup, '-c', '''
from pathlib import Path
import os
from meshcore_repeater.identity import create_identity
p=Path('/fixture')
p.chmod(0o700)
os.chown(p,0,0)
create_identity(p/'identity.key')
for f in p.iterdir():
    f.chmod(0o600)
    os.chown(f,10001,10001)
''')
        mounts = []
        for name in ('config.local.toml', 'identity.key'):
            mounts += ['--mount', f'type=bind,src={root/name},dst=/etc/meshcore-repeater/{name},readonly']
        docker(*base, image, 'version')
        docker(*base, image, 'preflight', ok=False)
        docker(*base, '--mount', f'type=bind,src={root}/absent,dst=/missing,readonly', image, 'preflight', ok=False)
        for _ in range(2):
            docker(*base, *mounts, image, 'preflight')
        public = []
        for _ in range(2):
            public.append(docker(*base, *mounts, '--entrypoint', 'python', image, '-c',
                'from meshcore_repeater.identity import load_identity; '
                'print(load_identity("/etc/meshcore-repeater/identity.key").get_public_key().hex())').stdout)
        assert public[0] == public[1]
        docker(*base, *mounts, '--entrypoint', 'python', image, '-c', '''
import os
from pathlib import Path
from meshcore_repeater.runtime import publish_status, health
from meshcore_repeater.cli import _main
assert os.getuid()==10001
for path in ('/write-test','/etc/meshcore-repeater/identity.key'):
    try:
        with open(path,'ab'): pass
    except OSError: pass
    else: raise AssertionError('Writable protected path')
class Radio:
    _sock=object()
    _receive_ready=True
    rf_ready=True
publish_status([Radio()], 'repeater')
assert health()==0
''')
        docker(*base, '--entrypoint', 'python', image, '-c', '''
from pathlib import Path
assert not Path('/etc/meshcore-repeater/identity.key').exists()
assert not Path('/etc/meshcore-repeater/config.local.toml').exists()
assert not Path('/build').exists()
assert not list(Path('/').glob('**/config.local.toml'))
''')
        docker(*setup, '-c', "from pathlib import Path; Path('/fixture/identity.key').chmod(0o644)")
        docker(*base, *mounts, image, 'preflight', ok=False)
    finally:
        docker(*setup, '-c', f"import os; from pathlib import Path; [os.chown(p,{os.getuid()},{os.getgid()}) for p in [Path('/fixture'), *Path('/fixture').iterdir()]]")
print('Container smoke checks passed: offline preflight, missing/bad mounts, permissions, identity persistence, read-only filesystem, passive health, image contents.')
