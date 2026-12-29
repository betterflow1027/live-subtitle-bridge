"""세션 스크립트 Markdown 저장 — 강좌 복습용."""
from __future__ import annotations

import re
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path


def format_offset(seconds: float) -> str:
    seconds = max(0, int(round(seconds)))
    minutes, sec = divmod(seconds, 60)
    hours, minutes = divmod(minutes, 60)
    if hours:
        return f"{hours:d}:{minutes:02d}:{sec:02d}"
    return f"{minutes:02d}:{sec:02d}"


def _safe_component(value: str) -> str:
    return re.sub(r"[^A-Za-z0-9_.-]+", "_", value).strip("_") or "session"


@dataclass
class TranscriptEntry:
    seq: int
    offset_s: float
    en: str = ""
    ko: str = ""
    status: str = "final"


@dataclass
class TranscriptWriter:
    directory: Path
    session_id: str
    meta: dict
    started_at: datetime = field(default_factory=datetime.now)
    entries: list[TranscriptEntry] = field(default_factory=list)
    _saved_path: Path | None = None

    def __post_init__(self) -> None:
        self.directory = Path(self.directory).expanduser()

    # ------------------------------------------------------------------ entries
    def add_entry(self, offset_s: float, en: str) -> int:
        """새 문장을 추가하고 인덱스(0부터)를 돌려준다."""
        seq = len(self.entries) + 1
        self.entries.append(TranscriptEntry(seq=seq, offset_s=max(0.0, offset_s), en=en, ko=""))
        return seq - 1

    def update_translation(self, index: int, ko: str) -> None:
        if 0 <= index < len(self.entries):
            self.entries[index].ko = ko

    def update_en(self, index: int, en: str) -> None:
        if 0 <= index < len(self.entries):
            self.entries[index].en = en

    @property
    def count(self) -> int:
        return len(self.entries)

    # -------------------------------------------------------------------- render
    def render(self) -> str:
        provider = self.meta.get("provider", "")
        model = self.meta.get("model", "")
        translator = f"{provider} / {model}" if model else provider
        stt_model = self.meta.get("stt_model", "")
        src = self.meta.get("source_lang", "en")
        dst = self.meta.get("target_lang", "ko")
        lines: list[str] = [
            "# 실시간 이중 자막 스크립트",
            "",
            f"- 일시: {self.started_at.strftime('%Y-%m-%d %H:%M:%S')}",
            f"- 세션: {self.session_id}",
            f"- 번역: {translator or '-'}",
            f"- STT: {stt_model} ({src} → {dst})",
            f"- 문장: {len(self.entries)}개",
            "",
        ]
        if not self.entries:
            lines.append("_인식된 문장이 없습니다._")
            lines.append("")
            return "\n".join(lines)
        for e in self.entries:
            lines.append(f"## {e.seq}. [{format_offset(e.offset_s)}]")
            lines.append("")
            lines.append(f"**EN**: {e.en}")
            lines.append("")
            lines.append(f"**KO**: {e.ko}")
            lines.append("")
        return "\n".join(lines)

    # ---------------------------------------------------------------------- save
    def target_path(self) -> Path:
        if self._saved_path is not None:
            return self._saved_path
        stamp = self.started_at.strftime("%Y-%m-%d_%H%M%S")
        base = f"{stamp}_{_safe_component(self.session_id)}"
        candidate = self.directory / f"{base}.md"
        n = 2
        while candidate.exists():
            candidate = self.directory / f"{base}_{n}.md"
            n += 1
        self._saved_path = candidate
        return candidate

    def save(self) -> Path | None:
        """내용이 있을 때만 Markdown 파일로 저장(원자적 쓰기)."""
        if not self.entries:
            return None
        try:
            self.directory.mkdir(parents=True, exist_ok=True)
            path = self.target_path()
            tmp = path.with_suffix(path.suffix + ".tmp")
            tmp.write_text(self.render(), encoding="utf-8")
            tmp.replace(path)
            return path
        except OSError:
            return None
