"""엔트리포인트 — python -m live_subtitle_bridge"""
from __future__ import annotations

import argparse
import logging
import sys

import uvicorn

from . import APP_NAME, __version__
from .config import load_config
from .netutil import create_bind_sockets, tailscale_ipv4
from .server import create_app


def build_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(prog="live_subtitle_bridge", description="실시간 이중 자막 서버 (맥 미니)")
    p.add_argument("--config", default=None, help="config.json 경로 (기본 ~/.live-subtitle-bridge/config.json)")
    p.add_argument("--host", default=None, help="특정 인터페이스에만 바인딩 (기본: 127.0.0.1 + Tailscale IP)")
    p.add_argument("--port", type=int, default=None, help="포트 (기본 8765)")
    p.add_argument("--token", default=None, help="Bearer 토큰 (기본 config.json/env)")
    p.add_argument("--log-level", default=None, help="DEBUG/INFO/WARNING/ERROR")
    p.add_argument("--print-token", action="store_true", help="설정된 토큰을 출력하고 종료(진단용)")
    return p


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    cfg = load_config(args.config)
    if args.host:
        cfg.host = args.host
    if args.port:
        cfg.port = args.port
    if args.token:
        cfg.token = args.token
    if args.log_level:
        cfg.log_level = args.log_level

    if args.print_token:
        print(cfg.token)
        return 0

    logging.basicConfig(
        level=getattr(logging, str(cfg.log_level).upper(), logging.INFO),
        format="%(asctime)s %(levelname)s %(name)s: %(message)s",
    )
    log = logging.getLogger("live_subtitle_bridge")

    if not cfg.token:
        log.error("토큰이 없습니다 — server/install.sh를 실행해 config.json을 만들거나 --token/LSB_TOKEN을 지정하세요.")
        return 2

    sockets, bound = create_bind_sockets(cfg.host, cfg.port)
    if not bound:
        log.error("바인딩 가능한 주소가 없습니다")
        return 1
    ts_ip = tailscale_ipv4()
    log.info("%s v%s — 바인딩: %s", APP_NAME, __version__, ", ".join(f"{a}:{cfg.port}" for a in bound))
    if cfg.host is None and ts_ip is None:
        log.warning("Tailscale IPv4를 찾지 못했습니다. 폰에서 연결하려면 Tailscale을 켜고 서버를 다시 시작하세요.")
    elif ts_ip:
        log.info("폰 앱 서버 주소: ws://%s:%d/ws/stream", ts_ip, cfg.port)

    app = create_app(cfg)
    uvicorn_cfg = uvicorn.Config(
        app,
        host=bound[0],
        port=cfg.port,
        log_level=str(cfg.log_level).lower(),
        access_log=False,
        ws_max_size=4 * 1024 * 1024,
        ws_ping_interval=20.0,
        ws_ping_timeout=20.0,
        timeout_graceful_shutdown=3,
    )
    server = uvicorn.Server(uvicorn_cfg)
    try:
        server.run(sockets=sockets)
    finally:
        for sock in sockets:
            try:
                sock.close()
            except OSError:
                pass
    return 0


if __name__ == "__main__":
    sys.exit(main())
