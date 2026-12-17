"""Interactive login and the CLI's local choice of authentication mode."""

from __future__ import annotations

import json
import os
import sys
import time
import webbrowser
from collections.abc import Callable
from contextlib import redirect_stdout
from typing import Any

import click

from . import cache
from .api_v2 import OAuthReader, exchange
from .exceptions import (
    AuthenticationError,
    InvalidInputError,
    NetworkError,
    RateLimitError,
    TwitterError,
)
from .models import UserProfile
from .oauth import DEFAULT_PORT, authorization_form


def _read() -> dict[str, Any]:
    path = cache._CACHE_DIR / "login.json"
    try:
        if os.name != "nt" and path.stat().st_mode & 0o077:
            raise AuthenticationError("Login file is not private. Run twitter login again.")
        state = json.loads(path.read_text(encoding="utf-8"))
    except FileNotFoundError:
        return {"mode": "web"}
    except (OSError, ValueError):
        raise AuthenticationError("Cannot read local login. Run twitter login again.") from None
    if not isinstance(state, dict) or state.get("mode") not in ("web", "oauth", "logged_out"):
        raise AuthenticationError("Invalid login file. Run twitter login again.")
    return state


def _save(state: dict[str, Any]) -> None:
    try:
        cache._CACHE_DIR.mkdir(mode=0o700, parents=True, exist_ok=True)
        with cache._open_owner_only(cache._CACHE_DIR / "login.json") as handle:
            json.dump(state, handle)
    except OSError:
        raise TwitterError("Unable to save login. Check ~/.twitter-cli permissions.") from None


def active_reader() -> OAuthReader | None:
    """Never fall back to a different web account after logout or OAuth expiry."""
    state = _read()
    if state["mode"] == "logged_out":
        raise AuthenticationError("CLI is signed out. Run twitter login.")
    if state["mode"] == "web":
        return None
    token = state.get("access_token")
    user_id = state.get("account_id")
    expiry = state.get("expires_at")
    if (
        not isinstance(token, str)
        or not token
        or not token.isascii()
        or not token.isprintable()
        or " " in token
        or not isinstance(user_id, str)
        or not user_id.isdecimal()
        or not isinstance(expiry, int)
        or expiry <= time.time()
    ):
        raise AuthenticationError("X API login expired or invalid. Run twitter login --oauth.")
    return OAuthReader(token, user_id)


def oauth_login(client_id: str, port: int = DEFAULT_PORT, timeout: int = 180) -> UserProfile:
    form = authorization_form(client_id, port=port, timeout=timeout)
    token, lifetime = exchange(form)
    expires_at = int(time.time()) + lifetime
    profile = OAuthReader(token).fetch_me()
    _save(
        {
            "mode": "oauth",
            "access_token": token,
            "account_id": profile.id,
            "expires_at": expires_at,
        }
    )
    return profile


def web_login(
    fetch_me: Callable[[], UserProfile], *, open_browser: bool, has_env: bool
) -> UserProfile:
    """Use the existing web client after the user signs in on X."""
    if open_browser:
        if has_env:
            raise InvalidInputError(
                "Environment credentials take precedence. Use twitter login to verify them "
                "or unset them before --browser."
            )
        if not sys.stdin.isatty():
            raise InvalidInputError("Browser sign-in requires an interactive terminal.")
        try:
            opened = webbrowser.open_new_tab("https://x.com/i/flow/login")
        except (webbrowser.Error, OSError):
            opened = False
        if not opened:
            raise AuthenticationError("Could not open X. Sign in at x.com and run twitter login.")
        # Click routes the last prompt character to stdout even with err=True.
        with redirect_stdout(sys.stderr):
            confirmed = click.confirm(
                "Finish signing in on X. Check the browser account in this CLI now?",
                default=True,
                err=True,
            )
        if not confirmed:
            raise AuthenticationError("Sign-in cancelled.")

    try:
        profile = fetch_me()
    except AuthenticationError:
        raise AuthenticationError(
            "X could not verify the configured account. Check the environment settings."
            if has_env
            else "X did not confirm sign-in. Try twitter login --browser."
        ) from None
    except NetworkError:
        raise NetworkError("Could not reach X to verify sign-in.") from None
    except RateLimitError:
        raise RateLimitError("X rate limit reached. Try again later.") from None
    except (RuntimeError, ValueError, OSError):
        raise TwitterError("Unable to verify the X account. Please retry.") from None
    if not profile.id or profile.id == "0" or not profile.screen_name:
        raise AuthenticationError("X did not confirm the account.")
    _save({"mode": "web"})
    return profile


def logout() -> None:
    """Forget any OAuth token and stop automatic web sign-in until the next login."""
    _save({"mode": "logged_out"})
