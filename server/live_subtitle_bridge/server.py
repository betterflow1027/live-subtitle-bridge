"""FastAPI 앱 — /health(인증) 와 /ws/stream(WebSocket 자막 스트림)."""
from __future__ import annotations

import asyncio
import hmac
import json
import logging
from contextlib import asynccontextmanager
from datetime import datetime
from typing import Callable

from fastapi import FastAPI, Request, WebSocket
from fastapi.responses import JSONResponse

from . import APP_NAME, __version__
from .config import Config, expand_path
from .pipeline import SessionPipeline
from .stt import BaseSTT, build_stt
from .translate import ProviderRegistry
from .vad import VadSegmenter, make_vad

log = logging.getLogger("live_subtitle_bridge.server")


def extract_token(headers, query_token: str | None) -> str | None:
    auth = headers.get("authorization") or ""
    if auth.lower().startswith("bearer "):
        return auth[7:].strip()
    token = headers.get("x-api-token")
    if token:
        return token.strip()
    if query_token:
        return query_token.strip()
    return None


def token_ok(provided: str | None, expected: str) -> bool:
    if not provided or not expected:
        return False
    return hmac.compare_digest(provided.encode("utf-8"), expected.encode("utf-8"))


def create_app(
    config: Config,
    *,
    stt: BaseSTT | None = None,
    registry: ProviderRegistry | None = None,
) -> FastAPI:
    vad_path = expand_path(config.silero_model_path)

    def vad_factory():
        return make_vad(config.vad, vad_path)

    state: dict = {"stt": stt, "registry": registry or ProviderRegistry(config), "vad_backend": "energy"}

    @asynccontextmanager
    async def lifespan(_app: FastAPI):
        if state["stt"] is None:
            state["stt"] = build_stt(config)
        _vad, backend = vad_factory()
        state["vad_backend"] = backend
        log.info(
            "서버 준비 — STT=%s(%s), VAD=%s, 기본 프로바이더=%s",
            state["stt"].name,
            state["stt"].model,
            backend,
            config.provider,
        )
        yield

    app = FastAPI(title=APP_NAME, version=__version__, lifespan=lifespan, docs_url=None, redoc_url=None, openapi_url=None)

    @app.get("/")
    async def root():
        return {"name": APP_NAME, "version": __version__}

    @app.get("/health")
    async def health(request: Request):
        provided = extract_token(request.headers, request.query_params.get("token"))
        if not token_ok(provided, config.token):
            return JSONResponse({"error": "unauthorized", "message": "Bearer 토큰이 필요합니다"}, status_code=401)
        stt_obj: BaseSTT = state["stt"]
        providers = await state["registry"].probe()
        return {
            "status": "ok",
            "version": __version__,
            "time": datetime.now().astimezone().isoformat(timespec="seconds"),
            "stt": {"backend": stt_obj.name, "model": stt_obj.model, "language": config.stt.language},
            "vad": state["vad_backend"],
            "default_provider": config.provider,
            "context_sentences": config.context_sentences,
            "providers": {name: info.to_dict() for name, info in providers.items()},
        }

    @app.websocket("/ws/stream")
    async def ws_stream(ws: WebSocket):
        provided = extract_token(ws.headers, ws.query_params.get("token"))
        await ws.accept()
        if not token_ok(provided, config.token):
            await ws.send_json({"type": "error", "code": "unauthorized", "message": "토큰이 없거나 올바르지 않습니다"})
            await ws.close(code=4401)
            return
        await _run_ws_session(ws, config, state, vad_factory)

    return app


async def _run_ws_session(ws: WebSocket, config: Config, state: dict, vad_factory: Callable) -> None:
    inbox: asyncio.Queue = asyncio.Queue()
    send_q: asyncio.Queue = asyncio.Queue()

    async def reader() -> None:
        try:
            while True:
                msg = await ws.receive()
                if msg.get("type") == "websocket.disconnect":
                    break
                await inbox.put(msg)
        except Exception:  # noqa: BLE001
            pass
        finally:
            await inbox.put(None)

    async def writer() -> None:
        try:
            while True:
                payload = await send_q.get()
                if payload is None:
                    break
                await ws.send_text(json.dumps(payload, ensure_ascii=False))
        except Exception:  # noqa: BLE001
            pass

    def emit(payload: dict) -> None:
        send_q.put_nowait(payload)

    vad, _backend = vad_factory()
    segmenter = VadSegmenter(vad, config.vad, partial_interval_ms=config.partial_interval_ms)
    pipeline = SessionPipeline(config, state["stt"], segmenter, state["registry"], emit)

    read_task = asyncio.create_task(reader())
    write_task = asyncio.create_task(writer())
    try:
        while True:
            try:
                msg = await asyncio.wait_for(inbox.get(), timeout=0.05)
            except asyncio.TimeoutError:
                pipeline.tick()
                continue
            if msg is None:
                break
            if msg.get("type") != "websocket.receive":
                continue
            data = msg.get("bytes")
            text = msg.get("text")
            if data is not None:
                pipeline.feed_audio(data)
            elif text is not None:
                try:
                    obj = json.loads(text)
                except json.JSONDecodeError:
                    emit({"type": "error", "code": "bad_json", "message": "JSON이 아닙니다"})
                    continue
                if not isinstance(obj, dict):
                    emit({"type": "error", "code": "bad_json", "message": "JSON 객체가 아닙니다"})
                    continue
                outcome = await pipeline.handle_control(obj)
                if outcome == "stopped":
                    # 'stopped' 메시지가 큐에 들어갔으니 writer가 내보낼 시간을 준다.
                    await asyncio.sleep(0.05)
                    break
    except Exception:  # noqa: BLE001
        log.exception("WebSocket 세션 처리 오류")
    finally:
        if not pipeline.closed:
            try:
                await pipeline.stop(timeout=3.0)
            except Exception:  # noqa: BLE001
                log.exception("pipeline 정리 실패")
        read_task.cancel()
        send_q.put_nowait(None)
        try:
            await asyncio.wait_for(write_task, timeout=2.0)
        except Exception:  # noqa: BLE001
            write_task.cancel()
        try:
            await ws.close()
        except Exception:  # noqa: BLE001
            pass
