# PROTOCOL — 실시간 이중 자막 WebSocket 프로토콜 (v1)

`live-subtitle-bridge` 서버(`server/`)와 안드로이드 앱(`android/`)이 주고받는 모든 메시지를 고정한 문서다.
양쪽 구현은 이 문서를 따른다. 필드 이름은 소문자 snake_case.

- 전송: WebSocket (`ws://` 또는 `wss://`)
- 경로: `/ws/stream`
- 인증: HTTP 헤더 `Authorization: Bearer <토큰>` (권장) · `X-Api-Token: <토큰>` · WebSocket 한정으로 쿼리 `?token=<토큰>`
  (브라우저 클라이언트가 헤더를 못 넣는 경우용. 앱은 항상 헤더를 쓴다.)
- 프레임 종류
  - **바이너리 프레임** = 오디오 PCM. 16 kHz · mono · 16-bit little-endian signed PCM, 헤더 없음.
    앱은 100 ms(3200 바이트) 조각으로 보낸다. 서버는 임의 크기 조각을 이어 붙여 512샘플(32 ms) 단위로 VAD에 넣는다.
  - **텍스트 프레임** = UTF-8 JSON 제어/자막 메시지. 최상위 `type` 필드로 구분한다.
- 수신 측은 모르는 필드를 무시해야 한다(하위 호환).

## 1. 한 세션의 흐름

```
앱                                   서버
 │── 텍스트 {"type":"start", …} ───────▶│  프로바이더 가용성 확인(필요 시 로컬로 대체)
 │◀──── 텍스트 {"type":"ready", …} ─────│
 │── 바이너리 PCM 100ms 조각 … ────────▶│  Silero VAD → 문장 분절 → mlx-whisper → 비동기 번역 큐
 │◀──── {"type":"subtitle", partial} ─│  말하는 중 자막(영문, 곧 한글)
 │◀──── {"type":"subtitle", final}   ─│  문장이 끝나면 확정(영문) → 번역 완료 시 같은 id로 한 번 더
 │◀──── {"type":"notice", …} ─────────│  (선택) 번역 실패 등 경고
 │── 텍스트 {"type":"stop"} ───────────▶│  남은 문장 flush → 번역 대기 → 스크립트 저장
 │◀──── {"type":"stopped", …} ─────────│  transcript_path 포함. 이어서 연결을 닫아도 된다.
```

- 서버는 `start`를 받기 전의 바이너리 오디오는 버린다.
- 한 WebSocket 연결 = 한 세션(`session_id`). 재연결하면 새 세션이다.

## 2. 앱 → 서버 (텍스트 JSON)

### 2.1 `start`
세션을 시작하고 번역 프로바이더를 고른다.

```json
{
  "type": "start",
  "session_id": "fold-1a2b3c4d",
  "provider": "ollama",
  "model": "exaone3.5:7.8b",
  "source_lang": "en",
  "target_lang": "ko"
}
```

| 필드 | 필수 | 설명 |
|---|---|---|
| `type` | ✔ | `"start"` |
| `session_id` | | 앱이 만든 세션 이름(영문·숫자·`-`·`_`, 48자 이내). 없으면 서버가 생성 |
| `provider` | | `"ollama"`(기본·로컬) / `"claude"` / `"gemini"`. 없으면 서버 기본값 |
| `model` | | 프로바이더 모델 덮어쓰기. 없으면 서버 설정의 모델 |
| `source_lang` | | 기본 `"en"` |
| `target_lang` | | 기본 `"ko"` |

요청한 프로바이더를 쓸 수 없으면 **로컬 `ollama`로 대체**하고 `ready.fallback_reason`에 이유를 담는다.
로컬마저 없으면 영문 자막만 흐르고(`provider_mode: "none"`), 역시 `fallback_reason`에 이유가 담긴다.

### 2.2 `stop`
남은 문장을 확정하고 번역을 마친 뒤 스크립트를 저장한다. 서버는 `stopped`를 보낸 뒤 연결을 닫는다.

```json
{"type": "stop"}
```

### 2.3 `ping`
```json
{"type": "ping", "t": 1767000000000}
```
서버는 `{"type":"pong","t":1767000000000}`으로 답한다. (연결 유지 확인용, 선택)

### 2.4 `config`
세션 중 프로바이더/모델 교체(선택).

