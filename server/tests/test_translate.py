from __future__ import annotations

import json
import os
import stat
import sys
from pathlib import Path

import httpx
import pytest

from live_subtitle_bridge.config import ClaudeConfig, Config, GeminiConfig, OllamaConfig
from live_subtitle_bridge.translate import (
    SYSTEM_PROMPT,
    ClaudeTranslator,
    FakeTranslator,
    GeminiTranslator,
    NullTranslator,
    OllamaTranslator,
    ProviderInfo,
    ProviderRegistry,
    TranslatorError,
    build_messages,
    clean_translation,
    run_cli,
)


def test_build_messages_includes_only_last_context_lines():
    ctx = [("a", "가"), ("b", "나"), ("c", "다"), ("d", "라"), ("e", "마")]
    system, user = build_messages("hello world", ctx, max_context=3)
    assert system == SYSTEM_PROMPT
    assert "EN: a" not in user and "EN: b" not in user
    for en in ("c", "d", "e"):
        assert f"EN: {en}" in user
    assert user.endswith("EN: hello world\nKO:")
    assert "context only" in user


def test_build_messages_without_context():
    _system, user = build_messages("hi", [], max_context=3)
    assert "Previous lines" not in user
    assert "EN: hi" in user


@pytest.mark.parametrize(
    "raw,expected",
    [
        ("  안녕하세요  ", "안녕하세요"),
        ('"안녕하세요"', "안녕하세요"),
        ("KO: 안녕하세요", "안녕하세요"),
        ("Korean: 안녕하세요", "안녕하세요"),
        ("번역: 안녕하세요", "안녕하세요"),
        ("```\n안녕하세요\n```", "안녕하세요"),
        ("EN: hello\nKO: 안녕하세요", "안녕하세요"),
        ("첫 줄\n둘째 줄", "첫 줄 둘째 줄"),
        ("", ""),
    ],
)
def test_clean_translation(raw, expected):
    assert clean_translation(raw) == expected


def test_fake_and_null_translators():
    assert FakeTranslator().mode == "fake"
    assert NullTranslator().mode == "none"


async def test_fake_translator_prefixes():
    out = await FakeTranslator().translate("Hello", [])
    assert out == "[KO] Hello"


# -------------------------------------------------------------------- Ollama
async def test_ollama_translator_request_and_parse():
    captured: dict = {}

    def handler(request: httpx.Request) -> httpx.Response:
        captured["url"] = str(request.url)
        captured["body"] = json.loads(request.content)
        return httpx.Response(200, json={"message": {"role": "assistant", "content": "안녕하세요"}})

    translator = OllamaTranslator(OllamaConfig(model="test-model"))
    await translator._client.aclose()
    translator._client = httpx.AsyncClient(transport=httpx.MockTransport(handler))
    out = await translator.translate("Hello", [("Hi", "안녕")])
    assert out == "안녕하세요"
    assert captured["url"].endswith("/api/chat")
    body = captured["body"]
    assert body["model"] == "test-model"
    assert body["stream"] is False
    assert body["messages"][0]["role"] == "system"
    assert body["messages"][1]["role"] == "user"
    assert "EN: Hello" in body["messages"][1]["content"]
    assert body["options"]["num_ctx"] == 4096
    assert body["options"]["num_predict"] == 256
    await translator.aclose()


async def test_ollama_translator_http_error_raises():
    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(500, text="boom")

    translator = OllamaTranslator(OllamaConfig(model="m"))
    await translator._client.aclose()
    translator._client = httpx.AsyncClient(transport=httpx.MockTransport(handler))
    with pytest.raises(TranslatorError):
        await translator.translate("Hello", [])
    await translator.aclose()


# -------------------------------------------------------------------- Claude
async def test_claude_api_path_uses_key_and_parses_blocks():
    captured: dict = {}

    def handler(request: httpx.Request) -> httpx.Response:
        captured["headers"] = dict(request.headers)
        captured["url"] = str(request.url)
        captured["body"] = json.loads(request.content)
        return httpx.Response(200, json={"content": [{"type": "text", "text": "안녕하세요"}, {"type": "thinking", "thinking": "..."}]})

    translator = ClaudeTranslator(ClaudeConfig(model="claude-haiku-5-5"), api_key="sk-test")
    assert translator.mode == "api"
    await translator._client.aclose()
    translator._client = httpx.AsyncClient(transport=httpx.MockTransport(handler))
    out = await translator.translate("Hello", [])
    assert out == "안녕하세요"
    assert captured["url"] == "https://api.anthropic.com/v1/messages"
    assert captured["headers"]["x-api-key"] == "sk-test"
    assert captured["body"]["model"] == "claude-haiku-5-5"
    assert "simultaneous interpreter" in captured["body"]["system"]
    await translator.aclose()


