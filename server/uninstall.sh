#!/usr/bin/env bash
# 실시간 이중 자막 서버 제거.
#   bash server/uninstall.sh           → launchd 등록만 해제(데이터·모델·venv는 유지)
#   bash server/uninstall.sh --purge   → ~/.live-subtitle-bridge, venv, 로그까지 삭제
set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
DATA_DIR="${LSB_DATA_DIR:-$HOME/.live-subtitle-bridge}"
PLIST_NAME="com.dogyeom.livesubtitle.server"
PLIST_PATH="$HOME/Library/LaunchAgents/$PLIST_NAME.plist"
LOG_DIR="$HOME/Library/Logs/live-subtitle-bridge"
UID_NUM="$(id -u)"

launchctl bootout "gui/$UID_NUM/$PLIST_NAME" >/dev/null 2>&1 || true
rm -f "$PLIST_PATH"
echo "launchd 등록 해제·plist 삭제 완료 ($PLIST_PATH)"

if [ "${1:-}" = "--purge" ]; then
  rm -rf "$DATA_DIR" "$SCRIPT_DIR/.venv" "$LOG_DIR"
  echo "데이터·venv·로그 삭제 완료"
  echo "(저장소 폴더 $SCRIPT_DIR 는 남겨 두었습니다 — 필요 없으면 직접 지우세요)"
fi
