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
        self.code_verifier = self._generate_code_verifier()
        self.code_challenge = self._generate_code_challenge(self.code_verifier)
        self.auth_code: str | None = None
        self.state = secrets.token_urlsafe(16)

    def _generate_code_verifier(self) -> str:
        token = secrets.token_urlsafe(32)
        return token.rstrip("=")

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
            def log_message(self, format, *args):
                pass

            def do_GET(self):
                query = urllib.parse.urlparse(self.path).query
                params = urllib.parse.parse_qs(query)

                if "code" in params:
                    if params.get("state", [""])[0] == handler_ref.state:
                        handler_ref.auth_code = params["code"][0]
                        self.send_response(200)
                        self.send_header("Content-type", "text/html")
                        self.end_headers()
                        self.wfile.write(
                            b"<html><body><h1>Authentication Successful</h1><p>You can close this tab.</p></body></html>"
                        )
                    else:
                        self.send_response(400)
                        self.wfile.write(b"Invalid state.")
                else:
                    self.send_response(400)
                    self.wfile.write(b"No code returned.")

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

    def _token(self, action, **data):
        data["client_id"] = TIDAL_CLIENT_ID
        if TIDAL_CLIENT_SECRET:
            data["client_secret"] = TIDAL_CLIENT_SECRET
        resp = requests.post(TIDAL_TOKEN_URL, data=data, timeout=REQUEST_TIMEOUT_SECONDS)
        if resp.status_code != 200:
            raise RuntimeError(f"Token {action} failed: HTTP {resp.status_code}")
        return resp.json()


def save_tokens(tokens: dict, file_path: Path) -> None:
    file_path.parent.mkdir(parents=True, exist_ok=True)
    if "expires_in" in tokens:
        tokens["expires_at"] = int(time.time()) + tokens["expires_in"]

    file_path.write_text(json.dumps(tokens), encoding="utf-8")
    os.chmod(file_path, stat.S_IRUSR | stat.S_IWUSR)


def load_tokens(file_path: Path) -> dict | None:
    if not file_path.exists():
        return None
    try:
        return json.loads(file_path.read_text(encoding="utf-8"))
    except Exception:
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
    except Exception:
        return None
    cc = data.get("cc")
    if isinstance(cc, str) and cc:
        return cc.upper()
    return None


def resolve_country_code(token: str, requested: str | None) -> str:
    if requested:
        normalized = requested.strip().upper()
        if normalized and normalized != "AUTO":
            return normalized
    token_cc = token_country_code(token)
    if token_cc:
        return token_cc
    return "US"


def get_valid_token(token_file: Path) -> str:
    tokens = load_tokens(token_file)
    handler = OAuthHandler()

    if tokens:
        expires_at = tokens.get("expires_at", 0)
        # Leave a minute for requests that start close to expiry.
        if time.time() < expires_at - 60:
            return tokens["access_token"]

        try:
            new_tokens = handler.refresh_tokens(tokens["refresh_token"])
            # The refresh response can omit the original refresh token.
            tokens.update(new_tokens)
            save_tokens(tokens, token_file)
            return tokens["access_token"]
        except Exception:
            tokens = None

    if not TIDAL_CLIENT_ID:
        raise RuntimeError("TIDAL_CLIENT_ID environment variable is not set.")

    print("Please log in to Tidal.")
    auth_url = handler.get_auth_url()
    print(f"Opening browser: {auth_url}")
    webbrowser.open(auth_url)

    print("Waiting for callback on localhost...")
    code = handler.wait_for_callback()

    tokens = handler.exchange_code(code)
    save_tokens(tokens, token_file)
    print("Authentication successful.")
    return tokens["access_token"]