# -------------------------------------------------------------------- Gemini
async def test_gemini_api_path_uses_key_header_and_parses_candidates():
    captured: dict = {}

    def handler(request: httpx.Request) -> httpx.Response:
        captured["headers"] = dict(request.headers)
        captured["url"] = str(request.url)
        captured["body"] = json.loads(request.content)
        return httpx.Response(
            200,
            json={"candidates": [{"content": {"parts": [{"text": "안녕하세요"}]}}]},
        )

    translator = GeminiTranslator(GeminiConfig(model="gemini-3.5-flash-lite"), api_key="AIza-test")
    assert translator.mode == "api"
    await translator._client.aclose()
    translator._client = httpx.AsyncClient(transport=httpx.MockTransport(handler))
    out = await translator.translate("Hello", [])
    assert out == "안녕하세요"
    assert "models/gemini-3.5-flash-lite:generateContent" in captured["url"]
    assert captured["headers"]["x-goog-api-key"] == "AIza-test"
    assert captured["body"]["contents"][0]["parts"][0]["text"].endswith("EN: Hello\nKO:")
    await translator.aclose()


# ----------------------------------------------------------------------- CLI
def _make_script(tmp_path: Path, name: str, body: str) -> str:
    path = tmp_path / name
    path.write_text("#!/bin/sh\n" + body + "\n", encoding="utf-8")
    path.chmod(path.stat().st_mode | stat.S_IEXEC)
    return str(path)


async def test_run_cli_returns_stdout(tmp_path: Path, monkeypatch):
    monkeypatch.setenv("LSB_DATA_DIR", str(tmp_path / "data"))
    script = _make_script(tmp_path, "fake_claude", 'printf "안녕하세요\\n"')
    out = await run_cli([script, "-p", "hello"], timeout_s=5)
    assert out.strip() == "안녕하세요"


async def test_run_cli_nonzero_raises(tmp_path: Path, monkeypatch):
    monkeypatch.setenv("LSB_DATA_DIR", str(tmp_path / "data"))
    script = _make_script(tmp_path, "fake_fail", 'echo "not logged in" >&2; exit 1')
    with pytest.raises(TranslatorError) as exc:
        await run_cli([script, "-p", "hello"], timeout_s=5)
    assert "not logged in" in str(exc.value)


async def test_claude_cli_path_passes_prompt_arg(tmp_path: Path, monkeypatch):
    monkeypatch.setenv("LSB_DATA_DIR", str(tmp_path / "data"))
    log = tmp_path / "args.txt"
    script = _make_script(tmp_path, "fake_claude", f'printf "%s\\n" "$@" > "{log}"; printf "안녕하세요\\n"')
    translator = ClaudeTranslator(ClaudeConfig(model="claude-haiku-5-5"), cli_path=script)
    assert translator.mode == "cli"
    out = await translator.translate("Hello", [])
    assert out == "안녕하세요"
    args = log.read_text(encoding="utf-8").splitlines()
    assert args[0] == "-p"
    assert "--output-format" in args and "text" in args
    assert "--model" in args and "claude-haiku-5-5" in args
    assert "EN: Hello" in log.read_text(encoding="utf-8")


# ------------------------------------------------------------------- registry
class StubRegistry(ProviderRegistry):
    def __init__(self, cfg: Config, statuses: dict[str, ProviderInfo]):
        super().__init__(cfg, fake=False)
        self.statuses = statuses

    async def probe(self):
        return self.statuses


def _info(name: str, available: bool, model: str = "m", mode: str = "local", reason: str | None = None) -> ProviderInfo:
    return ProviderInfo(name, available, model, mode, reason)


async def test_registry_falls_back_to_ollama_when_claude_unavailable():
    cfg = Config(token="t")
    reg = StubRegistry(
        cfg,
        {
            "ollama": _info("ollama", True, "exaone3.5:7.8b"),
            "claude": _info("claude", False, "claude-haiku-5-5", "none", "키 없음"),
            "gemini": _info("gemini", False, "gemini-3.5-flash-lite", "none", "키 없음"),
        },
    )
    translator, eff, reason = await reg.create("claude")
    assert isinstance(translator, OllamaTranslator)
    assert eff.name == "ollama" and eff.model == "exaone3.5:7.8b"
    assert "로컬 ollama" in reason
    await translator.aclose()


