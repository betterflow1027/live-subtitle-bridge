#!/usr/bin/env bash
# 실시간 이중 자막 서버 — 맥 미니 원라인 설치 진입점.
#   curl -fsSL https://raw.githubusercontent.com/betterflow1027/live-subtitle-bridge/main/install.sh | bash
# 저장소를 ~/live-subtitle-bridge 로 받거나 갱신한 뒤 server/install.sh 를 실행한다.
set -euo pipefail

REPO_URL="${LSB_REPO_URL:-https://github.com/betterflow1027/live-subtitle-bridge.git}"
TARBALL_URL="${LSB_TARBALL_URL:-https://github.com/betterflow1027/live-subtitle-bridge/archive/refs/heads/main.tar.gz}"
REPO_DIR="${LSB_REPO_DIR:-$HOME/live-subtitle-bridge}"
BRANCH="${LSB_BRANCH:-main}"

if [ -d "$REPO_DIR/server" ]; then
  if [ -d "$REPO_DIR/.git" ] && command -v git >/dev/null 2>&1; then
    echo "▸ 기존 설치를 최신으로 갱신합니다 ($REPO_DIR)"
    git -C "$REPO_DIR" fetch --depth 1 origin "$BRANCH" >/dev/null 2>&1 || true
    git -C "$REPO_DIR" checkout -B "$BRANCH" "origin/$BRANCH" >/dev/null 2>&1 || true
  fi
else
  echo "▸ 저장소를 받습니다 → $REPO_DIR"
  if command -v git >/dev/null 2>&1; then
    git clone --depth 1 --branch "$BRANCH" "$REPO_URL" "$REPO_DIR"
  else
    mkdir -p "$REPO_DIR"
    curl -fsSL "$TARBALL_URL" | tar -xz -C "$REPO_DIR" --strip-components=1
  fi
fi

exec bash "$REPO_DIR/server/install.sh" "$@"
