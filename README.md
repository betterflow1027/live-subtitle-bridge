# 실시간 이중 자막 — 맥 미니 서버 + 갤럭시 폴드 8 앱

영어 자막이 없는 영상(유튜브·Udemy·Coursera·로컬 강좌·화상 강연)을 볼 때
**영어 원문 + 한국어 번역 이중 자막**을 실시간으로 띄우는 시스템입니다.

```
갤럭시 폴드 8                              맥 미니 (M4 16GB · Apple Silicon)
┌──────────────────────────┐   Tailscale   ┌────────────────────────────────────────┐
│ 재생 소리 캡처            │   사설망       │ Silero VAD → 문장 분절                  │
│ (MediaProjection +       │ ── 16kHz PCM ─▶│ mlx-whisper (whisper-large-v3-turbo)   │
│  AudioPlaybackCapture)   │   WebSocket    │        │ partial/final                │
│ 간이 VAD로 무음 스킵      │◀─ JSON 자막 ───│ 비동기 번역 큐: Ollama(기본)·Claude·Gemini │
│ 풀로팅 이중 자막 창       │                │ 세션 종료 시 Markdown 스크립트 저장       │
└──────────────────────────┘                └────────────────────────────────────────┘
```

- 서버: Python FastAPI + WebSocket, `mlx-whisper`, Silero VAD(ONNX), Ollama 기본 · Claude/Gemini 선택
- 앱: Android(Kotlin, Compose) — `TYPE_APPLICATION_OVERLAY` 풀로팅 자막, 접근성 서비스 없음
- 프로토콜: [PROTOCOL.md](PROTOCOL.md) 에 고정

> **현재 검증 범위 (솔직하게)**
> - 서버: Linux 개발 환경에서 **단위+통합 테스트 58건 통과** (가짜 STT/번역으로 전체 WebSocket 파이프라인 검증), Silero VAD ONNX 로더는 공식 모델로 동작 확인.
> - 앱: **단위 테스트 37건 통과 · Lint 오류 0건 · 릴리스 APK 빌드/서명 완료**.
> - **실제 맥 미니(mlx-whisper + Ollama)의 지연시간 실측과 폴드 8 실기기 동작은 아직 확인하지 못했습니다.** 이 저장소는 그 설치를 위한 스크립트와 체크리스트를 제공합니다. 실측 결과는 아래 "확인할 것" 항목으로 남겨 두었습니다.

---

## 1. 준비물

