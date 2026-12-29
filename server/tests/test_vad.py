from __future__ import annotations

import math

import numpy as np
import pytest

from live_subtitle_bridge.audio import SAMPLE_RATE, FrameSplitter, float32_to_pcm16, pcm16_to_float32, rms
from live_subtitle_bridge.config import VadConfig
from live_subtitle_bridge.vad import EnergyVad, VadSegmenter

FRAME = 512
FRAME_S = FRAME / SAMPLE_RATE  # 0.032s


def tone_frame(amp: float = 0.3, i0: int = 0) -> np.ndarray:
    n = np.arange(i0, i0 + FRAME)
    return (amp * np.sin(2 * math.pi * 440.0 * n / SAMPLE_RATE)).astype(np.float32)


def silence_frame() -> np.ndarray:
    return np.zeros(FRAME, dtype=np.float32)


def cfg(**kw) -> VadConfig:
    base = dict(backend="energy", threshold=0.5, neg_threshold=0.35, min_speech_ms=250, min_silence_ms=550, pre_roll_ms=200, max_segment_s=14.0, idle_flush_ms=900, tail_ms=150)
    base.update(kw)
    return VadConfig(**base)


# ---------------------------------------------------------------------- audio
def test_pcm_roundtrip():
    audio = np.array([0.0, 0.5, -0.5, 0.99], dtype=np.float32)
    data = float32_to_pcm16(audio)
    back = pcm16_to_float32(data)
    assert back.shape == audio.shape
    assert np.allclose(back, audio, atol=1e-3)


def test_pcm_ignores_odd_trailing_byte():
    data = float32_to_pcm16(np.array([0.25, -0.25], dtype=np.float32)) + b"\x01"
    out = pcm16_to_float32(data)
    assert out.shape == (2,)


def test_frame_splitter_handles_remainders():
    splitter = FrameSplitter(FRAME)
    samples = np.arange(FRAME * 2 + 100, dtype=np.float32) / 100000.0
    frames = splitter.push(samples[:FRAME + 7])
    assert len(frames) == 1
    assert splitter.pending_samples == 7
    frames2 = splitter.push(samples[FRAME + 7:])
    assert len(frames2) == 1
    assert all(f.size == FRAME for f in frames2)
    assert splitter.pending_samples == 100


def test_energy_vad_distinguishes_tone_and_silence():
    vad = EnergyVad()
    for _ in range(3):
        assert vad.prob(silence_frame()) == 0.0
    assert vad.prob(tone_frame()) == 1.0
    assert rms(tone_frame()) > 0.1


# -------------------------------------------------------------------- segmenter
def make_seg(**kw) -> VadSegmenter:
    partial_interval_ms = kw.pop("partial_interval_ms", 450)
    return VadSegmenter(EnergyVad(), cfg(**kw), partial_interval_ms=partial_interval_ms)


def test_segmenter_partial_then_final_with_silence():
    seg = make_seg()
    events = []
    t = 100.0
    # 16개 톤 프레임(512ms)
    for i in range(16):
        events += seg.feed(tone_frame(i0=i * FRAME), t)
        t += FRAME_S
    partials = [e for e in events if e.kind == "partial"]
    assert len(partials) == 1  # 14프레임(448ms)마다
    assert partials[0].segment_id == "s0001"
    # 17개 무음 프레임(544ms) → 문장 끝
    for _ in range(17):
        events += seg.feed(silence_frame(), t)
        t += FRAME_S
    finals = [e for e in events if e.kind == "final"]
    assert len(finals) == 1
    fin = finals[0]
    assert fin.segment_id == "s0001"
    # 16 tone + tail 5 = 21 프레임
    assert abs(fin.duration_s - 21 * FRAME_S) < 1e-6
    assert fin.trigger_time == pytest.approx(t - FRAME_S)
    assert not seg.in_speech


def test_segmenter_drops_too_short_segments():
    seg = make_seg()
    events = []
    t = 0.0
    for i in range(3):  # 96ms < min_speech 250ms
        events += seg.feed(tone_frame(i0=i * FRAME), t)
        t += FRAME_S
    for _ in range(18):
        events += seg.feed(silence_frame(), t)
        t += FRAME_S
    assert [e for e in events if e.kind == "final"] == []
    assert seg.current_segment_id == ""
    # 다음 구간 번호는 s0002 (번호는 구간 시작 시 증가)
    for i in range(12):
        events += seg.feed(tone_frame(i0=i * FRAME), t)
        t += FRAME_S
    events += seg.flush(t)
    finals = [e for e in events if e.kind == "final"]
    assert len(finals) == 1 and finals[0].segment_id == "s0002"


def test_segmenter_pre_roll_is_included():
    seg = make_seg()
    t = 0.0
    events = []
    for _ in range(4):  # 무음 4프레임(128ms) — pre-roll 200ms(6프레임) 안에 들어감
        events += seg.feed(silence_frame(), t)
        t += FRAME_S
    for i in range(10):
        events += seg.feed(tone_frame(i0=i * FRAME), t)
        t += FRAME_S
    events += seg.flush(t)
    fin = [e for e in events if e.kind == "final"][0]
    # 4 pre + 10 tone (+tail 없음: flush는 마지막 프레임이 speech)
    assert abs(fin.duration_s - 14 * FRAME_S) < 1e-6
    assert fin.first_audio_time == pytest.approx(0.0)


def test_segmenter_max_length_splits_and_continues():
    seg = make_seg(max_segment_s=1.0)  # 31프레임
    events = []
    t = 0.0
    for i in range(70):
        events += seg.feed(tone_frame(i0=i * FRAME), t)
        t += FRAME_S
    finals = [e for e in events if e.kind == "final"]
    assert len(finals) >= 2
    assert finals[0].segment_id == "s0001"
    assert finals[1].segment_id == "s0002"
    assert finals[0].duration_s == pytest.approx(31 * FRAME_S)
    assert seg.in_speech  # 두 번째 구간이 아직 진행 중


def test_segmenter_idle_flush_via_tick():
    seg = make_seg()
    t = 0.0
    events = []
    for i in range(12):
        events += seg.feed(tone_frame(i0=i * FRAME), t)
        t += FRAME_S
    assert seg.in_speech
    # 마지막 프레임 후 0.9초 경과 → tick에서 flush
    events += seg.tick(t - FRAME_S + 0.5)
    assert [e for e in events if e.kind == "final"] == []
    events += seg.tick(t - FRAME_S + 0.95)
    finals = [e for e in events if e.kind == "final"]
    assert len(finals) == 1
    assert finals[0].trigger_time == pytest.approx(t - FRAME_S + 0.95)
    assert not seg.in_speech


def test_segmenter_flush_emits_nothing_when_idle():
    seg = make_seg()
    assert seg.flush(10.0) == []


def test_segmenter_no_partial_during_trailing_silence():
    seg = make_seg()
    t = 0.0
    events = []
    for i in range(16):
        events += seg.feed(tone_frame(i0=i * FRAME), t)
        t += FRAME_S
    n_partials_before = len([e for e in events if e.kind == "partial"])
    for _ in range(10):  # 아직 endpoint 전(320ms < 550ms)
        events += seg.feed(silence_frame(), t)
        t += FRAME_S
    assert len([e for e in events if e.kind == "partial"]) == n_partials_before
