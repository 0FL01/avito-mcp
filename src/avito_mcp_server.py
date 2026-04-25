#!/usr/bin/env python3
"""
Avito MCP Server — exposes Avito API as MCP tools for AI agents.

Usage:
    python3 -m avito_mcp_server
    
Requires environment variable:
    CONFIG_PATH  — path to config.json (default: ~/.avito_mcp/config.json)
"""

import json
import logging
import os
import sys
from pathlib import Path
from typing import Optional

from mcp.server.fastmcp import FastMCP

from avito_session import SessionManager, SessionExpired

# ---------------------------------------------------------------------------
# Setup
# ---------------------------------------------------------------------------

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s [%(name)s] %(levelname)s %(message)s",
    stream=sys.stderr,
)
logger = logging.getLogger("avito.mcp")

CONFIG_PATH = Path(os.environ.get("CONFIG_PATH", Path.home() / ".avito_mcp" / "config.json"))

# Create MCP server
mcp = FastMCP(
    name="Avito MCP",
    instructions="Avito.ru marketplace API — search listings, manage profile, read chats.",
)

# Session manager (initialized at startup)
session: Optional[SessionManager] = None


def get_session() -> SessionManager:
    """Get or create the session manager. Raises SessionExpired if dead."""
    global session
    if session is None:
        session = SessionManager(CONFIG_PATH)
    # Re-raise for tools to catch
    session.get_token()
    return session


# ---------------------------------------------------------------------------
# Tools
# ---------------------------------------------------------------------------

@mcp.tool()
async def avito_status() -> str:
    """Check Avito authentication status: logged in or not, profile name."""
    try:
        sm = get_session()
    except SessionExpired:
        return json.dumps({"status": "expired", "message": "Session expired — run login interactively"}, ensure_ascii=False)
    
    try:
        profile = sm.profile()
        return json.dumps({
            "status": "ok",
            "logged_in": True,
            "user_id": profile.get("id"),
            "name": profile.get("name"),
            "email": profile.get("email"),
        }, ensure_ascii=False)
    except SessionExpired:
        return json.dumps({"status": "expired", "message": "Session expired"}, ensure_ascii=False)


@mcp.tool()
async def avito_refresh() -> str:
    """Manually refresh Avito access token. Call if token might expire soon."""
    try:
        sm = get_session()
    except SessionExpired:
        return json.dumps({"status": "error", "message": "Not authenticated"}, ensure_ascii=False)
    
    ok = sm.force_refresh()
    if ok:
        return json.dumps({"status": "ok", "message": "Tokens refreshed"}, ensure_ascii=False)
    else:
        return json.dumps({"status": "error", "message": "Refresh failed — may need re-login"}, ensure_ascii=False)


# ---------------------------------------------------------------------------
# Entry point
# ---------------------------------------------------------------------------

def main():
    import argparse
    
    parser = argparse.ArgumentParser(description="Avito MCP Server")
    parser.add_argument("--host", default="127.0.0.1", help="Listen host (SSE mode)")
    parser.add_argument("--port", type=int, default=8010, help="Listen port (SSE mode)")
    parser.add_argument("--transport", choices=["sse", "stdio"], default="sse",
                        help="Transport: sse (HTTP) or stdio (child process)")
    args = parser.parse_args()
    
    # Initialize session on startup (starts auto-refresh timer)
    global session
    try:
        session = SessionManager(CONFIG_PATH)
        logger.info(f"Session initialized (valid={session.is_valid()})")
    except Exception as e:
        logger.error(f"Failed to initialize session: {e}")
        # Continue anyway — tools will return "not authenticated"
    
    # Run MCP server
    if args.transport == "stdio":
        logger.info("Starting MCP server (stdio transport)")
        mcp.run(transport="stdio")
    else:
        logger.info(f"Starting MCP server (SSE transport) on {args.host}:{args.port}")
        mcp.settings.host = args.host
        mcp.settings.port = args.port
        mcp.run(transport="sse")


if __name__ == "__main__":
    main()
