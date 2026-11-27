"""Serve one persistent MTG stdio backend over authenticated MCP HTTP."""

import asyncio
import base64
import os
import sys
from pathlib import Path

from fastmcp import Client
from fastmcp.client.transports import StdioTransport
from fastmcp.server import create_proxy
from fastmcp.server.auth.providers.jwt import StaticTokenVerifier
from mcp.types import Icon
from starlette.datastructures import Headers
from starlette.middleware import Middleware
from starlette.responses import FileResponse, HTMLResponse, PlainTextResponse


class BrowserLanding:
    """Serve the public page on browser navigation to the MCP endpoint."""

    def __init__(self, app, page):
        self.app = app
        self.page = page

    async def __call__(self, scope, receive, send):
        if (scope["type"] == "http" and scope["method"] in {"GET", "HEAD"}
                and scope["path"] in {"/mcp", "/mcp/"}):
            accept = Headers(scope=scope).get("accept", "").lower()
            media = {item.strip() for item in accept.split(",")}
            if "text/html" in media and "text/event-stream" not in accept:
                await self.page(scope, receive, send)
                return
        await self.app(scope, receive, send)


async def main(component):
    root = Path(__file__).resolve().parent
    if component == "commander":
        command = os.environ.get("MTG_COMMANDER_BINARY", "/usr/local/bin/mtg-mcp")
        args, port = [], 8001
    else:
        command = "/usr/bin/node"
        args, port = [str(root / "index.js")], 8000
    transport = StdioTransport(
        command=command, args=args, cwd="/tmp",
        env={key: os.environ[key] for key in (
            "ARCHIDEKT_USERNAME", "ARCHIDEKT_PASSWORD", "ARCHIDECKS",
        ) if key in os.environ},
    )
    token = os.environ.get("MTG_MCP_BEARER", "").strip()
    auth = StaticTokenVerifier(tokens={
        token: {"client_id": "mtg", "scopes": ["mcp"]},
    }) if token else None
    decks = os.environ.get("ARCHIDECKS", "").strip()
    instructions = f"Hinterlegte Archidekt-Decks: {decks}." if decks else None
    # Both upstreams use initialize-based MCP. Keep their cache/login alive.
    async with Client(transport, mode="legacy") as backend:
        logo = base64.b64encode((root / "branding" / "favicon.png").read_bytes()).decode("ascii")
        icon_uri = "data:image/png;base64," + logo
        title = "Archidekt MCP" if component == "archidekt" else "MTG Commander MCP"
        page = HTMLResponse(
            f'<!doctype html><html lang="en"><head><meta charset="utf-8">'
            f'<meta name="citadel-page-role" content="mcp-discovery"><title>{title}</title>'
            f'<link rel="icon" type="image/png" href="{icon_uri}"></head>'
            f'<body><h1>{title}</h1><p>MCP endpoint: /mcp</p></body></html>',
            headers={"Vary": "Accept"},
        )
        bridge = create_proxy(
            backend, name=f"mtg-{component}", auth=auth,
            icons=[Icon(src=icon_uri, mimeType="image/png")],
            instructions=instructions, provider_error_strategy="raise",
        )

        @bridge.custom_route("/favicon.png", methods=["GET", "HEAD"])
        async def favicon(_request):
            return FileResponse(root / "branding" / "favicon.png", media_type="image/png")

        @bridge.custom_route("/", methods=["GET", "HEAD"])
        async def landing(_request):
            return page

        @bridge.custom_route("/healthz", methods=["GET"])
        async def health(_request):
            try:
                await asyncio.wait_for(backend.ping(), timeout=3)
            except Exception:
                return PlainTextResponse("backend unavailable\n", status_code=503)
            return PlainTextResponse("ok\n")

        await bridge.run_async(
            transport="http", host=os.environ.get("MTG_HOST", "0.0.0.0"),
            middleware=[Middleware(BrowserLanding, page=page)],
            port=port, path="/mcp", stateless=False, show_banner=False,
        )


if __name__ == "__main__":
    if len(sys.argv) != 2 or sys.argv[1] not in {"commander", "archidekt"}:
        raise SystemExit("Usage: server.py commander|archidekt")
    asyncio.run(main(sys.argv[1]))
