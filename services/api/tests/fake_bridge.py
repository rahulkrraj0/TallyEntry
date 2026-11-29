"""A scripted stand-in for the TallyEntry Bridge that speaks the real wire format over a real WebSocket."""

import asyncio
import json

import httpx
from websockets.asyncio.client import connect


async def pair(
    base: str,
    code: str,
    device_id: str = "dev-1",
    name: str = "Test PC",
    machine_fingerprints: list[str] | None = None,
) -> httpx.Response:
    async with httpx.AsyncClient(base_url=base + "/api/v1") as c:
        return await c.post(
            "/connectors/pair",
            json={
                "code": code,
                "device_id": device_id,
                "device_name": name,
                "machine_fingerprints": machine_fingerprints if machine_fingerprints is not None else ["a" * 64],
            },
        )


class FakeBridge:
    def __init__(self, ws_url: str, token: str, machine_fingerprints: list[str] | None = None):
        self.ws_url, self.token, self.ws = ws_url, token, None
        self.machine_fingerprints = machine_fingerprints or []

    async def __aenter__(self):
        self.ws = await connect(self.ws_url, additional_headers={"Authorization": f"Bearer {self.token}"})
        await self.send({
            "type": "register",
            "agent_version": "test",
            "device_name": "Test PC",
            "machine_fingerprints": self.machine_fingerprints,
        })
        return self

    async def __aexit__(self, *exc):
        await self.ws.close()

    async def send(self, msg: dict):
        await self.ws.send(json.dumps(msg))

    async def recv(self, timeout: float = 5) -> dict:
        return json.loads(await asyncio.wait_for(self.ws.recv(), timeout))

    # ---- canned replies in the Bridge's wire format ----
    async def reply_companies(self, cmd, companies):
        await self.send({"type": "query.result", "correlation_id": cmd["correlation_id"], "query": "companies", "ok": True,
                         "companies": [{"guid": g, "name": n, "version": "TallyPrime 6.0"} for g, n in companies]})

    async def event(self, cmd_or_id, event, status="success", correlation=True, **extra):
        job = cmd_or_id["job"]["id"] if isinstance(cmd_or_id, dict) else cmd_or_id
        msg = {"type": "job.event", "event": event, "job_id": job, "status": status, **extra}
        if correlation and isinstance(cmd_or_id, dict):
            msg["correlation_id"] = cmd_or_id["correlation_id"]
        await self.send(msg)


async def register_company(base, api_headers, connector_token, ws_url, connector_id, guid="guid-demo", name="Demo Co"):
    """Discover one company through a connected fake Bridge; returns the API's company id."""
    async with FakeBridge(ws_url, connector_token) as b:
        async with httpx.AsyncClient(base_url=base + "/api/v1", headers=api_headers, timeout=15) as c:
            t = asyncio.create_task(c.post(f"/connectors/{connector_id}/companies/discover"))
            cmd = await b.recv()
            assert cmd["type"] == "query" and cmd["query"] == "companies"
            await b.reply_companies(cmd, [(guid, name)])
            r = await t
            assert r.status_code == 200, r.text
            return r.json()[0]["id"]
