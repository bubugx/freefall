"""Control requests never hold brain shutdown open. No capture, model or input."""

import asyncio
import json
import sys
from contextlib import asynccontextmanager, suppress
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock

import pytest
from websockets.asyncio.client import connect

from freefall import server
from freefall.config import Config
from ws_test_server import socket_dir


def test_cancelling_a_control_reader_closes_its_writer():
    async def run():
        hub = server.Hub(Config())
        reading = asyncio.Event()

        async def read():
            reading.set()
            await asyncio.Future()

        reader = SimpleNamespace(readline=read)
        writer = Mock(drain=AsyncMock())
        task = asyncio.create_task(hub.control(reader, writer))
        await reading.wait()
        task.cancel()
        with pytest.raises(asyncio.CancelledError):
            await task
        writer.close.assert_called_once()
        assert not hub._control_tasks

    asyncio.run(run())


def test_shutdown_cancels_concurrent_readers_and_an_app_call():
    async def run():
        hub = server.Hub(Config())
        entered, cleaned = asyncio.Event(), asyncio.Event()

        async def call(**request):
            entered.set()
            try:
                await asyncio.Future()
            finally:
                cleaned.set()

        hub.sessions.add(SimpleNamespaceSession(call))
        writers = [Mock(drain=AsyncMock()) for _ in range(3)]
        readers = [SimpleNamespace(readline=AsyncMock(return_value=b'{"op":"observe"}\n'))]
        readers.extend(asyncio.StreamReader() for _ in range(2))
        tasks = [asyncio.create_task(hub.control(r, w)) for r, w in zip(readers, writers)]
        await entered.wait()
        await hub.close_control()
        assert cleaned.is_set() and not hub._control_tasks
        assert all(t.cancelled() for t in tasks)
        for writer in writers:
            writer.close.assert_called_once()
            writer.write.assert_not_called()

    asyncio.run(run())


class SimpleNamespaceSession:
    def __init__(self, call):
        self.call = call


def test_shutdown_rejects_a_handler_accepted_just_before_the_listener_closed():
    async def run():
        hub = server.Hub(Config())
        await hub.close_control()
        reader, writer = Mock(), Mock()
        await hub.control(reader, writer)
        reader.readline.assert_not_called()
        writer.write.assert_not_called()
        writer.close.assert_called_once()
        assert not hub._control_tasks

    asyncio.run(run())


def test_shutdown_does_not_cancel_its_own_handler():
    async def run():
        hub = server.Hub(Config())

        async def call(**request):
            await hub.close_control()
            return "closed"

        hub.sessions.add(SimpleNamespaceSession(call))
        reader = SimpleNamespace(readline=AsyncMock(return_value=b'{"op":"tasks"}\n'))
        writer = Mock(drain=AsyncMock())
        await hub.control(reader, writer)
        assert json.loads(writer.write.call_args.args[0]) == {"value": "closed"}
        assert not hub._control_tasks

    asyncio.run(run())


@pytest.mark.parametrize(
    "error, expected", [(ValueError("busy"), "busy"), (RuntimeError("private"), "control request failed")]
)
def test_completed_control_errors_keep_their_mapping(error, expected):
    async def run():
        hub = server.Hub(Config())
        hub.sessions.add(SimpleNamespaceSession(AsyncMock(side_effect=error)))
        reader = SimpleNamespace(readline=AsyncMock(return_value=b'{"op":"tasks"}\n'))
        writer = Mock(drain=AsyncMock())
        await hub.control(reader, writer)
        assert json.loads(writer.write.call_args.args[0]) == {"error": expected}
        writer.close.assert_called_once()
        assert not hub._control_tasks

    asyncio.run(run())


@pytest.mark.parametrize(
    "transport", [pytest.param("unix", marks=pytest.mark.skipif(sys.platform == "win32", reason="POSIX socket")), "tcp"]
)
@pytest.mark.parametrize("pending", ["partial", "observe"])
def test_serving_exits_with_an_active_control_connection(monkeypatch, tmp_path, transport, pending):
    async def run():
        ready = asyncio.get_running_loop().create_future()
        listening = server.listen

        @asynccontextmanager
        async def capture(handler, *args, **kwargs):
            async with listening(handler, *args, **kwargs) as listener:
                ready.set_result((listener.sockets[0].getsockname()[1], handler.__self__))
                yield listener

        with socket_dir() as directory:
            path = Path(directory) / ("control.json" if transport == "tcp" else "control.sock")
            monkeypatch.setattr(server, "listen", capture)
            monkeypatch.setattr(server, "socket_path", lambda _: path)
            # Exercise the Windows token transport on every host, without
            # changing sys.platform for asyncio or any other module.
            monkeypatch.setattr(server, "sys", SimpleNamespace(platform="win32" if transport == "tcp" else "darwin"))
            cfg = Config(provider="fake", decider="fake", log_sessions=False, data_dir=str(tmp_path))
            serving = asyncio.create_task(server.serve("127.0.0.1", 0, cfg))
            writer = None
            try:
                port, hub = await asyncio.wait_for(ready, 2)
                async with connect(f"ws://127.0.0.1:{port}/v1/session", proxy=None) as ws:
                    await ws.send(json.dumps({"type": "session.create", "data": {"mode": "dry-run"}}))
                    for _ in range(2):
                        await ws.recv()
                    session = next(iter(hub.sessions))
                    waiting = asyncio.Event()
                    wait_first = session.ring.wait_first

                    async def frame():
                        waiting.set()
                        return await wait_first()

                    monkeypatch.setattr(session.ring, "wait_first", frame)
                    if transport == "tcp":
                        endpoint = json.loads(path.read_text(encoding="utf-8"))
                        reader, writer = await asyncio.open_connection("127.0.0.1", endpoint["port"])
                        payload = {"op": "observe", "token": endpoint["token"]}
                    else:
                        reader, writer = await asyncio.open_unix_connection(path)
                        payload = {"op": "observe"}
                    if pending == "observe":
                        writer.write(json.dumps(payload).encode() + b"\n")
                        await writer.drain()
                        await asyncio.wait_for(waiting.wait(), 2)
                    else:
                        writer.write(b'{"op":')
                        await writer.drain()
                        # Let the accepted handler reach readline, with no
                        # timing assertion about how fast the machine is.
                        await asyncio.sleep(0)
                    serving.cancel()
                    with pytest.raises(asyncio.CancelledError):
                        await asyncio.wait_for(serving, 1)
                    try:
                        assert await asyncio.wait_for(reader.read(), 1) == b""
                    except ConnectionResetError:
                        # Closing a socket with an unread partial request can
                        # reset its peer on Linux; both outcomes mean closed.
                        pass
                    assert not hub._control_tasks and not hub.sessions
                    assert not session.ring._waiters
                    if transport == "tcp":
                        assert not path.exists()
            finally:
                if writer is not None:
                    writer.close()
                    with suppress(ConnectionResetError):
                        await writer.wait_closed()
                serving.cancel()
                with suppress(asyncio.CancelledError):
                    await serving

    asyncio.run(run())
