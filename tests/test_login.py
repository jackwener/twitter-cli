"""Local browser, PKCE and CLI authentication checks without live X requests."""

from __future__ import annotations

import base64
import hashlib
import json
import os
import socket
import stat
import time
from concurrent.futures import ThreadPoolExecutor
from http.client import HTTPConnection
from unittest.mock import Mock
from urllib.parse import parse_qs, urlsplit

import pytest
import yaml
from click.testing import CliRunner
from curl_cffi import requests

from twitter_cli import api_v2, cache, login, oauth
from twitter_cli.cli import cli
from twitter_cli.exceptions import AuthenticationError, NetworkError
from twitter_cli.models import UserProfile


@pytest.fixture(autouse=True)
def offline(monkeypatch):
    monkeypatch.setattr(
        "twitter_cli.cli.get_cookies", Mock(side_effect=AssertionError("web fallback"))
    )
    monkeypatch.setattr(requests, "get", Mock(side_effect=AssertionError("unexpected GET")))
    monkeypatch.setattr(requests, "post", Mock(side_effect=AssertionError("unexpected POST")))
    monkeypatch.setattr(oauth.webbrowser, "open_new_tab", Mock(return_value=False))


def _run(*args):
    return CliRunner().invoke(cli, [*args, "--json"])


def _state():
    return cache._CACHE_DIR / "login.json"


def _authorize():
    login._save(
        {
            "mode": "oauth",
            "account_id": "42",
            "access_token": "mock-access",
            "expires_at": int(time.time()) + 7200,
        }
    )


def _callback(url, path, *, host=None):
    parsed = urlsplit(url)
    assert parsed.hostname == "127.0.0.1"
    conn = HTTPConnection(parsed.hostname, parsed.port, timeout=3)
    try:
        conn.request("GET", path, headers={"Host": host} if host else {})
        response = conn.getresponse()
        assert response.getheader("Cache-Control") == "no-store"
        assert b"mock-code" not in response.read()
        return response.status
    finally:
        conn.close()


@pytest.mark.parametrize("decline", [False, True])
def test_real_loopback_callback(monkeypatch, decline, capsys):
    """Only the expected random state, host, path and single code may complete."""
    observed = {}
    callbacks = []

    def simulate_browser(params):
        redirect = params["redirect_uri"][0]
        state = params["state"][0]
        assert redirect.startswith("http://127.0.0.1:")
        assert redirect.endswith("/callback")
        ok = f"/callback?state={state}&code=mock-code"
        assert _callback(redirect, ok, host="unrelated.test") == 400
        assert _callback(redirect, "/favicon.ico") == 404
        assert _callback(redirect, "/callback?state=wrong&code=ignored") == 400
        assert _callback(redirect, ok + "&state=wrong") == 400
        assert _callback(redirect, ok + "&code=another") == 400
        if decline:
            ok = f"/callback?state={state}&error=access_denied"
        assert _callback(redirect, ok) == 200

    with ThreadPoolExecutor(max_workers=1) as executor:

        def open_authorization(url):
            assert url.startswith("https://x.com/i/oauth2/authorize?")
            observed.update(parse_qs(urlsplit(url).query))
            callbacks.append(executor.submit(simulate_browser, observed))
            return True

        monkeypatch.setattr(oauth.webbrowser, "open_new_tab", open_authorization)
        if decline:
            with pytest.raises(AuthenticationError, match="declined"):
                oauth.authorization_form("public", port=0, timeout=5)
        else:
            form = oauth.authorization_form("public", port=0, timeout=5)
            assert form["client_id"] == "public" and form["code"] == "mock-code"
            assert form["redirect_uri"] == observed["redirect_uri"][0]
            assert "client_secret" not in form
            expected = hashlib.sha256(form["code_verifier"].encode()).digest()
            assert observed["code_challenge"] == [
                base64.urlsafe_b64encode(expected).decode().rstrip("=")
            ]
        callbacks[0].result()
    assert observed["scope"] == ["tweet.read users.read"]
    assert observed["code_challenge_method"] == ["S256"]
    assert "code_verifier" not in observed
    assert len(observed["state"][0]) >= 32
    assert "mock-code" not in str(capsys.readouterr())
    with pytest.raises(OSError):
        socket.create_connection(
            ("127.0.0.1", urlsplit(observed["redirect_uri"][0]).port), timeout=1
        )


