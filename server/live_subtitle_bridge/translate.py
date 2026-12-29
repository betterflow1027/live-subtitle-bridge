"""번역 프로바이더 — 기본 100% 로컬 Ollama, 선택적으로 Claude / Gemini.

- OllamaTranslator : http://127.0.0.1:11434/api/chat
- ClaudeTranslator  : ANTHROPIC_API_KEY가 있으면 Anthropic API, 없으면 Claude Code CLI(`claude -p`)
- GeminiTranslator  : GEMINI_API_KEY가 있으면 Gemini API, 없으면 Gemini CLI(`gemini -p`)
- FakeTranslator    : 테스트/개발용(LST_TRANSLATOR_FAKE=1)
- NullTranslator    : 번역기가 하나도 없을 때 영문 자막만 통과시킨다
"""
from __future__ import annotations

import asyncio
import logging
import os
import re
import shutil
from dataclasses import dataclass, replace
from pathlib import Path

import httpx

from .config import ClaudeConfig, Config, GeminiConfig, OllamaConfig, default_data_dir, fake_translator_enabled

log = logging.getLogger(__name__)

PROVIDER_NAMES = ("ollama", "claude", "gemini")

SYSTEM_PROMPT = (
    "You are a professional simultaneous interpreter for English-to-Korean subtitles. "
    "Translate the given English line into natural, concise Korean.\n"
    "Rules:\n"
    "1. Output ONLY the Korean translation. No quotes, no explanation, no notes, no romanization, no English.\n"
    "2. Keep names, product names, and technical terms consistent with the previous lines (context).\n"
    "3. Use the previous lines only as context; never repeat or translate them.\n"
    "4. Keep the speaker's tone. If the line is an incomplete sentence fragment, translate it smoothly as a subtitle fragment.\n"
    "5. If there is nothing meaningful to translate, output nothing."
)


class TranslatorError(Exception):
    """번역 호출 실패(타임아웃, HTTP 오류, CLI 오류)."""


def build_messages(text: str, context: list[tuple[str, str]], max_context: int = 3) -> tuple[str, str]:
    """(system, user) 프롬프트를 만든다. context는 직전 (영문, 한글) 문장들."""
    user_parts: list[str] = []
    if context and max_context > 0:
        lines: list[str] = []
        for en, ko in context[-max_context:]:
            lines.append(f"EN: {en}")
            lines.append(f"KO: {ko}")
        user_parts.append("Previous lines (context only):\n" + "\n".join(lines))
    user_parts.append(f"Translate this English line into Korean.\nEN: {text}\nKO:")
    return SYSTEM_PROMPT, "\n\n".join(user_parts)


def clean_translation(text: str) -> str:
    """모델 출력에서 군더더기를 걷어내 한 줄 한글 자막만 남긴다."""
    if not text:
        return ""
    t = str(text).strip()
    if t.startswith("```"):
        t = re.sub(r"^```[a-zA-Z]*\s*\n?", "", t)
        t = re.sub(r"\n?```\s*$", "", t)
        t = t.strip()
    t = re.sub(r"^(?:Korean|KO|한국어|번역|Translation|한글)\s*[:：]\s*", "", t, flags=re.IGNORECASE)
    t = re.sub(r"^KO\s*[:：]\s*", "", t, flags=re.IGNORECASE)
    lines = [ln.strip() for ln in t.splitlines() if ln.strip()]
    t = " ".join(lines).strip()
    if len(t) >= 2 and t[0] in "\"'“”‘’" and t[-1] in "\"'“”‘’":
        t = t[1:-1].strip()
    # "EN: ... / KO: ..." 형태로 되풀이한 경우 마지막 KO 줄만 취한다
    m = re.search(r"(?:^|\s)KO\s*[:：]\s*(.+)$", t)
    if m and re.search(r"(?:^|\s)EN\s*[:：]", t):
        t = m.group(1).strip()
    return t


class BaseTranslator:
    provider: str = "base"
    model: str = ""
    mode: str = "none"

    async def translate(self, text: str, context: list[tuple[str, str]]) -> str:  # pragma: no cover
        raise NotImplementedError

    async def aclose(self) -> None:
        return None


