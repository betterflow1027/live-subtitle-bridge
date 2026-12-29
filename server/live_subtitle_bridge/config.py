"""설정 로딩 — ~/.live-subtitle-bridge/config.json + env 파일 + 환경변수."""
from __future__ import annotations

import json
import os
from dataclasses import dataclass, field, fields, is_dataclass
from pathlib import Path
from typing import Any, get_type_hints


def default_data_dir() -> Path:
    return Path(os.environ.get("LSB_DATA_DIR", str(Path.home() / ".live-subtitle-bridge")))


def load_env_file(path: Path) -> None:
    """KEY=VALUE 줄을 os.environ에 넣는다(이미 있는 변수는 덮지 않음).

    - ~/.live-subtitle-bridge/env 에 ANTHROPIC_API_KEY / GEMINI_API_KEY 같은 키를 둘 수 있다.
    """
    if not path.exists():
        return
    try:
        for raw in path.read_text(encoding="utf-8").splitlines():
            line = raw.strip()
            if not line or line.startswith("#"):
                continue
            if line.startswith("export "):
                line = line[len("export "):].strip()
            if "=" not in line:
                continue
            key, value = line.split("=", 1)
            key = key.strip()
            value = value.strip()
            if len(value) >= 2 and value[0] == value[-1] and value[0] in "\"'":
                value = value[1:-1]
            if key and key not in os.environ:
                os.environ[key] = value
    except OSError:
        pass


@dataclass
class OllamaConfig:
    url: str = "http://127.0.0.1:11434"
    model: str = "exaone3.5:7.8b"
    timeout_s: float = 30.0
    num_ctx: int = 4096
    num_predict: int = 256
    temperature: float = 0.2
    keep_alive: str = "30m"


@dataclass
class ClaudeConfig:
    model: str = "claude-haiku-5-5"
    timeout_s: float = 25.0


@dataclass
class GeminiConfig:
    model: str = "gemini-3.5-flash-lite"
    timeout_s: float = 25.0


@dataclass
class SttConfig:
    model: str = "mlx-community/whisper-large-v3-turbo"
    language: str = "en"
    # auto | fake  (auto = mlx-whisper, Apple Silicon 전용. fake는 개발/프로토콜 테스트용)
    backend: str = "auto"
    initial_prompt: str = ""
    temperature: float = 0.0


@dataclass
class VadConfig:
    # silero | energy | auto(silero 파일이 있으면 silero, 없으면 energy)
    backend: str = "auto"
    threshold: float = 0.5
    neg_threshold: float = 0.35
    min_speech_ms: int = 250
    min_silence_ms: int = 550
    pre_roll_ms: int = 200
    max_segment_s: float = 14.0
    idle_flush_ms: int = 900
    tail_ms: int = 150


@dataclass
class Config:
    host: str | None = None
    port: int = 8765
    token: str = ""
    provider: str = "ollama"
    context_sentences: int = 3
    partial_interval_ms: int = 450
    partial_translate_interval_ms: int = 1000
    transcripts_dir: str = "~/.live-subtitle-bridge/transcripts"
    silero_model_path: str = "~/.live-subtitle-bridge/models/silero_vad.onnx"
    log_level: str = "INFO"
    ollama: OllamaConfig = field(default_factory=OllamaConfig)
    claude: ClaudeConfig = field(default_factory=ClaudeConfig)
    gemini: GeminiConfig = field(default_factory=GeminiConfig)
    stt: SttConfig = field(default_factory=SttConfig)
    vad: VadConfig = field(default_factory=VadConfig)


def _build(dc_type: type, data: Any):
    if data is None or not isinstance(data, dict):
        return dc_type()
    try:
        hints = get_type_hints(dc_type)
    except Exception:  # noqa: BLE001
        hints = {}
    kwargs: dict[str, Any] = {}
    for f in fields(dc_type):
        if f.name not in data:
            continue
        val = data[f.name]
        ftype = hints.get(f.name)
        if is_dataclass(ftype) and isinstance(ftype, type):
            kwargs[f.name] = _build(ftype, val)
        else:
            kwargs[f.name] = val
    return dc_type(**kwargs)


