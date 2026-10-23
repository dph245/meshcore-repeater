"""Offline vectors from MeshCore src/Identity.cpp validatePrivateKey."""
import getpass
import hashlib
import os
from pathlib import Path
import subprocess
import sys

import pytest

from meshcore_repeater import identity_cli as cli
from meshcore_repeater.identity import load_identity

# Public test material from the official firmware, never a production identity.
KEY = bytes.fromhex(
    '7065e18fd9fabb70c1ed90dca19907de698c88b709ea146eafd93d9b830c7b60'
    'c4681193c79bbc39945ba8064104bb618f8fd7a84a0af6f57033d6e8ddcd6471')
PUBLIC = '1ec77175b0918ed206f9ae04ec136d6d5d4315bb26305427f645b492e9350c10'


def test_official_vector_and_roundtrip(tmp_path, capsys):
    source = tmp_path / 'source.hex'
    source.write_text(KEY.hex().upper() + '\n')
    source.chmod(0o600)
    binary, exported, again = [tmp_path / x for x in ('identity.key', 'identity.hex', 'again.key')]
    cli.main(['import', '--input', str(source), '--output', str(binary)])
    cli.main(['export', '--input', str(binary), '--output', str(exported)])
    cli.main(['import', '--input', str(exported), '--output', str(again)])
    cli.main(['show-public', '--input', str(again)])
    assert binary.read_bytes() == again.read_bytes() == KEY
    assert exported.read_text() == KEY.hex() + '\n'
    assert capsys.readouterr().out.splitlines() == [PUBLIC]
    assert load_identity(binary).get_public_key().hex() == PUBLIC
    for path in (binary, exported, again):
        assert path.stat().st_mode & 0o777 == 0o600


def test_rfc8032_expanded_vector():
    # RFC8032 section 7.1 test 1, expanded using firmware keypair.c rules.
    key = bytearray(hashlib.sha512(bytes.fromhex(
        '9d61b19deffd5a60ba844af492ec2cc44449c5697b326919703bac031cae7f60')).digest())
    key[0] &= 248
    key[31] = (key[31] & 63) | 64
    assert cli.validate_key(bytes(key)).get_public_key().hex() == (
        'd75a980182b10ab7d54bfed3c964073a0ee172f3daa62325af021a68f707511a')


@pytest.mark.parametrize('text', ['00' * 64, 'ab' * 32, 'ab' * 65, 'gg' * 64,
                                     '0x' + KEY.hex(), KEY.hex()[:64] + ' ' + KEY.hex()[64:]])
def test_invalid_hex(text):
    with pytest.raises(ValueError):
        cli.decode_hex(text)


@pytest.mark.parametrize('index,mask', [(0, 1), (31, 128), (31, 64)])
def test_invalid_scalar(index, mask):
    key = bytearray(KEY)
    key[index] ^= mask
    with pytest.raises(ValueError):
        cli.validate_key(bytes(key))


@pytest.mark.parametrize('kind', ['permissions', 'directory_mode', 'symlink', 'hardlink', 'directory', 'fifo', 'seed'])
def test_bad_input(tmp_path, kind, capsys):
    source = tmp_path / 'input.key'
    source.write_bytes(KEY)
    source.chmod(0o600)
    if kind == 'permissions':
        source.chmod(0o644)
    elif kind == 'directory_mode':
        tmp_path.chmod(0o755)
    elif kind in ('symlink', 'hardlink'):
        other = tmp_path / 'other'
        if kind == 'symlink':
            other.symlink_to(source)
        else:
            os.link(source, other)
        source = other
    elif kind in ('directory', 'fifo'):
        source.unlink()
        source.mkdir() if kind == 'directory' else os.mkfifo(source)
    elif kind == 'seed':
        source.write_bytes(KEY[:32])
    output = tmp_path / 'out.hex'
    with pytest.raises(SystemExit):
        cli.main(['export', '--input', str(source), '--output', str(output)])
    assert not output.exists()
    captured = capsys.readouterr()
    assert not captured.out and KEY.hex() not in captured.err


@pytest.mark.parametrize('symlink', [False, True])
def test_no_overwrite(tmp_path, symlink):
    target = tmp_path / 'target'
    target.write_bytes(b'preserve')
    output = tmp_path / 'out'
    if symlink:
        output.symlink_to(target)
    else:
        output.write_bytes(b'preserve')
    with pytest.raises(FileExistsError):
        cli.write_private(output, KEY)
    assert output.read_bytes() == target.read_bytes() == b'preserve'
    assert not list(tmp_path.glob('.identity-*'))


def test_hidden_prompt(tmp_path, monkeypatch, capsys):
    monkeypatch.setattr(getpass, 'getpass', lambda prompt: KEY.hex())
    cli.main(['import', '--output', str(tmp_path / 'identity.key')])
    assert capsys.readouterr().out == ""


