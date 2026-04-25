# Avito MCP

MCP server (Model Context Protocol) that provides AI agents with access to Avito functionality:
authorization, search, messaging, profile management.

## Quick Start

### Prerequisites

- Python 3.12+
- Docker (optional, for containerized deployment)

### Installation

```bash
pip install -r src/requirements.txt
```

### Interactive Login

```bash
python3 src/avito_auth.py login
```

The tool will prompt for credentials and handle the full auth flow, including
TFA (SMS code) if required. Tokens are persisted to `~/.avito_mcp/config.json`.

### Commands

```bash
python3 src/avito_auth.py login    # Interactive login
python3 src/avito_auth.py status   # Check auth status
python3 src/avito_auth.py refresh  # Refresh access token
python3 src/avito_auth.py logout   # Clear stored credentials
```

## Docker Deployment

### Run login inside container

```bash
docker compose run avito-mcp login
```

### Start MCP Server

```bash
docker compose up -d
```

This starts an SSE server on port 8010 with two tools:
- `avito_status` — check authentication status
- `avito_refresh` — manually refresh access token

### Session Persistence

Session data is stored on a Docker volume at `/data/config.json`.

## Architecture

```
src/
  avito_auth.py       — CLI auth client (login, refresh, logout, status)
  avito_session.py    — SessionManager with automatic token refresh
  avito_mcp_server.py — FastMCP SSE server (port 8010)
  requirements.txt    — Python dependencies
```

### Auth Flow

1. `POST /api/1/authn` with login+password
2. `POST /api/2/authz/proceed` with preauthz_token
3. If TFA required: `POST /api/1/authz/tfa/request` + `POST /api/1/authz/tfa/confirm`
4. Final `POST /api/2/authz/proceed` yields access + refresh tokens

### Session Auto-Refresh

SessionManager monitors JWT expiry and refreshes tokens in the background
5-30 minutes before expiration with random jitter.

## MCP Tools

### avito_status

Returns current authentication state:
- `logged_in` — boolean
- `user_id` — Avito user ID
- `profile_name` — display name
- `has_refresh_token` — whether refresh is possible

### avito_refresh

Manually triggers token refresh. Returns success/failure.

## Configuration

- Default config path: `~/.avito_mcp/config.json`
- Override with `CONFIG_PATH` environment variable
- Config stores: access_token, refresh_token, device_id, user_id, profile

## API Reference

See `AVITO.md` for full API endpoint documentation.