class NullTranslator(BaseTranslator):
    """사용 가능한 번역기가 없을 때 — 빈 번역을 돌려주고 영문 자막만 계속 흐르게 한다."""

    mode = "none"

    def __init__(self, provider: str = "none", model: str = "none"):
        self.provider = provider
        self.model = model

    async def translate(self, text: str, context: list[tuple[str, str]]) -> str:
        return ""


class FakeTranslator(BaseTranslator):
    """테스트/개발용 — 결정적 가짜 번역."""

    mode = "fake"

    def __init__(self, provider: str = "ollama", model: str = "fake-model", delay_s: float = 0.0):
        self.provider = provider
        self.model = model
        self.delay_s = delay_s

    async def translate(self, text: str, context: list[tuple[str, str]]) -> str:
        if self.delay_s > 0:
            await asyncio.sleep(self.delay_s)
        return f"[KO] {text}"


class OllamaTranslator(BaseTranslator):
    provider = "ollama"
    mode = "local"

    def __init__(self, cfg: OllamaConfig, model: str | None = None):
        self.cfg = cfg
        self.base_url = cfg.url.rstrip("/")
        self.model = model or cfg.model
        self._client = httpx.AsyncClient(timeout=httpx.Timeout(cfg.timeout_s, connect=5.0))

    async def translate(self, text: str, context: list[tuple[str, str]]) -> str:
        system, user = build_messages(text, context)
        payload = {
            "model": self.model,
            "messages": [
                {"role": "system", "content": system},
                {"role": "user", "content": user},
            ],
            "stream": False,
            "keep_alive": self.cfg.keep_alive,
            "options": {
                "temperature": self.cfg.temperature,
                "num_ctx": self.cfg.num_ctx,
                "num_predict": self.cfg.num_predict,
            },
        }
        try:
            resp = await self._client.post(f"{self.base_url}/api/chat", json=payload)
        except httpx.HTTPError as exc:
            raise TranslatorError(f"ollama 연결 실패: {exc}") from exc
        if resp.status_code != 200:
            raise TranslatorError(f"ollama HTTP {resp.status_code}: {resp.text[:200]}")
        try:
            data = resp.json()
        except ValueError as exc:
            raise TranslatorError("ollama 응답이 JSON이 아닙니다") from exc
        content = (data.get("message") or {}).get("content", "")
        return clean_translation(content)

    async def aclose(self) -> None:
        await self._client.aclose()


def _cli_env(extra_path_dirs: list[str]) -> dict[str, str]:
    env = dict(os.environ)
    current = env.get("PATH", "")
    parts = [p for p in current.split(os.pathsep) if p]
    for d in extra_path_dirs:
        if d and d not in parts:
            parts.insert(0, d)
    env["PATH"] = os.pathsep.join(parts)
    return env


def find_cli(name: str) -> str | None:
    """PATH + 흔한 설치 위치에서 CLI 실행 파일을 찾는다."""
    found = shutil.which(name)
    if found:
        return found
    home = Path.home()
    extra = [
        "/opt/homebrew/bin",
        "/usr/local/bin",
        str(home / ".local" / "bin"),
        str(home / ".npm-global" / "bin"),
        str(home / ".bun" / "bin"),
        str(home / ".volta" / "bin"),
    ]
    for folder in extra:
        candidate = Path(folder) / name
        if candidate.exists() and os.access(candidate, os.X_OK):
            return str(candidate)
    return None


