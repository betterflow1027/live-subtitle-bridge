"""install.sh가 부르는 모델 다운로드/예열 — python -m live_subtitle_bridge.preload"""
from __future__ import annotations

import logging
import sys
import time

from .config import expand_path, load_config
from .vad import make_vad


def main() -> int:
    logging.basicConfig(level=logging.INFO, format="%(levelname)s: %(message)s")
    cfg = load_config()
    print(f"[preload] Silero VAD 확인 중… ({expand_path(cfg.silero_model_path)})")
    vad, backend = make_vad(cfg.vad, expand_path(cfg.silero_model_path))
    print(f"[preload] VAD 백엔드: {backend}")

    if (cfg.stt.backend or "auto").lower() == "fake":
        print("[preload] STT backend=fake — 모델 다운로드를 건너뜁니다")
        return 0
    try:
        import mlx_whisper  # noqa: F401
    except ImportError as exc:
        print(f"[preload] mlx-whisper를 불러올 수 없습니다: {exc}", file=sys.stderr)
        return 1

    import numpy as np
    from .audio import SAMPLE_RATE

    print(f"[preload] Whisper 모델 다운로드/예열: {cfg.stt.model} (처음 한 번은 수 분 걸릴 수 있습니다)")
    t0 = time.time()
    started = time.time()
    mlx_whisper.transcribe(
        np.zeros(SAMPLE_RATE, dtype=np.float32),
        path_or_hf_repo=cfg.stt.model,
        language=cfg.stt.language or None,
        task="transcribe",
        temperature=0.0,
        condition_on_previous_text=False,
        verbose=None,
    )
    print(f"[preload] 완료 — {time.time() - t0:.1f}초 (프로세스 시작 후 {time.time() - started:.1f}초)")
    return 0


if __name__ == "__main__":
    sys.exit(main())
