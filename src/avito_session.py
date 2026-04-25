#!/usr/bin/env python3
"""
Avito Session Manager — thread-safe token lifecycle with auto-refresh.

Features:
  - JWT expiry decoding (exp claim only)
  - Background refresh timer with random jitter (5-30 min before expiry)
  - Thread-safe via RLock
  - Graceful: 403 marks session as expired, stops timer
"""

import base64
import json
import logging
import random
import threading
import time
from pathlib import Path
from typing import Optional, Dict, Any

import requests

from avito_auth import (
    API_BASE,
    HEADERS_BASE,
    AuthConfig,
    generate_device_id,
)

logger = logging.getLogger("avito.session")

# ---------------------------------------------------------------------------
# JWT helpers (decode exp claim only)
# ---------------------------------------------------------------------------

class SessionExpired(Exception):
    """Access token expired and refresh failed — need interactive re-login."""


def jwt_payload(token: str) -> dict:
    """Decode JWT payload to read the exp claim.

    Returns the payload dict (with exp, iat, etc.).
    Raises ValueError if the token is not a valid JWT.
    """
    parts = token.split(".")
    if len(parts) != 3:
        raise ValueError(f"Not a JWT: expected 3 parts, got {len(parts)}")
    
    # Add padding for base64
    payload_b64 = parts[1]
    padding = 4 - len(payload_b64) % 4
    if padding != 4:
        payload_b64 += "=" * padding
    
    decoded = base64.urlsafe_b64decode(payload_b64)
    return json.loads(decoded)


def jwt_expires_in(token: str) -> int:
    """Return seconds until token expiry (may be negative if expired)."""
    payload = jwt_payload(token)
    exp = payload.get("exp", 0)
    return exp - int(time.time())


# ---------------------------------------------------------------------------
# Session Manager
# ---------------------------------------------------------------------------

