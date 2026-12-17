"""Cookie authentication for Twitter/X.

Supports:
1. Environment variables: TWITTER_COOKIE_STRING (full cookie header) or
   TWITTER_AUTH_TOKEN + TWITTER_CT0
2. Auto-extract from browser via browser-cookie3
   (Arc, Chrome, Edge, Firefox, Brave, Vivaldi, Zen, plus custom Chromium dirs
   via TWITTER_CHROMIUM_USER_DATA_DIR)
   Extracts ALL Twitter cookies for full browser-like fingerprint.
   Prefers in-process extraction (required on macOS for Keychain access),
   falls back to subprocess if in-process fails (e.g. SQLite lock).
"""

from __future__ import annotations

import configparser
import glob
import json
import logging
import os
import subprocess
import sys
from typing import Any, Dict, List, Optional, Tuple

from .constants import BEARER_TOKEN, get_user_agent
from .exceptions import AuthenticationError

logger = logging.getLogger(__name__)

# Domains to match for Twitter cookies
_TWITTER_DOMAINS = {"x.com", "twitter.com", ".x.com", ".twitter.com"}


def _is_twitter_domain(domain: str) -> bool:
    return domain in _TWITTER_DOMAINS or domain.endswith(".x.com") or domain.endswith(".twitter.com")


# ---------------------------------------------------------------------------
# Keychain / environment diagnostics
# ---------------------------------------------------------------------------

_KEYCHAIN_ERROR_KEYWORDS = (
    "key for cookie decryption",
    "safe storage",
    "keychain",
    "secretstorage",
    "dpapi",
)


def _diagnose_keychain_issues(diagnostics: List[str]) -> Optional[str]:
    """Analyse extraction diagnostics for Keychain / DPAPI permission issues.

    Returns a user-friendly hint string, or None.
    """
    lowered = " ".join(diagnostics).lower()
    if not any(kw in lowered for kw in _KEYCHAIN_ERROR_KEYWORDS):
        return None

    is_ssh = bool(os.environ.get("SSH_CLIENT") or os.environ.get("SSH_TTY") or os.environ.get("SSH_CONNECTION"))

    if sys.platform == "darwin":
        if is_ssh:
            return (
                "macOS Keychain is locked (SSH session detected).\n"
                "  Fix: security unlock-keychain ~/Library/Keychains/login.keychain-db\n"
                "  Then retry the command."
            )
        return (
            "macOS Keychain permission denied — your terminal is not authorized to read browser cookie encryption keys.\n"
            "  Fix: Open Keychain Access → search for \"<Browser> Safe Storage\" → Access Control → add your Terminal app.\n"
            "  Or click \"Always Allow\" when the Keychain authorization popup appears."
        )
    if sys.platform == "win32":
        if "decrypt" in lowered and "key" in lowered:
            return (
                "Windows: Chrome/Edge cookie decryption failed (DPAPI/App-Bound Encryption).\n"
                "  This is usually App-Bound Encryption (Chrome/Edge 127+), which\n"
                "  browser_cookie3 cannot decrypt. It is not a permissions issue, so\n"
                "  running as admin will not help.\n"
                "  If this is not App-Bound Encryption: close Chrome (it locks the\n"
                "  cookie database), or run as admin to allow a VSS shadowcopy.\n"
                "  Options:\n"
                "    1. Use Firefox or Zen for x.com — Gecko cookies are still readable:\n"
                "         set TWITTER_BROWSER=firefox\n"
                "    2. Export cookies manually and pass them as env vars:\n"
                "         set TWITTER_COOKIE_STRING=<full Cookie header from DevTools>\n"
                "       Or minimal tokens (reads work; writes prefer full cookie string):\n"
                "         set TWITTER_AUTH_TOKEN=<auth_token>\n"
                "         set TWITTER_CT0=<ct0>\n"
                "       In DevTools: Application -> Cookies -> https://x.com"
            )
        return (
            "Windows DPAPI cookie decryption failed.\n"
            "  Possible causes:\n"
            "  1. Chrome is running (locks the cookie database). Try closing Chrome first.\n"
            "  2. browser_cookie3 may not support the latest Chrome cookie encryption format.\n"
            "  3. If Chrome was running, admin privileges may be required for VSS shadowcopy.\n"
            "  Workaround: Set TWITTER_COOKIE_STRING (or TWITTER_AUTH_TOKEN and TWITTER_CT0) manually."
        )
    # Linux: gnome-keyring / SecretStorage issues
    return (
        "System keyring access failed — the cookie encryption key could not be retrieved.\n"
        "  If running headless or via SSH, ensure your keyring daemon is unlocked."
    )


