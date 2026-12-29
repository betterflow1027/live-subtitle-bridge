"""실제 uvicorn 프로세스 + WebSocket 클라이언트로 프로토콜을 끝까지 검증한다.

STT/번역은 fake 백엔드(LSB_STT_BACKEND=fake, LSB_TRANSLATOR_FAKE=1)로 돌린다.
Apple Silicon의 mlx-whisper·Ollama 실측이 아니라 서버 코드·프로토콜·저장 경로의 검증이다.
"""
from __future__ import annotations

import asyncio
import json
import math
import os
import socket
import subprocess
import sys
import time
import urllib.error
import urllib.request
from pathlib import Path

import numpy as np
import pytest
import websockets

SERVER_DIR = Path(__file__).resolve().parents[1]
TOKEN = "secret-token-123"
SAMPLE_RATE = 16000


def free_port() -> int:
    sock = socket.socket()
    sock.bind(("127.0.0.1", 0))
    port = sock.getsockname()[1]
    sock.close()
    return port


def sine_pcm(seconds: float, amp: float = 0.3) -> bytes:
    n = int(round(seconds * SAMPLE_RATE))
    idx = np.arange(n)
    samples = (amp * np.sin(2 * math.pi * 440.0 * idx / SAMPLE_RATE))
    return (np.clip(samples, -1, 1) * 32767).astype("<i2").tobytes()


def silence_pcm(seconds: float) -> bytes:
    return b"\x00\x00" * int(round(seconds * SAMPLE_RATE))


@pytest.fixture(scope="module")
def server(tmp_path_factory):
    tmp = tmp_path_factory.mktemp("lsb-e2e")
    port = free_port()
    env = dict(os.environ)
    env.update(
        {
            "LSB_DATA_DIR": str(tmp / "data"),
            "LSB_TRANSCRIPTS_DIR": str(tmp / "transcripts"),
            "LSB_TOKEN": TOKEN,
            "LSB_PORT": str(port),
            "LSB_HOST": "127.0.0.1",
            "LSB_STT_BACKEND": "fake",
            "LSB_TRANSLATOR_FAKE": "1",
            "LSB_VAD_BACKEND": "energy",
            "LSB_SILERO_MODEL_PATH": str(tmp / "missing.onnx"),
            "LSB_LOG_LEVEL": "WARNING",
            "PYTHONPATH": str(SERVER_DIR),
        }
    )
    proc = subprocess.Popen(
        [sys.executable, "-m", "live_subtitle_bridge"],
        cwd=str(SERVER_DIR),
        env=env,
        stdout=subprocess.PIPE,
        stderr=subprocess.STDOUT,
        text=True,
    )
    base = f"http://127.0.0.1:{port}"
    deadline = time.time() + 20
    healthy = False
    while time.time() < deadline:
        if proc.poll() is not None:
            break
        try:
            req = urllib.request.Request(base + "/health", headers={"Authorization": f"Bearer {TOKEN}"})
            with urllib.request.urlopen(req, timeout=1) as resp:
                if resp.status == 200:
                    healthy = True
                    break
        except Exception:
            time.sleep(0.15)
    if not healthy:
        proc.kill()
        output = proc.stdout.read() if proc.stdout else ""
        raise RuntimeError(f"server did not start:\n{output}")
    try:
        yield {"port": port, "base": base, "ws": f"ws://127.0.0.1:{port}/ws/stream", "tmp": tmp}
    finally:
        proc.terminate()
        try:
            proc.wait(timeout=5)
        except subprocess.TimeoutExpired:
            proc.kill()


def http_get(url: str, token: str | None = None):
    headers = {"Authorization": f"Bearer {token}"} if token else {}
    req = urllib.request.Request(url, headers=headers)
    return urllib.request.urlopen(req, timeout=3)


def test_root_is_public(server):
    with http_get(server["base"] + "/") as resp:
        data = json.loads(resp.read())
    assert data["name"] == "live-subtitle-bridge" and "version" in data


def test_health_requires_token(server):
    with pytest.raises(urllib.error.HTTPError) as exc:
        http_get(server["base"] + "/health")
    assert exc.value.code == 401
    with pytest.raises(urllib.error.HTTPError) as exc2:
        http_get(server["base"] + "/health", token="wrong")
    assert exc2.value.code == 401


