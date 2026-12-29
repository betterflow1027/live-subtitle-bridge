"""음성 구간 검출(VAD)과 문장 분절(Segmenter).

- SileroVadOnnx: onnxruntime으로 Silero VAD v5 ONNX 모델을 돌린다(맥 미니 기본).
- EnergyVad: 모델 파일이 없을 때 쓰는 간단한 RMS 기반 대체(개발/테스트용).
- VadSegmenter: 고정 32ms 프레임(512샘플)마다 VAD 확률을 받아
  partial(말하는 중 갱신) / final(문장 끝) 이벤트를 만든다.
"""
from __future__ import annotations

import logging
from collections import deque
from dataclasses import dataclass
from pathlib import Path
from typing import Callable, Protocol

import numpy as np

from .audio import SAMPLE_RATE, VAD_FRAME_MS, VAD_FRAME_SAMPLES, rms
from .config import VadConfig

log = logging.getLogger(__name__)

FRAME_MS = VAD_FRAME_MS  # 32ms


class Vad(Protocol):
    def prob(self, frame: np.ndarray) -> float: ...
    def reset(self) -> None: ...


class EnergyVad:
    """적응형 잡음 바닥 + 고정 RMS 문턱. VAD 모델이 없을 때의 대체 구현."""

    def __init__(self, threshold_rms: float = 0.012, noise_multiplier: float = 3.0):
        self.threshold_rms = threshold_rms
        self.noise_multiplier = noise_multiplier
        self._noise = 0.0

    def reset(self) -> None:
        self._noise = 0.0

    def prob(self, frame: np.ndarray) -> float:
        level = rms(frame)
        if level <= self._noise:
            # 조용한 프레임에서만 잡음 바닥을 내린다(말소리에 끌려 올라가지 않게).
            self._noise = 0.92 * self._noise + 0.08 * level
        else:
            self._noise = 0.999 * self._noise + 0.001 * level
        threshold = max(self.threshold_rms, self._noise * self.noise_multiplier)
        return 1.0 if level >= threshold else 0.0


class SileroVadOnnx:
    """Silero VAD v5 ONNX (16kHz, 512샘플 프레임, 내부 64샘플 컨텍스트)."""

    def __init__(self, model_path: str | Path):
        import onnxruntime as ort  # 지연 import — 에너지 VAD만 쓸 때는 필요 없음

        opts = ort.SessionOptions()
        opts.inter_op_num_threads = 1
        opts.intra_op_num_threads = 1
        opts.log_severity_level = 3
        self._session = ort.InferenceSession(
            str(model_path), sess_options=opts, providers=["CPUExecutionProvider"]
        )
        self._input_names = [i.name for i in self._session.get_inputs()]
        self._state = np.zeros((2, 1, 128), dtype=np.float32)
        self._context = np.zeros((1, 64), dtype=np.float32)
        self._sr = np.array(SAMPLE_RATE, dtype=np.int64)

    def reset(self) -> None:
        self._state = np.zeros((2, 1, 128), dtype=np.float32)
        self._context = np.zeros((1, 64), dtype=np.float32)

    def prob(self, frame: np.ndarray) -> float:
        x = np.concatenate(
            [self._context, frame.reshape(1, -1).astype(np.float32)], axis=1
        )
        # 표준 v5 이름이 있으면 그대로, 아니면 입력 순서대로 넣는다.
        if self._input_names[:3] == ["input", "state", "sr"]:
            feeds = {"input": x, "state": self._state, "sr": self._sr}
        else:
            feeds = {self._input_names[0]: x, self._input_names[1]: self._state, self._input_names[2]: self._sr}
        outputs = self._session.run(None, feeds)
        out = outputs[0]
        self._state = outputs[1]
        self._context = x[:, -64:]
        return float(np.asarray(out).reshape(-1)[0])