def _sanitize_cookie_header(raw: str) -> str:
    """Strip CR/LF and an accidental leading 'Cookie:' header prefix."""
    cleaned = raw.replace("\r", "").replace("\n", "").strip()
    if cleaned.lower().startswith("cookie:"):
        cleaned = cleaned.split(":", 1)[1].strip()
    return cleaned


def _unquote_cookie_value(value: str) -> str:
    """Strip one pair of surrounding double quotes from a cookie value."""
    if len(value) >= 2 and value[0] == '"' and value[-1] == '"':
        return value[1:-1]
    return value


def _parse_cookie_string(raw: str) -> Dict[str, str]:
    """Parse a raw HTTP Cookie header into a dict of cookie name -> value."""
    parsed: Dict[str, str] = {}
    cleaned = _sanitize_cookie_header(raw)
    for part in cleaned.split(";"):
        item = part.strip()
        if not item or "=" not in item:
            continue
        name, value = item.split("=", 1)
        name = name.strip()
        value = value.strip()
        if name in ("auth_token", "ct0"):
            value = _unquote_cookie_value(value)
        if name and value:
            parsed[name] = value
    return parsed


def load_from_env() -> Optional[Dict[str, str]]:
    """Load cookies from environment variables.

    Supports either:
    - ``TWITTER_COOKIE_STRING`` (full Cookie header — preserves all cookies for
      write/anti-detection compatibility; works with SigCLI and headless setups)
    - ``TWITTER_AUTH_TOKEN`` + ``TWITTER_CT0``
    """
    raw_cookie_string = _sanitize_cookie_header(os.environ.get("TWITTER_COOKIE_STRING", ""))
    auth_token = _unquote_cookie_value(os.environ.get("TWITTER_AUTH_TOKEN", "").strip())
    ct0 = _unquote_cookie_value(os.environ.get("TWITTER_CT0", "").strip())

    if raw_cookie_string:
        parsed = _parse_cookie_string(raw_cookie_string)
        resolved_auth = auth_token or parsed.get("auth_token", "")
        resolved_ct0 = ct0 or parsed.get("ct0", "")
        if resolved_auth and resolved_ct0:
            # Ensure Cookie header carries the exact auth_token/ct0 values
            # used for X-Csrf-Token (even when overridden or supplemented by env vars).
            needs_rebuild = (
                parsed.get("auth_token") != resolved_auth
                or parsed.get("ct0") != resolved_ct0
            )
            if needs_rebuild:
                rebuilt = dict(parsed)
                rebuilt["auth_token"] = resolved_auth
                rebuilt["ct0"] = resolved_ct0
                effective_cookie_string = "; ".join("%s=%s" % (k, v) for k, v in rebuilt.items())
            else:
                effective_cookie_string = raw_cookie_string
            return {
                "auth_token": resolved_auth,
                "ct0": resolved_ct0,
                "cookie_string": effective_cookie_string,
            }
        logger.debug(
            "TWITTER_COOKIE_STRING incomplete: auth_token=%s ct0=%s",
            bool(resolved_auth),
            bool(resolved_ct0),
        )
        return None

    if auth_token and ct0:
        return {"auth_token": auth_token, "ct0": ct0}
    if auth_token or ct0:
        logger.debug(
            "Environment cookies incomplete: auth_token=%s ct0=%s",
            bool(auth_token),
            bool(ct0),
        )
    return None


def verify_cookies(auth_token: str, ct0: str, cookie_string: Optional[str] = None) -> Dict[str, Any]:
    """Verify cookies by calling a Twitter API endpoint.

    Uses curl_cffi for proper TLS fingerprint.
    Tries multiple endpoints. Only raises on clear auth failures (401/403).
    For other errors (404, network), returns empty dict (proceed without verification).
    """
    from .client import _get_cffi_session

    urls = [
        "https://api.x.com/1.1/account/verify_credentials.json",
        "https://x.com/i/api/1.1/account/settings.json",
    ]

    cookie_header = cookie_string or "auth_token=%s; ct0=%s" % (auth_token, ct0)

    headers = {
        "Authorization": "Bearer %s" % BEARER_TOKEN,
        "Cookie": cookie_header,
        "X-Csrf-Token": ct0,
        "X-Twitter-Active-User": "yes",
        "X-Twitter-Auth-Type": "OAuth2Session",
        "User-Agent": get_user_agent(),
    }

    session = _get_cffi_session()
    attempts = []

    logger.debug(
        "Verifying Twitter cookies with %s cookie header",
        "full forwarded" if cookie_string else "minimal",
    )

    for url in urls:
        endpoint = url.split("/")[-1]
        try:
            resp = session.get(url, headers=headers, timeout=5)
            if resp.status_code in (401, 403):
                raise AuthenticationError(
                    "Cookie expired or invalid (HTTP %d). Please re-login to x.com in your browser." % resp.status_code
                )
            if resp.status_code == 200:
                data = resp.json()
                attempts.append("%s=200" % endpoint)
                logger.debug("Cookie verification succeeded via %s", endpoint)
                return {"screen_name": data.get("screen_name", "")}
            attempts.append("%s=%d" % (endpoint, resp.status_code))
            logger.debug("Verification endpoint %s returned HTTP %d, trying next...", url, resp.status_code)
            continue
        except RuntimeError:
            raise
        except Exception as e:
            attempts.append("%s=%s" % (endpoint, type(e).__name__))
            logger.debug("Verification endpoint %s failed: %s", url, e)
            continue

    logger.info(
        "Cookie verification skipped (attempts: %s), will verify on first API call",
        ", ".join(attempts) if attempts else "none",
    )
    return {}


