#!/usr/bin/env python3
"""
Avito CLI Auth — third-party API client for Avito v222.0.

Implements the Avito mobile API authentication flow:
  1. NEW: POST 1/authn (JSON body, multi-step with TFA support)
  2. OLD: POST 11/auth (form-urlencoded, one-shot login) — fallback
"""

import json
import os
import sys
import uuid
from dataclasses import dataclass, field, asdict
from getpass import getpass
from typing import Optional, Dict, Any
from pathlib import Path

import requests

# ---------------------------------------------------------------------------
# Constants (Avito app configuration)
# ---------------------------------------------------------------------------

API_BASE = "https://app.avito.ru/api"
APP_VERSION = "222.0"
APP_PACKAGE = "com.avito.android"
APP_VERSION_CODE = "3294"
ANDROID_VERSION = "15"  # configured for header format compatibility
LOCALE = "ru"

# Custom headers that OkHttp interceptors attach
HEADERS_BASE = {
    "User-Agent": f"AVITO {APP_VERSION} ({APP_PACKAGE} {APP_VERSION_CODE}; Android {ANDROID_VERSION}; {LOCALE})",
    "X-Platform": "android",
    "X-Geo": "55.7558;37.6176;100;1234567890",
    "Accept": "application/json",
}

# ---------------------------------------------------------------------------
# FID (client ID) generation
# ---------------------------------------------------------------------------
# Generated as: UUID without dashes, first 8 + next 8 hex chars = 16 chars

def generate_fid() -> str:
    """Generate a 16-hex-char client identifier matching the expected Avito format."""
    raw = uuid.uuid4().hex  # 32 hex chars, no dashes
    return raw[:8] + raw[8:16]  # 16 chars


def generate_device_id() -> str:
    """Generate a random device ID (X-DeviceId header)."""
    return uuid.uuid4().hex[:16]


# ---------------------------------------------------------------------------
# Persistence
# ---------------------------------------------------------------------------

DEFAULT_CONFIG_PATH = Path.home() / ".avito_mcp" / "config.json"


@dataclass
class AuthConfig:
    access_token: str = ""
    refresh_token: str = ""
    phash: Optional[str] = None
    user_id: Optional[str] = None
    device_id: str = ""
    profile: Dict[str, Any] = field(default_factory=dict)

    def save(self, path: Path = DEFAULT_CONFIG_PATH):
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps(asdict(self), indent=2, ensure_ascii=False))

    @classmethod
    def load(cls, path: Path = DEFAULT_CONFIG_PATH) -> "AuthConfig":
        if path.exists():
            data = json.loads(path.read_text())
            # Migration: if user_id is null but profile has id, fix it
            if not data.get("user_id") and data.get("profile", {}).get("id"):
                data["user_id"] = str(data["profile"]["id"])
            return cls(**data)
        return cls()

    def is_valid(self) -> bool:
        return bool(self.access_token)

    def clear(self, path: Path = DEFAULT_CONFIG_PATH):
        self.__init__()
        self.save(path)


# ---------------------------------------------------------------------------
# Auth Client
# ---------------------------------------------------------------------------

