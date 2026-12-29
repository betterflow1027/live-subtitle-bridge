from __future__ import annotations

from datetime import datetime

from live_subtitle_bridge.transcripts import TranscriptWriter, format_offset


def test_format_offset():
    assert format_offset(0) == "00:00"
    assert format_offset(12.4) == "00:12"
    assert format_offset(125) == "02:05"
    assert format_offset(3661) == "1:01:01"


def test_transcript_render_and_save(tmp_path):
    writer = TranscriptWriter(
        tmp_path / "tr",
        "sess-abc",
        {"provider": "ollama", "model": "exaone3.5:7.8b", "stt_model": "whisper-large-v3-turbo", "source_lang": "en", "target_lang": "ko"},
        started_at=datetime(2026, 12, 29, 20, 15, 3),
    )
    i0 = writer.add_entry(12.0, "Hello everyone.")
    i1 = writer.add_entry(18.5, "Second line.")
    writer.update_translation(i0, "여러분 안녕하세요.")
    assert writer.count == 2
    text = writer.render()
    assert "# 실시간 이중 자막 스크립트" in text
    assert "2026-12-29 20:15:03" in text
    assert "ollama / exaone3.5:7.8b" in text
    assert "whisper-large-v3-turbo (en → ko)" in text
    assert "## 1. [00:12]" in text
    assert "**EN**: Hello everyone." in text
    assert "**KO**: 여러분 안녕하세요." in text
    assert "## 2. [00:18]" in text
    assert "**KO**: " in text  # 아직 번역 전

    path = writer.save()
    assert path is not None and path.exists()
    assert path.parent == tmp_path / "tr"
    assert path.name == "2026-12-29_201503_sess-abc.md"
    assert "여러분 안녕하세요." in path.read_text(encoding="utf-8")

    # 같은 타임스탬프로 새 writer → 파일명이 겹치지 않는다
    writer2 = TranscriptWriter(tmp_path / "tr", "sess-abc", {}, started_at=datetime(2026, 12, 29, 20, 15, 3))
    writer2.add_entry(1.0, "Another")
    path2 = writer2.save()
    assert path2 is not None and path2 != path
    assert path2.name == "2026-12-29_201503_sess-abc_2.md"


def test_transcript_save_skips_when_empty(tmp_path):
    writer = TranscriptWriter(tmp_path / "tr", "s", {})
    assert writer.save() is None
    assert not (tmp_path / "tr").exists()


def test_transcript_handles_bad_session_id_in_filename(tmp_path):
    writer = TranscriptWriter(tmp_path, "a b/c..d", {})
    writer.add_entry(0.0, "x")
    path = writer.save()
    assert path is not None
    assert "/" not in path.name and " " not in path.name