def _extract_cookies_from_jar(jar: Any, source: str = "unknown") -> Optional[Dict[str, str]]:
    """Extract Twitter cookies from a cookie jar."""
    result: Dict[str, str] = {}
    all_cookies: Dict[str, str] = {}
    twitter_cookie_count = 0
    for cookie in jar:
        domain = cookie.domain or ""
        if _is_twitter_domain(domain):
            twitter_cookie_count += 1
            if cookie.name == "auth_token":
                result["auth_token"] = cookie.value
            elif cookie.name == "ct0":
                result["ct0"] = cookie.value
            if cookie.name and cookie.value:
                all_cookies[cookie.name] = cookie.value
    if "auth_token" in result and "ct0" in result:
        cookies = {"auth_token": result["auth_token"], "ct0": result["ct0"]}
        if all_cookies:
            cookies["cookie_string"] = "; ".join("%s=%s" % (k, v) for k, v in all_cookies.items())
            logger.info("Extracted %d total cookies for full browser fingerprint", len(all_cookies))
        return cookies
    logger.debug(
        "Cookie jar %s did not contain usable Twitter auth cookies (twitter_cookies=%d, auth_token=%s, ct0=%s)",
        source,
        twitter_cookie_count,
        "auth_token" in result,
        "ct0" in result,
    )
    return None


# Base directories for Chromium-based browsers, keyed by browser name.
_CHROMIUM_BASE_DIRS: Dict[str, str] = {
    "chrome": os.path.join("Google", "Chrome"),
    "arc": os.path.join("Arc", "User Data"),
    "edge": "Microsoft Edge",
    "brave": os.path.join("BraveSoftware", "Brave-Browser"),
    "vivaldi": "Vivaldi",
}

_CUSTOM_CHROMIUM_BROWSER = "custom-chromium"

# Default browser order for cookie extraction
_DEFAULT_BROWSER_ORDER = ["arc", "chrome", "edge", "firefox", "brave", "vivaldi", "zen"]
_SUPPORTED_BROWSERS = set(_DEFAULT_BROWSER_ORDER) | {_CUSTOM_CHROMIUM_BROWSER}


def _custom_chromium_user_data_dir() -> Optional[str]:
    """Return a custom Chromium user-data/profile directory, if configured."""
    root = os.environ.get("TWITTER_CHROMIUM_USER_DATA_DIR", "").strip()
    if not root:
        return None
    return os.path.abspath(os.path.expanduser(root))


def _get_browser_order() -> List[str]:
    """Return browser extraction order, respecting TWITTER_BROWSER and custom Chromium dir."""
    default_order = list(_DEFAULT_BROWSER_ORDER)
    if _custom_chromium_user_data_dir():
        default_order.insert(0, _CUSTOM_CHROMIUM_BROWSER)

    env = os.environ.get("TWITTER_BROWSER", "").strip().lower()
    if not env:
        return default_order
    if env not in _SUPPORTED_BROWSERS:
        logger.warning("TWITTER_BROWSER='%s' is invalid, using default order", env)
        return default_order
    return [env] + [b for b in default_order if b != env]


def _profile_cookie_paths(profile_dir: str) -> List[str]:
    """Return existing Chromium cookie database paths for one profile."""
    paths = []
    for relative_path in ("Cookies", os.path.join("Network", "Cookies")):
        cookie_path = os.path.join(profile_dir, relative_path)
        if os.path.exists(cookie_path):
            paths.append(cookie_path)
    return paths


def _profile_name_from_cookie_file(cookie_file: str) -> str:
    """Return the profile name for a Chromium or Zen cookie database path."""
    parent = os.path.basename(os.path.dirname(cookie_file))
    if parent == "Network":
        return os.path.basename(os.path.dirname(os.path.dirname(cookie_file)))
    return parent