def test_health_reports_fake_backends(server):
    with http_get(server["base"] + "/health", token=TOKEN) as resp:
        data = json.loads(resp.read())
    assert data["status"] == "ok"
    assert data["stt"]["backend"] == "fake"
    assert data["stt"]["model"] == "fake-stt"
    assert data["vad"] == "energy"
    assert data["default_provider"] == "ollama"
    for name in ("ollama", "claude", "gemini"):
        assert name in data["providers"]
        assert data["providers"][name]["available"] is True


async def recv_json(ws, timeout: float = 10.0) -> dict:
    raw = await asyncio.wait_for(ws.recv(), timeout=timeout)
    return json.loads(raw)


async def recv_until(ws, predicate, timeout: float = 15.0) -> list[dict]:
    msgs: list[dict] = []
    loop = asyncio.get_running_loop()
    deadline = loop.time() + timeout
    while True:
        remaining = deadline - loop.time()
        if remaining <= 0:
            raise AssertionError(f"조건을 만족하는 메시지를 받지 못했습니다. 받은 메시지: {msgs}")
        msg = await recv_json(ws, timeout=remaining)
        msgs.append(msg)
        if predicate(msg):
            return msgs


async def test_ws_unauthorized(server):
    async with websockets.connect(
        server["ws"], additional_headers={"Authorization": "Bearer wrong-token"}
    ) as ws:
        msg = await recv_json(ws)
        assert msg["type"] == "error" and msg["code"] == "unauthorized"
        with pytest.raises(websockets.exceptions.ConnectionClosed) as exc:
            await ws.recv()
        assert exc.value.rcvd.code == 4401


async def test_ws_end_to_end(server):
    headers = {"Authorization": f"Bearer {TOKEN}"}
    async with websockets.connect(server["ws"], additional_headers=headers, max_size=4 * 1024 * 1024) as ws:
        await ws.send(json.dumps({"type": "start", "provider": "claude", "session_id": "e2e-test"}))
        ready = await recv_json(ws)
        assert ready["type"] == "ready"
        assert ready["provider"] == "claude"
        assert ready["model"] == "fake-model"
        assert ready["session_id"] == "e2e-test"
        assert ready["fallback_reason"] is None

        await ws.send(json.dumps({"type": "ping", "t": 7}))
        pong = await recv_json(ws)
        assert pong == {"type": "pong", "t": 7}

        pcm = sine_pcm(1.2) + silence_pcm(0.8)
        chunk = 3200
        for off in range(0, len(pcm), chunk):
            await ws.send(pcm[off:off + chunk])
            await asyncio.sleep(0.06)  # 실시간 스트리밍처럼 조금씩 보낸다

        msgs = await recv_until(
            ws,
            lambda m: m.get("type") == "subtitle" and m.get("status") == "final" and bool(m.get("ko")),
            timeout=20.0,
        )
        subtitles = [m for m in msgs if m.get("type") == "subtitle"]
        assert subtitles[0]["status"] == "partial"
        assert all(m["id"] == "s0001" for m in subtitles)
        final = subtitles[-1]
        assert final["en"].startswith("This is a deterministic fake transcript")
        assert final["ko"] == f"[KO] {final['en']}"
        for key in ("id", "status", "en", "ko", "latency_ms"):
            assert key in final
        assert isinstance(final["latency_ms"], int) and final["latency_ms"] >= 0

        await ws.send(json.dumps({"type": "stop"}))
        msgs2 = await recv_until(ws, lambda m: m.get("type") == "stopped", timeout=15.0)
        stopped = msgs2[-1]
        assert stopped["session_id"] == "e2e-test"
        assert stopped["segments"] == 1
        assert stopped["transcript_path"]
        transcript = Path(stopped["transcript_path"])
        assert transcript.exists()
        content = transcript.read_text(encoding="utf-8")
        assert final["en"] in content and final["ko"] in content
        assert "claude / fake-model" in content


async def test_ws_query_token_auth(server):
    url = server["ws"] + f"?token={TOKEN}"
    async with websockets.connect(url, max_size=4 * 1024 * 1024) as ws:
        await ws.send(json.dumps({"type": "start"}))
        ready = await recv_json(ws)
        assert ready["type"] == "ready"
        assert ready["provider"] == "ollama"
        await ws.send(json.dumps({"type": "stop"}))
        stopped = await recv_until(ws, lambda m: m.get("type") == "stopped", timeout=10.0)
        assert stopped[-1]["segments"] == 0
        assert stopped[-1]["transcript_path"] is None
