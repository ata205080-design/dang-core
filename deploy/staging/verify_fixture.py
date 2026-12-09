"""Loopback-only DANG staging smoke. No cloud credentials or provider requests."""
from __future__ import annotations

import asyncio
import json
import os
import secrets
import socket
from pathlib import Path

import httpx
import uvicorn
from websockets.asyncio.client import connect
from websockets.exceptions import InvalidStatus

from deploy.staging.app import create_staging_app


async def verify() -> None:
    token = secrets.token_urlsafe(36)
    os.environ["DANG_STAGING_FIXTURE_TOKEN"] = token
    app = create_staging_app()
    root = Path(__file__).resolve().parents[2]
    fixture = json.loads((root / "examples/customer-responder/demo-catalog.json").read_text())
    business = fixture["businesses"][0]
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as listener:
        listener.bind(("127.0.0.1", 0))
        port = listener.getsockname()[1]
        server = uvicorn.Server(uvicorn.Config(
            app, log_level="warning", access_log=False,
            ws="websockets-sansio", ws_max_size=16_384, ws_per_message_deflate=False,
        ))
        server_task = asyncio.create_task(server.serve(sockets=[listener]))
        headers = {"Authorization": f"Bearer {token}"}
        try:
            async with asyncio.timeout(15):
                while not server.started:
                    if server_task.done():
                        await server_task
                        raise RuntimeError("The test server did not start")
                    await asyncio.sleep(.02)
                async with httpx.AsyncClient(
                    base_url=f"http://127.0.0.1:{port}", trust_env=False,
                ) as client:
                    health = (await client.get("/health")).json()
                    assert health["status"] == "ok"
                    status = (await client.get("/staging")).json()
                    assert status == {
                        "environment": "staging", "data": "synthetic", "provider_calls": False,
                        "audio_loopback": True, "business": business["slug"],
                    }
                    page = await client.get("/")
                    assert "آزمایشگاه دَنگ" in page.text
                    assert (await client.post("/v1/agent/run")).status_code == 404
                    chat = f"/v1/customer/{business['slug']}/chat"
                    result = await client.post(chat, json={"message": "چای موجوده؟"})
                    assert result.json()["kind"] == "answered"
                    order = {"message": "پیگیری سفارش", "order_ref": business["orders"][0]["reference"]}
                    assert (await client.post(chat, json=order)).json()["kind"] == "verification_required"
                    assert (await client.post(chat, json=order, headers=headers)).json()["kind"] == "answered"
                prefix = (
                    f"ws://127.0.0.1:{port}/v1/voice/live?"
                    f"organization_id={business['organization_id']}&consent=voice-v1"
                )
                try:
                    async with connect(prefix + "&mode=conversation", proxy=None):
                        raise AssertionError("Voice opened without a staff session")
                except InvalidStatus as exc:
                    assert exc.response.status_code == 403
                for mode in ("conversation", "conversation_3_8", "translation"):
                    url = prefix + "&mode=" + mode
                    if mode == "translation":
                        url += "&target_language=fa"
                    async with connect(url, additional_headers=headers, proxy=None) as ws:
                        assert json.loads(await ws.recv()) == {"type": "ready", "sample_rate_hz": 24_000}
                        await ws.send(b"\x01\x12" * 640)
                        pcm = await ws.recv()
                        assert isinstance(pcm, bytes) and len(pcm) == 1920 and not any(pcm)
                    await asyncio.sleep(.05)
                    print(f"PASS WebSocket fixture: {mode}")
                print("PASS health page, customer test, login boundary and all three audio modes (fixture)")
        finally:
            server.should_exit = True
            try:
                await asyncio.wait_for(server_task, timeout=5)
            except TimeoutError:
                server_task.cancel()


if __name__ == "__main__":
    asyncio.run(verify())