def _chromium_key_file_for_cookie(cookie_file: str) -> Optional[str]:
    """Return the Local State file associated with a Chromium cookie database."""
    candidates = []
    profile_dir = os.path.dirname(cookie_file)
    if os.path.basename(profile_dir) == "Network":
        profile_dir = os.path.dirname(profile_dir)
    # Check the profile's own parent user-data dir first (handles absolute TWITTER_CHROME_PROFILE).
    candidates.append(os.path.join(os.path.dirname(profile_dir), "Local State"))

    custom_root = _custom_chromium_user_data_dir()
    if custom_root:
        candidates.append(os.path.join(custom_root, "Local State"))

    for candidate in dict.fromkeys(candidates):
        if os.path.exists(candidate):
            return candidate
    return None


def _iter_chrome_cookie_files(browser_name: str) -> List[str]:
    """Return cookie file paths for all Chromium profiles.

    If TWITTER_CHROME_PROFILE is set, only that profile is returned.
    Otherwise yields Default first, then Profile 1, Profile 2, ... sorted.
    """
    if browser_name == _CUSTOM_CHROMIUM_BROWSER:
        root = _custom_chromium_user_data_dir()
        if not root:
            return []
    else:
        base_dir = _CHROMIUM_BASE_DIRS.get(browser_name)
        if base_dir is None:
            return []

        if sys.platform == "darwin":
            root = os.path.join(os.path.expanduser("~"), "Library", "Application Support", base_dir)
        elif sys.platform == "win32":
            if browser_name == "edge":
                root = os.path.join(os.environ.get("LOCALAPPDATA", ""), "Microsoft", "Edge", "User Data")
            elif browser_name == "vivaldi":
                root = os.path.join(os.environ.get("LOCALAPPDATA", ""), "Vivaldi", "User Data")
            else:
                root = os.path.join(os.environ.get("LOCALAPPDATA", ""), base_dir)
        else:
            if browser_name == "edge":
                root = os.path.join(os.path.expanduser("~"), ".config", "microsoft-edge")
            elif browser_name == "vivaldi":
                root = os.path.join(os.path.expanduser("~"), ".config", "vivaldi")
            else:
                root = os.path.join(os.path.expanduser("~"), ".config", base_dir)

    if not os.path.isdir(root):
        return []

    env_profile = os.environ.get("TWITTER_CHROME_PROFILE", "").strip()
    if env_profile:
        profile_dir = env_profile if os.path.isabs(env_profile) else os.path.join(root, env_profile)
        profile_paths = _profile_cookie_paths(profile_dir)
        if profile_paths:
            logger.debug("Using specified Chromium profile: %s", env_profile)
            return profile_paths
        logger.warning("TWITTER_CHROME_PROFILE='%s' not found under %s", env_profile, root)
        return []

    paths: List[str] = []
    seen = set()

    def append_profile(profile_dir: str) -> None:
        for cookie_path in _profile_cookie_paths(profile_dir):
            if cookie_path not in seen:
                seen.add(cookie_path)
                paths.append(cookie_path)

    # Configured path may be either a User Data root or a direct profile dir.
    append_profile(root)
    append_profile(os.path.join(root, "Default"))
    for profile_dir in sorted(glob.glob(os.path.join(root, "Profile *"))):
        append_profile(profile_dir)

    return paths


def _iter_zen_cookie_files() -> List[str]:
    """Discover Zen browser profiles across Linux (incl. Flatpak), macOS, and Windows."""
    home = os.path.expanduser("~")
    if sys.platform == "darwin":
        roots = [os.path.join(home, "Library", "Application Support", "zen")]
    elif sys.platform == "win32":
        appdata = os.environ.get("APPDATA")
        roots = [os.path.join(appdata, "zen")] if appdata else []
    else:
        roots = [
            os.path.join(os.environ.get("XDG_CONFIG_HOME") or os.path.join(home, ".config"), "zen"),
            os.path.join(home, ".zen"),
            os.path.join(home, ".var", "app", "app.zen_browser.zen", "config", "zen"),
            os.path.join(home, ".var", "app", "app.zen_browser.zen", "zen"),
            os.path.join(home, ".var", "app", "app.zen_browser.zen", ".zen"),
        ]
    paths: List[str] = []
    seen = set()
    for root in roots:
        config = configparser.ConfigParser(interpolation=None)
        try:
            config.read(os.path.join(root, "profiles.ini"), encoding="utf-8")
        except (configparser.Error, OSError, UnicodeError) as exc:
            logger.debug("Could not read Zen profiles.ini at %s: %s", root, exc)
            config = configparser.ConfigParser(interpolation=None)
        # Prefer the install default over the legacy Default=1 profile (like Firefox).
        defaults = [
            config[section].get("Default", "")
            for section in config.sections()
            if section.startswith("Install")
        ]
        profiles = [
            config[section]
            for section in config.sections()
            if section.startswith("Profile") and config[section].get("Path")
        ]
        profiles.sort(
            key=lambda profile: (profile["Path"] not in defaults, profile.get("Default") != "1")
        )
        candidates = []
        for profile in profiles:
            directory = profile["Path"]
            if profile.get("IsRelative", "1") != "0":
                directory = os.path.join(root, directory)
            candidates.append(os.path.join(directory, "cookies.sqlite"))
        for pattern in ("*/cookies.sqlite", "Profiles/*/cookies.sqlite"):
            candidates.extend(sorted(glob.glob(os.path.join(root, pattern))))
        for path in candidates:
            norm = os.path.normpath(path)
            if os.path.isfile(norm) and norm not in seen:
                seen.add(norm)
                paths.append(norm)
    return paths