| | 필요한 것 |
|---|---|
| 맥 미니 | Apple Silicon(macOS) · 16GB 이상 · Python 3.10+ · 인터넷(설치 때만) · [Tailscale](https://tailscale.com/download/mac) 로그인 |
| 폴드 8 | Android 10+ (폴드 8은 해당) · [Tailscale](https://play.google.com/store/apps/details?id=com.tailscale.ipn) 앱 + 같은 tailnet 로그인 |
| 선택 | Ollama는 설치 스크립트가 자동 설치(Homebrew 있을 때) · Claude/Gemini를 쓰려면 각 CLI 로그인 또는 API 키 |

> 폰과 맥 미니가 **같은 Tailscale 계정(tailnet)** 에 있어야 합니다. 공유기 포트 포워딩은 하지 않습니다 — 서버는 `127.0.0.1` 과 Tailscale IP 에만 바인딩합니다.

---

## 2. 맥 미니 — 한 줄 설치

맥 미니 **터미널**을 열고 아래 한 블록을 그대로 붙여 넣으세요.

```bash
curl -fsSL https://raw.githubusercontent.com/betterflow1027/live-subtitle-bridge/main/install.sh | bash
```

이 스크립트가 하는 일(순서대로, 처음엔 10~20분 걸릴 수 있음):

1. 저장소를 `~/live-subtitle-bridge` 로 받거나 최신으로 갱신
2. Python 3.10+ 확인 → `server/.venv` 생성 → 의존성 설치 (`fastapi`, `uvicorn`, `websockets`, `onnxruntime`, `mlx-whisper`)
3. Silero VAD 모델(`~/.live-subtitle-bridge/models/silero_vad.onnx`, 2.2MB) 다운로드
4. 설정 파일 생성: `~/.live-subtitle-bridge/config.json` (권한 600, **랜덤 토큰 자동 생성**), `~/.live-subtitle-bridge/env` 템플릿(권한 600)
5. Whisper 모델(`mlx-community/whisper-large-v3-turbo`, 약 1.5GB) 다운로드·예열
6. Ollama 확인: 없으면 `brew install ollama` → 서비스 시작 → **`exaone3.5:7.8b` (4.8GB) pull**
7. `~/Library/LaunchAgents/com.dogyeom.livesubtitle.server.plist` 등록 → `launchctl bootstrap` → 부팅 시 자동 시작
8. `http://127.0.0.1:8765/health` 로 응답 확인 후 **아래 두 줄을 화면에 출력**

```
폰 앱 [서버 주소] 에 입력:   ws://<Tailscale-IP>:8765/ws/stream
폰 앱 [토큰] 에 입력:        <랜덤 토큰>
```

이 두 값을 메모해 두세요(앱 설정에 붙여 넣습니다). 토큰은 나중에 `~/.live-subtitle-bridge/config.json` 의 `token` 에서 다시 볼 수 있고,
`~/live-subtitle-bridge/server/.venv/bin/python -m live_subtitle_bridge --print-token` 으로도 출력됩니다.

### 설치 옵션 (환경변수)

| 변수 | 기본값 | 설명 |
|---|---|---|
| `LSB_SKIP_OLLAMA=1` | `0` | Ollama 설치·모델 pull 건너뛰기 |
| `LSB_SKIP_PRELOAD=1` | `0` | Whisper 모델 예열 건너뛰기(첫 사용 때 내려받음) |
| `LSB_OLLAMA_MODEL` | `exaone3.5:7.8b` | 기본 로컬 번역 모델 바꾸기 (예: `translategemma:4b`) |
| `LSB_PYTHON=/path/to/python3.12` | 자동 탐색 | 사용할 Python 지정 |
| `LSB_DATA_DIR=~/...` | `~/.live-subtitle-bridge` | 데이터 폴더 변경 |

예: `LSB_OLLAMA_MODEL=translategemma:4b curl -fsSL … | bash` — 단, `curl | bash` 는 앞의 환경변수를 자식에게 넘기므로 위처럼 한 줄에 쓸 수 있습니다.

### 설치 후 상태 확인

```bash
# 1) 서버 상태 (토큰은 설치 마지막 출력값 또는 config.json)
TOKEN=$(python3 -c "import json,os;print(json.load(open(os.path.expanduser('~/.live-subtitle-bridge/config.json')))['token'])")
curl -s -H "Authorization: Bearer $TOKEN" http://127.0.0.1:8765/health | python3 -m json.tool

# 2) 로그
tail -f ~/Library/Logs/live-subtitle-bridge/server.log
tail -f ~/Library/Logs/live-subtitle-bridge/server.err.log

# 3) 서버 관리
launchctl kickstart -k gui/$(id -u)/com.dogyeom.livesubtitle.server   # 재시작
launchctl bootout gui/$(id -u)/com.dogyeom.livesubtitle.server        # 중지
bash ~/live-subtitle-bridge/server/install.sh                         # 재실행(설정 유지, 갱신)
bash ~/live-subtitle-bridge/server/uninstall.sh                       # 등록 해제
bash ~/live-subtitle-bridge/server/uninstall.sh --purge               # 데이터·venv·로그 삭제
```

### 맥 미니 혼자서 파이프라인 맛보기 (폰 없이)

macOS `say` 로 만든 영어 음성 파일을 테스트 클라이언트로 흘려보내 실제 STT·번역·스크립트 저장을 확인할 수 있습니다.

```bash
cd ~/live-subtitle-bridge/server
.venv/bin/python tools/make_test_wav.py --say "Hello everyone. Welcome to this course on distributed systems. Today we will talk about consensus algorithms." --out ~/test.wav
.venv/bin/python tools/stream_wav.py --url ws://127.0.0.1:8765/ws/stream --token "$TOKEN" --wav ~/test.wav
```

- `[ 1.23s] partial s0001 lat=420ms EN: … | KO: -` 처럼 자막이 찍히고, 마지막에 latency 요약이 나옵니다.
- 끝나면 `~/.live-subtitle-bridge/transcripts/` 에 방금 세션의 Markdown 스크립트가 저장됩니다.
- `--provider claude` 처럼 다른 프로바이더를 시험할 수도 있습니다. `--speed 2` 로 2배속 전송.

---

## 3. 번역 프로바이더

기본은 **100% 로컬 Ollama** 입니다. 토큰·인터넷·과금 없이 맥 미니 안에서만 돕니다.

| 프로바이더 | 켜지는 조건 | 기본 모델 | 동작 |
|---|---|---|---|
| `ollama` (기본) | Ollama가 `127.0.0.1:11434` 에서 응답하고 모델이 pull 되어 있을 것 | `exaone3.5:7.8b` (4.8GB) | 로컬 추론 |
| `claude` | `ANTHROPIC_API_KEY` 또는 `claude` CLI(Claude Code) 로그인 | `claude-haiku-5-5` | 키가 있으면 Anthropic API, 없으면 `claude -p` CLI(구독 사용) |
| `gemini` | `GEMINI_API_KEY` 또는 `gemini` CLI(Google 계정 로그인, `~/.gemini/oauth_creds.json`) | `gemini-3.5-flash-lite` | 키가 있으면 Gemini API, 없으면 `gemini --prompt` CLI |

- 앱의 "연결 테스트"는 `/health` 를 읽어 각 프로바이더의 가용 상태·이유를 보여 줍니다.
- **쓸 수 없는 프로바이더를 골라도 조용히 실패하지 않습니다**: 서버가 로컬 `ollama` 로 대체하고 `ready.fallback_reason` 에 이유를 담아 앱이 노란 안내로 보여 줍니다.
- 유료 호출은 사용자가 앱에서 `claude`/`gemini` 를 **명시적으로 고를 때만** 나갑니다. 기본값은 항상 로컬입니다.

Claude·Gemini를 CLI 로그인으로 쓸 경우, launchd 서비스는 터미널과 환경이 달라 PATH가 좁습니다. `install.sh` 가 만드는 plist의 PATH에는 `/opt/homebrew/bin`, `~/.local/bin` 등이 들어 있으니
`which claude` 가 `/usr/local/bin` 등에 있다면 `~/.live-subtitle-bridge/env` 에 `PATH=...` 을 추가하거나 API 키를 넣으세요.
API 키를 넣는 방법(이 파일은 `chmod 600`, 이 서버만 읽음):

```bash
echo 'ANTHROPIC_API_KEY=sk-ant-...' >> ~/.live-subtitle-bridge/env
# 또는
echo 'GEMINI_API_KEY=AIza...' >> ~/.live-subtitle-bridge/env
launchctl kickstart -k gui/$(id -u)/com.dogyeom.livesubtitle.server
```

### 왜 16GB에서 `exaone3.5:7.8b` 인가

실제 맥 미니에서 벤치마크를 돌린 것이 아니라 **모델 크기 산수 + 공개 정보**로 고른 기본값입니다.

- `exaone3.5:7.8b` (LG AI Research, 한국어·영어 이중언어, Q4_K_M **4.8GB**): 16GB 맥에서 `Whisper large-v3-turbo`(약 1.6GB, mlx-whisper 실측 글 기준 프로세스 피크 ~1.7GB)와 macOS 기본 사용량(~4~5GB)을 더해도 **여유가 남는 유일한 7~8B급 한국어 특화 모델**로 판단했습니다.
- `gemma3:12b` / `gemma4:12b` (**7.7~8.2GB**) + KV 캐시(~1GB) + Whisper + macOS → **15GB 안팎으로 16GB에서 스왑 위험**이 있어 기본값에서 뺐습니다. (공개 사양상 "M4 16GB 최소"로 표기되지만 Whisper와 동시 상주하면 여유가 거의 없습니다.)
- 더 가볍게 가거나 다른 품질을 원하면 `LSB_OLLAMA_MODEL` 이나 `config.json` 의 `ollama.model` 만 바꾸면 됩니다:
  - `translategemma:4b` (3.3GB, 번역 특화, 한국어 포함 55개 언어) — 가장 가볍고 빠름
  - `gemma4:12b` (7.7~8.0GB) — 품질 우선, 16GB에서는 빠듯
  - `exaone3.5:2.4b` (1.6GB) — 최소 메모리
- `exaone3.5` 라이선스는 비상업용(EXAONE AI Model License 1.1 - NC)입니다. 개인 시청용으로는 무방하지만 상업적 사용 계획이 있다면 `gemma4`·`translategemma`(Gemma Terms) 쪽을 고르세요.
- `config.json` 의 `ollama.num_ctx` 는 4096, `num_predict` 256, `temperature` 0.2 로 짧은 자막 번역에 맞춰 두었습니다(메모리 절약).

---

## 4. 폴드 8 — 앱 설치와 사용

### 4.1 설치

1. 폴드 8 크롬/삼성 인터넷에서 아래 주소를 엽니다 → **APK 다운로드**
   <https://github.com/betterflow1027/live-subtitle-bridge/releases/download/v1.0.0/LiveSubtitleBridge-v1.0.0.apk>
   (파일 이름 `LiveSubtitleBridge-v1.0.0.apk`, 패키지 `com.dogyeom.livesubtitle`, 버전 `1.0.0`)
2. 설치 중 **"보안 위험 자동 차단 / Google Play 프로텍트"** 알림이 나오면 기존 도겸 님 앱들처럼 `무시하고 설치`(또는 설정 → 보안 → 자동 차단 해제)를 누릅니다.
3. 앱을 열면 "이중 자막" 설정 화면이 나옵니다.

### 4.2 첫 설정 (순서대로)

1. **서버 주소**: 설치 마지막에 나온 `ws://100.x.x.x:8765/ws/stream` 을 붙여 넣습니다.
   `100.x.x.x:8765` 만 넣어도 자동으로 `ws://…/ws/stream` 로 바뀝니다.
2. **토큰**: 설치 마지막에 나온 토큰을 붙여 넣습니다.
3. **연결 테스트** 버튼 → "서버 v1.0.0 · STT … · 사용 가능: Ollama (로컬)" 이 나오면 성공.
   프로바이더 목록에서 각 번역기의 가용 여부와 이유를 확인합니다.
4. **번역 프로바이더**: 기본 `Ollama`. Claude/Gemini가 켜져 있으면 골라서 쓸 수 있습니다(모델 칸은 비워 두면 서버 기본값).
5. **자막 모양**: 표시 방식(둘 다/원문/번역), 글자 크기, 배경 투명도를 슬라이더로 조절합니다(즉시 저장).
6. **권한**: 상태 카드의 칩을 눌러 **"다른 앱 위에 표시"** 와 **"소리 캡처 권한"**(RECORD_AUDIO, Android 정책상 필요)을 허용하고, Android 13+라면 **알림**도 허용합니다.
7. **자막 시작** → Android가 띄우는 **"화면·오디오 캡처 시작"** 동의 창에서 `지금 시작`을 누릅니다(Android 14+는 세션마다 한 번 동의).
8. 유튜브·Udemy·브라우저 등 영상을 재생하면 화면 아래에 검은 반투명 자막 창이 뜹니다.
   - **드래그**로 옮기고, **탭**하면 `A− / A+ / 투명도 / 모드 / ■ 정지` 조절 바가 열립니다.
   - 알림 창의 **자막 중지** 버튼이나 앱의 **자막 중지**로 끝냅니다. 끝내면 서버가 스크립트를 저장합니다.

### 4.3 폴드 8 실기기 체크리스트

설치·사용 후 아래 항목을 순서대로 확인해 주세요. 하나라도 어긋나면 알려 주시면 고치겠습니다.

- [ ] `install.sh` 마지막에 `✅ 설치 완료` 와 서버 주소·토큰이 출력됐다
- [ ] 맥 미니에서 `tail -f ~/Library/Logs/live-subtitle-bridge/server.log` 에 `서버 준비 — STT=mlx-whisper(...), VAD=silero` 가 보인다
- [ ] 앱 "연결 테스트" → 서버 v1.0.0, `STT mlx-community/whisper-large-v3-turbo (mlx-whisper)`, `VAD silero`, `Ollama 사용 가능` 표시
- [ ] **접은 화면**에서 유튜브 영어 영상을 틀고 **자막 시작** → 1초 안팎에 영문 partial, 2~3초 안팎에 한글 번역이 뜬다
- [ ] 같은 문장이 진행되는 동안 자막 줄이 **깜박이지 않고 제자리에서 길어진다**(같은 id 교체)
- [ ] 문장이 끝나면 영문이 확정되고 한글이 그 줄에 채워진다
- [ ] **폴드를 펼친 화면**으로 바꾸면 자막 창이 화면 가운데 아래에 맞춰지고 폭이 넓어진다(최대 680dp)
- [ ] 자막 창을 **드래그**해 옮기고, 접기/펼치기를 오가도 화면 밖으로 나가지 않는다
- [ ] 자막 창 **탭** → `A−/A+` 글자 크기, `투명도` 순환(100→85→70→55→40%), `모드(둘 다/원문/번역)` 순환이 동작한다
- [ ] `■ 정지` 또는 알림의 **자막 중지** → 자막 창이 사라지고 알림이 사라진다
- [ ] 세션 종료 후 맥 미니 `~/.live-subtitle-bridge/transcripts/` 에 `YYYY-MM-DD_HHMMSS_fold-xxxxxxxx.md` 파일이 생겼고 영/한 문장이 들어 있다
- [ ] 와이파이를 잠깐 끊었다 다시 켜면(또는 서버 재시작) 자막 창에 `재연결 중…` 이 뜬 뒤 **자동으로 다시 연결**된다
- [ ] 넷플릭스/디즈니+ 를 틀면 자막이 안 나오는 것을 확인한다(정상 — DRM 보호, 아래 제한사항)
- [ ] (선택) 앱에서 `Claude` 또는 `Gemini` 를 고르고 "연결 테스트"에서 사용 가능으로 뜨면 한 문장 번역을 확인한다
- [ ] (선택) 맥 미니 터미널의 `stream_wav.py` 요약에서 실제 partial/한글 `latency_ms` 를 확인한다

### 4.4 앱 화면 요약

- **상태 카드**: 중지됨 / 서버 연결 중 / 자막 수신 중(프로바이더·모델) / 재연결 중(시도 횟수) / 오류 + 권한 칩 + 자막 시작·중지
- **서버 연결**: 서버 주소, 토큰, 연결 테스트 결과(프로바이더별 가용 상태와 이유)
- **번역 프로바이더**: Ollama / Claude / Gemini, 모델 덮어쓰기
- **자막 모양**: 표시 방식, 글자 크기(14~48sp, 2sp 단위), 배경 투명도(30~100%)
- **알아 둘 것**: DRM·권한·네트워크 안내

---

## 5. 제한사항 (꼭 읽어 주세요)

1. **DRM 보호 앱은 자막이 나오지 않습니다.** 넷플릭스·디즈니+·티빙 등은 OS가 `AudioPlaybackCapture` 출력을 무음 처리합니다(보안 오디오). 유튜브·Udemy·Coursera·브라우저 강의·로컬 영상·화상 강연(웹/앱에서 재생되는 소리)은 정상입니다.
   캡처 대상 앱이 `android:allowAudioPlaybackCapture="false"` 로 막아 둔 경우도 무음입니다.
2. **캡처되는 소리**: `USAGE_MEDIA`, `USAGE_GAME`, `USAGE_UNKNOWN` 만 받습니다(Android 정책상 이 세 가지 사용만 허용). 통화 음성·알림음·내비게이션 안내음 등은 들어가지 않습니다.
3. **한국어 음성 인식 품질**: STT는 `whisper-large-v3-turbo` 를 `language=en` 으로 돌립니다. **영어 → 한국어 자막용**이며, 한국어 음성을 한국어로 받아쓰는 품질은 보장하지 않습니다(영어 억양·전문용어·배경음악이 섞이면 오인식이 늘어납니다).
4. **지연시간 목표는 설계값입니다**: 영문 partial ~0.4~1초, 한글 번역 ~2~3초. 실제 수치는 맥 미니에서 `stream_wav.py` 로, 또는 앱 HUD 없이 서버 `latency_ms` 로 확인해야 합니다. 아직 실측하지 않았습니다.
5. **16GB 메모리**: `exaone3.5:7.8b` + Whisper large-v3-turbo 동시 상주를 전제로 골랐습니다. 다른 앱을 많이 띄우거나 `gemma4:12b` 등 큰 모델을 쓰면 스왑이 생겨 번역이 느려질 수 있습니다(`ollama ps` 로 100% GPU 확인).
6. **`partial` 번역의 한계**: partial 번역은 문장이 길어지기 전의 조각을 번역한 것이라 final 번역과 문장이 달라질 수 있습니다. `final` 이 오면 같은 id로 덮어씁니다.
7. **실기기 미검증**: 폴드 8에서의 `AudioPlaybackCapture`(삼성 One UI 동작), 풀로팅 창 위치·크기, 접기/펼치기 전환은 에뮬레이터·실기기 없이 빌드·단위 테스트만 거쳤습니다. 위 체크리스트로 확인이 필요합니다.
8. **접근성 서비스 없음**: 입력 자동화 같은 접근성 기능은 쓰지 않습니다(여보세요 v1.5.4 Play 프로텍트 차단 이력 대응).
9. **Android 14+ 화면 캡처 동의**: 세션을 시작할 때마다 시스템 동의 창이 한 번 뜹니다(OS 정책, 앱이 생략 불가).
10. **Claude/Gemini CLI 경로**: CLI 로그인을 쓸 경우 launchd 환경의 PATH/키체인 접근 때문에 실패할 수 있습니다. 그때는 API 키를 `~/.live-subtitle-bridge/env` 에 넣는 방식이 확실합니다.
11. **음성 자체는 저장하지 않습니다.** 서버가 남기는 것은 영/한 텍스트 스크립트뿐입니다.

---

## 6. 문제 해결

| 증상 | 확인할 것 |
|---|---|
| 설치 후 서버가 응답 안 함 | `tail -f ~/Library/Logs/live-subtitle-bridge/server.err.log`. `config.json` 권한/토큰 확인, `lsof -iTCP:8765 -sTCP:LISTEN` 로 바인딩 확인 |
| 앱 "연결 테스트" 실패(연결 불가) | 맥 미니·폰 모두 Tailscale 켜짐·같은 계정? 맥에서 `tailscale ip -4` 로 본 IP가 앱 서버 주소와 같은가? macOS 방화벽이 Python을 막지 않는지 |
| 연결 테스트 401 | 토큰 불일치. `~/.live-subtitle-bridge/config.json`의 `token` 과 앱 토큰을 다시 맞추기 |
| 연결 테스트는 되는데 Ollama 사용 불가 | `ollama list` 에 모델이 있는지, `curl http://127.0.0.1:11434/api/tags` 응답? 없으면 `ollama pull exaone3.5:7.8b` |
| 자막이 아예 안 뜸 | 유튜브 소리가 실제로 나고 있는지(음소거면 무음), 앱의 표시 방식이 `원문`/`번역`인지, 자막 창이 다른 앱 위에 떠 있는지(권한), 1~2초 말한 뒤 반응하는지 |
| 넷플릭스·디즈니+에서 안 뜸 | 정상 동작입니다 — DRM 보호 앱은 OS가 소리를 막습니다(제한사항 1) |
| Play 프로텍트가 설치를 막음 | `무시하고 설치` 또는 설정 → 보안 → 자동 차단 해제(기존 도겸 님 앱과 동일) |
| 번역이 너무 느리거나 메모리가 부족 | `ollama ps` 확인 → 더 작은 모델로: `ollama pull translategemma:4b` 후 `~/.live-subtitle-bridge/config.json` 의 `ollama.model` 변경 → `launchctl kickstart -k gui/$(id -u)/com.dogyeom.livesubtitle.server` (앱 모델 칸에 적어도 그 세션만 바뀜) |
| 재연결이 반복됨 | 맥 미니 서버 로그와 앱 상태의 사유(`연결이 닫혔습니다 (코드)`) 확인. Tailscale이 절전 후 끊기는지 |
| Whisper 첫 인식이 오래 걸림 | 첫 호출 때 모델 로드·커널 컴파일이 일어납니다. `install.sh` 의 예열 단계를 건너뛰었다면 재실행하거나 한두 번 말해 보세요 |
| 포트·토큰을 바꾸고 싶음 | `~/.live-subtitle-bridge/config.json` 의 `port`/`token` 수정 → 재시작. 포트를 바꾸면 앱 서버 주소도 바꿉니다 |

---

## 7. 저장소 구조

```
live-subtitle-bridge/
├── README.md                 ← 이 문서
├── PROTOCOL.md               ← WebSocket 프로토콜 고정 문서
├── install.sh                ← 맥 미니 원라인 설치 진입점 (저장소 받고 server/install.sh 실행)
├── android/                  ← 안드로이드 앱 (Kotlin, Compose, Gradle)
│   ├── app/src/main/java/com/dogyeom/livesubtitle/
│   │   ├── core/             Protocol · Settings · SubtitleState · VadGate · PcmDownsampler · OverlayGeometry · Health
│   │   ├── service/          CaptureService · SubtitleOverlay · SubtitleSocket · HealthClient · CaptureStatus
│   │   ├── ui/               Theme · Components · AppState · MainScreen
│   │   └── MainActivity.kt
│   └── app/src/test/         단위 테스트 37건
└── server/
    ├── live_subtitle_bridge/ 서버 패키지
    │   ├── __main__.py       엔트리포인트(127.0.0.1+Tailscale 바인딩, uvicorn)
    │   ├── server.py         FastAPI 앱: / , /health , /ws/stream
    │   ├── pipeline.py       세션 파이프라인(VAD→STT→비동기 번역 큐, partial/final)
    │   ├── vad.py            Silero VAD ONNX · 에너지 VAD 대체 · VadSegmenter
    │   ├── stt.py            mlx-whisper · FakeSTT(테스트)
    │   ├── translate.py      Ollama · Claude · Gemini · Fake · Null, ProviderRegistry
    │   ├── transcripts.py    Markdown 스크립트 저장
    │   ├── config.py         config.json + ~/.live-subtitle-bridge/env + 환경변수
    │   ├── netutil.py        Tailscale IP 탐지 · 바인딩 소켓
    │   ├── preload.py        install.sh 용 모델 예열
    │   └── install_config.py install.sh 용 설정·토큰 생성
    ├── install.sh / uninstall.sh
    ├── launchd/com.dogyeom.livesubtitle.server.plist   ← LaunchAgent 템플릿
    ├── requirements.txt / requirements-mac.txt / requirements-dev.txt
    ├── tools/stream_wav.py · make_test_wav.py          ← 테스트 클라이언트
    └── tests/                                           ← pytest 58건
```

---

## 8. 개발자용 — 검증 명령

```bash
# 서버 테스트 (Linux/macOS 공통, 가짜 STT·번역으로 실제 WebSocket E2E 포함)
cd server
python3 -m venv .venv && .venv/bin/pip install -r requirements.txt -r requirements-dev.txt
.venv/bin/python -m pytest -q          # 58 passed

# 안드로이드 단위 테스트 · 린트 · 릴리스 APK
cd ../android
JAVA_HOME=… ANDROID_HOME=… ./gradlew testReleaseUnitTest lintRelease assembleRelease
# 결과: app/build/outputs/apk/release/app-release.apk
```

- 서버 환경변수(개발용): `LSB_STT_BACKEND=fake`, `LSB_TRANSLATOR_FAKE=1`, `LSB_VAD_BACKEND=energy`, `LSB_HOST=127.0.0.1`, `LSB_PORT`, `LSB_TOKEN`, `LSB_DATA_DIR`, `LSB_TRANSCRIPTS_DIR`, `LSB_OLLAMA_URL`, `LSB_OLLAMA_MODEL`, `LSB_CLAUDE_MODEL`, `LSB_GEMINI_MODEL`, `LSB_LOG_LEVEL`
- 릴리스 서명 키는 저장소 밖(`android-apps/.keys/livesubtitle-*`)에 있고, 없으면 unsigned 로 빌드됩니다.
- 서명 인증서 SHA-256: `9ffe62a9bbb917bca25caf47795e1e0c920ff956d83a1cc96ffb67ad1d9cc650` (v1.0.0, APK Signature Scheme v2)
