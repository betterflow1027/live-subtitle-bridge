from __future__ import annotations

import asyncio
import math
from pathlib import Path

import numpy as np
import pytest

from live_subtitle_bridge.audio import SAMPLE_RATE, float32_to_pcm16
from live_subtitle_bridge.config import Config, VadConfig
from live_subtitle_bridge.pipeline import SessionPipeline
from live_subtitle_bridge.stt import FakeSTT
from live_subtitle_bridge.translate import ProviderRegistry
from live_subtitle_bridge.vad import EnergyVad, VadSegmenter

CHUNK_SAMPLES = 1600  # 100ms


def make_cfg(tmp_path: Path, **kw) -> Config:
    cfg = Config(
        token="t",
        transcripts_dir=str(tmp_path / "transcripts"),
        partial_interval_ms=450,
        partial_translate_interval_ms=100,
        context_sentences=3,
        vad=VadConfig(backend="energy", min_speech_ms=250, min_silence_ms=550, pre_roll_ms=200, max_segment_s=14.0, idle_flush_ms=900, tail_ms=150),
    )
    for k, v in kw.items():
        setattr(cfg, k, v)
    return cfg


def sine_pcm(seconds: float, amp: float = 0.3, start_sample: int = 0) -> bytes:
    n = int(round(seconds * SAMPLE_RATE))
    idx = np.arange(start_sample, start_sample + n)
    samples = (amp * np.sin(2 * math.pi * 440.0 * idx / SAMPLE_RATE)).astype(np.float32)
    return float32_to_pcm16(samples)


def silence_pcm(seconds: float) -> bytes:
    return b"\x00\x00" * int(round(seconds * SAMPLE_RATE))


def make_pipeline(tmp_path: Path, cfg: Config | None = None):
    cfg = cfg or make_cfg(tmp_path)
    messages: list[dict] = []
    stt = FakeSTT()
    vad = EnergyVad()
    segmenter = VadSegmenter(vad, cfg.vad, partial_interval_ms=cfg.partial_interval_ms)
    registry = ProviderRegistry(cfg, fake=True)
    pipeline = SessionPipeline(cfg, stt, segmenter, registry, messages.append)
    return pipeline, messages


async def wait_until(predicate, timeout: float = 5.0):
    deadline = asyncio.get_running_loop().time() + timeout
    while asyncio.get_running_loop().time() < deadline:
        if predicate():
            return True
        await asyncio.sleep(0.01)
    return False


async def feed_buffer(pipeline: SessionPipeline, pcm: bytes, t0: float, step_delay: float = 0.03) -> float:
    t = t0
    for off in range(0, len(pcm), CHUNK_SAMPLES * 2):
        pipeline.feed_audio(pcm[off:off + CHUNK_SAMPLES * 2], t)
        t += CHUNK_SAMPLES / SAMPLE_RATE
        await asyncio.sleep(step_delay)
    return t


async def test_pipeline_partial_final_translation_and_transcript(tmp_path: Path):
    pipeline, messages = make_pipeline(tmp_path)
    ready = await pipeline.start(provider="ollama")
    assert ready["type"] == "ready"
    assert ready["provider"] == "ollama" and ready["model"] == "fake-model"
    assert ready["fallback_reason"] is None
    assert messages[0] == ready

    pcm = sine_pcm(1.2) + silence_pcm(0.8)
    await feed_buffer(pipeline, pcm, 10.0)
    # partial이 final보다 먼저 나와야 한다
    ok = await wait_until(lambda: any(m.get("type") == "subtitle" and m["status"] == "final" and m.get("ko") for m in messages))
    assert ok, messages

    subtitles = [m for m in messages if m.get("type") == "subtitle"]
    partials = [m for m in subtitles if m["status"] == "partial"]
    finals = [m for m in subtitles if m["status"] == "final"]
    assert partials, "partial 자막이 있어야 한다"
    assert all(p["id"] == "s0001" for p in subtitles)
    # 필수 스키마 필드
    for m in subtitles:
        for key in ("id", "status", "en", "ko", "latency_ms"):
            assert key in m
        assert isinstance(m["latency_ms"], int) and m["latency_ms"] >= 0
        assert "type" in m and m["type"] == "subtitle"
    # partial은 점점 길어지고 final은 더 길다
    assert len(partials[0]["en"].split()) <= len(finals[0]["en"].split())
    assert finals[-1]["ko"] == f"[KO] {finals[-1]['en']}"
    assert finals[-1]["en"].startswith("This is a deterministic fake transcript")
    assert "translate_ms" in finals[-1]

    result = await pipeline.stop(timeout=5.0)
    assert result["segments"] == 1
    assert result["transcript_path"]
    path = Path(result["transcript_path"])
    assert path.exists()
    text = path.read_text(encoding="utf-8")
    assert "**EN**: " + finals[-1]["en"] in text
    assert "**KO**: " + finals[-1]["ko"] in text


