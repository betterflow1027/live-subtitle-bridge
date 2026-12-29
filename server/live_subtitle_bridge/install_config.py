"""install.sh가 부르는 설정 파일 생성기.

- ~/.live-subtitle-bridge/config.json 이 없으면 기본값 + 랜덤 토큰으로 만든다.
- 이미 있으면 비어 있는 항목만 기본값으로 채우고 기존 토큰·모델 선택은 유지한다.
- ~/.live-subtitle-bridge/env 가 없으면 주석만 있는 템플릿을 만든다(권한 600).
- --print-token 이면 최종 토큰만 stdout에 출력한다.
"""
from __future__ import annotations

import argparse
import json
import os
import secrets
import sys
from pathlib import Path

from .config import Config, config_to_dict, default_data_dir, merge_dict


def ensure_config(data_dir: Path, *, default_provider: str | None = None, ollama_model: str | None = None) -> tuple[dict, Path]:
    data_dir.mkdir(parents=True, exist_ok=True)
    try:
        os.chmod(data_dir, 0o700)
    except OSError:
        pass
    path = data_dir / "config.json"
    defaults = config_to_dict(Config())
    existing: dict = {}
    if path.exists():
        try:
            loaded = json.loads(path.read_text(encoding="utf-8"))
            if isinstance(loaded, dict):
                existing = loaded
        except (OSError, json.JSONDecodeError):
            existing = {}
    merged = merge_dict(defaults, existing)
    if not merged.get("token"):
        merged["token"] = secrets.token_urlsafe(32)
    if default_provider:
        merged["provider"] = default_provider
    if ollama_model:
        ollama = merged.get("ollama") if isinstance(merged.get("ollama"), dict) else {}
        ollama["model"] = ollama_model
        merged["ollama"] = ollama
    path.write_text(json.dumps(merged, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    try:
        os.chmod(path, 0o600)
    except OSError:
        pass

    for sub in ("models", "transcripts", "cli"):
        (data_dir / sub).mkdir(exist_ok=True)

    env_path = data_dir / "env"
    if not env_path.exists():
        env_path.write_text(
            "# 여기에 선택 프로바이더의 API 키를 한 줄씩 적을 수 있습니다(이 서버만 읽습니다, chmod 600).\n"
            "# 예) ANTHROPIC_API_KEY=sk-ant-...\n"
            "#     GEMINI_API_KEY=AIza...\n"
            "# 이미 claude / gemini CLI에 로그인되어 있으면 키 없이도 선택할 수 있습니다.\n"
            "# 변경 후: launchctl kickstart -k gui/$(id -u)/com.dogyeom.livesubtitle.server\n",
            encoding="utf-8",
        )
        try:
            os.chmod(env_path, 0o600)
        except OSError:
            pass
    return merged, path


def main(argv: list[str] | None = None) -> int:
    p = argparse.ArgumentParser(description="live-subtitle-bridge 설정 생성")
    p.add_argument("--data-dir", default=str(default_data_dir()))
    p.add_argument("--provider", default=None)
    p.add_argument("--ollama-model", default=None)
    p.add_argument("--print-token", action="store_true")
    args = p.parse_args(argv)
    merged, _path = ensure_config(Path(args.data_dir).expanduser(), default_provider=args.provider, ollama_model=args.ollama_model)
    if args.print_token:
        sys.stdout.write(str(merged["token"]))
    else:
        print(f"config: {_path}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