def _get_browser_cookie_fn(browser_cookie3: Any, browser_name: str) -> Any:
    """Return a browser-cookie3 loader for a configured browser."""
    if browser_name == _CUSTOM_CHROMIUM_BROWSER:
        env_browser = os.environ.get("TWITTER_BROWSER", "").strip().lower()
        loader_names = ["chromium"]
        if env_browser in _CHROMIUM_BASE_DIRS:
            loader_names = [env_browser] + [n for n in loader_names if n != env_browser]
        if sys.platform != "win32":
            for fallback_name in ("chrome", "brave", "edge", "vivaldi", "arc"):
                if fallback_name not in loader_names:
                    loader_names.append(fallback_name)

        def _load_custom(cookie_file: Optional[str] = None) -> Any:
            key_file = _chromium_key_file_for_cookie(cookie_file) if cookie_file else None
            last_exc: Optional[Exception] = None
            for loader_name in loader_names:
                loader = getattr(browser_cookie3, loader_name, None)
                if loader is None:
                    continue
                try:
                    return loader(cookie_file=cookie_file, key_file=key_file)
                except Exception as exc:
                    last_exc = exc
                    continue
            if last_exc is not None:
                raise last_exc
            return browser_cookie3.chromium(cookie_file=cookie_file, key_file=key_file)

        return _load_custom
    if browser_name == "zen":
        return browser_cookie3.firefox
    return getattr(browser_cookie3, browser_name)


def _extract_in_process() -> Tuple[Optional[Dict[str, str]], List[str]]:
    """Extract cookies in the main process (required on macOS for Keychain access).

    Returns (cookies_dict | None, diagnostics_list).
    """
    try:
        import browser_cookie3
    except ImportError:
        logger.debug("browser_cookie3 not installed, skipping in-process extraction")
        return None, ["browser-cookie3 not installed"]

    attempts: List[str] = []
    diagnostics: List[str] = []

    for name in _get_browser_order():
        try:
            fn = _get_browser_cookie_fn(browser_cookie3, name)
        except AttributeError as e:
            logger.debug("%s browser-cookie3 loader missing: %s", name, e)
            attempts.append("%s=missing-loader" % name)
            diagnostics.append("%s: %s" % (name, e))
            continue

        if name in _CHROMIUM_BASE_DIRS or name in (_CUSTOM_CHROMIUM_BROWSER, "zen"):
            cookie_files = (
                _iter_zen_cookie_files() if name == "zen" else _iter_chrome_cookie_files(name)
            )
            if not cookie_files:
                if name == _CUSTOM_CHROMIUM_BROWSER:
                    attempts.append("%s=not-found" % name)
                    continue
                if name == "zen":
                    attempts.append("zen=no-profiles")
                    continue
                try:
                    jar = fn()
                except Exception as e:
                    logger.debug("%s in-process extraction failed: %s", name, e)
                    attempts.append("%s=%s" % (name, type(e).__name__))
                    diagnostics.append("%s: %s" % (name, e))
                    continue
                cookies = _extract_cookies_from_jar(jar, source="%s(in-process)" % name)
                if cookies:
                    logger.info("Found cookies in %s (in-process, default)", name)
                    return cookies, diagnostics
                attempts.append("%s=no-cookies" % name)
                continue

            for cookie_file in cookie_files:
                profile_name = _profile_name_from_cookie_file(cookie_file)
                try:
                    jar = fn(cookie_file=cookie_file)
                except Exception as e:
                    logger.debug("%s[%s] in-process extraction failed: %s", name, profile_name, e)
                    attempts.append("%s[%s]=%s" % (name, profile_name, type(e).__name__))
                    diagnostics.append("%s[%s]: %s" % (name, profile_name, e))
                    continue
                cookies = _extract_cookies_from_jar(jar, source="%s[%s](in-process)" % (name, profile_name))
                if cookies:
                    logger.info("Found cookies in %s profile '%s' (in-process)", name, profile_name)
                    return cookies, diagnostics
                attempts.append("%s[%s]=no-cookies" % (name, profile_name))
        else:
            # Non-Chromium (Firefox): use default behavior
            try:
                jar = fn()
            except Exception as e:
                logger.debug("%s in-process extraction failed: %s", name, e)
                attempts.append("%s=%s" % (name, type(e).__name__))
                diagnostics.append("%s: %s" % (name, e))
                continue
            cookies = _extract_cookies_from_jar(jar, source="%s(in-process)" % name)
            if cookies:
                logger.info("Found cookies in %s (in-process)", name)
                return cookies, diagnostics
            attempts.append("%s=no-cookies" % name)

    if attempts:
        logger.debug("In-process extraction attempts: %s", ", ".join(attempts))
    return None, diagnostics


