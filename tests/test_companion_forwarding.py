"""Compare actual CLI RX/forwarding with optional companion sessions, without RF."""
import asyncio
import json
from pathlib import Path
import tempfile
from unittest.mock import AsyncMock, Mock

from meshcore_repeater.cli import run
from meshcore_repeater.config import CompanionConfig
from meshcore_repeater.identity import create_identity
from meshcore_repeater.radio import Reception
from meshcore_repeater.repeater import ManagedDispatcher
from test_companion import free_port, frame, read_frame
from test_repeater import config, live_rf, packet


async def test_companion_does_not_change_simulated_forwarding(monkeypatch):
    monkeypatch.setattr(ManagedDispatcher, '_client_repeat_delay_ms', lambda *args: 0)
    results = []
    with tempfile.TemporaryDirectory() as directory:
        root = Path(directory)
        create_identity(root / 'repeater.key')
        create_identity(root / 'companion.key')
        for state in ('disabled', 'connected', 'partial', 'disconnected', 'malformed'):
            options = CompanionConfig(enabled=state != 'disabled',
                identity_path=str(root / 'companion.key'), tcp_port=free_port())
            settings = config(mode='simulate', format='jsonl', identity_path=str(root / 'repeater.key'),
                              radio=live_rf(), companion=options, heartbeat_interval=0.01)
            radio = Mock(radio_id='lab', generation=0, _receive_ready=True, rf_ready=False)
            radio.heartbeat = AsyncMock()
            radio.send = AsyncMock(side_effect=AssertionError('RF send'))
            factory = Mock(return_value=radio)
            stopped = asyncio.Event()
            events = []
            task = asyncio.create_task(run(settings, stopped, factory=factory,
                                           emit=lambda line: events.append(json.loads(line))))
            writer = None
            try:
                async with asyncio.timeout(3):
                    while not radio.heartbeat.await_count:
                        assert not task.done()
                        await asyncio.sleep(0.001)
                if options.enabled:
                    reader, writer = await asyncio.open_connection('127.0.0.1', options.tcp_port)
                    if state == 'partial':
                        writer.write(b'<\x10\x00\x01')
                    elif state == 'malformed':
                        writer.write(b'<\xff\xff')
                        assert await asyncio.wait_for(reader.read(), 2) == b''
                    else:
                        writer.write(frame(b'\x16\x03'))
                        await read_frame(reader)
                    if state == 'disconnected':
                        writer.close()
                        await writer.wait_closed()
                # An empty incoming path avoids random local-prefix collisions.
                raw = packet().write_to()
                receive = factory.call_args.kwargs['on_receive']
                receive(Reception('test', 'lab', raw, -70, 5, generation=0))
                async with asyncio.timeout(3):
                    while not any(item['event'] == 'tx_simulated' for item in events):
                        assert not task.done()
                        await asyncio.sleep(0.001)
                # Duplicate reception must still be suppressed with a companion.
                receive(Reception('test', 'lab', raw, -70, 5, generation=0))
                await asyncio.sleep(0.05)
            finally:
                if writer is not None:
                    writer.close()
                    await writer.wait_closed()
                stopped.set()
                await asyncio.wait_for(task, 3)
            forwarded = [item for item in events if item['event'] == 'tx_simulated']
            assert len(forwarded) == 1
            results.append({key: forwarded[0][key] for key in
                            ('raw_sha256', 'path_hex', 'length', 'meshcore_id')})
            factory.assert_called_once()
            radio.send.assert_not_called()
            radio.cleanup.assert_called_once()
    assert all(result == results[0] for result in results)