async def run_cli(args: list[str], *, timeout_s: float) -> str:
    """CLI를 셸 없이 실행하고 stdout을 돌려준다(중립 작업 폴더에서 실행)."""
    cwd = default_data_dir() / "cli"
    try:
        cwd.mkdir(parents=True, exist_ok=True)
    except OSError:
        cwd = Path.home()
    env = _cli_env([str(Path(args[0]).parent)])
    try:
        proc = await asyncio.create_subprocess_exec(
            *args,
            stdin=asyncio.subprocess.DEVNULL,
            stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.PIPE,
            cwd=str(cwd),
            env=env,
        )
    except OSError as exc:
        raise TranslatorError(f"CLI 실행 실패({args[0]}): {exc}") from exc
    try:
        out, err = await asyncio.wait_for(proc.communicate(), timeout=timeout_s)
    except asyncio.TimeoutError as exc:
        try:
            proc.kill()
        except ProcessLookupError:
            pass
        await proc.wait()
        raise TranslatorError(f"CLI 시간 초과({timeout_s:.0f}s): {Path(args[0]).name}") from exc
    if proc.returncode != 0:
        err_lines = [ln for ln in (err or b"").decode("utf-8", "replace").splitlines() if ln.strip()]
        tail = err_lines[-1] if err_lines else ""
        raise TranslatorError(f"CLI 실패(code {proc.returncode}): {tail[:240]}")
    return (out or b"").decode("utf-8", "replace")


class ClaudeTranslator(BaseTranslator):
    provider = "claude"

    def __init__(self, cfg: ClaudeConfig, model: str | None = None, api_key: str | None = None, cli_path: str | None = None):
        self.cfg = cfg
        self.model = model or cfg.model
        self.api_key = api_key or None
        self.cli_path = cli_path
        self.mode = "api" if self.api_key else "cli"
        self._client = httpx.AsyncClient(timeout=httpx.Timeout(cfg.timeout_s, connect=5.0))

    async def translate(self, text: str, context: list[tuple[str, str]]) -> str:
        system, user = build_messages(text, context)
        if self.api_key:
            return await self._via_api(system, user)
        return await self._via_cli(system, user)

    async def _via_api(self, system: str, user: str) -> str:
        payload = {
            "model": self.model,
            "max_tokens": 512,
            "temperature": 0.2,
            "system": system,
            "messages": [{"role": "user", "content": user}],
        }
        try:
            resp = await self._client.post(
                "https://api.anthropic.com/v1/messages",
                headers={
                    "x-api-key": self.api_key or "",
                    "anthropic-version": "2023-06-01",
                    "content-type": "application/json",
                },
                json=payload,
            )
        except httpx.HTTPError as exc:
            raise TranslatorError(f"Claude API 연결 실패: {exc}") from exc
        if resp.status_code != 200:
            raise TranslatorError(f"Claude API HTTP {resp.status_code}: {resp.text[:200]}")
        data = resp.json()
        blocks = data.get("content") or []
        text = "".join(b.get("text", "") for b in blocks if isinstance(b, dict) and b.get("type") == "text")
        return clean_translation(text)

    async def _via_cli(self, system: str, user: str) -> str:
        if not self.cli_path:
            raise TranslatorError("claude CLI를 찾을 수 없습니다")
        prompt = f"{system}\n\n{user}"
        out = await run_cli(
            [self.cli_path, "-p", prompt, "--output-format", "text", "--model", self.model],
            timeout_s=self.cfg.timeout_s,
        )
        return clean_translation(out)

    async def aclose(self) -> None:
        await self._client.aclose()