def _extract_via_subprocess() -> Tuple[Optional[Dict[str, str]], List[str]]:
    """Extract cookies via subprocess (fallback if in-process fails, e.g. SQLite lock).

    Returns (cookies_dict | None, diagnostics_list).
    """
    extract_script = '''
import glob, json, os, sys
try:
    import browser_cookie3
except ImportError:
    print(json.dumps({"error": "browser-cookie3 not installed"}))
    sys.exit(1)

CHROMIUM_BASE_DIRS = {
    "chrome": os.path.join("Google", "Chrome"),
    "arc": os.path.join("Arc", "User Data"),
    "edge": "Microsoft Edge",
    "brave": os.path.join("BraveSoftware", "Brave-Browser"),
    "vivaldi": "Vivaldi",
}
CUSTOM_CHROMIUM_BROWSER = "custom-chromium"
ZEN_COOKIE_FILES = __ZEN_COOKIE_FILES__

def custom_chromium_user_data_dir():
    root = os.environ.get("TWITTER_CHROMIUM_USER_DATA_DIR", "").strip()
    if not root:
        return None
    return os.path.abspath(os.path.expanduser(root))

def profile_cookie_paths(profile_dir):
    paths = []
    for relative_path in ("Cookies", os.path.join("Network", "Cookies")):
        cookie_path = os.path.join(profile_dir, relative_path)
        if os.path.exists(cookie_path):
            paths.append(cookie_path)
    return paths

def profile_name_from_cookie_file(cookie_file):
    parent = os.path.basename(os.path.dirname(cookie_file))
    if parent == "Network":
        return os.path.basename(os.path.dirname(os.path.dirname(cookie_file)))
    return parent

def chromium_key_file_for_cookie(cookie_file):
    candidates = []
    profile_dir = os.path.dirname(cookie_file)
    if os.path.basename(profile_dir) == "Network":
        profile_dir = os.path.dirname(profile_dir)
    candidates.append(os.path.join(os.path.dirname(profile_dir), "Local State"))
    custom_root = custom_chromium_user_data_dir()
    if custom_root:
        candidates.append(os.path.join(custom_root, "Local State"))
    for candidate in dict.fromkeys(candidates):
        if os.path.exists(candidate):
            return candidate
    return None

def iter_cookie_files(browser_name):
    if browser_name == CUSTOM_CHROMIUM_BROWSER:
        root = custom_chromium_user_data_dir()
        if not root:
            return []
    else:
        base_dir = CHROMIUM_BASE_DIRS.get(browser_name)
        if base_dir is None:
            return []
        if sys.platform == "darwin":
            root = os.path.join(os.path.expanduser("~"), "Library", "Application Support", base_dir)
        elif sys.platform == "win32":
            if browser_name == "edge":
                root = os.path.join(os.environ.get("LOCALAPPDATA", ""), "Microsoft", "Edge", "User Data")
            elif browser_name == "vivaldi":
                root = os.path.join(os.environ.get("LOCALAPPDATA", ""), "Vivaldi", "User Data")
            else:
                root = os.path.join(os.environ.get("LOCALAPPDATA", ""), base_dir)
        else:
            if browser_name == "edge":
                root = os.path.join(os.path.expanduser("~"), ".config", "microsoft-edge")
            elif browser_name == "vivaldi":
                root = os.path.join(os.path.expanduser("~"), ".config", "vivaldi")
            else:
                root = os.path.join(os.path.expanduser("~"), ".config", base_dir)
    if not os.path.isdir(root):
        return []
    env_profile = os.environ.get("TWITTER_CHROME_PROFILE", "").strip()
    if env_profile:
        profile_dir = env_profile if os.path.isabs(env_profile) else os.path.join(root, env_profile)
        return profile_cookie_paths(profile_dir)
    paths = []
    seen = set()
    def append_profile(profile_dir):
        for cookie_path in profile_cookie_paths(profile_dir):
            if cookie_path not in seen:
                seen.add(cookie_path)
                paths.append(cookie_path)
    append_profile(root)
    append_profile(os.path.join(root, "Default"))
    for pd in sorted(glob.glob(os.path.join(root, "Profile *"))):
        append_profile(pd)
    return paths

def get_browser_cookie_fn(browser_name):
    if browser_name == CUSTOM_CHROMIUM_BROWSER:
        return lambda cookie_file=None: browser_cookie3.chromium(
            cookie_file=cookie_file,
            key_file=chromium_key_file_for_cookie(cookie_file) if cookie_file else None,
        )
    if browser_name == "zen":
        return browser_cookie3.firefox
    return getattr(browser_cookie3, browser_name)

def extract_from_jar(jar, name, profile=""):
    result = {}
    all_cookies = {}
    for cookie in jar:
        domain = cookie.domain or ""
        if domain.endswith(".x.com") or domain.endswith(".twitter.com") or domain in ("x.com", "twitter.com", ".x.com", ".twitter.com"):
            if cookie.name == "auth_token":
                result["auth_token"] = cookie.value
            elif cookie.name == "ct0":
                result["ct0"] = cookie.value
            if cookie.name and cookie.value:
                all_cookies[cookie.name] = cookie.value
    if "auth_token" in result and "ct0" in result:
        result["browser"] = name
        if profile:
            result["profile"] = profile
        result["all_cookies"] = all_cookies
        return result
    return None

DEFAULT_ORDER = ["arc", "chrome", "edge", "firefox", "brave", "vivaldi", "zen"]
SUPPORTED_BROWSERS = set(DEFAULT_ORDER) | {CUSTOM_CHROMIUM_BROWSER}
browser_order = list(DEFAULT_ORDER)
if custom_chromium_user_data_dir():
    browser_order.insert(0, CUSTOM_CHROMIUM_BROWSER)
env_browser = os.environ.get("TWITTER_BROWSER", "").strip().lower()
if env_browser in SUPPORTED_BROWSERS:
    browser_order = [env_browser] + [b for b in browser_order if b != env_browser]
attempts = []

for name in browser_order:
    try:
        fn = get_browser_cookie_fn(name)
    except AttributeError as exc:
        attempts.append(f"{name}=missing-loader: {exc}")
        continue
    if name in CHROMIUM_BASE_DIRS or name in (CUSTOM_CHROMIUM_BROWSER, "zen"):
        cookie_files = ZEN_COOKIE_FILES if name == "zen" else iter_cookie_files(name)
        if not cookie_files:
            if name == CUSTOM_CHROMIUM_BROWSER:
                attempts.append(f"{name}=not-found")
                continue
            if name == "zen":
                attempts.append("zen=no-profiles")
                continue
            try:
                jar = fn()
            except Exception as exc:
                attempts.append(f"{name}={type(exc).__name__}: {exc}")
                continue
            r = extract_from_jar(jar, name)
            if r:
                print(json.dumps(r))
                sys.exit(0)
            attempts.append(f"{name}=no-cookies")
            continue
        for cf in cookie_files:
            pname = profile_name_from_cookie_file(cf)
            try:
                jar = fn(cookie_file=cf)
            except Exception as exc:
                attempts.append(f"{name}[{pname}]={type(exc).__name__}: {exc}")
                continue
            r = extract_from_jar(jar, name, pname)
            if r:
                print(json.dumps(r))
                sys.exit(0)
            attempts.append(f"{name}[{pname}]=no-cookies")
    else:
        try:
            jar = fn()
        except Exception as exc:
            attempts.append(f"{name}={type(exc).__name__}: {exc}")
            continue
        r = extract_from_jar(jar, name)
        if r:
            print(json.dumps(r))
            sys.exit(0)
        attempts.append(f"{name}=no-cookies")

print(json.dumps({
    "error": "No Twitter cookies found in any browser. Make sure you are logged into x.com.",
    "attempts": attempts,
}))
sys.exit(1)
'''
    extract_script = extract_script.replace("__ZEN_COOKIE_FILES__", repr(_iter_zen_cookie_files()))

    diagnostics: List[str] = []

    def _run_extract_command(
        cmd: list[str],
        timeout: int,
        label: str,
    ) -> Tuple[Optional[Dict[str, Any]], bool]:
        try:
            result = subprocess.run(
                cmd,
                capture_output=True,
                text=True,
                timeout=timeout,
            )
        except subprocess.TimeoutExpired:
            logger.debug("Cookie extraction %s timed out", label)
            return None, False
        except FileNotFoundError as exc:
            logger.debug("Cookie extraction %s launcher missing: %s", label, exc)
            return None, False

        output = result.stdout.strip()
        stderr = result.stderr.strip()
        if stderr:
            logger.debug("Cookie extraction stderr from %s: %s", label, stderr[:300])
        if not output:
            logger.debug("Cookie extraction from %s produced no stdout", label)
            return None, True

        try:
            data = json.loads(output)
        except json.JSONDecodeError as exc:
            logger.debug("Cookie extraction %s returned invalid JSON: %s", label, exc)
            return None, True

        if "error" in data:
            attempts = data.get("attempts") or []
            if attempts:
                logger.debug("Subprocess extraction attempts (%s): %s", label, ", ".join(str(item) for item in attempts))
                diagnostics.extend(str(item) for item in attempts)
            retryable = data.get("error") == "browser-cookie3 not installed"
            return None, retryable

        return data, False

    try:
        data, retry_with_uv = _run_extract_command(
            [sys.executable, "-c", extract_script],
            timeout=15,
            label="current env",
        )
        if data is None and retry_with_uv:
            data, _ = _run_extract_command(
                ["uv", "run", "--with", "browser-cookie3", "python", "-c", extract_script],
                timeout=30,
                label="uv fallback",
            )

        if data is None:
            return None, diagnostics
        logger.info("Found cookies in %s (subprocess)", data.get("browser", "unknown"))

        cookies: Dict[str, str] = {"auth_token": data["auth_token"], "ct0": data["ct0"]}
        all_cookies = data.get("all_cookies", {})
        if all_cookies:
            cookie_str = "; ".join("%s=%s" % (k, v) for k, v in all_cookies.items())
            cookies["cookie_string"] = cookie_str
            logger.info("Extracted %d total cookies for full browser fingerprint", len(all_cookies))
        return cookies, diagnostics
    except KeyError as exc:
        logger.debug("Cookie extraction subprocess returned incomplete payload: %s", exc)
        return None, diagnostics