@pytest.mark.skipif(os.name == "nt", reason="Different callback port reuse rules on Windows")
def test_repeat_sign_in_can_immediately_reuse_callback_port(monkeypatch):
    states = set()
    callbacks = []
    with ThreadPoolExecutor(max_workers=1) as executor:

        def open_authorization(url):
            params = parse_qs(urlsplit(url).query)
            redirect = params["redirect_uri"][0]
            state = params["state"][0]
            states.add(state)
            callbacks.append(
                executor.submit(_callback, redirect, f"/callback?state={state}&code=ok")
            )
            return True

        monkeypatch.setattr(oauth.webbrowser, "open_new_tab", open_authorization)
        port = 0
        for _ in range(3):
            form = oauth.authorization_form("public", port=port, timeout=5)
            assert callbacks[-1].result() == 200
            port = urlsplit(form["redirect_uri"]).port
    assert len(states) == 3


def test_authorization_timeout(monkeypatch):
    monkeypatch.setattr(oauth.webbrowser, "open_new_tab", Mock(return_value=True))
    with pytest.raises(AuthenticationError, match="timed out"):
        oauth.authorization_form("public", port=0, timeout=0)


def test_unavailable_port_does_not_launch_browser():
    with socket.socket() as listener:
        listener.bind(("127.0.0.1", 0))
        listener.listen()
        with pytest.raises(NetworkError, match="port"):
            oauth.authorization_form("public", port=listener.getsockname()[1], timeout=1)
    oauth.webbrowser.open_new_tab.assert_not_called()


def _response(data, status=200):
    response = Mock(status_code=status)
    response.json.return_value = data
    return response


def _profile(user_id="42"):
    return {
        "data": {
            "id": user_id,
            "username": "alice",
            "name": "Alice",
            "public_metrics": {"followers_count": 9},
        }
    }


def _token(**fields):
    return {
        "token_type": "bearer",
        "access_token": "mock-access",
        "expires_in": 7200,
        "scope": "users.read tweet.read",
        **fields,
    }


def test_oauth_login_status_user_and_logout(monkeypatch):
    monkeypatch.setenv("TWITTER_CLIENT_ID", "public")
    form = {"code": "mock-code", "code_verifier": "mock-verifier"}
    monkeypatch.setattr(login, "authorization_form", Mock(return_value=form))
    monkeypatch.setattr(requests, "post", Mock(return_value=_response(_token())))
    monkeypatch.setattr(requests, "get", Mock(return_value=_response(_profile())))
    result = _run("login", "--oauth")
    assert result.exit_code == 0, result.output
    assert json.loads(result.stdout)["data"]["method"] == "oauth"
    requests.post.assert_called_once_with(
        "https://api.x.com/2/oauth2/token", data=form, timeout=15, allow_redirects=False
    )
    assert requests.get.call_args.args == ("https://api.x.com/2/users/me",)
    assert requests.get.call_args.kwargs["allow_redirects"] is False
    assert requests.get.call_args.kwargs["headers"] == {"Authorization": "Bearer mock-access"}
    if os.name != "nt":
        assert stat.S_IMODE(_state().stat().st_mode) == 0o600
    for word in ("mock-code", "mock-access", "mock-verifier"):
        assert word not in result.output
    assert "mock-verifier" not in _state().read_text()
    assert "mock-code" not in _state().read_text()
    for command in ("status", "whoami"):
        output = _run(command)
        assert json.loads(output.stdout)["data"]["user"]["username"] == "alice"
        assert "mock-access" not in output.output
    assert json.loads(_run("user", "@alice").stdout)["data"]["followers"] == 9
    assert requests.get.call_args.args == ("https://api.x.com/2/users/by/username/alice",)
    assert "mock-access" not in _run("doctor").output
    assert json.loads(_run("logout").stdout)["data"]["logged_out"]
    assert "mock-access" not in _state().read_text()
    status = _run("status")
    assert (
        status.exit_code == 1 and json.loads(status.stdout)["error"]["code"] == "not_authenticated"
    )