class AvitoAuthClient:
    """Handles Avito authentication using the mobile API."""

    def __init__(self, config_path: Path = DEFAULT_CONFIG_PATH):
        self.config_path = config_path
        self.config = AuthConfig.load(config_path)
        # Persistent device ID: generate once, reuse forever
        if not self.config.device_id:
            self.config.device_id = generate_device_id()
            self.config.save(config_path)
        self._device_id = self.config.device_id
        self.session = requests.Session()
        self.session.headers.update(HEADERS_BASE)
        self.session.headers["X-DeviceId"] = self._device_id

    # ------------------------------------------------------------------
    # TFA: two-factor auth via authz API (state-machine with preauthzToken)
    # ------------------------------------------------------------------

    def tfa_request(self, phone: str, preauthz_token: str) -> Dict[str, Any]:
        """Request TFA code via 1/authz/tfa/request (SMS/push)."""
        url = f"{API_BASE}/1/authz/tfa/request"
        body = {
            "phone": phone,
            "preauthzToken": preauthz_token,
        }
        headers = {
            "Content-Type": "application/json; charset=utf-8",
            "X-Geo-required": "true",
        }

        print(f"[tfa/request] POST {url}", file=sys.stderr)
        print(f"[tfa/request] body: {json.dumps(body)}", file=sys.stderr)

        resp = self.session.post(url, json=body, headers=headers)

        print(f"[tfa/request] HTTP {resp.status_code}", file=sys.stderr)
        if resp.status_code >= 400:
            return {"error": f"HTTP {resp.status_code}", "body": resp.text[:500]}

        try:
            result = resp.json()
        except json.JSONDecodeError:
            return {"error": "invalid_json", "body": resp.text[:500]}

        print(f"[tfa/request] Response: {json.dumps(result, indent=2)}", file=sys.stderr)

        # Parse AuthzTfaRequestApiResponse (sealed)
        # Handle wrappers: {"success": {"ok": {...}}} or direct
        inner = result
        if "success" in result and isinstance(result["success"], dict):
            if "ok" in result["success"]:
                inner = result["success"]["ok"]
            elif "dialog" in result["success"]:
                inner = result["success"]["dialog"]

        if "preauthzToken" in inner and "timer" in inner:
            return {
                "status": "code_sent",
                "preauthz_token": inner["preauthzToken"],
                "timer": inner["timer"],
            }
        if "preauthzToken" in inner:
            return {
                "status": "code_sent",
                "preauthz_token": inner["preauthzToken"],
            }
        if "actions" in inner:
            return {
                "status": "dialog",
                "title": inner.get("title", ""),
                "message": inner.get("message", ""),
                "actions": inner.get("actions", []),
            }
        if "message" in inner:
            return {"status": "error", "message": inner["message"]}

        return {"status": "unknown", "result": result}

    def tfa_confirm(self, code: str, preauthz_token: str) -> Dict[str, Any]:
        """Confirm TFA code via 1/authz/tfa/confirm."""
        url = f"{API_BASE}/1/authz/tfa/confirm"
        body = {
            "code": code,
            "preauthzToken": preauthz_token,
        }
        headers = {
            "Content-Type": "application/json; charset=utf-8",
            "X-Geo-required": "true",
        }

        print(f"[tfa/confirm] POST {url}", file=sys.stderr)
        print(f"[tfa/confirm] body: {json.dumps(body)}", file=sys.stderr)

        resp = self.session.post(url, json=body, headers=headers)

        print(f"[tfa/confirm] HTTP {resp.status_code}", file=sys.stderr)
        if resp.status_code >= 400:
            return {"error": f"HTTP {resp.status_code}", "body": resp.text[:500]}

        try:
            result = resp.json()
        except json.JSONDecodeError:
            return {"error": "invalid_json", "body": resp.text[:500]}

        print(f"[tfa/confirm] Response: {json.dumps(result, indent=2)}", file=sys.stderr)

        # Parse AuthzTfaConfirmApiResponse (sealed)
        inner = result
        if "success" in result and isinstance(result["success"], dict):
            if "ok" in result["success"]:
                inner = result["success"]["ok"]
            elif "dialog" in result["success"]:
                inner = result["success"]["dialog"]

        if "preauthzToken" in inner:
            return {
                "status": "confirmed",
                "preauthz_token": inner["preauthzToken"],
            }
        if "actions" in inner:
            return {
                "status": "dialog",
                "title": inner.get("title", ""),
                "message": inner.get("message", ""),
                "actions": inner.get("actions", []),
            }
        if "message" in inner:
            return {"status": "error", "message": inner["message"]}
        if "messages" in inner:
            return {"status": "error", "messages": inner["messages"]}

        return {"status": "unknown", "result": result}

    # ------------------------------------------------------------------
    # Full auth flow: 1/authn → 2/authz/proceed → (TFA if needed) → tokens
    # ------------------------------------------------------------------

    def login_interactive(self, login: str, password: str) -> Dict[str, Any]:
        """Full interactive auth flow: handles TFA with user prompts.

        Flow:
          1. POST 1/authn with login+password → follow-link
          2. Parse preauthz_token from URI
          3. POST 2/authz/proceed → may return TFA follow-link
          4. Loop TFA: request → confirm → proceed → tokens
        """
        from urllib.parse import urlparse, parse_qs

        # Step 1: POST 1/authn
        fid = generate_fid()
        url = f"{API_BASE}/1/authn"
        body = {"login": login, "password": password}
        headers = {
            "Content-Type": "application/json; charset=utf-8",
            "X-Geo-required": "true",
        }

        print(f"[1/authn] POST {url}", file=sys.stderr)
        print(f"[1/authn] fid={fid} device_id={self._device_id}", file=sys.stderr)
        print(f"[1/authn] body: {json.dumps(body)}", file=sys.stderr)

        resp = self.session.post(url, json=body, headers=headers)
        print(f"[1/authn] HTTP {resp.status_code}", file=sys.stderr)

        if resp.status_code >= 400:
            return {"status": "error", "http": resp.status_code, "body": resp.text[:500]}

        result = resp.json()
        print(f"[1/authn] Response: {json.dumps(result, indent=2)}", file=sys.stderr)

        # Step 2: Extract follow-link and preauthz_token
        uri = None
        if "success" in result and isinstance(result["success"], dict):
            if "follow-link" in result["success"]:
                uri = result["success"]["follow-link"]
            elif "followLink" in result["success"]:
                uri = result["success"]["followLink"]
        if not uri and "follow-link" in result:
            uri = result["follow-link"]
        if not uri and "followLink" in result:
            ul = result["followLink"]
            uri = ul.get("uri", ul) if isinstance(ul, dict) else ul

        if not uri:
            # Maybe error response
            if "message" in result:
                return {"status": "error", "message": result["message"]}
            return {"status": "unknown", "result": result}

        print(f"[1/authn] Follow-link: {uri}", file=sys.stderr)

        # Parse preauthz_token from URI
        parsed = urlparse(uri)
        params_dict = {k: v[0] for k, v in parse_qs(parsed.query).items()}
        preauthz_token = params_dict.get("preauthz_token", "")

        if not preauthz_token:
            return {"status": "error", "message": "No preauthz_token in follow-link"}

        print(f"[1/authn] preauthz_token (len={len(preauthz_token)})", file=sys.stderr)

        # Step 3: Call 2/authz/proceed → loop TFA as needed
        return self._authz_tfa_loop(fid, preauthz_token)

    def _authz_tfa_loop(self, initial_fid: str, preauthz_token: str) -> Dict[str, Any]:
        """Loop: authz/proceed → (TFA) → proceed → tokens.

        Each call to 2/authz/proceed consumes the preauthz_token.
        If the server responds with a TFA follow-link, we parse the NEW preauthz_token
        from it, request a code, confirm it, and retry proceed.
        """
        from urllib.parse import urlparse, parse_qs

        current_token = preauthz_token
        fid = initial_fid

        while True:
            print(f"\n[loop] Calling 2/authz/proceed with fid={fid}", file=sys.stderr)
            authz_result = self._authz_proceed(fid, current_token)

            if authz_result.get("status") == "ok":
                return authz_result

            if authz_result.get("status") != "follow_link":
                # Not a redirect — error or unknown
                print(f"\n[loop] Unexpected result: {json.dumps(authz_result, indent=2)}",
                      file=sys.stderr)
                return authz_result

            # Server returned a follow-link — parse it
            follow_data = authz_result.get("result", {})
            link = None
            if "success" in follow_data:
                inner = follow_data["success"]
                if "follow-link" in inner:
                    link = inner["follow-link"]
                elif "followLink" in inner:
                    link = inner["followLink"]
            if not link:
                # Try top-level
                if "follow-link" in follow_data:
                    link = follow_data["follow-link"]
                elif "followLink" in follow_data:
                    link = follow_data["followLink"]

            if not link:
                print(f"[loop] No follow-link in response", file=sys.stderr)
                return {"status": "no_follow_link", "result": authz_result}

            print(f"\n[loop] Follow-link: {link[:200]}", file=sys.stderr)

            parsed = urlparse(link)
            params = {k: v[0] for k, v in parse_qs(parsed.query).items()}
            path = parsed.path  # e.g., "/1/authz/tfa"

            if "tfa" in path:
                # TFA required — interact with user
                flow = params.get("flow", "push")
                phones = params.get("phone_list", "").split(",")
                new_token = params.get("preauthz_token", "")

                print(f"\n{'='*50}", file=sys.stderr)
                print(f"  TFA Required — flow: {flow}", file=sys.stderr)
                print(f"  Phone(s): {phones}", file=sys.stderr)
                print(f"{'='*50}", file=sys.stderr)

                if not new_token:
                    print("[loop] No new preauthz_token in TFA link!", file=sys.stderr)
                    return {"status": "tfa_no_token", "params": params}

                # Request TFA code
                phone = phones[0] if phones else input("Enter phone: ").strip()
                tfa_req = self.tfa_request(phone, new_token)

                if tfa_req.get("status") == "code_sent":
                    timer = tfa_req.get("timer", 60)
                    print(f"\n  Code sent to {phone}! Timer: {timer}s", file=sys.stderr)
                    code = input("Enter TFA code: ").strip()
                    tfa_conf = self.tfa_confirm(code, tfa_req.get("preauthz_token", new_token))

                    if tfa_conf.get("status") == "confirmed":
                        current_token = tfa_conf["preauthz_token"]
                        # Reuse the same FID throughout auth session
                        print(f"\n  TFA confirmed! Retrying authz/proceed...", file=sys.stderr)
                        continue
                    else:
                        return {"status": "tfa_failed", "result": tfa_conf}

                elif tfa_req.get("status") == "dialog":
                    print(f"\n  Dialog: {tfa_req.get('title')}", file=sys.stderr)
                    print(f"  {tfa_req.get('message')}", file=sys.stderr)
                    for act in tfa_req.get("actions", []):
                        print(f"  [{act.get('id')}] {act.get('title')} → {act.get('uri')}",
                              file=sys.stderr)
                    actions = tfa_req.get("actions", [])
                    if actions and actions[0].get("uri"):
                        uri_str = actions[0]["uri"]
                        if isinstance(uri_str, str) and "preauthz_token" in uri_str:
                            p2 = {k: v[0] for k, v in parse_qs(urlparse(uri_str).query).items()}
                            if "preauthz_token" in p2:
                                current_token = p2["preauthz_token"]
                                continue
                    return {"status": "tfa_dialog_unhandled", "result": tfa_req}
                else:
                    return {"status": "tfa_request_failed", "result": tfa_req}

            elif "authz" in path:
                # Another authz step (e.g., security challenge) — extract token and loop
                new_token = params.get("preauthz_token", "")
                if new_token:
                    current_token = new_token
                    print(f"\n  Followed authz link, continuing...", file=sys.stderr)
                    continue
                else:
                    return {"status": "authz_no_token", "link": link, "params": params}

            else:
                print(f"[loop] Unknown follow-link path: {path}", file=sys.stderr)
                return {"status": "unknown_step", "link": link, "params": params}

            # Should not reach here; the loop continues or returns

    # ------------------------------------------------------------------
    # Method 2: NEW flow — 1/authn → 2/authz/proceed
    # ------------------------------------------------------------------

    def login_1authn(self, login: str, password: str,
                     src: Optional[str] = None,
                     suggest_key: Optional[str] = None) -> Dict[str, Any]:
        """
        Authenticate via the new 1/authn endpoint (JSON body).

        This endpoint returns AuthnResponse (sealed):
          - FollowLink: success path — follow the deep link
          - TfaCheck: 2FA required
          - FailedWithMessage/Dialog/Messages: error
          - ShowDialog: frontend dialog

        On FollowLink, we call 2/authz/proceed to finalize auth.
        """
        fid = generate_fid()
        url = f"{API_BASE}/1/authn"

        body = {
            "login": login,
            "password": password,
        }
        if src:
            body["src"] = src
        if suggest_key:
            body["suggestKey"] = suggest_key

        headers = {
            "Content-Type": "application/json; charset=utf-8",
            "X-Geo-required": "true",
        }

        print(f"[1/authn] POST {url}", file=sys.stderr)
        print(f"[1/authn] fid={fid} device_id={self._device_id}", file=sys.stderr)
        print(f"[1/authn] body: {json.dumps(body)}", file=sys.stderr)

        resp = self.session.post(url, json=body, headers=headers)

        print(f"[1/authn] HTTP {resp.status_code}", file=sys.stderr)
        print(f"[1/authn] Response headers: {dict(resp.headers)}", file=sys.stderr)

        if resp.status_code == 429:
            print("[1/authn] GOT 429 — request rejected", file=sys.stderr)
            return {"error": "server_rejected_429", "status": 429}

        if resp.status_code >= 400:
            return {
                "error": f"HTTP {resp.status_code}",
                "status": resp.status_code,
                "body": resp.text[:1000]
            }

        try:
            result = resp.json()
        except json.JSONDecodeError:
            return {"error": "invalid_json", "body": resp.text[:500]}

        # Parse AuthnResponse sealed type
        authn_type = result.get("@type", result.get("type", ""))
        print(f"[1/authn] Response type: {authn_type}", file=sys.stderr)
        print(f"[1/authn] Full response: {json.dumps(result, indent=2)}", file=sys.stderr)

        # Check for success indicators — various response wrappers
        # Format 1: {"success": {"follow-link": "ru.avito://..."}}
        # Format 2: {"followLink": {"uri": "..."}}
        # Format 3: {"follow-link": "..."}
        if "success" in result and isinstance(result["success"], dict):
            success = result["success"]
            if "follow-link" in success:
                uri = success["follow-link"]
                print(f"[1/authn] FollowLink (via success): {uri}", file=sys.stderr)
                return self._process_follow_link(uri, fid)
            if "followLink" in success:
                ul = success["followLink"]
                if isinstance(ul, dict):
                    uri = ul.get("uri", ul)
                else:
                    uri = ul
                print(f"[1/authn] FollowLink (via success): {uri}", file=sys.stderr)
                return self._process_follow_link(uri, fid)

        if "followLink" in result:
            deep_link = result["followLink"]
            if isinstance(deep_link, dict):
                uri = deep_link.get("uri", str(deep_link))
            else:
                uri = deep_link
            print(f"[1/authn] FollowLink: {uri}", file=sys.stderr)
            return self._process_follow_link(uri, fid)

        if "follow-link" in result:
            deep_link = result["follow-link"]
            if isinstance(deep_link, dict):
                uri = deep_link.get("uri", str(deep_link))
            else:
                uri = deep_link
            print(f"[1/authn] FollowLink: {uri}", file=sys.stderr)
            return self._process_follow_link(uri, fid)

        if "tfaCheck" in str(authn_type).lower():
            return {"status": "tfa_required", "result": result}

        if "message" in result:
            return {"status": "error", "message": result.get("message")}

        return {"status": "unknown", "result": result}

    def _process_follow_link(self, uri: str, fid: str) -> Dict[str, Any]:
        """Follow a deep link (typically 1/authz/proceed or 2/authz/proceed) after 1/authn success.

        If the proceed returns another follow-link (TFA), recursively follow it.
        """
        from urllib.parse import urlparse, parse_qs

        print(f"[follow_link] Processing: {uri}", file=sys.stderr)

        parsed = urlparse(uri)
        params = parse_qs(parsed.query)

        preauthz_token = None
        for key in ["preauthz_token", "preauthzToken", "token", "code"]:
            if key in params:
                preauthz_token = params[key][0]
                break

        if not preauthz_token:
            print(f"[follow_link] No preauthz token in URI. Params: {list(params.keys())}",
                  file=sys.stderr)
            return {"status": "follow_link", "uri": uri, "params": {k: v[0] for k, v in params.items()}}

        print(f"[follow_link] Found preauthz_token (len={len(preauthz_token)})",
              file=sys.stderr)

        # Call 2/authz/proceed
        result = self._authz_proceed(fid, preauthz_token)

        # If authz_proceed returns another follow-link, recurse
        if result.get("status") == "follow_link":
            inner = result.get("result", {})
            link = None
            if "success" in inner:
                success_inner = inner["success"]
                link = success_inner.get("follow-link") or success_inner.get("followLink")
            if not link:
                link = inner.get("follow-link") or inner.get("followLink")

            if link:
                # Extract new preauthz_token from the TFA link
                parsed2 = urlparse(link)
                p2 = {k: v[0] for k, v in parse_qs(parsed2.query).items()}
                new_token = p2.get("preauthz_token", "")
                if new_token:
                    print(f"[follow_link] Recursing into TFA link...", file=sys.stderr)
                    result = self._authz_proceed(fid, new_token)
                    result["preauthz_token"] = new_token
                    result["tfa_follow_link"] = link
                    return result

        result["preauthz_token"] = preauthz_token
        return result

    def _extract_tokens(self, data: dict) -> Optional[Dict[str, Any]]:
        """Extract tokens from any response structure. Returns None if not found."""
        # Direct tokens at this level
        if "accessToken" in data:
            return data
        # Check for tokens inside any sub-dict (ok, ok-api, etc.)
        for key, value in data.items():
            if isinstance(value, dict) and "accessToken" in value:
                return value
            # One more level: success → [some-key] → {accessToken, ...}
            if isinstance(value, dict):
                for subkey, subvalue in value.items():
                    if isinstance(subvalue, dict) and "accessToken" in subvalue:
                        return subvalue
        return None

    def _authz_proceed(self, fid: str, preauthz_token: str) -> Dict[str, Any]:
        """Call POST 2/authz/proceed to finalize authentication."""
        url = f"{API_BASE}/2/authz/proceed"
        body = {
            "fid": fid,
            "gibSessionId": None,
            "preauthzToken": preauthz_token,
        }
        headers = {
            "Content-Type": "application/json; charset=utf-8",
            "X-Geo-required": "true",
        }

        print(f"[2/authz/proceed] POST {url}", file=sys.stderr)
        print(f"[2/authz/proceed] body: {json.dumps(body)}", file=sys.stderr)

        resp = self.session.post(url, json=body, headers=headers)

        print(f"[2/authz/proceed] HTTP {resp.status_code}", file=sys.stderr)

        if resp.status_code == 429:
            return {"error": "server_rejected_429", "status": 429}

        if resp.status_code >= 400:
            return {"error": f"HTTP {resp.status_code}", "status": resp.status_code}

        try:
            result = resp.json()
        except json.JSONDecodeError:
            return {"error": "invalid_json", "body": resp.text[:500]}

        print(f"[2/authz/proceed] Response: {json.dumps(result, indent=2)}", file=sys.stderr)

        # Handle wrapped success: {"success": {"follow-link": "..."}} — TFA or next step
        if "success" in result:
            inner = result["success"]
            if "follow-link" in inner or "followLink" in inner:
                return {"status": "follow_link", "result": result}
            if "failure" in inner:
                msg = inner.get("failure", {})
                if isinstance(msg, dict):
                    return {"status": "error", "message": msg.get("message", str(msg))}
                return {"status": "error", "message": str(msg)}
            # Try to extract tokens (handles ok, ok-api, and any other wrapper)
            tokens = self._extract_tokens(inner)
            if tokens:
                self.config.access_token = tokens["accessToken"]
                self.config.refresh_token = tokens.get("refreshToken", "")
                self.config.profile = tokens.get("user", tokens.get("profile", {}))
                self.config.user_id = str(self.config.profile.get("id", ""))
                self.config.save(self.config_path)
                print("[OK] Authz proceed success", file=sys.stderr)
                return {"status": "ok", "result": result}

        # Check for session tokens at top level
        tokens = self._extract_tokens(result)
        if tokens:
            self.config.access_token = tokens["accessToken"]
            self.config.refresh_token = tokens.get("refreshToken", "")
            self.config.profile = tokens.get("user", tokens.get("profile", {}))
            self.config.user_id = str(self.config.profile.get("id", ""))
            self.config.save(self.config_path)
            print("[OK] Authz proceed success", file=sys.stderr)
            return {"status": "ok", "result": result}

        return {"status": "unknown", "result": result}

    # ------------------------------------------------------------------
    # Session refresh
    # ------------------------------------------------------------------

    def refresh_session(self) -> bool:
        """Refresh the access token using the stored refresh token."""
        if not self.config.refresh_token:
            print("[refresh] No refresh token stored", file=sys.stderr)
            return False

        path = "3/refresh"
        url = f"{API_BASE}/{path}"
        headers = {
            "Content-Type": "application/x-www-form-urlencoded;charset=UTF-8",
        }

        data = {
            "accessToken": self.config.access_token,
            "refreshToken": self.config.refresh_token,
        }

        print(f"[refresh] POST {url}", file=sys.stderr)

        try:
            resp = self.session.post(url, data=data, headers=headers)
        except requests.RequestException as e:
            print(f"[refresh] Request failed: {e}", file=sys.stderr)
            return False

        print(f"[refresh] HTTP {resp.status_code}", file=sys.stderr)

        if resp.status_code == 429:
            print("[refresh] 429 — request rejected", file=sys.stderr)
            return False

        if resp.status_code in (401, 403):
            print(f"[refresh] {resp.status_code} — token expired, body: {resp.text[:500]}",
                  file=sys.stderr)
            return False

        if resp.status_code != 200:
            print(f"[refresh] HTTP {resp.status_code}: {resp.text[:300]}", file=sys.stderr)
            return False

        try:
            result = resp.json()
        except json.JSONDecodeError:
            print(f"[refresh] Invalid JSON: {resp.text[:200]}", file=sys.stderr)
            return False

        print(f"[refresh] Response: {json.dumps(result, indent=2)}", file=sys.stderr)

        # Handle Avito wrapping: {"success": {"ok": {"accessToken": ..., "refreshToken": ...}}}
        tokens = self._extract_tokens(result)
        if not tokens:
            print("[refresh] No accessToken found in response", file=sys.stderr)
            return False

        self.config.access_token = tokens.get("accessToken", self.config.access_token)
        self.config.refresh_token = tokens.get("refreshToken", self.config.refresh_token)
        self.config.save(self.config_path)
        print("[refresh] Tokens updated successfully", file=sys.stderr)
        return True

    # ------------------------------------------------------------------
    # Status / info
    # ------------------------------------------------------------------

    def status(self) -> Dict[str, Any]:
        """Return current auth status."""
        return {
            "logged_in": self.config.is_valid(),
            "user_id": self.config.user_id,
            "has_refresh_token": bool(self.config.refresh_token),
            "profile_name": self.config.profile.get("name"),
        }


