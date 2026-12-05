"""Production entrypoint and passive health snapshot; never opens a radio itself."""
import argparse
import json
import logging
import os
from pathlib import Path
import time
from importlib.metadata import version

from .config import load_config
from .config_errors import ConfigurationError
from .identity import load_identity

CONFIG = '/etc/meshcore-repeater/config.local.toml'
KEY = '/etc/meshcore-repeater/identity.key'
STATUS = Path('/run/meshcore-repeater/status.json')


def metadata():
    return dict(version=version('meshcore-repeater'),
                commit=os.environ.get('BUILD_COMMIT', 'unknown'),
                release=os.environ.get('RELEASE_TAG', 'unknown'))


class ProductionError(ValueError):
    """Only fixed, secret-free diagnostic text may be supplied here."""


def _checked(stage, operation, *args):
    try:
        return operation(*args)
    except FileNotFoundError:
        raise ProductionError(f'{stage}: file or parent directory missing; check bind mounts.') from None
    except PermissionError:
        raise ProductionError(f'{stage}: permission denied; container UID {os.getuid()} must be able to read it.') from None
    except IsADirectoryError:
        raise ProductionError(f'{stage}: expected a regular file, got a directory; check bind mounts.') from None
    except OSError:
        raise ProductionError(f'{stage}: cannot read file; check bind mounts and file type.') from None
    except ConfigurationError as error:
        raise ProductionError(f'{stage}: {error}') from None
    except (TypeError, ValueError) as error:
        # Allowlist our own identity errors; never echo parser or crypto errors.
        key_hints = {
            'Identity directory must be owned by this user with mode 0700':
                f'key_directory_permissions: parent must belong to UID {os.getuid()} with mode 0700.',
            'Identity must be a private, owned regular file with mode 0600':
                f'key_permissions: key must belong to UID {os.getuid()}, mode 0600, regular file, one hard link.',
            'Identity path must not contain symlinks':
                'key_symlink: identity path must not contain symlinks.',
            'Invalid identity key length':
                'key_length: expected existing binary identity of 32 or 64 bytes; do not generate a replacement.',
            'Invalid identity key': 'key_invalid: existing identity could not be decoded.',
            'Identity has a reserved routing prefix': 'key_prefix: identity has a reserved routing prefix.',
        }
        if stage == 'identity' and str(error) in key_hints:
            raise ProductionError(key_hints[str(error)]) from None
        raise ProductionError(f'{stage}: invalid configuration or data; contents suppressed.') from None


def preflight():
    config = _checked('configuration', load_config, CONFIG)
    if config.identity_path != KEY:
        raise ProductionError('identity_path: set private_key_file OR identity_path to '
                              '/etc/meshcore-repeater/identity.key in the mounted configuration.')
    if config.mode != 'repeater':
        raise ProductionError('mode: production requires mode="repeater".')
    _checked('rf_configuration', config.require_live_rf)
    _checked('identity', load_identity, KEY)
    for radio in config.radios:
        if radio.token_env and not os.environ.get(radio.token_env):
            raise ProductionError('radio_token: required credential is missing from the container environment.')
    return config


def publish_status(radios, mode):
    if os.environ.get('MESHCORE_STATUS') != '1':
        return
    state = dict(metadata(), timestamp=time.time(), pid=os.getpid(), mode=mode,
                 process='running', radios=[dict(
                     tcp_connected=getattr(r, '_sock', None) is not None,
                     receive_ready=getattr(r, '_receive_ready', False),
                     rf_ready=getattr(r, 'rf_ready', False)) for r in radios])
    temporary = STATUS.with_suffix('.tmp')
    temporary.write_text(json.dumps(state))
    temporary.replace(STATUS)


def health():
    state = json.loads(STATUS.read_text())
    os.kill(state['pid'], 0)
    fresh = 0 <= time.time() - state['timestamp'] < 15
    ready = bool(state['radios']) and all(r['tcp_connected'] and r['rf_ready'] for r in state['radios'])
    print(json.dumps(dict(state, fresh=fresh, ready=ready)))
    return 0 if fresh and ready else 1


def main():
    logging.basicConfig(level=logging.INFO, format="%(levelname)s %(name)s: %(message)s")
    parser = argparse.ArgumentParser()
    parser.add_argument('action', choices=['start', 'preflight', 'health', 'version'])
    args = parser.parse_args()
    stage = args.action
    try:
        if args.action == 'health':
            raise SystemExit(health())
        if args.action == 'version':
            print(json.dumps(metadata()))
            return
        stage = 'preflight'
        config = preflight()
        print(json.dumps(dict(event='production_preflight_ok', **metadata())), flush=True)
        if args.action == 'start':
            stage = 'runtime'
            import asyncio
            from .cli import _main
            asyncio.run(_main(config, enable_rf_tx=True))
    except ProductionError as error:
        parser.exit(1, f'Production preflight failed: {error}\n')
    except (OSError, ValueError, RuntimeError, KeyError):
        # Do not echo configuration parser errors or untrusted credential content.
        parser.exit(1, f'Production {stage} failed; details suppressed. '
                    'For runtime failures inspect preceding rf_state events; '
                    'for health failures check the process and status tmpfs.\n')


if __name__ == '__main__':
    main()
