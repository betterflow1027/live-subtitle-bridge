"""PCM 오디오 유틸 — 16kHz mono 16-bit little-endian."""
from __future__ import annotations

import numpy as np

SAMPLE_RATE = 16000
BYTES_PER_SAMPLE = 2

# Silero VAD(16kHz)가 요구하는 프레임 길이: 512 샘플 = 32ms
VAD_FRAME_SAMPLES = 512
VAD_FRAME_MS = VAD_FRAME_SAMPLES * 1000.0 / SAMPLE_RATE


def pcm16_to_float32(data: bytes) -> np.ndarray:
    """s16le 바이트 → float32 [-1, 1). 홀수 바이트는 버린다."""
    if len(data) < 2:
        return np.zeros(0, dtype=np.float32)
    if len(data) % 2:
        data = data[:-1]
    return np.frombuffer(data, dtype="<i2").astype(np.float32) / 32768.0


def float32_to_pcm16(audio: np.ndarray) -> bytes:
    clipped = np.clip(audio, -1.0, 1.0)
    return (clipped * 32767.0).astype("<i2").tobytes()


class FrameSplitter:
    """임의 길이의 float32 PCM을 고정 길이(기본 512샘플) 프레임으로 잘라 준다."""

    def __init__(self, frame_samples: int = VAD_FRAME_SAMPLES):
        if frame_samples <= 0:
            raise ValueError("frame_samples must be positive")
        self.frame_samples = frame_samples
        self._buf = np.zeros(0, dtype=np.float32)

    @property
    def pending_samples(self) -> int:
        return int(self._buf.size)

    def push(self, samples: np.ndarray) -> list[np.ndarray]:
        if samples.size == 0:
            return []
        data = np.concatenate([self._buf, samples.astype(np.float32, copy=False)])
        n = self.frame_samples
        count = data.size // n
        frames = [data[i * n:(i + 1) * n].copy() for i in range(count)]
        self._buf = data[count * n:].copy()
        return frames

    def reset(self) -> None:
        self._buf = np.zeros(0, dtype=np.float32)


def rms(frame: np.ndarray) -> float:
    if frame.size == 0:
        return 0.0
    x = frame.astype(np.float64)
    return float(np.sqrt(np.mean(x * x)))