class GeminiTranslator(BaseTranslator):
    provider = "gemini"

    def __init__(self, cfg: GeminiConfig, model: str | None = None, api_key: str | None = None, cli_path: str | None = None, oauth_logged_in: bool = False):
        self.cfg = cfg
        self.model = model or cfg.model
        self.api_key = api_key or None
        self.cli_path = cli_path
        self.oauth_logged_in = oauth_logged_in
        self.mode = "api" if self.api_key else "cli"
        self._client = httpx.AsyncClient(timeout=httpx.Timeout(cfg.timeout_s, connect=5.0))

    async def translate(self, text: str, context: list[tuple[str, str]]) -> str:
        system, user = build_messages(text, context)
        if self.api_key:
            return await self._via_api(system, user)
        return await self._via_cli(system, user)

    async def _via_api(self, system: str, user: str) -> str:
        url = f"https://generativelanguage.googleapis.com/v1beta/models/{self.model}:generateContent"
        payload = {
            "system_instruction": {"parts": [{"text": system}]},
            "contents": [{"role": "user", "parts": [{"text": user}]}],
            "generationConfig": {"temperature": 0.2, "maxOutputTokens": 512},
        }
        try:
            resp = await self._client.post(url, headers={"x-goog-api-key": self.api_key or "", "content-type": "application/json"}, json=payload)
        except httpx.HTTPError as exc:
            raise TranslatorError(f"Gemini API 연결 실패: {exc}") from exc
        if resp.status_code != 200:
            raise TranslatorError(f"Gemini API HTTP {resp.status_code}: {resp.text[:200]}")
        data = resp.json()
        candidates = data.get("candidates") or []
        parts: list[str] = []
        if candidates:
            content = candidates[0].get("content") or {}
            for part in content.get("parts") or []:
                if isinstance(part, dict) and "text" in part:
                    parts.append(part["text"])
        return clean_translation("".join(parts))

    async def _via_cli(self, system: str, user: str) -> str:
        if not self.cli_path:
            raise TranslatorError("gemini CLI를 찾을 수 없습니다")
        prompt = f"{system}\n\n{user}"
        out = await run_cli(
            [self.cli_path, "--prompt", prompt, "--model", self.model],
            timeout_s=self.cfg.timeout_s,
        )
        return clean_translation(out)

    async def aclose(self) -> None:
        await self._client.aclose()


# --------------------------------------------------------------------------- registry


@dataclass
class ProviderInfo:
    name: str
    available: bool
    model: str
    mode: str = "local"  # local | api | cli | fake | none
    reason: str | None = None

    def to_dict(self) -> dict:
        return {"available": self.available, "model": self.model, "mode": self.mode, "reason": self.reason}


def _normalize_ollama_tag(name: str) -> str:
    return name if ":" in name else f"{name}:latest"


