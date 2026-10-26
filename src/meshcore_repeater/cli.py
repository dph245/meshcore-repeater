"""Async lifecycle and Linux signal handling."""
import argparse
import asyncio
import logging
import os
import signal

from .companion import start_companion
from .config import load_config
from .config_errors import ConfigurationError
from .observer import record
from .radio import RxOnlyRadio, RepeaterRadio
from .identity import create_identity, load_identity
from .repeater import Backend, ManagedDispatcher
from .diagnostics import RoutingTrace, now
from .mqtt import Publisher, observer_metadata
from .noise import NoiseMonitor
from .event_logging import EventLogger


async def run(config, stop, *, factory=None, emit=print, enable_rf_tx=False):
    if config.mode == "repeater" and not enable_rf_tx:
        raise ValueError("repeater requires --enable-rf-tx on every start")
    if enable_rf_tx and config.mode != "repeater":
        raise ValueError("--enable-rf-tx requires mode=repeater")
    identity = load_identity(config.identity_path) if config.mode != "observe" or any(b.enabled for b in config.mqtt_brokers) or config.noise_floor.enabled else None
    if config.mode == "repeater":
        config.require_live_rf()
    if factory is None:
        factory = RepeaterRadio if config.mode == "repeater" else RxOnlyRadio
    events = EventLogger(config.logging, config.format, emit)
    loop = asyncio.get_running_loop()
    radios = []
    dispatcher = None
    maintenance = None
    companion = None
    publishers = []
    noise_tasks = []
    from .runtime import publish_status
    async def report_status():
        previous = {}
        while True:
            publish_status(radios, config.mode)
            for radio in radios:
                state = (getattr(radio, '_receive_ready', False), radio.generation)
                if previous.get(radio.radio_id) != state:
                    events(dict(event='connection_state', radio_id=radio.radio_id,
                                receive_ready=state[0], generation=state[1]))
                    previous[radio.radio_id] = state
            await asyncio.sleep(2)
    # Validate all credentials before opening any endpoint.
    tokens = {}
    for entry in config.radios:
        token = os.environ.get(entry.token_env) if entry.token_env else ""
        if token is None or (entry.token_env and not token):
            raise ValueError(f"Missing token environment variable for radio {entry.id}")
        tokens[entry.id] = token
    async def report_statistics():
        while True:
            await asyncio.sleep(config.logging.statistics_interval)
            events.statistics(dispatcher, publishers)
    root = logging.getLogger()
    previous_level = root.level
    root.setLevel(config.logging.level)
    for handler in root.handlers:
        handler.addFilter(events.limiter)
    status_task = asyncio.create_task(report_status())
    statistics_task = asyncio.create_task(report_statistics())
    try:
        for index, broker in enumerate(config.mqtt_brokers):
            if not broker.enabled:
                continue
            publisher = Publisher(broker, config.name, identity.get_public_key().hex().upper())
            if isinstance(config.mqtt, tuple):
                publisher.client_id += f"-{index + 1}"
            publisher.identity = identity
            publisher.status_metadata = observer_metadata(config.radio)
            publishers.append(publisher)
            publisher.start()
        for entry in config.radios:
            if stop.is_set():
                break
            backend = None

            def receive(rx):
                if stop.is_set():
                    return
                item = record(rx)
                for publisher in publishers:
                    publisher.observe(rx, item["meshcore_id"])
                item["mode"] = config.mode
                events(item)
                if rx.forwarding_block_reason:
                    trace = RoutingTrace(item, config.mode, "policy_blocked", rx.forwarding_block_reason)
                    trace.emit_decision(events)
                elif backend is not None and backend.callback is not None:
                    backend.receive(rx, item)
                elif config.mode == "observe":
                    trace = RoutingTrace(item, config.mode, "policy_blocked", "observe_mode")
                    trace.emit_decision(events)

            options = config.radio.driver_options() if config.radio else {}
            if config.mode == "repeater":
                def rf_state(item):
                    loop.call_soon_threadsafe(events, item)
                options.update(allow_rf_tx=True, rf_config=config.radio, on_rf_state=rf_state,
                               on_tx_state=lambda item: events(item))
            else:
                events(dict(event="rf_state", timestamp=now(), radio_id=entry.id,
                    configured=config.radio.parameters() if config.radio else None,
                    applied=None, verified=None, hardware_state="unknown", rf_ready=False,
                    reason="rx_only_no_configuration_sent", mode=config.mode,
                    airtime_profile_source="radio" if config.radio else "legacy_estimates"))
            radio = factory(radio_id=entry.id, host=entry.host, port=entry.port,
                            connect_timeout=entry.connect_timeout, token=tokens[entry.id],
                            on_receive=receive, **options)
            radios.append(radio)
            if identity is not None and config.mode != "observe":
                backend = Backend(config, radio, lambda item: events(item))
                dispatcher = ManagedDispatcher(backend, identity, config)
                maintenance = asyncio.create_task(dispatcher.run_forever())
                events(dict(event="startup", mode=config.mode, name=config.name,
                                        public_key=identity.get_public_key().hex(),
                                        ack_extra_transmissions=config.ack.extra_transmissions,
                                        ack_spacing_ms=config.ack.spacing_ms, log_level=config.logging.level))
            radio.set_event_loop(loop)
            # Cancellation must not race cleanup against begin() spawning a worker.
            startup = asyncio.create_task(asyncio.to_thread(radio.begin))
            try:
                await asyncio.shield(startup)
            except asyncio.CancelledError:
                await startup
                raise
            if config.mode == "repeater" and not radio.rf_ready:
                raise RuntimeError("RF startup check failed; TX remains blocked (see rf_state)")
            if config.noise_floor.enabled:
                monitor = NoiseMonitor(config.noise_floor, radio, config.name, identity.get_public_key().hex().upper(),
                    lambda item: events(item), publishers)
                await monitor.sample()
                noise_tasks.append(asyncio.create_task(monitor.run()))
            if dispatcher is not None:
                dispatcher.local_services.start()
        if not stop.is_set():
            companion = await start_companion(config, identity)
        while not stop.is_set():
            try:
                await asyncio.wait_for(stop.wait(), config.heartbeat_interval)
            except TimeoutError:
                await asyncio.gather(*(radio.heartbeat() for radio in radios))
    finally:
        if companion is not None:
            await companion.stop()
        for task in noise_tasks:
            task.cancel()
        await asyncio.gather(*noise_tasks, return_exceptions=True)
        for publisher in publishers:
            publisher.stopping.set()
        statistics_task.cancel()
        await asyncio.gather(statistics_task, return_exceptions=True)
        status_task.cancel()
        await asyncio.gather(status_task, return_exceptions=True)
        for radio in radios:
            if isinstance(radio, RepeaterRadio):
                radio.disarm()
        try:
            if dispatcher is not None:
                await dispatcher.close()
            if maintenance is not None:
                await maintenance
        finally:
            results = await asyncio.gather(*(asyncio.to_thread(r.cleanup) for r in radios),
                                           return_exceptions=True)
            await asyncio.gather(*(asyncio.to_thread(p.close) for p in publishers))
            events.statistics(dispatcher, publishers)
            events(dict(event='shutdown', mode=config.mode))
            for handler in root.handlers:
                handler.removeFilter(events.limiter)
            root.setLevel(previous_level)
            for result in results:
                if isinstance(result, BaseException):
                    raise result