def config_to_dict(cfg: Config) -> dict[str, Any]:
    out: dict[str, Any] = {}
    for f in fields(cfg):
        val = getattr(cfg, f.name)
        out[f.name] = config_to_dict(val) if is_dataclass(val) else val
    return out


def merge_dict(base: dict[str, Any], override: dict[str, Any]) -> dict[str, Any]:
    out = dict(base)
    for k, v in override.items():
        if isinstance(v, dict) and isinstance(out.get(k), dict):
            out[k] = merge_dict(out[k], v)
        else:
            out[k] = v
    return out


def default_config_dict() -> dict[str, Any]:
    return config_to_dict(Config())


def config_path_default() -> Path:
    return default_data_dir() / "config.json"


def apply_env(cfg: Config) -> Config:
    """환경변수는 config.json 값보다 우선한다(테스트·일회성 실행용)."""
    env = os.environ
    if env.get("LSB_HOST"):
        cfg.host = env["LSB_HOST"]
    if env.get("LSB_PORT"):
        cfg.port = int(env["LSB_PORT"])
    if env.get("LSB_TOKEN"):
        cfg.token = env["LSB_TOKEN"]
    if env.get("LSB_PROVIDER"):
        cfg.provider = env["LSB_PROVIDER"]
    if env.get("LSB_STT_MODEL"):
        cfg.stt.model = env["LSB_STT_MODEL"]
    if env.get("LSB_STT_BACKEND"):
        cfg.stt.backend = env["LSB_STT_BACKEND"]
    if env.get("LSB_STT_LANGUAGE"):
        cfg.stt.language = env["LSB_STT_LANGUAGE"]
    if env.get("LSB_OLLAMA_URL"):
        cfg.ollama.url = env["LSB_OLLAMA_URL"]
    if env.get("LSB_OLLAMA_MODEL"):
        cfg.ollama.model = env["LSB_OLLAMA_MODEL"]
    if env.get("LSB_CLAUDE_MODEL"):
        cfg.claude.model = env["LSB_CLAUDE_MODEL"]
    if env.get("LSB_GEMINI_MODEL"):
        cfg.gemini.model = env["LSB_GEMINI_MODEL"]
    if env.get("LSB_VAD_BACKEND"):
        cfg.vad.backend = env["LSB_VAD_BACKEND"]
    if env.get("LSB_TRANSCRIPTS_DIR"):
        cfg.transcripts_dir = env["LSB_TRANSCRIPTS_DIR"]
    if env.get("LSB_SILERO_MODEL_PATH"):
        cfg.silero_model_path = env["LSB_SILERO_MODEL_PATH"]
    if env.get("LSB_LOG_LEVEL"):
        cfg.log_level = env["LSB_LOG_LEVEL"]
    if env.get("LSB_CONTEXT_SENTENCES"):
        cfg.context_sentences = int(env["LSB_CONTEXT_SENTENCES"])
    return cfg


def load_config(path: str | Path | None = None) -> Config:
    """기본값 ← config.json ← 환경변수 순서로 합친 설정을 돌려준다."""
    data_dir = default_data_dir()
    load_env_file(data_dir / "env")

    cfg_path = Path(path).expanduser() if path else data_dir / "config.json"
    merged = default_config_dict()
    if cfg_path.exists():
        try:
            file_data = json.loads(cfg_path.read_text(encoding="utf-8"))
            if isinstance(file_data, dict):
                merged = merge_dict(merged, file_data)
        except (OSError, json.JSONDecodeError):
            pass
    cfg = _build(Config, merged)
    return apply_env(cfg)


def expand_path(value: str) -> Path:
    return Path(value).expanduser()


def fake_translator_enabled() -> bool:
    return os.environ.get("LSB_TRANSLATOR_FAKE", "").strip().lower() in ("1", "true", "yes")