```json
{"type": "config", "provider": "claude", "model": "claude-haiku-5-5"}
```
서버는 `provider` 메시지로 응답한다. `start` 전에 보내면 `error(not_started)`.

### 2.5 `flush`
지금 말하는 중인 문장을 기다리지 않고 즉시 확정한다(선택).

```json
{"type": "flush"}
```

## 3. 서버 → 앱 (텍스트 JSON)

### 3.1 `subtitle` — 자막 (핵심 스키마)

```json
{
  "type": "subtitle",
  "id": "s0001",
  "status": "partial",
  "en": "Hello everyone, welcome to",
  "ko": "여러분 안녕하세요, 오신 것을",
  "latency_ms": 412,
  "stt_ms": 380,
  "translate_ms": 1890
}
```

| 필드 | 항상 | 설명 |
|---|---|---|
| `type` | ✔ | `"subtitle"` |
| `id` | ✔ | 발화(문장) 구간 id. 세션 안에서 `s0001`, `s0002`, … 로 증가. **같은 id의 새 메시지는 같은 줄을 제자리 교체**한다(깜박임 방지) |
| `status` | ✔ | `"partial"` = 말하는 중 / `"final"` = 문장 확정 |
| `en` | ✔ | 영어 원문 (Whisper 출력) |
| `ko` | ✔ | 한국어 번역. 아직 없으면 `""` |
| `latency_ms` | ✔ | 서버가 이 갱신을 계산하기로 한 시점(부분: 그 partial을 만든 프레임, 최종: VAD가 문장 끝을 확정한 프레임의 오디오 도착)부터 이 메시지를 보낸 순간까지의 ms. **서버 처리 기준**이며 폰의 캡처·전송 지연은 포함하지 않는다 |
| `stt_ms` | 선택 | Whisper 호출에 걸린 ms (진단용) |
| `translate_ms` | 선택 | 번역 호출에 걸린 ms (`ko`가 번역 결과일 때만) |

발생 순서와 규칙:
1. 문장이 시작되면 약 450 ms마다 `partial`이 나온다. `en`은 점점 길어지고, `ko`는 비어 있거나 직전 partial 번역이 들어 있다.
2. `partial` 번역은 최소 `partial_translate_interval_ms`(기본 1000 ms) 간격으로만 요청하고, 더 새 partial이 오면 대기 중인 번역은 최신 것으로 교체한다. 문장이 끝나면 대기 중인 partial 번역은 버린다.
3. 문장이 끝나면(VAD가 약 550 ms 무음을 확인) `final`이 먼저 온다. 이때 `ko`는 partial 번역이 최종 영문과 **정확히 같을 때만** 유지되고, 아니면 `""`.
4. 번역이 끝나면 **같은 id·같은 `status: "final"`** 으로 `ko`가 채워진 메시지가 한 번 더 온다. 앱은 같은 id를 제자리 교체하면 된다.
5. 빈 인식 결과(무음·잡음)는 보내지 않는다.

### 3.2 `ready`
```json
{
  "type": "ready",
  "session_id": "fold-1a2b3c4d",
  "provider": "ollama",
  "provider_mode": "local",
  "model": "exaone3.5:7.8b",
  "stt_model": "mlx-community/whisper-large-v3-turbo",
  "stt_backend": "mlx-whisper",
  "source_lang": "en",
  "target_lang": "ko",
  "fallback_reason": null
}
```
`provider_mode`: `local`(Ollama) · `api`(API 키) · `cli`(Claude Code / Gemini CLI 로그인) · `fake`(테스트) · `none`(번역기 없음).

### 3.3 `stopped`
```json
{
  "type": "stopped",
  "session_id": "fold-1a2b3c4d",
  "segments": 12,
  "transcript_path": "/Users/<user>/.live-subtitle-bridge/transcripts/2026-12-29_201503_fold-1a2b3c4d.md",
  "provider": "ollama",
  "model": "exaone3.5:7.8b"
}
```
인식된 문장이 없으면 `segments: 0`, `transcript_path: null`.

### 3.4 `notice`
치명적이지 않은 안내(번역 실패 등). 자막 스트림은 계속된다.
```json
{"type": "notice", "level": "warn", "id": "s0003", "message": "번역 실패(ollama): ..."}
```

