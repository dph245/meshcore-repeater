"""Async lifecycle and Linux signal handling."""
import argparse
import asyncio
import logging
import os
import signal

from .config import load_config
from .observer import format_record, record
from .radio import RxOnlyRadio


async def run(config, stop, *, factory=RxOnlyRadio, emit=print):
    loop = asyncio.get_running_loop()
    radios = []
    # Validate all credentials before opening any endpoint.
    tokens = {}
    for entry in config.radios:
        token = os.environ.get(entry.token_env) if entry.token_env else ""
        if token is None or (entry.token_env and not token):
            raise ValueError(f"Missing token environment variable for radio {entry.id}")
        tokens[entry.id] = token
    try:
        for entry in config.radios:
            if stop.is_set():
                break
            radio = factory(radio_id=entry.id, host=entry.host, port=entry.port,
                            connect_timeout=entry.connect_timeout, token=tokens[entry.id],
                            on_receive=lambda rx: emit(format_record(record(rx), config.format)))
            radios.append(radio)
            radio.set_event_loop(loop)
            # Cancellation must not race cleanup against begin() spawning a worker.
            startup = asyncio.create_task(asyncio.to_thread(radio.begin))
            try:
                await asyncio.shield(startup)
            except asyncio.CancelledError:
                await startup
                raise
        while not stop.is_set():
            try:
                await asyncio.wait_for(stop.wait(), config.heartbeat_interval)
            except TimeoutError:
                await asyncio.gather(*(radio.heartbeat() for radio in radios))
    finally:
        results = await asyncio.gather(*(asyncio.to_thread(r.cleanup) for r in radios),
                                       return_exceptions=True)
        for result in results:
            if isinstance(result, BaseException):
                raise result


async def _main(config):
    stop = asyncio.Event()
    loop = asyncio.get_running_loop()
    for sig in (signal.SIGINT, signal.SIGTERM):
        loop.add_signal_handler(sig, stop.set)
    try:
        await run(config, stop, emit=lambda line: print(line, flush=True))
    finally:
        for sig in (signal.SIGINT, signal.SIGTERM):
            loop.remove_signal_handler(sig)


def main():
    parser = argparse.ArgumentParser(description="OpenHop TCP observer with enforced RX-only")
    parser.add_argument("--config", required=True, help="TOML configuration path")
    parser.add_argument("--check-config", action="store_true", help="validate without connecting")
    args = parser.parse_args()
    logging.basicConfig(level=logging.INFO, format="%(levelname)s %(name)s: %(message)s")
    try:
        config = load_config(args.config)
        if args.check_config:
            print(f"Configuration valid: {len(config.radios)} radio(s), RX-only")
            return
        asyncio.run(_main(config))
    except (OSError, ValueError, RuntimeError) as error:
        parser.exit(1, f"Error: {error}\n")


if __name__ == "__main__":
    main()