@pytest.mark.parametrize(
    "bad",
    [
        {"access_token": ""},
        {"access_token": "invalid\nvalue"},
        {"expires_in": 0},
        {"scope": "users.read"},
        {"scope": "users.read tweet.read tweet.write"},
        {"token_type": "bad"},
    ],
)
def test_invalid_grant_preserves_login(monkeypatch, bad):
    login.logout()
    previous = _state().read_bytes()
    monkeypatch.setattr(login, "authorization_form", Mock(return_value={"code": "mock-code"}))
    monkeypatch.setattr(requests, "post", Mock(return_value=_response(_token(**bad))))
    result = _run("login", "--oauth", "--client-id", "public")
    assert result.exit_code == 1
    assert json.loads(result.stdout)["error"]["code"] == "not_authenticated"
    assert "mock-access" not in result.output and _state().read_bytes() == previous


@pytest.mark.parametrize("status", [302, 401, 403, 429, 500])
def test_api_errors_do_not_print_remote_body_or_change_login(monkeypatch, status):
    login.logout()
    previous = _state().read_bytes()
    monkeypatch.setattr(login, "authorization_form", Mock(return_value={"code": "mock-code"}))
    monkeypatch.setattr(requests, "post", Mock(return_value=_response(_token())))
    monkeypatch.setattr(
        requests, "get", Mock(return_value=_response({"error": "mock-access"}, status))
    )
    result = _run("login", "--oauth", "--client-id", "public")
    assert result.exit_code == 1
    assert json.loads(result.stdout)["ok"] is False
    assert "mock-access" not in result.output and _state().read_bytes() == previous


def test_oauth_timelines_map_to_existing_output(monkeypatch):
    _authorize()
    timeline = {
        "data": [
            {
                "id": "17",
                "text": "short",
                "note_tweet": {"text": "full"},
                "public_metrics": {"like_count": 6},
                "author_id": "42",
                "created_at": "2025-02-01T01:02:03Z",
            }
        ],
        "includes": {"users": [_profile()["data"]]},
        "meta": {"next_token": "next"},
    }
    api = Mock(side_effect=[timeline, _profile(), timeline])
    monkeypatch.setattr(api_v2, "_request", api)
    result = _run("feed", "-t", "following", "--cursor", "start")
    assert result.exit_code == 0, result.output
    payload = json.loads(result.stdout)
    assert payload["pagination"] == {"nextCursor": "next"}
    tweet = payload["data"][0]
    assert tweet["author"]["screenName"] == "alice"
    assert tweet["text"] == "full" and tweet["metrics"]["likes"] == 6
    assert api.call_args.args == ("users/42/timelines/reverse_chronological",)
    assert api.call_args.kwargs["params"]["pagination_token"] == "start"
    output = _run("user-posts", "@alice", "-n", "1")
    assert json.loads(output.stdout)["data"][0]["id"] == "17"
    assert api.call_args.args == ("users/42/tweets",)
    assert api.call_args.kwargs["params"]["max_results"] == "5"


@pytest.mark.parametrize(
    "args", [["post", "ignore"], ["feed"], ["bookmarks"], ["user", "invalid/name"]]
)
def test_unsupported_command_cannot_switch_accounts(args):
    _authorize()
    result = _run(*args)
    assert result.exit_code == 1, result.output
    assert json.loads(result.stdout)["error"]["code"] == "invalid_input"


