"""In-memory registry of connected connectors.

SINGLE-PROCESS ONLY. With multiple workers/replicas, a command can be
requested on a process that does not hold the connector's socket. Before
scaling out, route commands via Redis Pub/Sub (or a broker) with connector
ownership. Keep this module's public API (connect/disconnect/send_command/
resolve) so that swap stays local.
"""

from __future__ import annotations

import asyncio
import json
import time
from typing import TYPE_CHECKING, Any

if TYPE_CHECKING:  # pragma: no cover
    from fastapi import WebSocket


class ConnectorOffline(Exception):
    """No live socket for this connector. The command was NOT sent."""


class CommandUncertain(Exception):
    """The command was (or may have been) sent but no definitive result arrived.

    Covers response timeout and disconnect mid-flight. The operation may or may
    not have been applied in Tally, so callers must record UNCERTAIN, never
    FAILED, and reconcile before any retry.
    """

    def __init__(self, reason: str, accepted: bool = False):
        super().__init__(reason)
        self.reason = reason
        self.accepted = accepted


class ConnectorConnection:
    def __init__(self, websocket: "WebSocket"):
        self.websocket = websocket
        self.pending: dict[str, asyncio.Future] = {}
        self.accepted: set[str] = set()
        self.send_lock = asyncio.Lock()
        self.connected_at = time.time()
        self.last_seen = self.connected_at


class ConnectionManager:
    def __init__(self) -> None:
        self.connections: dict[str, ConnectorConnection] = {}

    def is_online(self, connector_id: str) -> bool:
        return connector_id in self.connections

    async def connect(self, connector_id: str, websocket: "WebSocket") -> ConnectorConnection:
        await websocket.accept()
        old = self.connections.get(connector_id)
        connection = ConnectorConnection(websocket)
        self.connections[connector_id] = connection
        if old is not None:
            # Same device reconnected: the old socket's in-flight commands are uncertain.
            self._fail_pending(old, "connector reconnected")
            try:
                await old.websocket.close(code=1012)
            except Exception:
                pass
        return connection

    async def disconnect(self, connector_id: str, connection: ConnectorConnection | None = None) -> None:
        current = self.connections.get(connector_id)
        if connection is not None and current is not connection:
            # A newer connection already replaced this one; only clean up the stale one.
            self._fail_pending(connection, "connector disconnected")
            return
        self.connections.pop(connector_id, None)
        target = connection or current
        if target is not None:
            self._fail_pending(target, "connector disconnected")

    def touch(self, connector_id: str) -> None:
        conn = self.connections.get(connector_id)
        if conn:
            conn.last_seen = time.time()

    async def send_command(
        self,
        connector_id: str,
        command: dict[str, Any],
        timeout: float = 60,
    ) -> dict[str, Any]:
        """Send a command and wait for command.completed / command.failed.

        Raises ConnectorOffline if nothing was sent, CommandUncertain on
        timeout or disconnect after sending.
        """
        connection = self.connections.get(connector_id)
        if connection is None:
            raise ConnectorOffline(f"connector {connector_id} is offline")

        correlation_id = command["correlation_id"]
        loop = asyncio.get_running_loop()
        future: asyncio.Future = loop.create_future()
        connection.pending[correlation_id] = future

        try:
            try:
                async with connection.send_lock:
                    await connection.websocket.send_text(json.dumps(command))
            except Exception as exc:
                # Socket write failed; we cannot be sure nothing reached the wire.
                raise CommandUncertain(f"send failed: {exc}") from exc

            try:
                return await asyncio.wait_for(future, timeout=timeout)
            except asyncio.TimeoutError:
                raise CommandUncertain(
                    f"no response within {timeout}s",
                    accepted=correlation_id in connection.accepted,
                )
        finally:
            connection.pending.pop(correlation_id, None)
            connection.accepted.discard(correlation_id)

    def mark_accepted(self, connector_id: str, correlation_id: str) -> None:
        conn = self.connections.get(connector_id)
        if conn and correlation_id in conn.pending:
            conn.accepted.add(correlation_id)

    def resolve(self, connector_id: str, message: dict[str, Any]) -> bool:
        """Complete the waiting request for message['correlation_id']."""
        conn = self.connections.get(connector_id)
        if conn is None:
            return False
        future = conn.pending.get(message.get("correlation_id", ""))
        if future is None or future.done():
            return False
        future.set_result(message)
        return True

    def resolve_uncertain(self, connector_id: str, correlation_id: str, reason: str) -> bool:
        """The connector says the outcome is unknown: wake the waiter now with CommandUncertain instead of
        letting it sit until the timeout. Returns False if nobody is waiting."""
        conn = self.connections.get(connector_id)
        if conn is None:
            return False
        future = conn.pending.get(correlation_id)
        if future is None or future.done():
            return False
        future.set_exception(CommandUncertain(reason, accepted=True))
        return True

    @staticmethod
    def _fail_pending(connection: ConnectorConnection, reason: str) -> None:
        for correlation_id, future in list(connection.pending.items()):
            if not future.done():
                future.set_exception(
                    CommandUncertain(reason, accepted=correlation_id in connection.accepted)
                )


manager = ConnectionManager()