def test_refuse_echo_fallback(tmp_path, monkeypatch):
    import warnings
    def fallback(prompt):
        warnings.warn('Cannot hide input', getpass.GetPassWarning)
        pytest.fail('Must not read echoed input')
    monkeypatch.setattr(getpass, 'getpass', fallback)
    with pytest.raises(SystemExit):
        cli.main(['import', '--output', str(tmp_path / 'identity.key')])
    assert not list(tmp_path.iterdir())


def test_module_entrypoint(tmp_path):
    key = tmp_path / 'identity.key'
    cli.write_private(key, KEY)
    result = subprocess.run([sys.executable, '-m', 'meshcore_repeater.identity_cli',
                             'show-public', '--input', str(key)], capture_output=True, text=True)
    assert result.returncode == 0 and result.stdout.strip() == PUBLIC


def test_invalid_import_does_not_generate(tmp_path, monkeypatch, capsys):
    secret = 'invalid-private-input'
    monkeypatch.setattr(getpass, 'getpass', lambda prompt: secret)
    with pytest.raises(SystemExit):
        cli.main(['import', '--output', str(tmp_path / 'identity.key')])
    assert not list(tmp_path.iterdir())
    captured = capsys.readouterr()
    assert secret not in captured.err and not captured.out


def test_output_directory_permissions(tmp_path):
    tmp_path.chmod(0o755)
    with pytest.raises(ValueError):
        cli.write_private(tmp_path / 'identity.key', KEY)
    assert not list(tmp_path.iterdir())


def test_reserved_prefix():
    from openhop_core.protocol import LocalIdentity
    for number in range(4096):
        expanded = bytearray(hashlib.sha512(number.to_bytes(32, 'little')).digest())
        expanded[0] &= 248
        expanded[31] = (expanded[31] & 63) | 64
        key = bytes(expanded)
        if LocalIdentity(key).get_public_key()[0] in (0, 255):
            with pytest.raises(ValueError, match='Reserved'):
                cli.validate_key(key)
            break
    else:
        pytest.fail('No reserved-prefix fixture found')


def system_cli(*args, cwd=None):
    # The system interpreter with all site-packages and PYTHONPATH disabled.
    # This also proves the launcher does not rely on an installed project.
    import shutil
    python = shutil.which('python3', path='/usr/bin:/bin')
    assert python is not None
    tool = Path(__file__).resolve().parents[1] / 'tools/identity.py'
    return subprocess.run([python, '-I', '-S', str(tool), *map(str, args)],
                          cwd=cwd, capture_output=True, text=True, timeout=10)


def test_system_python_roundtrip(tmp_path):
    source, binary, exported, again = [tmp_path / name for name in
                                      ('source.hex', 'identity.key', 'identity.hex', 'again.key')]
    cli.write_private(source, (KEY.hex().upper() + '\n').encode('ascii'))
    for args in [
        ('import', '--input', source, '--output', binary),
        ('export', '--input', binary, '--output', exported),
        ('import', '--input', exported, '--output', again),
    ]:
        result = system_cli(*args, cwd=tmp_path)
        assert result.returncode == 0, result.stderr
        assert result.stdout == result.stderr == ''
    assert binary.read_bytes() == again.read_bytes() == KEY
    assert exported.read_bytes() == (KEY.hex() + '\n').encode('ascii')
    for path in (binary, exported, again):
        assert path.stat().st_mode & 0o777 == 0o600
    result = system_cli('import', '--input', source, '--output', binary)
    assert result.returncode == 1
    assert binary.read_bytes() == KEY
    assert KEY.hex() not in result.stdout + result.stderr


@pytest.mark.parametrize('kind', ['invalid_hex', 'invalid_scalar', 'permissions', 'directory_mode'])
def test_system_python_rejects_input(tmp_path, kind):
    source, output = tmp_path / 'source.hex', tmp_path / 'identity.key'
    cli.write_private(source, KEY.hex().encode('ascii'))
    if kind == 'invalid_hex':
        source.write_bytes(b'not-private-hex')
    elif kind == 'invalid_scalar':
        source.write_bytes(b'00' * 64)
    elif kind == 'permissions':
        source.chmod(0o644)
    else:
        tmp_path.chmod(0o755)
    result = system_cli('import', '--input', source, '--output', output)
    assert result.returncode == 1 and not output.exists()
    assert result.stdout == ''
    assert source.read_text() not in result.stderr


def test_system_python_public_requires_crypto(tmp_path):
    binary = tmp_path / 'identity.key'
    cli.write_private(binary, KEY)
    result = system_cli('show-public', '--input', binary)
    assert result.returncode == 1 and result.stdout == ''
    assert 'Docker image' in result.stderr
    assert KEY.hex() not in result.stderr
