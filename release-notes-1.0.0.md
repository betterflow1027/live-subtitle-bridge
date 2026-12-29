# v1.0.0 — 실시간 이중 자막 시스템 (맥 미니 서버 + 폴드 8 앱)

영어 자막이 없는 영상을 볼 때 **영어 원문 + 한국어 번역 이중 자막**을 실시간으로 띄우는 시스템 첫 릴리스입니다.

## 포함된 것

### 맥 미니 서버 (`server/`)
- FastAPI + WebSocket(`/ws/stream`) · 인증 Bearer 토큰 필수 · `127.0.0.1` + Tailscale IP 에만 바인딩
- `mlx-whisper` (`mlx-community/whisper-large-v3-turbo`) STT · Silero VAD v5 ONNX 문장 분절
- 비동기 번역 큐(직전 3문장 문맥 유지): 기본 **로컬 Ollama**(`exaone3.5:7.8b`), 선택 **Claude**(API 키 또는 Claude Code CLI 로그인), **Gemini**(API 키 또는 Gemini CLI 로그인) — 사용 불가 시 로컬로 자동 대체
- partial → final 제자리 교체 스키마 `{id, status, en, ko, latency_ms}`
- 세션 종료 시 영/한 스크립트 Markdown 자동 저장
- 원라인 설치 스크립트 `install.sh` (venv·의존성·Silero VAD·Whisper 모델·Ollama 모델·config/토큰·launchd 등록)
- `uninstall.sh`, `launchd` plist 템플릿, 테스트 클라이언트 `tools/stream_wav.py`

### 안드로이드 앱 (`android/`) — `LiveSubtitleBridge-v1.0.0.apk`
- `MediaProjection` + `AudioPlaybackCapture` 로 **재생 소리만** 캡처(마이크 입력 사용 안 함) · 간이 VAD로 무음 스킵
- `TYPE_APPLICATION_OVERLAY` 풀로팅 이중 자막 창: 드래그 이동, 글자 크기, 투명도, 원문/번역/둘 다, 정지
- 접은 화면/펼친 화면(폴드 펼침) 폭·위치 자동 조정
- 설정 화면: 서버 주소(자동 정규화)·토큰·프로바이더·모델·연결 테스트(`/health`)
- WebSocket 자동 재연결, 포그라운드 서비스 알림
- **접근성 서비스 없음**, 미니파이·리소스 축소 릴리스 빌드, 서명 v2

### 문서
- `PROTOCOL.md` — WebSocket 프로토콜 v1 고정 문서
- `README.md` — 한국어 설치·실행·문제해결·폴드 8 체크리스트·제한사항

## 검증 상태
- 서버: pytest 58건 통과 (가짜 STT/번역으로 WebSocket E2E 포함). Silero VAD ONNX 로더는 공식 모델(2.2MB)로 동작 확인.
- 앱: 단위 테스트 37건 통과, Lint 오류 0건, 릴리스 APK 빌드·서명 확인 (`apksigner verify`, v2).
- **미검증**: 실제 맥 미니에서의 mlx-whisper·Ollama 지연시간 실측, 폴드 8 실기기 AudioPlaybackCapture·오버레이 동작.

## 제한사항
- 넷플릭스·디즈니+ 등 DRM 보호 앱은 OS가 소리를 막아 자막이 나오지 않습니다. 유튜브·Udemy·브라우저·로컬 영상은 정상입니다.
- STT는 영어(`language=en`) 기준이며 한국어 음성 인식 품질은 보장하지 않습니다.
- Android 정책상 `RECORD_AUDIO` 권한을 함께 허용해야 재생 소리를 캡처할 수 있습니다(실제 마이크 입력은 쓰지 않음).
- Android 14+ 는 세션마다 화면 캡처 동의 창이 한 번 뜹니다.