async def _main(config, enable_rf_tx=False):
    stop = asyncio.Event()
    loop = asyncio.get_running_loop()
    for sig in (signal.SIGINT, signal.SIGTERM):
        loop.add_signal_handler(sig, stop.set)
    try:
        await run(config, stop, emit=lambda line: print(line, flush=True), enable_rf_tx=enable_rf_tx)
    finally:
        for sig in (signal.SIGINT, signal.SIGTERM):
            loop.remove_signal_handler(sig)


def main():
    parser = argparse.ArgumentParser(description="Single-radio MeshCore forwarder; default observe-only")
    parser.add_argument("--config", required=True, help="TOML configuration path")
    parser.add_argument("--check-config", action="store_true", help="validate without connecting")
    parser.add_argument("--enable-rf-tx", action="store_true", help="explicit live TX opt-in for repeater mode")
    parser.add_argument("--init-identity", action="store_true", help="create identity offline and exit")
    args = parser.parse_args()
    logging.basicConfig(level=logging.INFO, format="%(levelname)s %(name)s: %(message)s")
    try:
        config = load_config(args.config)
        if args.init_identity:
            if args.enable_rf_tx or args.check_config:
                raise ValueError("Identity initialization must be a separate offline invocation")
            identity = create_identity(config.identity_path)
            print(f"Identity created; public key: {identity.get_public_key().hex()}")
            return
        if args.check_config:
            if config.mode == "repeater":
                config.require_live_rf()
            print(f"Configuration valid: one radio, mode={config.mode}; no connection opened")
            return
        asyncio.run(_main(config, args.enable_rf_tx))
    except ConfigurationError as error:
        parser.exit(1, f"Configuration invalid: {error}\n")
    except OSError:
        parser.exit(1, "Error: cannot read required file; check existence, permissions and file type\n")
    except (ValueError, RuntimeError) as error:
        parser.exit(1, f"Error: {error}\n")


if __name__ == "__main__":
    main()