class ProviderRegistry:
    """프로바이더 가용성 확인과 인스턴스 생성. 기본은 로컬 ollama."""

    def __init__(self, cfg: Config, fake: bool | None = None):
        self.cfg = cfg
        self.fake = fake_translator_enabled() if fake is None else fake

    @staticmethod
    def default_model_for(cfg: Config, name: str) -> str:
        if name == "ollama":
            return cfg.ollama.model
        if name == "claude":
            return cfg.claude.model
        if name == "gemini":
            return cfg.gemini.model
        return ""

    async def probe(self) -> dict[str, ProviderInfo]:
        if self.fake:
            return {n: ProviderInfo(n, True, "fake-model", "fake", None) for n in PROVIDER_NAMES}
        results = await asyncio.gather(
            self._probe_ollama(None),
            self._probe_claude(None),
            self._probe_gemini(None),
            return_exceptions=True,
        )
        out: dict[str, ProviderInfo] = {}
        for name, res in zip(PROVIDER_NAMES, results):
            if isinstance(res, BaseException):
                out[name] = ProviderInfo(name, False, self.default_model_for(self.cfg, name), "none", f"확인 중 오류: {res}")
            else:
                out[name] = res  # type: ignore[assignment]
        return out

    async def _probe_ollama(self, model: str | None) -> ProviderInfo:
        model = model or self.cfg.ollama.model
        url = self.cfg.ollama.url.rstrip("/")
        try:
            async with httpx.AsyncClient(timeout=httpx.Timeout(1.5, connect=1.0)) as client:
                resp = await client.get(f"{url}/api/tags")
                resp.raise_for_status()
                data = resp.json()
        except Exception:  # noqa: BLE001 — 연결 실패는 '사용 불가'로 보고
            return ProviderInfo("ollama", False, model, "local", f"Ollama 서버 응답 없음 ({url}) — Ollama 앱 또는 서비스를 켜세요")
        names = []
        for item in data.get("models") or []:
            if isinstance(item, dict):
                n = item.get("name") or item.get("model")
                if n:
                    names.append(str(n))
        wanted = _normalize_ollama_tag(model)
        have = {_normalize_ollama_tag(n) for n in names}
        if wanted not in have:
            return ProviderInfo("ollama", False, model, "local", f"모델 '{model}'이(가) 없습니다 — 터미널에서 `ollama pull {model}` 실행")
        return ProviderInfo("ollama", True, model, "local", None)

    async def _probe_claude(self, model: str | None) -> ProviderInfo:
        model = model or self.cfg.claude.model
        if os.environ.get("ANTHROPIC_API_KEY") or os.environ.get("ANTHROPIC_AUTH_TOKEN"):
            return ProviderInfo("claude", True, model, "api", None)
        cli = find_cli("claude")
        if cli:
            return ProviderInfo("claude", True, model, "cli", None)
        return ProviderInfo("claude", False, model, "none", "ANTHROPIC_API_KEY가 없고 `claude` CLI도 설치되어 있지 않습니다")

    async def _probe_gemini(self, model: str | None) -> ProviderInfo:
        model = model or self.cfg.gemini.model
        if os.environ.get("GEMINI_API_KEY") or os.environ.get("GOOGLE_API_KEY"):
            return ProviderInfo("gemini", True, model, "api", None)
        cli = find_cli("gemini")
        if not cli:
            return ProviderInfo("gemini", False, model, "none", "GEMINI_API_KEY가 없고 `gemini` CLI도 설치되어 있지 않습니다")
        creds = Path.home() / ".gemini" / "oauth_creds.json"
        if creds.exists():
            return ProviderInfo("gemini", True, model, "cli", None)
        return ProviderInfo("gemini", True, model, "cli", "Gemini CLI에 Google 계정으로 로그인되어 있지 않으면 실패합니다 — 터미널에서 `gemini` 실행 후 로그인")

    def _make(self, name: str, model: str) -> BaseTranslator:
        if name == "ollama":
            return OllamaTranslator(self.cfg.ollama, model=model)
        if name == "claude":
            api_key = os.environ.get("ANTHROPIC_API_KEY") or os.environ.get("ANTHROPIC_AUTH_TOKEN")
            return ClaudeTranslator(self.cfg.claude, model=model, api_key=api_key, cli_path=find_cli("claude"))
        if name == "gemini":
            api_key = os.environ.get("GEMINI_API_KEY") or os.environ.get("GOOGLE_API_KEY")
            creds = Path.home() / ".gemini" / "oauth_creds.json"
            return GeminiTranslator(self.cfg.gemini, model=model, api_key=api_key, cli_path=find_cli("gemini"), oauth_logged_in=creds.exists())
        raise ValueError(f"unknown provider: {name}")

    async def create(self, requested: str | None, model_override: str | None = None) -> tuple[BaseTranslator, ProviderInfo, str | None]:
        """(translator, effective_info, fallback_reason) — 요청 프로바이더가 없으면 로컬로 대체한다."""
        req_raw = (requested or self.cfg.provider or "ollama").strip().lower()
        extra_reason = None
        if req_raw not in PROVIDER_NAMES:
            extra_reason = f"알 수 없는 프로바이더 '{req_raw}'"
            req_raw = "ollama"
        if self.fake:
            return FakeTranslator(provider=req_raw), ProviderInfo(req_raw, True, "fake-model", "fake", None), extra_reason

        infos = await self.probe()
        req = req_raw
        if model_override:
            model_override = model_override.strip()[:120]
            if req == "ollama":
                infos["ollama"] = await self._probe_ollama(model_override)
            elif infos[req].available:
                infos[req] = replace(infos[req], model=model_override)

        if infos[req].available:
            eff = infos[req]
            return self._make(req, eff.model), eff, extra_reason

        reason = extra_reason or f"{req} 사용 불가: {infos[req].reason}"
        if req != "ollama" and infos["ollama"].available:
            eff = infos["ollama"]
            return self._make("ollama", eff.model), eff, f"{reason} — 로컬 ollama({eff.model})로 대체합니다"
        if req == "ollama":
            return NullTranslator(provider="ollama", model="none"), ProviderInfo("ollama", False, "none", "none", infos["ollama"].reason), f"{reason} — 영문 자막만 표시합니다"
        return NullTranslator(provider=req, model="none"), ProviderInfo(req, False, "none", "none", reason), f"{reason} — 영문 자막만 표시합니다"