class SessionManager:
    """Manages Avito session tokens with automatic background refresh.
    
    Usage:
        sm = SessionManager("/data/config.json")
        
        # For MCP tools:
        token = sm.get_token()          # raises SessionExpired if dead
        headers = sm.auth_headers()     # ready-to-use headers dict
        
        # Manual refresh:
        sm.force_refresh()
        
        # Cleanup:
        sm.stop()
    """
    
    MIN_REFRESH_BEFORE = 300      # Don't refresh if > 5 min left (seconds)
    MAX_REFRESH_BEFORE = 1800     # Refresh no earlier than 30 min before (seconds)
    
    def __init__(self, config_path: Path = Path.home() / ".avito_mcp" / "config.json"):
        self._config_path = Path(config_path)
        self._config = AuthConfig.load(self._config_path)
        self._lock = threading.RLock()
        self._timer: Optional[threading.Timer] = None
        self._expired = False
        self._running = True
        
        # Ensure device_id exists (migration from old config)
        if not self._config.device_id:
            self._config.device_id = generate_device_id()
            self._config.save(self._config_path)
        
        # HTTP session (shared, thread-safe for GET/POST)
        self._http = requests.Session()
        self._http.headers.update(HEADERS_BASE)
        self._http.headers["X-DeviceId"] = self._config.device_id
        
        # Start background refresh if we have tokens
        if self._config.access_token:
            self._schedule_refresh()
    
    # ------------------------------------------------------------------
    # Public API
    # ------------------------------------------------------------------
    
    def get_token(self) -> str:
        """Return current access token.
        
        Raises SessionExpired if the session is dead (refresh failed with 403).
        Thread-safe.
        """
        with self._lock:
            if self._expired:
                raise SessionExpired("Session expired — run login interactively")
            if not self._config.access_token:
                raise SessionExpired("Not authenticated — run login interactively")
            return self._config.access_token
    
    def auth_headers(self) -> Dict[str, str]:
        """Return headers dict with Authorization header for API calls."""
        return {"Authorization": f"Bearer {self.get_token()}"}
    
    def is_valid(self) -> bool:
        """Check if session is alive."""
        with self._lock:
            return not self._expired and bool(self._config.access_token)
    
    def profile(self) -> Dict[str, Any]:
        """Return stored user profile."""
        with self._lock:
            return dict(self._config.profile)
    
    def force_refresh(self) -> bool:
        """Manually refresh tokens. Returns True on success."""
        with self._lock:
            return self._do_refresh()
    
    def stop(self):
        """Stop background refresh timer. Call on shutdown."""
        self._running = False
        with self._lock:
            if self._timer:
                self._timer.cancel()
                self._timer = None
        logger.info("SessionManager stopped")
    
    # ------------------------------------------------------------------
    # Internal: refresh
    # ------------------------------------------------------------------
    
    def _schedule_refresh(self):
        """Schedule the next background refresh based on JWT expiry + jitter."""
        try:
            seconds_left = jwt_expires_in(self._config.access_token)
        except (ValueError, KeyError) as e:
            logger.warning(f"Cannot decode JWT expiry: {e}")
            seconds_left = 3600  # fallback: refresh in 1 hour
        
        if seconds_left <= self.MIN_REFRESH_BEFORE:
            # Token expires soon — refresh now
            logger.info(f"Token expires in {seconds_left}s — refreshing now")
            with self._lock:
                ok = self._do_refresh()
            if ok:
                # Reschedule with new expiry
                self._schedule_refresh()
            # If refresh failed, don't reschedule — wait for force_refresh
            return
        
        # Schedule refresh with jitter
        jitter = random.randint(self.MIN_REFRESH_BEFORE, self.MAX_REFRESH_BEFORE)
        delay = max(0, seconds_left - jitter)
        
        logger.info(f"Scheduling refresh in {delay}s (exp={seconds_left}s, jitter={jitter}s)")
        
        self._timer = threading.Timer(delay, self._on_timer_tick)
        self._timer.daemon = True
        self._timer.start()
    
    def _on_timer_tick(self):
        """Timer callback — refresh and reschedule."""
        if not self._running:
            return
        
        logger.info("Timer tick — refreshing tokens")
        with self._lock:
            if self._expired:
                return
            ok = self._do_refresh()
        
        if ok and self._running:
            self._schedule_refresh()
    
    def _do_refresh(self) -> bool:
        """Execute the refresh request against 3/refresh. Caller must hold lock."""
        if not self._config.refresh_token:
            logger.warning("No refresh token — cannot refresh")
            self._expired = True
            return False
        
        url = f"{API_BASE}/3/refresh"
        data = {
            "accessToken": self._config.access_token,
            "refreshToken": self._config.refresh_token,
        }
        headers = {
            "Content-Type": "application/x-www-form-urlencoded;charset=UTF-8",
        }
        
        logger.info(f"POST {url}")
        
        try:
            resp = self._http.post(url, data=data, headers=headers, timeout=15)
        except requests.RequestException as e:
            logger.error(f"Refresh request failed: {e}")
            return False
        
        if resp.status_code == 200:
            try:
                result = resp.json()
            except json.JSONDecodeError:
                logger.error(f"Refresh: invalid JSON: {resp.text[:200]}")
                return False
            
            # Extract tokens (handles Avito wrapping)
            tokens = self._extract_tokens(result)
            if not tokens:
                logger.error(f"Refresh: no tokens in response: {json.dumps(result)[:300]}")
                return False
            
            self._config.access_token = tokens.get("accessToken", self._config.access_token)
            self._config.refresh_token = tokens.get("refreshToken", self._config.refresh_token)
            self._config.save(self._config_path)
            
            try:
                new_exp = jwt_expires_in(self._config.access_token)
                logger.info(f"Tokens refreshed — new expiry in {new_exp}s")
            except Exception:
                logger.info("Tokens refreshed (cannot decode new JWT)")
            
            return True
        
        if resp.status_code in (401, 403):
            logger.error(f"Refresh: {resp.status_code} — session expired")
            self._expired = True
            return False
        
        logger.error(f"Refresh: HTTP {resp.status_code}: {resp.text[:200]}")
        return False
    
    @staticmethod
    def _extract_tokens(data: dict) -> Optional[dict]:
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
