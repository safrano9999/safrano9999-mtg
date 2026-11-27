#!/usr/bin/env python3
# Source of truth: SCRIPTS/githubactions. Generated copies are overwritten.
"""Check service selection and MCP HTTP using only synthetic credentials."""
import asyncio
import base64
import os
import subprocess
from html.parser import HTMLParser

import httpx
from fastmcp import Client


class Favicon(HTMLParser):
    href = ""

    def handle_starttag(self, tag, attrs):
        attrs = dict(attrs)
        if tag == "link" and attrs.get("rel") == "icon":
            self.href = attrs.get("href", "")


async def main():
    token = os.environ.get("MTG_MCP_BEARER", "")
    decks = os.environ.get("ARCHIDECKS", "").strip()
    expected_archidekt = {"create_deck", "list_decks", "read_deck", "update_deck", "lookup_cards", "search_cards"}
    for component, port, count in [("archidekt", 8000, 6), ("commander", 8001, 20)]:
        url = f"http://127.0.0.1:{port}"
        enabled = os.environ.get(f"MTG_{component.upper()}_ENABLED", "true") != "false"
        state = subprocess.check_output([
            "systemctl", "show", f"mtg-{component}.service", "--property=ActiveState", "--value",
        ], text=True).strip()
        assert state == ("active" if enabled else "inactive"), (component, state)
        async with httpx.AsyncClient(timeout=5) as http:
            if not enabled:
                try:
                    await http.get(url + "/healthz")
                except httpx.ConnectError:
                    pass
                else:
                    raise AssertionError(f"Disabled {component} still accepts HTTP connections")
                print(f"{component}: service inactive and port closed OK", flush=True)
                continue
            health = await http.get(url + "/healthz")
            assert health.status_code == 200, (component, health.status_code)
            title = "Archidekt MCP" if component == "archidekt" else "MTG Commander MCP"
            page = await http.get(url + "/mcp", headers={"Accept": "text/html"})
            assert page.status_code == 200 and f"<title>{title}</title>" in page.text
            favicon = Favicon()
            favicon.feed(page.text)
            assert favicon.href.startswith("data:image/png;base64,")
            assert base64.b64decode(favicon.href.split(",", 1)[1]).startswith(b"\x89PNG\r\n\x1a\n")
            if token:
                stream = await http.get(url + "/mcp", headers={"Accept": "text/event-stream"})
                assert stream.status_code == 401
                for headers in [{}, {"Authorization": "Bearer invalid-test-token"}]:
                    response = await http.post(url + "/mcp", headers=headers, json={
                        "jsonrpc": "2.0", "id": 1, "method": "initialize", "params": {
                            "protocolVersion": "2025-11-25", "capabilities": {},
                            "clientInfo": {"name": "mtg-smoke", "version": "1"},
                        },
                    })
                    assert response.status_code == 401, (component, response.status_code)
        async with Client(url + "/mcp", auth=token or None, mode="legacy") as client:
            tools = await client.list_tools()
            names = {tool.name for tool in tools}
            assert len(tools) == count, (component, names)
            if component == "archidekt":
                assert names == expected_archidekt
            else:
                assert {"get_archidekt_user_decks", "get_archidekt_deck", "get_card_image"} <= names
                version = subprocess.check_output(["mtg-mcp", "--version"], text=True)
                assert version.startswith("mtg-mcp version 3.2.1 "), version
            icons = client.initialize_result.serverInfo.icons
            assert icons and icons[0].src == favicon.href, component
            instructions = client.initialize_result.instructions
            assert instructions == (f"Hinterlegte Archidekt-Decks: {decks}." if decks else None), instructions
            assert await client.ping()
        print(f"{component}: health, bearer, initialize and {count} tools OK", flush=True)


asyncio.run(main())
