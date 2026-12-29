"""세션 파이프라인 — PCM 수신 → VAD 분절 → STT(mlx-whisper) → 비동기 번역 큐 → 자막 메시지.

한 WebSocket 연결 = SessionPipeline 하나. STT는 단일 스레드 실행기에서 순차 실행해
무거운 Whisper 호출이 이벤트 루프를 막지 않게 하고, 번역은 별도 asyncio 워커가 처리한다.
"""
from __future__ import annotations

import asyncio
import logging
import time
import uuid
from collections import deque
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass
from typing import Callable

from .audio import FrameSplitter, SAMPLE_RATE, pcm16_to_float32
from .config import Config, expand_path
from .stt import BaseSTT, clean_transcript
from .transcripts import TranscriptWriter
from .translate import BaseTranslator, NullTranslator, ProviderRegistry, clean_translation
from .vad import SegmentEvent, VadSegmenter

log = logging.getLogger(__name__)


@dataclass
class _TranslateJob:
    kind: str  # "final" | "partial"
    segment_id: str
    text: str
    trigger_time: float
    entry_index: int | None = None


class SessionPipeline:
    def __init__(
        self,
        cfg: Config,
        stt: BaseSTT,
        segmenter: VadSegmenter,
        registry: ProviderRegistry,
        emit: Callable[[dict], None],
        *,
        session_id: str | None = None,
        clock: Callable[[], float] = time.monotonic,
    ):
        self.cfg = cfg
        self.stt = stt
        self.segmenter = segmenter
        self.registry = registry
        self._emit = emit
        self._clock = clock
        self.session_id = session_id or f"sess-{uuid.uuid4().hex[:8]}"
        self.started = False
        self.stopped = False
        self._closed = False

        self._translator: BaseTranslator | None = None
        self.provider_name = ""
        self.provider_mode = ""
        self.model_name = ""
        self.source_lang = cfg.stt.language or "en"
        self.target_lang = "ko"
        self.fallback_reason: str | None = None

        self._splitter = FrameSplitter()
        self._stt_executor = ThreadPoolExecutor(max_workers=1, thread_name_prefix="stt")
        self._stt_lock = asyncio.Lock()

        self._latest_partial_event: dict[str, SegmentEvent] = {}
        self._finalize_requested: set[str] = set()
        self._finalized: set[str] = set()
        self._partial_text: dict[str, str] = {}
        self._partial_ko: dict[str, tuple[str, str]] = {}
        self._last_partial_emit: dict[str, str] = {}
        self._last_partial_translate_req: dict[str, float] = {}
        self._final_en: dict[str, str] = {}
        self._context: list[tuple[str, str]] = []

        self._transcript: TranscriptWriter | None = None
        self._session_start_mono = self._clock()

        self._bg_tasks: set[asyncio.Task] = set()
        self._pending_todos = 0
        self._idle_event = asyncio.Event()
        self._idle_event.set()

        self._final_queue: deque[_TranslateJob] = deque()
        self._partial_jobs: dict[str, _TranslateJob] = {}
        self._worker_wake = asyncio.Event()
        self._worker_stop = False
        self._worker_task: asyncio.Task | None = None

    @property
    def closed(self) -> bool:
        return self._closed

    # ------------------------------------------------------------ busy tracking
    def _todo_add(self) -> None:
        self._pending_todos += 1
        self._idle_event.clear()

    def _todo_done(self) -> None:
        self._pending_todos = max(0, self._pending_todos - 1)
        if self._pending_todos == 0:
            self._idle_event.set()
            # 종료 중이면 번역 워커를 깨워 빠져나가게 한다
            self._worker_wake.set()

    def _spawn(self, coro) -> asyncio.Task:
        self._todo_add()
        task = asyncio.create_task(coro)
        self._bg_tasks.add(task)

        def _done(t: asyncio.Task) -> None:
            self._bg_tasks.discard(t)
            self._todo_done()
            if not t.cancelled() and t.exception() is not None:
                log.error("background task failed: %r", t.exception())

        task.add_done_callback(_done)
        return task

    # ------------------------------------------------------------------ session
    def _ready_payload(self) -> dict:
        return {
            "type": "ready",
            "session_id": self.session_id,
            "provider": self.provider_name,
            "provider_mode": self.provider_mode,
            "model": self.model_name,
            "stt_model": self.stt.model,
            "stt_backend": self.stt.name,
            "source_lang": self.source_lang,
            "target_lang": self.target_lang,
            "fallback_reason": self.fallback_reason,
        }

    async def start(
        self,
        *,
        provider: str | None = None,
        model: str | None = None,
        source_lang: str | None = None,
        target_lang: str | None = None,
        session_id: str | None = None,
    ) -> dict:
        if self.started:
            return self._ready_payload()
        if session_id:
            safe = "".join(ch for ch in str(session_id) if ch.isalnum() or ch in "-_")[:48]
            if safe:
                self.session_id = safe
        if source_lang:
            self.source_lang = str(source_lang)[:16]
        if target_lang:
            self.target_lang = str(target_lang)[:16]

        translator, info, fallback_reason = await self.registry.create(provider, model)
        self._translator = translator
        self.provider_name = translator.provider
        self.provider_mode = translator.mode
        self.model_name = translator.model
        self.fallback_reason = fallback_reason
        self.started = True
        self._session_start_mono = self._clock()

        self._transcript = TranscriptWriter(
            expand_path(self.cfg.transcripts_dir),
            self.session_id,
            {
                "provider": self.provider_name,
                "model": self.model_name,
                "stt_model": self.stt.model,
                "source_lang": self.source_lang,
                "target_lang": self.target_lang,
            },
        )
        if self._worker_task is None:
            self._worker_task = asyncio.create_task(self._translation_loop())
        payload = self._ready_payload()
        self._emit(payload)
        return payload

    async def switch_provider(self, provider: str | None, model: str | None = None) -> dict:
        """세션 중 프로바이더/모델 교체."""
        translator, _info, fallback_reason = await self.registry.create(provider, model)
        self._translator = translator
        self.provider_name = translator.provider
        self.provider_mode = translator.mode
        self.model_name = translator.model
        self.fallback_reason = fallback_reason
        payload = {
            "type": "provider",
            "provider": self.provider_name,
            "provider_mode": self.provider_mode,
            "model": self.model_name,
            "fallback_reason": fallback_reason,
        }
        self._emit(payload)
        return payload

    # ------------------------------------------------------------------ audio in
    def feed_audio(self, data: bytes, t: float | None = None) -> None:
        if not self.started or self.stopped:
            return
        now = self._clock() if t is None else t
        samples = pcm16_to_float32(data)
        if samples.size == 0:
            return
        for frame in self._splitter.push(samples):
            for ev in self.segmenter.feed(frame, now):
                self._handle_event(ev)

    def tick(self, now: float | None = None) -> None:
        if not self.started or self.stopped:
            return
        t = self._clock() if now is None else now
        for ev in self.segmenter.tick(t):
            self._handle_event(ev)

    def flush(self, now: float | None = None) -> None:
        if not self.started or self.stopped:
            return
        t = self._clock() if now is None else now
        for ev in self.segmenter.flush(t):
            self._handle_event(ev)

    def _handle_event(self, ev: SegmentEvent) -> None:
        if ev.kind == "partial":
            if self.stopped or ev.segment_id in self._finalize_requested:
                return
            self._latest_partial_event[ev.segment_id] = ev
            self._spawn(self._handle_partial(ev))
            return
        # final
        self._finalize_requested.add(ev.segment_id)
        self._latest_partial_event.pop(ev.segment_id, None)
        if self._partial_jobs.pop(ev.segment_id, None) is not None:
            self._todo_done()
        self._spawn(self._handle_final(ev))

    # ------------------------------------------------------------------ subtitle
    def _subtitle_message(
        self,
        seg: str,
        status: str,
        en: str,
        ko: str,
        trigger_time: float,
        *,
        stt_ms: float | None = None,
        translate_ms: float | None = None,
    ) -> dict:
        msg: dict = {
            "type": "subtitle",
            "id": seg,
            "status": status,
            "en": en,
            "ko": ko,
            "latency_ms": max(0, int(round((self._clock() - trigger_time) * 1000.0))),
        }
        if stt_ms is not None:
            msg["stt_ms"] = int(round(stt_ms))
        if translate_ms is not None:
            msg["translate_ms"] = int(round(translate_ms))
        return msg

    async def _handle_partial(self, ev: SegmentEvent) -> None:
        seg = ev.segment_id
        if self._latest_partial_event.get(seg) is not ev:
            return
        async with self._stt_lock:
            if self.stopped or seg in self._finalize_requested:
                return
            if self._latest_partial_event.get(seg) is not ev:
                return  # 더 새로운 partial로 대체됨
            t0 = self._clock()
            loop = asyncio.get_running_loop()
            en = await loop.run_in_executor(self._stt_executor, self.stt.transcribe, ev.audio)
            stt_ms = (self._clock() - t0) * 1000.0
        en = clean_transcript(en)
        if not en:
            return
        if self.stopped or seg in self._finalize_requested:
            return
        if self._last_partial_emit.get(seg) == en:
            return
        self._last_partial_emit[seg] = en
        self._partial_text[seg] = en
        prev = self._partial_ko.get(seg)
        if prev and prev[0] == en:
            ko = prev[1]
        else:
            ko = ""
            if prev:
                self._partial_ko.pop(seg, None)
        self._emit(self._subtitle_message(seg, "partial", en, ko, ev.trigger_time, stt_ms=stt_ms))

        if self._translator is not None and self._translator.mode != "none":
            now = self._clock()
            interval = self.cfg.partial_translate_interval_ms / 1000.0
            last_req = self._last_partial_translate_req.get(seg, -1e9)
            if now - last_req >= interval:
                self._last_partial_translate_req[seg] = now
                self._enqueue_translation(
                    _TranslateJob(kind="partial", segment_id=seg, text=en, trigger_time=ev.trigger_time)
                )

    async def _handle_final(self, ev: SegmentEvent) -> None:
        seg = ev.segment_id
        t0 = self._clock()
        async with self._stt_lock:
            loop = asyncio.get_running_loop()
            en = await loop.run_in_executor(self._stt_executor, self.stt.transcribe, ev.audio)
            stt_ms = (self._clock() - t0) * 1000.0
        en = clean_transcript(en)
        self._finalized.add(seg)
        self._latest_partial_event.pop(seg, None)
        if not en:
            return

        entry_index: int | None = None
        if self._transcript is not None:
            offset = max(0.0, ev.first_audio_time - self._session_start_mono)
            entry_index = self._transcript.add_entry(offset, en)
        self._final_en[seg] = en

        prev = self._partial_ko.get(seg)
        ko = prev[1] if prev and prev[0] == en else ""
        self._emit(self._subtitle_message(seg, "final", en, ko, ev.trigger_time, stt_ms=stt_ms))

        if self._translator is not None and self._translator.mode != "none":
            self._enqueue_translation(
                _TranslateJob(
                    kind="final",
                    segment_id=seg,
                    text=en,
                    trigger_time=ev.trigger_time,
                    entry_index=entry_index,
                )
            )

    # --------------------------------------------------------------- translation
    def _enqueue_translation(self, job: _TranslateJob) -> None:
        if job.kind == "final":
            self._todo_add()
            self._final_queue.append(job)
        else:
            # 같은 구간의 대기 중 partial 번역은 최신 것으로 교체(호출 횟수 절약)
            if job.segment_id not in self._partial_jobs:
                self._todo_add()
            self._partial_jobs[job.segment_id] = job
        self._worker_wake.set()

    async def _translation_loop(self) -> None:
        try:
            while True:
                job: _TranslateJob | None = None
                if self._final_queue:
                    job = self._final_queue.popleft()
                elif self._partial_jobs:
                    _seg, job = self._partial_jobs.popitem()
                if job is not None:
                    try:
                        if job.kind == "partial" and (
                            self.stopped or job.segment_id in self._finalize_requested or job.segment_id in self._finalized
                        ):
                            continue
                        await self._run_translation(job)
                    finally:
                        self._todo_done()
                    continue
                if self._worker_stop and self._pending_todos == 0:
                    break
                self._worker_wake.clear()
                if self._final_queue or self._partial_jobs:
                    continue
                if self._worker_stop and self._pending_todos == 0:
                    break
                await self._worker_wake.wait()
        except asyncio.CancelledError:
            while self._final_queue:
                self._final_queue.popleft()
                self._todo_done()
            while self._partial_jobs:
                self._partial_jobs.popitem()
                self._todo_done()
            raise

    async def _run_translation(self, job: _TranslateJob) -> None:
        translator = self._translator
        if translator is None or translator.mode == "none":
            return
        context: list[tuple[str, str]] = []
        if self.cfg.context_sentences > 0:
            context = self._context[-self.cfg.context_sentences:]
        t0 = self._clock()
        try:
            raw = await translator.translate(job.text, context)
            ko = clean_translation(raw)
        except Exception as exc:  # noqa: BLE001 — 번역 실패가 자막 스트림을 끊지 않게
            log.warning("translation failed (%s): %s", translator.provider, exc)
            self._emit(
                {
                    "type": "notice",
                    "level": "warn",
                    "id": job.segment_id,
                    "message": f"번역 실패({translator.provider}): {str(exc)[:200]}",
                }
            )
            return
        translate_ms = (self._clock() - t0) * 1000.0

        if job.kind == "final":
            if not ko:
                return
            self._context.append((job.text, ko))
            if self.cfg.context_sentences > 0 and len(self._context) > self.cfg.context_sentences:
                self._context = self._context[-self.cfg.context_sentences:]
            if self._transcript is not None and job.entry_index is not None:
                self._transcript.update_translation(job.entry_index, ko)
            self._emit(
                self._subtitle_message(
                    job.segment_id, "final", job.text, ko, job.trigger_time, translate_ms=translate_ms
                )
            )
            return

        seg = job.segment_id
        if self.stopped or seg in self._finalize_requested or seg in self._finalized:
            return
        if not ko or self._partial_text.get(seg) != job.text:
            return
        self._partial_ko[seg] = (job.text, ko)
        self._emit(
            self._subtitle_message(seg, "partial", job.text, ko, job.trigger_time, translate_ms=translate_ms)
        )

    # ------------------------------------------------------------------ controls
    async def handle_control(self, msg: dict) -> str | None:
        typ = msg.get("type")
        if typ == "start":
            await self.start(
                provider=msg.get("provider"),
                model=msg.get("model"),
                source_lang=msg.get("source_lang"),
                target_lang=msg.get("target_lang"),
                session_id=msg.get("session_id"),
            )
            return None
        if typ == "stop":
            result = await self.stop(timeout=10.0)
            self._emit(result)
            return "stopped"
        if typ == "ping":
            self._emit({"type": "pong", "t": msg.get("t")})
            return None
        if typ == "config":
            if not self.started:
                self._emit({"type": "error", "code": "not_started", "message": "start 메시지를 먼저 보내세요"})
                return None
            await self.switch_provider(msg.get("provider"), msg.get("model"))
            return None
        if typ == "flush":
            self.flush()
            return None
        self._emit({"type": "error", "code": "unknown_type", "message": f"알 수 없는 메시지 type: {typ!r}"})
        return None

    # ---------------------------------------------------------------------- stop
    async def stop(self, timeout: float = 8.0) -> dict:
        if self._closed:
            return self._stopped_payload()
        if not self.stopped:
            self.stopped = True
            try:
                for ev in self.segmenter.flush(self._clock()):
                    self._handle_event(ev)
            except Exception:  # noqa: BLE001
                log.exception("flush failed")
        self._worker_stop = True
        self._worker_wake.set()

        try:
            await asyncio.wait_for(self._idle_event.wait(), timeout=timeout)
        except asyncio.TimeoutError:
            log.warning("세션 종료 대기 시간 초과(%.1fs) — 남은 작업을 취소합니다", timeout)
            for task in list(self._bg_tasks):
                task.cancel()
            if self._worker_task is not None and not self._worker_task.done():
                self._worker_task.cancel()
            if self._bg_tasks:
                await asyncio.gather(*list(self._bg_tasks), return_exceptions=True)
            if self._worker_task is not None:
                await asyncio.gather(self._worker_task, return_exceptions=True)

        if self._worker_task is not None and not self._worker_task.done():
            try:
                await asyncio.wait_for(asyncio.shield(self._worker_task), timeout=2.0)
            except (asyncio.TimeoutError, asyncio.CancelledError):
                self._worker_task.cancel()
                await asyncio.gather(self._worker_task, return_exceptions=True)

        path = None
        if self._transcript is not None:
            path = self._transcript.save()

        if self._translator is not None:
            try:
                await self._translator.aclose()
            except Exception:  # noqa: BLE001
                pass
        self._stt_executor.shutdown(wait=False, cancel_futures=True)
        self._closed = True
        return self._stopped_payload(path)

    def _stopped_payload(self, path=None) -> dict:
        if path is None and self._transcript is not None:
            path = self._transcript.target_path() if self._transcript.count else None
        return {
            "type": "stopped",
            "session_id": self.session_id,
            "segments": self._transcript.count if self._transcript is not None else 0,
            "transcript_path": str(path) if path else None,
            "provider": self.provider_name,
            "model": self.model_name,
        }