def make_vad(cfg: VadConfig, silero_model_path: str | Path | None) -> tuple[Vad, str]:
    """설정에 맞는 VAD 인스턴스와 백엔드 이름을 돌려준다."""
    backend = (cfg.backend or "auto").lower()
    if backend == "energy":
        return EnergyVad(), "energy"
    path = Path(silero_model_path).expanduser() if silero_model_path else None
    if path is not None and path.exists() and path.stat().st_size > 100_000:
        try:
            return SileroVadOnnx(path), "silero"
        except Exception as exc:  # noqa: BLE001 — 모델/런타임 문제는 에너지 VAD로 대체
            log.warning("Silero VAD 로드 실패(%s) — 에너지 VAD로 대체합니다", exc)
            return EnergyVad(), "energy"
    if backend == "silero":
        log.warning("Silero VAD 모델이 없습니다(%s) — 에너지 VAD로 대체합니다", path)
    return EnergyVad(), "energy"


@dataclass
class SegmentEvent:
    kind: str  # "partial" | "final"
    segment_id: str
    audio: np.ndarray
    trigger_time: float  # 이벤트를 만들기로 결정한 시각(monotonic)
    first_audio_time: float  # 구간 첫 오디오 프레임 도착 시각
    speech_end_time: float  # 마지막 '말' 프레임 도착 시각
    duration_s: float

    def slice_audio(self) -> np.ndarray:
        return self.audio


@dataclass
class _Frame:
    data: np.ndarray
    time: float
    prob: float


