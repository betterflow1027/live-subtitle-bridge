"""바인딩 주소 결정 — 127.0.0.1 + Tailscale 인터페이스에만 연다(외부 포트 개방 금지)."""
from __future__ import annotations

import logging
import re
import shutil
import socket
import subprocess

log = logging.getLogger(__name__)

_TAILSCALE_BINARIES = (
    "/Applications/Tailscale.app/Contents/MacOS/Tailscale",
    "/opt/homebrew/bin/tailscale",
    "/usr/local/bin/tailscale",
)

_IPV4_RE = re.compile(r"^\d{1,3}(?:\.\d{1,3}){3}$")
_TS_IFCONFIG_RE = re.compile(r"inet\s+(100\.(?:6[4-9]|[7-9]\d|1[01]\d|12[0-7])\.\d{1,3}\.\d{1,3})")


def _is_ipv4(value: str) -> bool:
    if not _IPV4_RE.match(value):
        return False
    return all(0 <= int(part) <= 255 for part in value.split("."))


def tailscale_ipv4() -> str | None:
    """이 Mac의 Tailscale IPv4(100.64.0.0/10)를 찾는다. 없으면 None."""
    candidates: list[str] = []
    which = shutil.which("tailscale")
    if which:
        candidates.append(which)
    candidates.extend(_TAILSCALE_BINARIES)
    for binary in candidates:
        try:
            out = subprocess.run([binary, "ip", "-4"], capture_output=True, text=True, timeout=3)
        except (OSError, subprocess.SubprocessError):
            continue
        for token in (out.stdout or "").split():
            if _is_ipv4(token):
                return token
    # CLI를 못 쓰는 경우: 인터페이스 주소에서 100.64.0.0/10 대역을 찾는다.
    for cmd in (["ifconfig"], ["ip", "-4", "addr"]):
        try:
            out = subprocess.run(cmd, capture_output=True, text=True, timeout=3)
        except (OSError, subprocess.SubprocessError):
            continue
        m = _TS_IFCONFIG_RE.search(out.stdout or "")
        if m:
            return m.group(1)
    return None


def create_bind_sockets(host: str | None, port: int) -> tuple[list[socket.socket], list[str]]:
    """바인딩할 소켓 목록과 실제 주소 목록을 돌려준다.

    host가 지정되면 그 주소 하나만. 아니면 127.0.0.1 + Tailscale IPv4.
    """
    addrs: list[str] = []
    if host:
        addrs.append(host)
    else:
        addrs.append("127.0.0.1")
        ts_ip = tailscale_ipv4()
        if ts_ip:
            addrs.append(ts_ip)
        else:
            log.warning("Tailscale IPv4를 찾지 못했습니다 — 127.0.0.1에만 바인딩합니다")
    sockets: list[socket.socket] = []
    bound: list[str] = []
    for addr in addrs:
        sock = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        sock.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        try:
            sock.bind((addr, port))
        except OSError as exc:
            sock.close()
            if addr == "127.0.0.1" and not bound:
                raise
            log.warning("%s:%d 바인딩 실패(%s) — 건너뜁니다", addr, port, exc)
            continue
        sock.setblocking(False)
        sock.listen(128)
        sockets.append(sock)
        bound.append(addr)
    return sockets, bound
