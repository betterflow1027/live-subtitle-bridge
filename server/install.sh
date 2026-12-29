#!/usr/bin/env bash
# 실시간 이중 자막 서버 설치 — 맥 미니(Apple Silicon)에서 한 번 실행하면 끝.
# 하는 일: venv 생성 → 의존성 설치 → Silero VAD 다운로드 → Whisper 모델 예열
#          → Ollama 설치/모델 pull → config.json·토큰 생성 → launchd 등록·시작 → 상태 확인
set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
DATA_DIR="${LSB_DATA_DIR:-$HOME/.live-subtitle-bridge}"
VENV="$SCRIPT_DIR/.venv"
PLIST_NAME="com.dogyeom.livesubtitle.server"
AGENTS_DIR="$HOME/Library/LaunchAgents"
PLIST_PATH="$AGENTS_DIR/$PLIST_NAME.plist"
LOG_DIR="$HOME/Library/Logs/live-subtitle-bridge"
OLLAMA_MODEL="${LSB_OLLAMA_MODEL:-exaone3.5:7.8b}"
SKIP_OLLAMA="${LSB_SKIP_OLLAMA:-0}"
SKIP_PRELOAD="${LSB_SKIP_PRELOAD:-0}"
SILERO_URL="https://github.com/snakers4/silero-vad/raw/master/src/silero_vad/data/silero_vad.onnx"

say() { printf '\n\033[1m▸ %s\033[0m\n' "$*"; }
warn() { printf '\033[33m⚠️  %s\033[0m\n' "$*"; }

if [ "$(uname -s)" != "Darwin" ]; then
  echo "이 설치 스크립트는 macOS(맥 미니 Apple Silicon)용입니다. 현재: $(uname -s)" >&2
  exit 1
fi

say "[1/8] Python 3.10+ 찾기"
PY_BIN="${LSB_PYTHON:-}"
if [ -z "$PY_BIN" ]; then
  for cand in python3.13 python3.12 python3.11 python3.10 python3; do
    if command -v "$cand" >/dev/null 2>&1 && "$cand" -c 'import sys; sys.exit(0 if sys.version_info >= (3, 10) else 1)' 2>/dev/null; then
      PY_BIN="$(command -v "$cand")"
      break
    fi
  done
fi
if [ -z "$PY_BIN" ]; then
  echo "Python 3.10 이상이 필요합니다. 'brew install python@3.12' 후 다시 실행하세요." >&2
  exit 1
fi
echo "  $PY_BIN ($("$PY_BIN" --version 2>&1))"

say "[2/8] 데이터 폴더 준비 ($DATA_DIR)"
mkdir -p "$DATA_DIR/models" "$DATA_DIR/transcripts" "$DATA_DIR/cli" "$LOG_DIR" "$AGENTS_DIR"
chmod 700 "$DATA_DIR"

say "[3/8] 가상환경과 의존성 설치 ($VENV)"
if [ ! -x "$VENV/bin/python" ]; then
  "$PY_BIN" -m venv "$VENV"
fi
"$VENV/bin/python" -m pip install --quiet --upgrade pip
"$VENV/bin/python" -m pip install --quiet -r "$SCRIPT_DIR/requirements.txt"
if [ "$(uname -m)" = "arm64" ]; then
  "$VENV/bin/python" -m pip install --quiet -r "$SCRIPT_DIR/requirements-mac.txt"
else
  warn "Apple Silicon(arm64)이 아닙니다 — mlx-whisper 설치를 건너뜁니다"
fi

say "[4/8] Silero VAD 모델 다운로드"
SILERO_PATH="$DATA_DIR/models/silero_vad.onnx"
SILERO_SIZE=0
if [ -f "$SILERO_PATH" ]; then SILERO_SIZE="$(wc -c < "$SILERO_PATH" | tr -d ' ')"; fi
if [ "$SILERO_SIZE" -lt 100000 ]; then
  curl -fsSL --retry 3 -o "$SILERO_PATH.tmp" "$SILERO_URL"
  mv "$SILERO_PATH.tmp" "$SILERO_PATH"
fi
echo "  $SILERO_PATH ($(wc -c < "$SILERO_PATH" | tr -d ' ') bytes)"

say "[5/8] 설정 파일과 토큰 생성"
TOKEN="$(cd "$SCRIPT_DIR" && "$VENV/bin/python" -m live_subtitle_bridge.install_config --data-dir "$DATA_DIR" --provider ollama --ollama-model "$OLLAMA_MODEL" --print-token)"
echo "  config: $DATA_DIR/config.json (권한 600)"

say "[6/8] Whisper 모델 다운로드·예열 (처음 한 번, 수 분 걸릴 수 있음)"
if [ "$SKIP_PRELOAD" = "1" ]; then
  echo "  LSB_SKIP_PRELOAD=1 — 건너뜀"
else
  (cd "$SCRIPT_DIR" && "$VENV/bin/python" -m live_subtitle_bridge.preload) || warn "모델 예열 실패 — 서버 첫 실행 때 다시 내려받습니다"
fi

say "[7/8] Ollama(로컬 번역) 확인"
if [ "$SKIP_OLLAMA" = "1" ]; then
  echo "  LSB_SKIP_OLLAMA=1 — 건너뜀"
