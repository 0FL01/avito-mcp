# Avito MCP — API Reference

This document describes the Avito mobile API endpoints that the MCP server interacts with.
The information is derived from observing the official Avito Android application's network behavior.

## Base URL

```
https://app.avito.ru/api
```

## Authentication Flow

The Avito API uses a token-based authentication system with refresh token rotation.

### 1. Login (1/authn)

```
POST /api/1/authn
Content-Type: application/json
X-Geo-required: true
User-Agent: AVITO <version> (com.avito.android <versionCode>; Android <os>; <locale>)
X-Platform: android
X-DeviceId: <16-hex-chars>

Body:
{
  "login": "<email or phone>",
  "password": "<password>"
}

Response:
{
  "success": {
    "follow-link": "ru.avito://1/authz/proceed?preauthz_token=<JWT>"
  }
}
```

### 2. Authorization Proceed (2/authz/proceed)

```
POST /api/2/authz/proceed
Content-Type: application/json
X-Geo-required: true

Body:
{
  "fid": "<16-hex client ID>",
  "gibSessionId": null,
  "preauthzToken": "<JWT from step 1>"
}

Response (no TFA):
{
  "success": {
    "ok": {
      "accessToken": "...",
      "refreshToken": "...",
      "user": { ... }
    }
  }
}

Response (TFA required):
{
  "success": {
    "follow-link": "ru.avito://1/authz/tfa?flow=push&phone_list=...&preauthz_token=<JWT>"
  }
}
```

### 3. TFA Request (1/authz/tfa/request)

```
POST /api/1/authz/tfa/request
Content-Type: application/json
X-Geo-required: true

Body:
{
  "phone": "<phone number>",
  "preauthzToken": "<JWT from step 2>"
}

Response:
{
  "preauthzToken": "<new JWT>",
  "timer": 60
}
```

### 4. TFA Confirm (1/authz/tfa/confirm)

```
POST /api/1/authz/tfa/confirm
Content-Type: application/json
X-Geo-required: true

Body:
{
  "code": "<SMS code>",
  "preauthzToken": "<JWT from step 3>"
}

Response:
{
  "preauthzToken": "<new JWT>"
}
```

### 5. Finalize with Proceed (2/authz/proceed)

Repeat step 2 with the new preauthzToken from step 4 to receive access/refresh tokens.

## Session Refresh

```
POST /api/3/refresh
Content-Type: application/x-www-form-urlencoded;charset=UTF-8

Body:
  accessToken=<current access token>
  refreshToken=<current refresh token>

Response:
{
  "accessToken": "<new token>",
  "refreshToken": "<new refresh token>"
}
```

Alternative endpoint (under feature flag):

```
POST /api/1/global/tokens/refresh
```

## Client Headers

All requests to `app.avito.ru` include:

| Header | Value | Source |
|--------|-------|--------|
| `User-Agent` | `AVITO <ver> (<pkg> <code>; Android <ver>; <locale>)` | App config |
| `X-Platform` | `android` | Static |
| `X-DeviceId` | Random 16-hex-char string | Generated once, persisted |
| `X-Geo-required` | `true` | Per-endpoint annotation |
| `Accept` | `application/json` | Standard |

## Client ID (fid)

A 16-character hex string generated from a UUID:

```
raw = uuid.uuid4().hex   # 32 hex chars, no dashes
fid = raw[:8] + raw[8:16]  # first 16 chars
```

## Response Wrapping

API responses use a two-level wrapping format:

```json
{
  "success": {
    "ok": { ... },
    "follow-link": "...",
    "failure": { "message": "..." }
  }
}
```

or alternatively:

```json
{
  "failure": {
    "message": "..."
  }
}
```

## Known Auth Endpoints

| Endpoint | Method | Purpose |
|----------|--------|---------|
| `1/authn` | POST | Login with credentials |
| `2/authz/proceed` | POST | Finalize authorization |
| `1/authz/tfa/request` | POST | Request TFA code (SMS) |
| `1/authz/tfa/confirm` | POST | Confirm TFA code |
| `3/refresh` | POST | Token refresh |
| `1/global/tokens/refresh` | POST | Token refresh (new) |
| `2/profile/logout` | POST | Logout |
| `11/auth` | POST | Legacy login (form-urlencoded) |

## Infrastructure URLs

| Service | URL |
|---------|-----|
| API | `https://app.avito.ru/api` |
| WebSocket | `https://socket.avito.ru/socket` |
| File Upload | `https://files.avito.ru/upload/` |
| Clickstream | `https://www.avito.ru/clickstream/events/` |
| Support | `https://support.avito.ru` |
