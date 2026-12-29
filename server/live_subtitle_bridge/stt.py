"""STT 백엔드 — mlx-whisper(Apple Silicon)와 테스트용 FakeSTT."""
from __future__ import annotations

import logging
import time

import numpy as np

from .audio import SAMPLE_RATE
from .config import Config

log = logging.getLogger(__name__)


def clean_transcript(text: str) -> str:
    """Whisper 출력 정리 — 공백 정규화, 양끝 공백 제거."""
    if not text:
        return ""
    return " ".join(str(text).split()).strip()


class BaseSTT:
    name = "base"
    model = ""

    def transcribe(self, audio: np.ndarray) -> str:  # pragma: no cover - interface
        raise NotImplementedError


class FakeSTT(BaseSTT):
    """실제 음성 모델 없이 파이프라인을 검증하기 위한 결정적 대체 구현.

    오디오 길이에 비례해 고정 스크립트의 앞 단어부터 돌려준다(partial은 짧게, final은 길게).
    """

    name = "fake"
    SCRIPT = (
        "This is a deterministic fake transcript used to test the subtitle pipeline "
        "without a speech model. Every word appears in order as the audio gets longer."
    )

    def __init__(self, delay_s: float = 0.0):
        self.model = "fake-stt"
        self.delay_s = delay_s

    def transcribe(self, audio: np.ndarray) -> str:
        if self.delay_s > 0:
            time.sleep(self.delay_s)
        words = self.SCRIPT.split()
        duration = float(audio.size) / SAMPLE_RATE
        count = max(1, min(len(words), int(duration / 0.25) + 1))
        return " ".join(words[:count])


class MlxWhisperSTT(BaseSTT):
    """mlx-whisper — Apple Silicon GPU에서 whisper-large-v3-turbo 등을 돌린다."""

    name = "mlx-whisper"

    def __init__(self, model: str, language: str = "en", initial_prompt: str = "", temperature: float = 0.0):
        import mlx_whisper  # 지연 import — Linux/테스트 환경에서는 설치되지 않는다

        self._mlx_whisper = mlx_whisper
        self.model = model
        self.language = language
        self.initial_prompt = initial_prompt
        self.temperature = temperature
        self.warm_up()

    def warm_up(self) -> None:
        """모델 다운로드 + 첫 호출(커널 컴파일)을 끝내 둔다."""
        try:
            self.transcribe(np.zeros(SAMPLE_RATE, dtype=np.float32))
        except Exception as exc:  # noqa: BLE001
            log.warning("Whisper warm-up 실패: %s", exc)

    def transcribe(self, audio: np.ndarray) -> str:
        if audio.size < 1600:  # 0.1초 미만은 건너뛴다
            return ""
        result = self._mlx_whisper.transcribe(
            np.asarray(audio, dtype=np.float32),
            path_or_hf_repo=self.model,
            language=self.language or None,
            task="transcribe",
            temperature=self.temperature,
            condition_on_previous_text=False,
            word_timestamps=False,
            initial_prompt=self.initial_prompt or None,
            verbose=None,
        )
        return clean_transcript(result.get("text", ""))


def build_stt(cfg: Config) -> BaseSTT:
    """설정에 맞는 STT 백엔드를 만든다. backend=auto는 mlx-whisper만 시도한다."""
    backend = (cfg.stt.backend or "auto").lower()
    if backend == "fake":
        return FakeSTT()
    if backend == "mlx":
        return MlxWhisperSTT(
            cfg.stt.model,
            language=cfg.stt.language,
            initial_prompt=cfg.stt.initial_prompt,
            temperature=cfg.stt.temperature,
        )
    # auto
    try:
        return MlxWhisperSTT(
            cfg.stt.model,
            language=cfg.stt.language,
            initial_prompt=cfg.stt.initial_prompt,
            temperature=cfg.stt.temperature,
        )
    except ImportError as exc:  # mlx-whisper 미설치
        raise RuntimeError(
            "mlx-whisper를 불러올 수 없습니다. Apple Silicon Mac에서 install.sh를 실행했는지 확인하세요. "
            "(파이프라인만 시험하려면 LSB_STT_BACKEND=fake)"
        ) from exc
