"""TIDAL browser authorization and token refresh."""

from __future__ import annotations

import base64
import hashlib
import json
import os
import secrets
import stat
import time
import urllib.parse
import webbrowser
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path

import requests

TIDAL_AUTH_URL = "https://login.tidal.com/authorize"
TIDAL_TOKEN_URL = "https://auth.tidal.com/v1/oauth2/token"
TIDAL_CLIENT_ID = os.environ.get("TIDAL_CLIENT_ID")
TIDAL_CLIENT_SECRET = os.environ.get("TIDAL_CLIENT_SECRET")
TIDAL_REDIRECT_URI = os.environ.get("TIDAL_REDIRECT_URI", "http://127.0.0.1:8765/callback")
TIDAL_SCOPES = os.environ.get(
    "TIDAL_SCOPES",
    "playlists.read playlists.write collection.read collection.write search.read user.read",
)
TIDAL_COUNTRY_CODE = os.environ.get("TIDAL_COUNTRY_CODE", "auto")
REQUEST_TIMEOUT_SECONDS = float(os.environ.get("TIDAL_REQUEST_TIMEOUT_SECONDS", "20"))

TOKEN_FILE_DIR = Path.home() / ".config" / "tidal-utils"
TOKEN_FILE_NAME = "tokens.json"


class OAuthHandler:
    def __init__(self) -> None:
        # 32 random bytes produce the minimum 43 URL-safe characters for PKCE.
        self.code_verifier = secrets.token_urlsafe(32)
        self.code_challenge = self._generate_code_challenge(self.code_verifier)
        self.auth_code: str | None = None
        self.state = secrets.token_urlsafe(16)

    def _generate_code_challenge(self, verifier: str) -> str:
        digest = hashlib.sha256(verifier.encode("ascii")).digest()
        return base64.urlsafe_b64encode(digest).decode("ascii").rstrip("=")

    def get_auth_url(self) -> str:
        params = {
            "response_type": "code",
            "client_id": TIDAL_CLIENT_ID,
            "redirect_uri": TIDAL_REDIRECT_URI,
            "scope": TIDAL_SCOPES,
            "state": self.state,
            "code_challenge": self.code_challenge,
            "code_challenge_method": "S256",
            "lang": "en",
        }
        return f"{TIDAL_AUTH_URL}?{urllib.parse.urlencode(params)}"

    def wait_for_callback(self) -> str:
        parsed = urllib.parse.urlparse(TIDAL_REDIRECT_URI)
        port = parsed.port or 80
        handler_ref = self

        # Check state before accepting the one local browser callback.
        class CallbackHandler(BaseHTTPRequestHandler):
            # Default HTTP logging would expose the code and state in the query.
            def log_message(self, format, *args):
                pass

            def do_GET(self):
                query = urllib.parse.urlparse(self.path).query
                params = urllib.parse.parse_qs(query)

                if "code" not in params:
                    return self.send_error(400, "No code returned.")
                if params.get("state") != [handler_ref.state]:
                    return self.send_error(400, "Invalid state.")
                handler_ref.auth_code = params["code"][0]
                self.send_response(200)
                self.send_header("Content-Type", "text/plain")
                self.end_headers()
                self.wfile.write(b"Authentication successful. You can close this tab.")

        with HTTPServer(("127.0.0.1", port), CallbackHandler) as server:
            server.handle_request()

        if not self.auth_code:
            raise RuntimeError("Failed to capture authorization code.")
        return self.auth_code

    def exchange_code(self, code: str) -> dict:
        return self._token(
            "exchange",
            grant_type="authorization_code",
            code=code,
            redirect_uri=TIDAL_REDIRECT_URI,
            code_verifier=self.code_verifier,
        )

    def refresh_tokens(self, refresh_token: str) -> dict:
        return self._token("refresh", grant_type="refresh_token", refresh_token=refresh_token)

    def _token(self, action: str, **data: str) -> dict:
        if not TIDAL_CLIENT_ID:
            raise RuntimeError("TIDAL_CLIENT_ID environment variable is not set.")
        data["client_id"] = TIDAL_CLIENT_ID
        if TIDAL_CLIENT_SECRET:
            data["client_secret"] = TIDAL_CLIENT_SECRET
        resp = requests.post(TIDAL_TOKEN_URL, data=data, timeout=REQUEST_TIMEOUT_SECONDS)
        if resp.status_code != 200:
            raise RuntimeError(f"Token {action} failed: HTTP {resp.status_code}")
        tokens = resp.json()
        if not isinstance(tokens, dict) or not tokens.get("access_token"):
            raise RuntimeError(f"Token {action} returned no access token")
        return tokens


def save_tokens(tokens: dict, file_path: Path) -> None:
    file_path.parent.mkdir(parents=True, exist_ok=True)
    if "expires_in" in tokens:
        tokens["expires_at"] = int(time.time()) + tokens["expires_in"]

    # Restrict both new and existing files before writing any credentials.
    mode = stat.S_IRUSR | stat.S_IWUSR
    fd = os.open(file_path, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, mode)
    with os.fdopen(fd, "w", encoding="utf-8") as stream:
        os.chmod(file_path, mode)
        json.dump(tokens, stream)


def load_tokens(file_path: Path) -> dict | None:
    try:
        tokens = json.loads(file_path.read_text(encoding="utf-8"))
        return tokens if isinstance(tokens, dict) else None
    except (FileNotFoundError, ValueError):
        return None


def token_country_code(token: str) -> str | None:
    # Use the unverified claim only for catalogue selection, never authorization.
    parts = token.split(".")
    if len(parts) < 2:
        return None
    payload = parts[1]
    padding = "=" * (-len(payload) % 4)
    try:
        data = json.loads(base64.urlsafe_b64decode(payload + padding))
    except ValueError:
        return None
    cc = data.get("cc") if isinstance(data, dict) else None
    if isinstance(cc, str) and cc:
        return cc.upper()
    return None


def resolve_country_code(token: str, requested: str | None) -> str:
    normalized = (requested or "").strip().upper()
    if normalized and normalized != "AUTO":
        return normalized
    return token_country_code(token) or "US"


def token_is_current(tokens: dict) -> bool:
    # Allow one minute for requests started just before the token expires.
    expires = tokens.get("expires_at")
    return (
        bool(tokens.get("access_token"))
        and isinstance(expires, (float, int))
        and expires > time.time() + 60
    )


def get_valid_token(token_file: Path) -> str:
    tokens = load_tokens(token_file) or {}
    if token_is_current(tokens):
        return tokens["access_token"]
    # Cached tokens work without a client ID. Both OAuth grants require it.
    if not TIDAL_CLIENT_ID:
        raise RuntimeError("TIDAL_CLIENT_ID environment variable is not set.")

    handler = OAuthHandler()
    if tokens.get("refresh_token"):
        try:
            refreshed = handler.refresh_tokens(tokens["refresh_token"])
        except (requests.RequestException, RuntimeError):
            # Only exchange failures fall back to login. Surface storage failures.
            pass
        else:
            # Refresh can rotate the refresh token or omit it entirely.
            tokens.update(refreshed)
            save_tokens(tokens, token_file)
            return tokens["access_token"]

    print("Please log in to Tidal.")
    webbrowser.open(handler.get_auth_url())
    print("Waiting for callback on localhost...")
    code = handler.wait_for_callback()

    tokens = handler.exchange_code(code)
    save_tokens(tokens, token_file)
    print("Authentication successful.")
    return tokens["access_token"]
