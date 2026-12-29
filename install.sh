#!/usr/bin/env bash
# 실시간 이중 자막 서버 — 맥 미니 원라인 설치 진입점.
#   curl -fsSL https://raw.githubusercontent.com/betterflow1027/live-subtitle-bridge/main/install.sh | bash
# 저장소를 ~/live-subtitle-bridge 로 받거나 갱신한 뒤 server/install.sh 를 실행한다.
# git(Xcode 명령줄 도구)이 없어도 동작하도록 tarball 다운로드를 기본으로 쓴다.
set -euo pipefail

TARBALL_URL="${LSB_TARBALL_URL:-https://github.com/betterflow1027/live-subtitle-bridge/archive/refs/heads/main.tar.gz}"
REPO_DIR="${LSB_REPO_DIR:-$HOME/live-subtitle-bridge}"

if [ -d "$REPO_DIR/.git" ] && command -v git >/dev/null 2>&1; then
  echo "▸ 기존 설치를 최신으로 갱신합니다 (git, $REPO_DIR)"
  git -C "$REPO_DIR" fetch --depth 1 origin main >/dev/null 2>&1 || true
  git -C "$REPO_DIR" checkout -B main origin/main >/dev/null 2>&1 || true
else
  echo "▸ 저장소를 받습니다 → $REPO_DIR"
  mkdir -p "$REPO_DIR"
  curl -fsSL "$TARBALL_URL" | tar -xz -C "$REPO_DIR" --strip-components=1
fi

exec bash "$REPO_DIR/server/install.sh" "$@"
