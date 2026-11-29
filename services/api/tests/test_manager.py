"""Connection manager tests. Pure asyncio, no FastAPI needed."""

import asyncio
import json

import pytest

from app.websocket.manager import CommandUncertain, ConnectionManager, ConnectorOffline
from app.websocket.protocol import Envelope


class FakeWebSocket:
    def __init__(self, fail_send: bool = False):
        self.sent: list[dict] = []
        self.accepted = False
        self.closed_with: int | None = None
        self.fail_send = fail_send

    async def accept(self):
        self.accepted = True

    async def send_text(self, text: str):
        if self.fail_send:
            raise RuntimeError("socket closed")
        self.sent.append(json.loads(text))

    async def close(self, code: int = 1000):
        self.closed_with = code


def command(correlation_id: str = "c1") -> dict:
    return {"correlation_id": correlation_id, "type": "command", "action": "ledger.list"}


def run(coro):
    return asyncio.run(coro)


def test_response_is_matched_by_correlation_id():
    async def scenario():
        mgr = ConnectionManager()
        ws = FakeWebSocket()
        await mgr.connect("dev1", ws)

        task = asyncio.create_task(mgr.send_command("dev1", command("abc"), timeout=2))
        await asyncio.sleep(0.01)
        assert ws.sent[0]["correlation_id"] == "abc"

        assert mgr.resolve("dev1", {"correlation_id": "abc", "type": "command.completed", "payload": {"x": 1}})
        result = await task
        assert result["payload"] == {"x": 1}
        assert mgr.connections["dev1"].pending == {}

    run(scenario())


def test_offline_connector_raises_and_sends_nothing():
    async def scenario():
        mgr = ConnectionManager()
        with pytest.raises(ConnectorOffline):
            await mgr.send_command("nobody", command())

    run(scenario())


def test_timeout_is_uncertain_not_failed():
    async def scenario():
        mgr = ConnectionManager()
        await mgr.connect("dev1", FakeWebSocket())
        with pytest.raises(CommandUncertain) as exc:
            await mgr.send_command("dev1", command(), timeout=0.05)
        assert not exc.value.accepted
        # The pending entry must be cleaned up after the timeout.
        assert mgr.connections["dev1"].pending == {}

    run(scenario())


def test_timeout_after_ack_reports_accepted():
    async def scenario():
        mgr = ConnectionManager()
        await mgr.connect("dev1", FakeWebSocket())
        task = asyncio.create_task(mgr.send_command("dev1", command("k"), timeout=0.1))
        await asyncio.sleep(0.01)
        mgr.mark_accepted("dev1", "k")
        with pytest.raises(CommandUncertain) as exc:
            await task
        assert exc.value.accepted

    run(scenario())


def test_disconnect_mid_flight_is_uncertain():
    async def scenario():
        mgr = ConnectionManager()
        await mgr.connect("dev1", FakeWebSocket())
        task = asyncio.create_task(mgr.send_command("dev1", command(), timeout=5))
        await asyncio.sleep(0.01)
        await mgr.disconnect("dev1")
        with pytest.raises(CommandUncertain):
            await task
        assert not mgr.is_online("dev1")

    run(scenario())


def test_send_failure_is_uncertain():
    async def scenario():
        mgr = ConnectionManager()
        await mgr.connect("dev1", FakeWebSocket(fail_send=True))
        with pytest.raises(CommandUncertain):
            await mgr.send_command("dev1", command(), timeout=1)

    run(scenario())


def test_reconnect_replaces_old_socket_and_fails_its_pending():
    async def scenario():
        mgr = ConnectionManager()
        old_ws, new_ws = FakeWebSocket(), FakeWebSocket()
        old_conn = await mgr.connect("dev1", old_ws)
        task = asyncio.create_task(mgr.send_command("dev1", command(), timeout=5))
        await asyncio.sleep(0.01)

        new_conn = await mgr.connect("dev1", new_ws)
        with pytest.raises(CommandUncertain):
            await task
        assert old_ws.closed_with == 1012
        assert mgr.connections["dev1"] is new_conn

        # The old socket's cleanup must not knock the new connection offline.
        await mgr.disconnect("dev1", old_conn)
        assert mgr.is_online("dev1")

    run(scenario())


def test_response_from_another_connector_cannot_resolve():
    async def scenario():
        mgr = ConnectionManager()
        await mgr.connect("dev1", FakeWebSocket())
        await mgr.connect("dev2", FakeWebSocket())
        task = asyncio.create_task(mgr.send_command("dev1", command("only-dev1"), timeout=0.1))
        await asyncio.sleep(0.01)

        # dev2 tries to answer dev1's command.
        assert not mgr.resolve("dev2", {"correlation_id": "only-dev1", "type": "command.completed"})
        with pytest.raises(CommandUncertain):
            await task

    run(scenario())


def test_envelope_validation():
    ok = Envelope.model_validate({"message_id": "m1", "type": "connector.heartbeat"})
    assert ok.protocol_version == "1.0" and ok.payload == {}
    with pytest.raises(Exception):
        Envelope.model_validate({"type": "connector.heartbeat"})  # missing message_id