async def test_pipeline_ignores_audio_before_start(tmp_path: Path):
    pipeline, messages = make_pipeline(tmp_path)
    pipeline.feed_audio(sine_pcm(0.5), 0.0)
    assert messages == []
    await pipeline.start()
    pipeline.feed_audio(sine_pcm(0.5), 1.0)
    await pipeline.stop(timeout=2.0)


async def test_pipeline_two_segments_and_context(tmp_path: Path):
    pipeline, messages = make_pipeline(tmp_path)
    await pipeline.start(provider="ollama")
    t = 0.0
    # 문장 1 → 침묵 → 문장 2 → 침묵
    t = await feed_buffer(pipeline, sine_pcm(1.0) + silence_pcm(0.8), t)
    t = await feed_buffer(pipeline, sine_pcm(1.0, start_sample=SAMPLE_RATE * 2) + silence_pcm(0.8), t)
    ok = await wait_until(
        lambda: len([m for m in messages if m.get("type") == "subtitle" and m["status"] == "final" and m.get("ko")]) >= 2
    )
    assert ok, messages
    ids = sorted({m["id"] for m in messages if m.get("type") == "subtitle"})
    assert ids == ["s0001", "s0002"]
    # 문맥: 두 번째 번역 요청에는 첫 문장이 context로 들어갔는지 — FakeTranslator는 context를 쓰지 않으므로
    # 파이프라인 내부 context를 확인한다
    assert len(pipeline._context) == 2
    assert pipeline._context[0][0].startswith("This is a deterministic")
    result = await pipeline.stop(timeout=5.0)
    assert result["segments"] == 2


async def test_pipeline_provider_fallback_ready_payload(tmp_path: Path):
    cfg = make_cfg(tmp_path)
    messages: list[dict] = []
    segmenter = VadSegmenter(EnergyVad(), cfg.vad, partial_interval_ms=450)
    registry = ProviderRegistry(cfg, fake=True)
    pipeline = SessionPipeline(cfg, FakeSTT(), segmenter, registry, messages.append)
    ready = await pipeline.start(provider="claude", model=None)
    assert ready["provider"] == "claude"
    assert ready["provider_mode"] == "fake"
    await pipeline.stop(timeout=2.0)


async def test_pipeline_switch_provider_emits_provider_message(tmp_path: Path):
    pipeline, messages = make_pipeline(tmp_path)
    await pipeline.start(provider="ollama")
    await pipeline.handle_control({"type": "config", "provider": "gemini", "model": "gemini-x"})
    prov = [m for m in messages if m.get("type") == "provider"]
    assert prov and prov[-1]["provider"] == "gemini" and prov[-1]["model"] == "fake-model"
    await pipeline.stop(timeout=2.0)


async def test_pipeline_control_errors_and_ping(tmp_path: Path):
    pipeline, messages = make_pipeline(tmp_path)
    await pipeline.handle_control({"type": "ping", "t": 123})
    assert any(m.get("type") == "pong" and m.get("t") == 123 for m in messages)
    await pipeline.handle_control({"type": "bogus"})
    assert any(m.get("type") == "error" and m["code"] == "unknown_type" for m in messages)
    await pipeline.handle_control({"type": "config", "provider": "ollama"})
    assert any(m.get("type") == "error" and m["code"] == "not_started" for m in messages)
    await pipeline.stop(timeout=1.0)


async def test_pipeline_stop_flushes_open_segment(tmp_path: Path):
    pipeline, messages = make_pipeline(tmp_path)
    await pipeline.start()
    await feed_buffer(pipeline, sine_pcm(0.8), 0.0)  # 침묵 없이 말하다가 stop
    result = await pipeline.stop(timeout=5.0)
    finals = [m for m in messages if m.get("type") == "subtitle" and m["status"] == "final"]
    assert len(finals) >= 1
    assert all(f["id"] == "s0001" for f in finals)
    assert finals[-1]["ko"].startswith("[KO] ")
    assert result["segments"] == 1
    assert result["transcript_path"] is not None


async def test_pipeline_stop_is_idempotent(tmp_path: Path):
    pipeline, _messages = make_pipeline(tmp_path)
    await pipeline.start()
    r1 = await pipeline.stop(timeout=2.0)
    r2 = await pipeline.stop(timeout=2.0)
    assert r1["session_id"] == r2["session_id"]
    assert r2["segments"] == 0 and r2["transcript_path"] is None


async def test_pipeline_tick_idle_flush(tmp_path: Path):
    pipeline, messages = make_pipeline(tmp_path)
    await pipeline.start()
    await feed_buffer(pipeline, sine_pcm(0.8), 0.0)
    # 오디오가 끊긴 뒤 1.0초 경과 → tick이 구간을 확정
    pipeline.tick(0.8 + 0.5)
    assert not any(m.get("type") == "subtitle" and m["status"] == "final" for m in messages)
    pipeline.tick(0.8 + 1.1)
    ok = await wait_until(lambda: any(m.get("type") == "subtitle" and m["status"] == "final" for m in messages))
    assert ok
    await pipeline.stop(timeout=3.0)
