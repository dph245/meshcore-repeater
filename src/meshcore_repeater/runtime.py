"""Production entrypoint and passive health snapshot; never opens a radio itself."""
import argparse
import json
import os
from pathlib import Path
import time
from importlib.metadata import version

from .config import load_config
from .identity import load_identity

CONFIG = '/etc/meshcore-repeater/config.local.toml'
KEY = '/etc/meshcore-repeater/identity.key'
STATUS = Path('/run/meshcore-repeater/status.json')


def metadata():
    return dict(version=version('meshcore-repeater'),
                commit=os.environ.get('BUILD_COMMIT', 'unknown'),
                release=os.environ.get('RELEASE_TAG', 'unknown'))


def preflight():
    config = load_config(CONFIG)
    if config.identity_path != KEY:
        raise ValueError('Production identity path must be /etc/meshcore-repeater/identity.key')
    if config.mode != 'repeater':
        raise ValueError('Production requires mode=repeater')
    config.require_live_rf()
    load_identity(KEY)
    for radio in config.radios:
        if radio.token_env and not os.environ.get(radio.token_env):
            raise ValueError('Required radio credential is missing')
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
    parser = argparse.ArgumentParser()
    parser.add_argument('action', choices=['start', 'preflight', 'health', 'version'])
    args = parser.parse_args()
    try:
        if args.action == 'health':
            raise SystemExit(health())
        if args.action == 'version':
            print(json.dumps(metadata()))
            return
        config = preflight()
        print(json.dumps(dict(event='production_preflight_ok', **metadata())), flush=True)
        if args.action == 'start':
            import asyncio
            from .cli import _main
            asyncio.run(_main(config, enable_rf_tx=True))
    except (OSError, ValueError, RuntimeError, KeyError):
        # Do not echo configuration parser errors or untrusted credential content.
        parser.exit(1, 'Production validation/runtime failure; check mounts, permissions, configuration and radio state.\n')


if __name__ == '__main__':
    main()
