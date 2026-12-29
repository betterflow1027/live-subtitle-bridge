#!/usr/bin/env python3
"""테스트 클라이언트 — WAV(16kHz mono 16-bit)를 서버 WebSocket으로 흘려보내고 자막을 출력한다.

맥 미니에서 실제 파이프라인(Whisper+번역)을 서버 없이 확인할 때 쓴다.
  server/.venv/bin/python server/tools/stream_wav.py --url ws://127.0.0.1:8765/ws/stream \\
      --token "$TOKEN" --wav ~/test.wav
"""
from __future__ import annotations

import argparse
import asyncio
import json
import statistics
import sys
import time
import uuid
import wave

import websockets


def read_wav(path: str) -> tuple[bytes, float]:
    with wave.open(path, "rb") as w:
        channels = w.getnchannels()
        width = w.getsampwidth()
        rate = w.getframerate()
        frames = w.getnframes()
        data = w.readframes(frames)
    if channels != 1 or width != 2 or rate != 16000:
        raise SystemExit(
            f"16kHz mono 16-bit WAV가 필요합니다 (현재 {rate}Hz, {channels}ch, {width * 8}bit). "
            "server/tools/make_test_wav.py 로 만드세요."
        )
    return data, frames / 16000.0


async def run(args: argparse.Namespace) -> int:
    pcm, audio_sec = read_wav(args.wav)
    headers = {"Authorization": f"Bearer {args.token}"} if args.token else {}
    chunk_bytes = int(16000 * 2 * args.chunk_ms / 1000)
    chunk_bytes -= chunk_bytes % 2

    started_wall = time.time()
    lat: dict[str, list[int]] = {"partial": [], "final": []}
    totals = {"partial": 0, "final": 0, "ko": 0}
    first_partial_at: float | None = None
    ready = asyncio.Event()
    stopped = asyncio.Event()
    failed = asyncio.Event()

    async with websockets.connect(args.url, additional_headers=headers, max_size=4 * 1024 * 1024) as ws:
        start_msg: dict = {"type": "start", "session_id": f"test-{uuid.uuid4().hex[:6]}", "provider": args.provider}
        if args.model:
            start_msg["model"] = args.model
        await ws.send(json.dumps(start_msg))

        async def receiver() -> None:
            nonlocal first_partial_at
            try:
                async for raw in ws:
                    msg = json.loads(raw)
                    kind = msg.get("type")
                    if kind == "ready":
                        print(f"READY {json.dumps(msg, ensure_ascii=False)}", flush=True)
                        ready.set()
                    elif kind == "subtitle":
                        status = msg.get("status")
                        totals[status] = totals.get(status, 0) + 1
                        if msg.get("ko"):
                            totals["ko"] += 1
                        if status == "partial" and first_partial_at is None:
                            first_partial_at = time.time() - started_wall
                        if msg.get("latency_ms") is not None:
                            lat.setdefault(status, []).append(int(msg["latency_ms"]))
                        print(
                            f"[{time.time() - started_wall:6.2f}s] {status:7s} {msg.get('id', ''):6s} "
                            f"lat={msg.get('latency_ms')}ms EN: {msg.get('en', '')} | KO: {msg.get('ko') or '-'}",
                            flush=True,
                        )
                    elif kind in ("stopped", "error", "notice", "provider"):
                        print(f"[{kind}] {json.dumps(msg, ensure_ascii=False)}", flush=True)
                        if kind == "stopped":
                            stopped.set()
                        if kind == "error":
                            failed.set()
            except websockets.ConnectionClosed:
                pass

        recv_task = asyncio.create_task(receiver())
        try:
            await asyncio.wait_for(ready.wait(), timeout=30.0)
        except asyncio.TimeoutError:
            print("서버가 ready를 보내지 않았습니다(30초).", file=sys.stderr)
            recv_task.cancel()
            return 1

        print(f"▸ {audio_sec:.1f}초 오디오를 {args.chunk_ms}ms 조각으로 전송합니다 (배속 {args.speed}x)…", flush=True)
        stream_start = time.time()
        for offset in range(0, len(pcm), chunk_bytes):
            await ws.send(pcm[offset:offset + chunk_bytes])
            if args.speed > 0:
                target = stream_start + (offset + chunk_bytes) / (16000 * 2) / args.speed
                delay = target - time.time()
                if delay > 0:
                    await asyncio.sleep(delay)
            if failed.is_set():
                break
        await ws.send(json.dumps({"type": "stop"}))
        try:
            await asyncio.wait_for(stopped.wait(), timeout=args.timeout)
        except asyncio.TimeoutError:
            print("⚠️ stop 응답(stopped)을 받지 못했습니다", file=sys.stderr)
        recv_task.cancel()

    print("\n── 요약 ──────────────────────────────")
    print(f"오디오 길이 {audio_sec:.1f}s, partial {totals['partial']}건, final {totals['final']}건, 한글 포함 {totals['ko']}건")
    if first_partial_at is not None:
        print(f"첫 partial 도착: 스트리밍 시작 후 {first_partial_at:.2f}s")
    for status in ("partial", "final"):
        values = lat.get(status, [])
        if values:
            print(
                f"{status} latency_ms — 최소 {min(values)} / 중앙값 {int(statistics.median(values))} / 최대 {max(values)} (n={len(values)}, 서버 처리 기준)"
            )
    return 0


def main() -> int:
    p = argparse.ArgumentParser(description="live-subtitle-bridge 테스트 스트리머")
    p.add_argument("--url", default="ws://127.0.0.1:8765/ws/stream")
    p.add_argument("--token", default="")
    p.add_argument("--wav", required=True)
    p.add_argument("--provider", default=None)
    p.add_argument("--model", default=None)
    p.add_argument("--chunk-ms", type=int, default=100)
    p.add_argument("--speed", type=float, default=1.0, help="1.0=실시간, 0=최대 속도")
    p.add_argument("--timeout", type=float, default=30.0)
    args = p.parse_args()
    return asyncio.run(run(args))


if __name__ == "__main__":
    sys.exit(main())