async def test_registry_returns_null_translator_when_nothing_available():
    cfg = Config(token="t")
    reg = StubRegistry(
        cfg,
        {
            "ollama": _info("ollama", False, "exaone3.5:7.8b", "local", "서버 꺼짐"),
            "claude": _info("claude", False, "claude-haiku-5-5", "none", "키 없음"),
            "gemini": _info("gemini", False, "gemini-3.5-flash-lite", "none", "키 없음"),
        },
    )
    translator, eff, reason = await reg.create("claude")
    assert isinstance(translator, NullTranslator)
    assert eff.available is False
    assert "영문 자막만" in reason


async def test_registry_unknown_provider_falls_back_to_ollama():
    cfg = Config(token="t")
    reg = StubRegistry(
        cfg,
        {
            "ollama": _info("ollama", True, "exaone3.5:7.8b"),
            "claude": _info("claude", True, "claude-haiku-5-5", "api"),
            "gemini": _info("gemini", True, "gemini-3.5-flash-lite", "api"),
        },
    )
    translator, eff, reason = await reg.create("gpt-9000")
    assert isinstance(translator, OllamaTranslator)
    assert eff.name == "ollama"
    assert "알 수 없는" in reason
    await translator.aclose()


async def test_registry_fake_returns_fake_translator():
    reg = ProviderRegistry(Config(token="t"), fake=True)
    translator, eff, reason = await reg.create("gemini")
    assert isinstance(translator, FakeTranslator)
    assert eff.name == "gemini" and translator.provider == "gemini"
    assert reason is None


async def test_probe_ollama_missing_model(monkeypatch):
    cfg = Config(token="t", ollama=OllamaConfig(model="exaone3.5:7.8b"))
    reg = ProviderRegistry(cfg, fake=False)

    holder = {"models": [{"name": "llama3:latest"}]}
    real_client = httpx.AsyncClient

    def fake_client(*args, **kwargs):
        kwargs["transport"] = httpx.MockTransport(lambda req: httpx.Response(200, json={"models": holder["models"]}))
        return real_client(*args, **kwargs)

    monkeypatch.setattr(httpx, "AsyncClient", fake_client)
    info = await reg._probe_ollama(None)
    assert info.available is False
    assert "ollama pull exaone3.5:7.8b" in (info.reason or "")

    holder["models"] = [{"name": "exaone3.5:7.8b"}]
    info2 = await reg._probe_ollama(None)
    assert info2.available is True and info2.mode == "local"


async def test_probe_claude_and_gemini_with_env_keys(monkeypatch):
    monkeypatch.setenv("ANTHROPIC_API_KEY", "sk-x")
    monkeypatch.setenv("GEMINI_API_KEY", "AIza-y")
    reg = ProviderRegistry(Config(token="t"), fake=False)
    claude = await reg._probe_claude(None)
    gemini = await reg._probe_gemini(None)
    assert claude.available and claude.mode == "api"
    assert gemini.available and gemini.mode == "api"


async def test_probe_cli_detection(tmp_path: Path, monkeypatch):
    monkeypatch.delenv("ANTHROPIC_API_KEY", raising=False)
    monkeypatch.delenv("ANTHROPIC_AUTH_TOKEN", raising=False)
    monkeypatch.delenv("GEMINI_API_KEY", raising=False)
    monkeypatch.delenv("GOOGLE_API_KEY", raising=False)
    home = tmp_path / "home"
    (home / ".gemini").mkdir(parents=True)
    (home / ".gemini" / "oauth_creds.json").write_text('{"access_token":"x"}')
    monkeypatch.setenv("HOME", str(home))
    reg = ProviderRegistry(Config(token="t"), fake=False)
    monkeypatch.setattr("live_subtitle_bridge.translate.find_cli", lambda name: f"/fake/bin/{name}")
    claude = await reg._probe_claude(None)
    gemini = await reg._probe_gemini(None)
    assert claude.available and claude.mode == "cli"
    assert gemini.available and gemini.mode == "cli" and gemini.reason is None


async def test_probe_gemini_cli_without_login_explains(tmp_path: Path, monkeypatch):
    monkeypatch.setenv("HOME", str(tmp_path / "home2"))
    monkeypatch.delenv("GEMINI_API_KEY", raising=False)
    monkeypatch.delenv("GOOGLE_API_KEY", raising=False)
    reg = ProviderRegistry(Config(token="t"), fake=False)
    monkeypatch.setattr("live_subtitle_bridge.translate.find_cli", lambda name: "/fake/bin/gemini")
    info = await reg._probe_gemini(None)
    assert info.available is True
    assert "로그인" in (info.reason or "")