class VadSegmenter:
    """VAD 확률 프레임을 문장 단위로 묶는다.

    feed(frame, t)로 32ms 프레임을 넣으면 partial/final SegmentEvent가 나온다.
    tick(now)은 일정 간격(50ms)으로 불러 partial 주기와 유휴 flush를 처리한다.
    """

    def __init__(
        self,
        vad: Vad,
        cfg: VadConfig,
        partial_interval_ms: int = 450,
        frame_samples: int = VAD_FRAME_SAMPLES,
    ):
        self.vad = vad
        self.cfg = cfg
        self.frame_samples = frame_samples
        self.frame_ms = frame_samples * 1000.0 / SAMPLE_RATE
        self.pre_roll_frames = max(1, int(round(cfg.pre_roll_ms / self.frame_ms)))
        self.min_silence_frames = max(1, int(round(cfg.min_silence_ms / self.frame_ms)))
        self.min_speech_frames = max(1, int(round(cfg.min_speech_ms / self.frame_ms)))
        self.max_segment_frames = max(1, int(round(cfg.max_segment_s * 1000.0 / self.frame_ms)))
        self.tail_frames = max(0, int(round(cfg.tail_ms / self.frame_ms)))
        self.partial_frames = max(1, int(round(partial_interval_ms / self.frame_ms)))
        self.idle_flush_s = cfg.idle_flush_ms / 1000.0

        self._pre: deque[_Frame] = deque(maxlen=self.pre_roll_frames)
        self._state = "idle"
        self._seg_no = 0
        self._current_id = ""
        self._frames: list[_Frame] = []
        self._last_speech_idx = -1
        self._silence_count = 0
        self._speech_frames = 0
        self._last_partial_len = 0

    # ------------------------------------------------------------------ helpers
    @property
    def in_speech(self) -> bool:
        return self._state == "speech"

    @property
    def current_segment_id(self) -> str:
        return self._current_id

    def _concat(self, frames: list[_Frame]) -> np.ndarray:
        if not frames:
            return np.zeros(0, dtype=np.float32)
        return np.concatenate([f.data for f in frames]).astype(np.float32, copy=False)

    def _maybe_partial(self, now: float) -> list[SegmentEvent]:
        if self._state != "speech":
            return []
        if self._speech_frames < 2:
            return []
        if self._silence_count > 0:
            return []  # 침묵(문장 끝 대기) 중에는 새 partial을 만들지 않는다
        if len(self._frames) - self._last_partial_len < self.partial_frames:
            return []
        end_idx = max(self._last_speech_idx + 1, 1)
        used = self._frames[:end_idx]
        self._last_partial_len = len(self._frames)
        audio = self._concat(used)
        return [
            SegmentEvent(
                kind="partial",
                segment_id=self._current_id,
                audio=audio,
                trigger_time=now,
                first_audio_time=used[0].time,
                speech_end_time=used[-1].time,
                duration_s=audio.size / SAMPLE_RATE,
            )
        ]

    def _finalize(self, trigger_time: float) -> SegmentEvent | None:
        if self._state != "speech":
            return None
        frames = self._frames
        last_speech = self._last_speech_idx
        end_idx = min(len(frames), last_speech + 1 + self.tail_frames) if last_speech >= 0 else len(frames)
        used = frames[:end_idx]
        audio = self._concat(used)
        duration_s = audio.size / SAMPLE_RATE
        speech_end_time = frames[last_speech].time if last_speech >= 0 else trigger_time
        first_audio_time = frames[0].time if frames else trigger_time
        seg_id = self._current_id
        valid = (
            self._speech_frames >= self.min_speech_frames
            and duration_s >= self.cfg.min_speech_ms / 1000.0
            and audio.size > 0
        )

        # 다음 구간의 pre-roll: 방금 프레임의 꼬리를 물려준다(최대 길이 분할 시 이어짐 보존).
        tail = frames[-self.pre_roll_frames:] if frames else []
        self._pre = deque(tail, maxlen=self.pre_roll_frames)
        self._state = "idle"
        self._frames = []
        self._last_speech_idx = -1
        self._silence_count = 0
        self._speech_frames = 0
        self._last_partial_len = 0
        self._current_id = ""

        if not valid:
            return None
        return SegmentEvent(
            kind="final",
            segment_id=seg_id,
            audio=audio,
            trigger_time=trigger_time,
            first_audio_time=first_audio_time,
            speech_end_time=speech_end_time,
            duration_s=duration_s,
        )

    # -------------------------------------------------------------------- public
    def feed(self, frame: np.ndarray, t: float) -> list[SegmentEvent]:
        """VAD 프레임 하나(512샘플)를 처리하고 발생한 이벤트를 돌려준다."""
        frame = np.asarray(frame, dtype=np.float32)
        prob = float(self.vad.prob(frame))

        if self._state == "idle":
            if prob >= self.cfg.threshold:
                self._seg_no += 1
                self._current_id = f"s{self._seg_no:04d}"
                self._state = "speech"
                self._frames = list(self._pre) + [_Frame(frame, t, prob)]
                self._last_speech_idx = len(self._frames) - 1
                self._silence_count = 0
                self._speech_frames = 1
                self._last_partial_len = 0
                return []
            self._pre.append(_Frame(frame, t, prob))
            return []

        # speech 상태
        self._frames.append(_Frame(frame, t, prob))
        if prob >= self.cfg.neg_threshold:
            self._last_speech_idx = len(self._frames) - 1
            self._silence_count = 0
            if prob >= self.cfg.threshold:
                self._speech_frames += 1
        else:
            self._silence_count += 1

        if self._silence_count >= self.min_silence_frames:
            ev = self._finalize(trigger_time=t)
            return [ev] if ev else []
        if len(self._frames) >= self.max_segment_frames:
            ev = self._finalize(trigger_time=t)
            return [ev] if ev else []
        return self._maybe_partial(t)

    def tick(self, now: float) -> list[SegmentEvent]:
        """주기 호출 — partial 갱신, 오디오가 끊긴 구간 flush."""
        if self._state != "speech":
            return []
        last_time = self._frames[-1].time if self._frames else now
        if now - last_time >= self.idle_flush_s:
            ev = self._finalize(trigger_time=now)
            return [ev] if ev else []
        return self._maybe_partial(now)

    def flush(self, now: float) -> list[SegmentEvent]:
        """세션 종료·stop 시 남은 구간을 final로 확정한다."""
        if self._state != "speech":
            return []
        ev = self._finalize(trigger_time=now)
        return [ev] if ev else []