def extract_from_browser() -> Tuple[Optional[Dict[str, str]], List[str]]:
    """Auto-extract ALL Twitter cookies from local browser using browser-cookie3.

    Strategy:
    1. Try in-process first (required on macOS for Keychain access)
    2. Fall back to subprocess (handles SQLite lock when browser is running)

    Returns (cookies_dict | None, diagnostics_list).
    """
    all_diagnostics: List[str] = []

    cookies, diag = _extract_in_process()
    all_diagnostics.extend(diag)
    if cookies:
        return cookies, all_diagnostics

    logger.debug("In-process extraction failed, trying subprocess fallback")
    cookies, diag = _extract_via_subprocess()
    all_diagnostics.extend(diag)
    if not cookies:
        logger.warning("Twitter cookie extraction failed in both in-process and subprocess modes")
    return cookies, all_diagnostics


def get_cookies() -> Dict[str, str]:
    """Get Twitter cookies. Priority: env vars -> browser extraction.

    Raises AuthenticationError if no cookies found.
    """
    cookies: Optional[Dict[str, str]] = None
    diagnostics: List[str] = []

    cookies = load_from_env()
    from_environment = bool(cookies)
    if cookies:
        logger.info("Loaded cookies from environment variables")

    if not cookies:
        logger.debug("Attempting browser cookie extraction")
        cookies, diagnostics = extract_from_browser()

    if not cookies:
        lines = ["No Twitter cookies found."]
        hint = _diagnose_keychain_issues(diagnostics)
        if hint:
            lines.append("")
            lines.append("Likely cause:")
            lines.extend("  " + line for line in hint.splitlines())
            lines.append("")
        lines.append(
            "Option 1: Set TWITTER_COOKIE_STRING (or TWITTER_AUTH_TOKEN and TWITTER_CT0) environment variables"
        )
        lines.append(
            "Option 2: Make sure you are logged into x.com in your browser "
            "(Arc/Chrome/Edge/Firefox/Brave/Vivaldi/Zen)"
        )
        lines.append(
            "Option 3: For a custom Chromium profile, set TWITTER_CHROMIUM_USER_DATA_DIR "
            "to its --user-data-dir"
        )
        lines.append("")
        lines.append("Run 'twitter -v <command>' for debug diagnostics.")
        raise AuthenticationError("\n".join(lines))

    try:
        verify_cookies(cookies["auth_token"], cookies["ct0"], cookies.get("cookie_string"))
    except RuntimeError:
        if from_environment:
            # A rejected explicit account must not select another local user.
            raise AuthenticationError(
                "X rejected the configured environment credentials. "
                "Update them or unset them before using twitter login --browser."
            ) from None
        logger.info("Cookie verification failed, re-extracting from browser")
        fresh_cookies, _ = extract_from_browser()
        if fresh_cookies:
            verify_cookies(fresh_cookies["auth_token"], fresh_cookies["ct0"], fresh_cookies.get("cookie_string"))
            return fresh_cookies
        raise
    return cookies
