"""Native-app OAuth 2.0 for X. The browser talks directly to X, never to a relay."""

from __future__ import annotations

import base64
import hashlib
import os
import secrets
import socket
import time
import webbrowser
from http.server import BaseHTTPRequestHandler, HTTPServer
from urllib.parse import parse_qs, quote, urlencode

from .exceptions import AuthenticationError, InvalidInputError, NetworkError

DEFAULT_PORT = 8765
SCOPES = "tweet.read users.read"
_AUTHORIZE_URL = "https://x.com/i/oauth2/authorize"
_HOST = "127.0.0.1"


def _challenge(verifier: str) -> str:
    digest = hashlib.sha256(verifier.encode("ascii")).digest()
    return base64.urlsafe_b64encode(digest).rstrip(b"=").decode("ascii")


def _callback_handler(state: str, outcome: list[str]) -> type[BaseHTTPRequestHandler]:
    class Callback(BaseHTTPRequestHandler):
        def log_message(self, format, *args):
            # The request URL contains a single-use code.
            pass

        def _respond(self, status: int, message: str) -> None:
            data = message.encode("utf-8")
            self.send_response(status)
            self.send_header("Content-Type", "text/plain; charset=utf-8")
            self.send_header("Content-Length", str(len(data)))
            self.send_header("Cache-Control", "no-store")
            self.send_header("Referrer-Policy", "no-referrer")
            self.send_header(
                "Content-Security-Policy", "default-src 'none'; frame-ancestors 'none'"
            )
            self.end_headers()
            self.wfile.write(data)

        def do_GET(self) -> None:
            port = self.connection.getsockname()[1]
            if self.headers.get_all("Host") != [f"{_HOST}:{port}"]:
                return self._respond(400, "Invalid host.")
            path, _, query = self.path.partition("?")
            if path != "/callback":
                return self._respond(404, "Not found.")
            try:
                params = parse_qs(query, keep_blank_values=True, max_num_fields=12)
            except ValueError:
                return self._respond(400, "Invalid callback.")
            states = params.get("state", [])
            if len(states) != 1 or not secrets.compare_digest(states[0].encode(), state.encode()):
                return self._respond(400, "This sign-in request does not match. Return to X.")
            if "error" in params:
                outcome.append("")
                return self._respond(200, "Access was not granted. Return to the terminal.")
            codes = params.get("code", [])
            if len(codes) != 1 or not codes[0].strip():
                return self._respond(400, "Missing or invalid authorization code.")
            outcome.append(codes[0])
            self._respond(
                200, "Authorization received. Check your terminal to confirm the account."
            )

    return Callback


class _LoopbackServer(HTTPServer):
    """A short-lived listener limited to the local IPv4 loopback interface."""

    # Let the next sign-in reuse a closed port in TIME_WAIT on POSIX. Windows
    # interprets SO_REUSEADDR differently, including for active listeners.
    allow_reuse_address = os.name != "nt"

    def get_request(self) -> tuple[socket.socket, tuple[str, int]]:
        conn, addr = super().get_request()
        # Browser preconnects must not block the actual redirect indefinitely.
        conn.settimeout(min(1.0, self.timeout or 1.0))
        return conn, addr


def authorization_form(client_id: str, *, port: int, timeout: int) -> dict[str, str]:
    """Launch X and return a one-use PKCE form for a public native client."""
    if not client_id or not client_id.isascii() or not client_id.isprintable() or " " in client_id:
        raise InvalidInputError("Set TWITTER_CLIENT_ID to your X Native App's public Client ID.")
    verifier = secrets.token_urlsafe(48)
    state = secrets.token_urlsafe(32)
    outcome: list[str] = []
    try:
        server = _LoopbackServer((_HOST, port), _callback_handler(state, outcome))
    except OSError:
        raise NetworkError(
            "Cannot open the local callback port. Check --port and try again."
        ) from None

    with server:
        redirect = f"http://{_HOST}:{server.server_port}/callback"
        params = {
            "response_type": "code",
            "client_id": client_id,
            "redirect_uri": redirect,
            "scope": SCOPES,
            "state": state,
            "code_challenge": _challenge(verifier),
            "code_challenge_method": "S256",
        }
        url = _AUTHORIZE_URL + "?" + urlencode(params, quote_via=quote)
        try:
            opened = webbrowser.open_new_tab(url)
        except (OSError, webbrowser.Error):
            opened = False
        if not opened:
            raise AuthenticationError("Could not open the browser for X authorization.")
        deadline = time.monotonic() + timeout
        while not outcome:
            server.timeout = deadline - time.monotonic()
            if server.timeout <= 0:
                raise AuthenticationError(
                    "X authorization timed out. Run twitter login --oauth again."
                )
            server.handle_request()

    if not outcome[0]:
        raise AuthenticationError("X authorization was declined.")
    return {
        "grant_type": "authorization_code",
        "client_id": client_id,
        "code": outcome[0],
        "redirect_uri": redirect,
        "code_verifier": verifier,
    }