def test_failed_identity_and_expiry(monkeypatch):
    _authorize()
    monkeypatch.setattr(requests, "get", Mock(return_value=_response(_profile("99"))))
    assert json.loads(_run("status").stdout)["error"]["code"] == "not_authenticated"
    monkeypatch.setattr(login, "time", Mock(time=lambda: int(time.time()) + 7201))
    assert json.loads(_run("whoami").stdout)["error"]["code"] == "not_authenticated"
    requests.get.assert_called_once()


def test_web_sign_in_and_local_disconnect(monkeypatch):
    _authorize()
    monkeypatch.setattr(login, "sys", Mock(stdin=Mock(isatty=lambda: True)))
    monkeypatch.setattr(login.webbrowser, "open_new_tab", Mock(return_value=True))
    monkeypatch.setattr(login.click, "confirm", Mock(return_value=True))
    web = Mock()
    web.return_value.fetch_me.return_value = UserProfile(id="42", name="Alice", screen_name="alice")
    monkeypatch.setattr("twitter_cli.cli._web_client", web)
    result = _run("login", "--browser")
    assert result.exit_code == 0, result.output
    assert json.loads(result.stdout)["data"]["user"]["id"] == "42"
    login.webbrowser.open_new_tab.assert_called_once_with("https://x.com/i/flow/login")
    assert "mock-access" not in _state().read_text()
    assert _run("status").exit_code == 0
    assert _run("logout").exit_code == 0
    assert _run("status").exit_code == 1
    assert web.call_count == 2
    assert _run("login").exit_code == 0
    assert _run("status").exit_code == 0


def test_reject_ambiguous_browser_selection(monkeypatch):
    monkeypatch.setenv("TWITTER_AUTH_TOKEN", "test-token")
    monkeypatch.setenv("TWITTER_CT0", "test-ct")
    result = CliRunner().invoke(cli, ["login", "--browser", "--yaml"])
    assert yaml.safe_load(result.stdout)["error"]["code"] == "invalid_input"
    assert "test-token" not in result.output
    login.webbrowser.open_new_tab.assert_not_called()


@pytest.mark.parametrize(
    "args",
    [
        ["--qrcode"],
        ["--browser"],
        ["--oauth"],
        ["--timeout", "3"],
        ["--client-id", "public"],
        ["--browser", "--oauth", "--client-id", "public"],
    ],
)
def test_invalid_options_or_headless(args):
    result = _run("login", *args)
    assert result.exit_code == 1
    assert json.loads(result.stdout)["error"]["code"] == "invalid_input"
    oauth.webbrowser.open_new_tab.assert_not_called()
    assert not _state().exists()


def test_invalid_environment_credentials_never_fall_back_to_browser(monkeypatch):
    from twitter_cli import auth

    monkeypatch.setenv("TWITTER_AUTH_TOKEN", "test-token")
    monkeypatch.setenv("TWITTER_CT0", "test-csrf")
    monkeypatch.setattr("twitter_cli.cli.get_cookies", auth.get_cookies)
    monkeypatch.setattr(auth, "verify_cookies", Mock(side_effect=AuthenticationError("test-token")))
    monkeypatch.setattr(auth, "extract_from_browser", Mock(side_effect=AssertionError))
    _authorize()
    previous = _state().read_bytes()
    result = _run("login")
    assert json.loads(result.stdout)["error"]["code"] == "not_authenticated"
    assert "test-token" not in result.output
    auth.extract_from_browser.assert_not_called()
    assert _state().read_bytes() == previous


@pytest.mark.parametrize("cause", [RuntimeError, NetworkError, ValueError])
def test_web_login_does_not_expose_provider_errors(monkeypatch, cause):
    _authorize()
    previous = _state().read_bytes()
    monkeypatch.setattr("twitter_cli.cli._web_client", Mock(side_effect=cause("private-value")))
    result = _run("login")
    assert result.exit_code == 1
    assert not json.loads(result.stdout)["ok"]
    assert "private-value" not in result.output
    assert _state().read_bytes() == previous


