#!/bin/bash
# Avito MCP Entrypoint
#
# Usage:
#   docker compose run avito-mcp login      → interactive auth
#   docker compose run avito-mcp status     → check session
#   docker compose run avito-mcp refresh    → manual refresh
#   docker compose up                       → start MCP server (SSE)

set -e

CONFIG_PATH="${CONFIG_PATH:-/data/config.json}"

# Ensure data directory exists
mkdir -p "$(dirname "$CONFIG_PATH")"

if [ $# -gt 0 ]; then
    case "$1" in
        login|status|refresh|logout)
            exec python3 /app/avito_auth.py "$@"
            ;;
        *)
            echo "Unknown command: $1"
            echo "Available: login, status, refresh, logout"
            exit 1
            ;;
    esac
else
    # Check if session exists before starting server
    if [ ! -f "$CONFIG_PATH" ]; then
        echo "⚠ No session found at $CONFIG_PATH"
        echo "  Run: docker compose run avito-mcp login"
        echo "  Then: docker compose up"
    fi

    # Start MCP server
    exec python3 /app/avito_mcp_server.py --host 0.0.0.0 --port 8010
fi