else
  if ! command -v ollama >/dev/null 2>&1; then
    if command -v brew >/dev/null 2>&1; then
      echo "  ollama 설치 (brew install ollama)"
      brew install ollama || warn "ollama 설치 실패 — https://ollama.com/download 에서 직접 설치하세요"
    else
      warn "Homebrew가 없어 ollama를 자동 설치하지 못했습니다 — https://ollama.com/download"
    fi
  fi
  if command -v ollama >/dev/null 2>&1; then
    if ! curl -fsS --max-time 2 http://127.0.0.1:11434/api/tags >/dev/null 2>&1; then
      echo "  ollama 서버 시작"
      if command -v brew >/dev/null 2>&1; then
        brew services start ollama >/dev/null 2>&1 || true
      else
        (nohup ollama serve >>"$LOG_DIR/ollama.log" 2>&1 &) || true
      fi
      i=0
      while [ "$i" -lt 20 ]; do
        if curl -fsS --max-time 2 http://127.0.0.1:11434/api/tags >/dev/null 2>&1; then break; fi
        sleep 1
        i=$((i + 1))
      done
    fi
    if curl -fsS --max-time 3 http://127.0.0.1:11434/api/tags >/dev/null 2>&1; then
      if ollama list 2>/dev/null | awk '{print $1}' | grep -qx "$OLLAMA_MODEL"; then
        echo "  모델 준비됨: $OLLAMA_MODEL"
      else
        echo "  모델 다운로드: $OLLAMA_MODEL (약 4.8GB, 처음 한 번)"
        ollama pull "$OLLAMA_MODEL" || warn "모델 다운로드 실패 — 나중에 'ollama pull $OLLAMA_MODEL' 실행"
      fi
    else
      warn "Ollama 서버(127.0.0.1:11434)가 응답하지 않습니다. Ollama 앱을 실행한 뒤 'ollama pull $OLLAMA_MODEL' 하세요."
    fi
  fi
fi

say "[8/8] launchd 등록 및 서버 시작"
sed -e "s|@PYTHON@|$VENV/bin/python|g" \
    -e "s|@SERVER_DIR@|$SCRIPT_DIR|g" \
    -e "s|@DATA_DIR@|$DATA_DIR|g" \
    -e "s|@LOG_DIR@|$LOG_DIR|g" \
    -e "s|@HOME@|$HOME|g" \
    "$SCRIPT_DIR/launchd/com.dogyeom.livesubtitle.server.plist" > "$PLIST_PATH"

UID_NUM="$(id -u)"
launchctl bootout "gui/$UID_NUM/$PLIST_NAME" >/dev/null 2>&1 || true
launchctl bootstrap "gui/$UID_NUM" "$PLIST_PATH"
launchctl enable "gui/$UID_NUM/$PLIST_NAME" >/dev/null 2>&1 || true
launchctl kickstart -k "gui/$UID_NUM/$PLIST_NAME" >/dev/null 2>&1 || true

PORT="$(LSB_DATA_DIR="$DATA_DIR" "$VENV/bin/python" -c "import json,os;print(json.load(open(os.path.join(os.environ['LSB_DATA_DIR'],'config.json')))['port'])" 2>/dev/null || echo 8765)"
HEALTH_OK=0
i=0
while [ "$i" -lt 30 ]; do
  if curl -fsS --max-time 2 -H "Authorization: Bearer $TOKEN" "http://127.0.0.1:$PORT/health" >/dev/null 2>&1; then
    HEALTH_OK=1
    break
  fi
  sleep 1
  i=$((i + 1))
done

TS_IP=""
if command -v tailscale >/dev/null 2>&1; then
  TS_IP="$(tailscale ip -4 2>/dev/null | head -1 || true)"
fi
if [ -z "$TS_IP" ] && [ -x "/Applications/Tailscale.app/Contents/MacOS/Tailscale" ]; then
  TS_IP="$("/Applications/Tailscale.app/Contents/MacOS/Tailscale" ip -4 2>/dev/null | head -1 || true)"
fi

echo ""
echo "════════════════════════════════════════════════════════════"
if [ "$HEALTH_OK" = "1" ]; then
  echo "✅ 설치 완료 — 서버가 응답합니다 (127.0.0.1:$PORT)"
else
  echo "⚠️  서버가 아직 응답하지 않습니다 — 로그: tail -f $LOG_DIR/server.err.log"
fi
echo "────────────────────────────────────────────────────────────"
echo "폰 앱 [서버 주소] 에 입력:"
if [ -n "$TS_IP" ]; then
  echo "    ws://$TS_IP:$PORT/ws/stream"
else
  echo "    ws://<Tailscale-IP>:$PORT/ws/stream   (Tailscale 앱을 켜면 IP가 표시됩니다: tailscale ip -4)"
fi
echo "폰 앱 [토큰] 에 입력:"
echo "    $TOKEN"
echo "────────────────────────────────────────────────────────────"
echo "상태 확인 : curl -H \"Authorization: Bearer $TOKEN\" http://127.0.0.1:$PORT/health"
echo "서버 로그 : tail -f $LOG_DIR/server.log"
echo "재시작    : launchctl kickstart -k gui/$UID_NUM/$PLIST_NAME"
echo "중지      : launchctl bootout gui/$UID_NUM/$PLIST_NAME"
echo "완전 삭제 : bash $SCRIPT_DIR/uninstall.sh --purge"
echo "════════════════════════════════════════════════════════════"