# ---------------------------------------------------------------------------
# CLI entry point
# ---------------------------------------------------------------------------

def main():
    import argparse

    parser = argparse.ArgumentParser(
        description="Avito CLI Auth — interactive authentication for Avito v222.0"
    )
    sub = parser.add_subparsers(dest="command", required=True)

    # login (always interactive — no credential flags to protect bash history)
    sub.add_parser("login", help="Interactive login (email + password prompt, TFA support)")

    # refresh
    sub.add_parser("refresh", help="Refresh access token")

    # status
    sub.add_parser("status", help="Show auth status")

    # logout
    sub.add_parser("logout", help="Clear stored credentials")

    args = parser.parse_args()

    config_path = Path(os.environ.get("CONFIG_PATH", Path.home() / ".avito_mcp" / "config.json"))
    client = AvitoAuthClient(config_path)

    if args.command == "login":
        from getpass import getpass

        print("Avito Auth (interactive)", file=sys.stderr)
        print("─" * 40, file=sys.stderr)
        login = input("Login (email/phone): ").strip()
        password = getpass("Password: ")

        if not login or not password:
            print("Error: login and password are required", file=sys.stderr)
            sys.exit(1)

        result = client.login_interactive(login, password)
        print(json.dumps(result, indent=2, ensure_ascii=False))

    elif args.command == "refresh":
        ok = client.refresh_session()
        if ok:
            print(json.dumps({"status": "ok", "message": "tokens refreshed"},
                             indent=2))
        else:
            print(json.dumps({"status": "error", "message": "refresh failed"},
                             indent=2))

    elif args.command == "status":
        print(json.dumps(client.status(), indent=2, ensure_ascii=False))

    elif args.command == "logout":
        client.config.clear()
        print(json.dumps({"status": "ok", "message": "credentials cleared"},
                         indent=2))


if __name__ == "__main__":
    main()