### 3.5 `provider`
`config` 메시지에 대한 응답.
```json
{"type": "provider", "provider": "ollama", "provider_mode": "local", "model": "exaone3.5:7.8b", "fallback_reason": "claude 사용 불가: … — 로컬 ollama로 대체합니다"}
```

### 3.6 `pong`
```json
{"type": "pong", "t": 1767000000000}
```

### 3.7 `error`
```json
{"type": "error", "code": "unauthorized", "message": "토큰이 없거나 올바르지 않습니다"}
```
| `code` | 의미 |
|---|---|
| `unauthorized` | 토큰 없음/불일치. 서버는 이 메시지를 보낸 뒤 close code **4401** 로 닫는다 |
| `bad_json` | 텍스트 프레임이 JSON 객체가 아님 |
| `not_started` | `start` 전에 `config` 등을 보냄 |
| `unknown_type` | 모르는 `type` |

## 4. HTTP 엔드포인트

| 경로 | 인증 | 응답 |
|---|---|---|
| `GET /` | 없음 | `{"name":"live-subtitle-bridge","version":"1.0.0"}` |
| `GET /health` | `Authorization: Bearer <토큰>` | 아래 참고. 토큰 없으면 `401` |

`GET /health` 응답 예:
```json
{
  "status": "ok",
  "version": "1.0.0",
  "time": "2026-12-29T20:15:03+09:00",
  "stt": {"backend": "mlx-whisper", "model": "mlx-community/whisper-large-v3-turbo", "language": "en"},
  "vad": "silero",
  "default_provider": "ollama",
  "context_sentences": 3,
  "providers": {
    "ollama": {"available": true,  "model": "exaone3.5:7.8b",           "mode": "local", "reason": null},
    "claude": {"available": false, "model": "claude-haiku-5-5",          "mode": "none",  "reason": "ANTHROPIC_API_KEY가 없고 `claude` CLI도 설치되어 있지 않습니다"},
    "gemini": {"available": false, "model": "gemini-3.5-flash-lite",     "mode": "none",  "reason": "GEMINI_API_KEY가 없고 `gemini` CLI도 설치되어 있지 않습니다"}
  }
}
```
앱은 이 응답으로 프로바이더 가용성 표시와 "연결 테스트"를 한다.

## 5. 오디오 규약 요약

- 포맷: **16 kHz, mono, 16-bit signed little-endian PCM** (s16le), 바이트 순서 little-endian.
- 폰(VAD 게이트): 48 kHz 캡처 → 3:1 상자 필터로 16 kHz → 20 ms(320샘플) 프레임 RMS 판정.
  말소리가 시작되면 직전 300 ms(15프레임) pre-roll과 함께 전송 시작, 말이 끝나면 500 ms(25프레임) 무음을 더 보낸 뒤 전송을 멈춘다. 전송은 100 ms(3200바이트) 조각.
- 서버: 프레임을 512샘플(32 ms)로 잘라 Silero VAD(v5 ONNX, 16 kHz)에 넣는다.
  `threshold 0.5`, `neg_threshold 0.35`, `min_speech 250 ms`, `min_silence 550 ms`, `pre_roll 200 ms`, `max_segment 14 s`, `idle_flush 900 ms`, `partial_interval 450 ms`.
  VAD 모델 파일이 없으면 에너지(RMS) 기반 대체 VAD로 동작한다(개발용).
- 서버는 오디오를 파일로 저장하지 않는다. 세션 종료 시 영/한 **텍스트** 스크립트만 `~/.live-subtitle-bridge/transcripts/`에 Markdown으로 남긴다.

## 6. 세션 스크립트 형식 (보너스)

`transcripts_dir/YYYY-MM-DD_HHMMSS_<session_id>.md`

```markdown
# 실시간 이중 자막 스크립트

- 일시: 2026-12-29 20:15:03
- 세션: fold-1a2b3c4d
- 번역: ollama / exaone3.5:7.8b
- STT: mlx-community/whisper-large-v3-turbo (en → ko)
- 문장: 1개

## 1. [00:12]

**EN**: Hello everyone, welcome to the course.

**KO**: 여러분 안녕하세요, 강좌에 오신 것을 환영합니다.
```

## 7. 버전

- 프로토콜 v1 — 서버 `1.0.0`, 안드로이드 앱 `1.0.0` (2026-12-29).
- 호환 규칙: 필드 추가는 마이너 변경으로 간주한다. 수신 측은 모르는 `type`·필드를 무시한다.
