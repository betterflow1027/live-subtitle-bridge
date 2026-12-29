#!/usr/bin/env python3
"""테스트용 16kHz mono 16-bit WAV 만들기.

- --say "문장": macOS의 `say` + `afconvert`로 영어 음성을 만든다(맥 미니에서 실제 STT 확인용).
- --tone: 사인파 DSL (Linux 등에서 VAD/프로토콜 확인용, Whisper는 소리로 인식하지 못함).
"""
from __future__ import annotations

import argparse
import math
import shutil
import struct
import subprocess
import sys
import tempfile
import wave
from pathlib import Path

DEFAULT_TEXT = (
    "Hello everyone, and welcome to this course on distributed systems. "
    "Today we will talk about consensus algorithms, and why they matter in real production systems."
)


def write_pcm16(path: Path, samples: list[float], rate: int = 16000) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with wave.open(str(path), "wb") as w:
        w.setnchannels(1)
        w.setsampwidth(2)
        w.setframerate(rate)
        frames = bytearray()
        for value in samples:
            v = max(-1.0, min(1.0, value))
            frames += struct.pack("<h", int(v * 32000))
        w.writeframes(bytes(frames))


def make_tone(path: Path, pattern: str) -> None:
    """pattern 예: '1.5s톤,1.2s무음,1.5s톤' → '1200:400:1200' (ms·톤/무음 교대, 톤=440Hz 변조)."""
    parts = [int(p) for p in pattern.split(":") if p.strip()]
    if not parts:
        parts = [1200, 400, 1200, 1000]
    samples: list[float] = []
    for idx, ms in enumerate(parts):
        count = int(16000 * ms / 1000)
        is_tone = idx % 2 == 0
        for i in range(count):
            if is_tone:
                t = i / 16000.0
                env = 0.55 + 0.45 * math.sin(2 * math.pi * 4.0 * t)
                samples.append(0.35 * env * math.sin(2 * math.pi * 440.0 * t))
            else:
                samples.append(0.0)
    write_pcm16(path, samples)


def make_with_say(path: Path, text: str, voice: str) -> None:
    if not shutil.which("say") or not shutil.which("afconvert"):
        raise RuntimeError("macOS의 say/afconvert 명령이 필요합니다")
    with tempfile.TemporaryDirectory() as td:
        aiff = Path(td) / "speech.aiff"
        subprocess.run(
            ["say", "-v", voice, "-o", str(aiff), "--data-format=LEI16@16000", text],
            check=True,
        )
        path.parent.mkdir(parents=True, exist_ok=True)
        subprocess.run(
            ["afconvert", "-f", "WAVE", "-d", "LEI16@16000", "-c", "1", str(aiff), str(path)],
            check=True,
        )


def main() -> int:
    p = argparse.ArgumentParser(description="테스트용 16kHz mono WAV 생성")
    p.add_argument("--out", default="test.wav")
    p.add_argument("--say", dest="text", default=None, help="macOS say로 읽을 영어 문장 (지정 시 say 사용)")
    p.add_argument("--voice", default="Samantha")
    p.add_argument("--tone", action="store_true", help="사인파 톤 패턴 생성")
    p.add_argument("--pattern", default="1200:400:1200:1000", help="톤/무음 ms 교대 패턴")
    args = p.parse_args()
    out = Path(args.out).expanduser()
    if args.tone:
        make_tone(out, args.pattern)
    else:
        make_with_say(out, args.text or DEFAULT_TEXT, args.voice)
    print(f"WAV 생성: {out} ({out.stat().st_size} bytes)")
    return 0


if __name__ == "__main__":
    sys.exit(main())