@pytest.mark.parametrize("data", [{}, {"data": {}}, {"data": [{"foo": 1}]}])
def test_invalid_api_timeline_is_not_an_empty_success(monkeypatch, data):
    _authorize()
    monkeypatch.setattr(api_v2, "_request", Mock(return_value=data))
    result = _run("feed", "-t", "following")
    assert result.exit_code == 1
    assert json.loads(result.stdout)["error"]["code"] == "network_error"


def test_empty_timeline_is_valid(monkeypatch):
    _authorize()
    monkeypatch.setattr(api_v2, "_request", Mock(return_value={"meta": {"result_count": 0}}))
    assert json.loads(_run("feed", "-t", "following").stdout)["data"] == []


def test_cancel_real_prompt_keeps_yaml_parseable(monkeypatch):
    """Click can write a trailing prompt space to stdout, shifting the first YAML key."""
    monkeypatch.setattr(login, "sys", Mock(stdin=Mock(isatty=lambda: True)))
    monkeypatch.setattr(login.webbrowser, "open_new_tab", Mock(return_value=True))
    result = CliRunner().invoke(cli, ["login", "--browser", "--yaml"], input="n\n")
    assert result.exit_code == 1, result.output
    assert result.stdout == result.stdout.lstrip()
    assert yaml.safe_load(result.stdout)["ok"] is False
    assert "[Y/n]" in result.stderr


def test_full_cli_pkce_flow_uses_matching_state_and_verified_user(monkeypatch):
    """Exercise the CLI, loopback listener, form exchange, profile check and persistence."""
    observed = {}
    callbacks = []
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        port = sock.getsockname()[1]

    def exchange(url, *, data, **kwargs):
        assert url == "https://api.x.com/2/oauth2/token"
        assert data["redirect_uri"] == observed["redirect_uri"][0]
        assert data["code"] == "mock-code"
        assert oauth._challenge(data["code_verifier"]) == observed["code_challenge"][0]
        assert data["grant_type"] == "authorization_code"
        return _response(_token())

    with ThreadPoolExecutor(max_workers=1) as executor:

        def open_authorization(url):
            observed.update(parse_qs(urlsplit(url).query))
            path = f"/callback?state={observed['state'][0]}&code=mock-code"
            callbacks.append(executor.submit(_callback, observed["redirect_uri"][0], path))
            return True

        monkeypatch.setattr(oauth.webbrowser, "open_new_tab", open_authorization)
        monkeypatch.setattr(requests, "post", exchange)
        monkeypatch.setattr(requests, "get", Mock(return_value=_response(_profile())))
        result = _run(
            "login", "--oauth", "--client-id", "public", "--port", str(port), "--timeout", "5"
        )
        assert callbacks[0].result() == 200
    assert result.exit_code == 0, result.output
    assert json.loads(result.stdout)["data"]["user"]["id"] == "42"
    assert observed["state"][0] not in result.output
    assert "mock-code" not in result.output and "mock-access" not in result.output
    assert _run("status").exit_code == 0
    assert _run("logout").exit_code == 0
    assert _run("status").exit_code == 1


@pytest.mark.parametrize("contents", ["not-json", "[]", '{"mode":"unknown"}'])
def test_invalid_login_state_never_switches_accounts(contents):
    _state().parent.mkdir(parents=True, exist_ok=True)
    _state().write_text(contents)
    _state().chmod(0o600)
    result = _run("status")
    assert json.loads(result.stdout)["error"]["code"] == "not_authenticated"
    assert _run("logout").exit_code == 0


@pytest.mark.skipif(os.name == "nt", reason="POSIX file permissions")
def test_broad_login_file_permissions_refused():
    _authorize()
    _state().chmod(0o644)
    result = _run("status")
    assert json.loads(result.stdout)["error"]["code"] == "not_authenticated"
    assert "mock-access" not in result.output
    requests.get.assert_not_called()
    assert _run("logout").exit_code == 0
    assert stat.S_IMODE(_state().stat().st_mode) == 0o600
