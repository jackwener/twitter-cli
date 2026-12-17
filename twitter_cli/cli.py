"""CLI entry point for twitter-cli.

Read commands:
    twitter feed                      # home timeline (For You)
    twitter feed -t following         # following feed
    twitter bookmarks                 # bookmarks
    twitter bookmarks folders         # list bookmark folders
    twitter bookmarks folders <id>    # tweets in a folder
    twitter search "query"            # search tweets
    twitter search "query" --from user  # advanced search
    twitter user elonmusk             # user profile
    twitter user-posts elonmusk       # user tweets
    twitter likes elonmusk            # user likes
    twitter tweet <id>                # tweet detail + replies
    twitter article <id>              # Twitter Article as Markdown
    twitter list <id>                 # list timeline
    twitter followers <handle>        # followers list
    twitter following <handle>        # following list
    twitter whoami                    # current user profile

Write commands:
    twitter post "text"               # post a tweet
    twitter post "text" -i photo.jpg  # post with image(s)
    twitter reply <id> "text"         # reply to a tweet
    twitter quote <id> "text"         # quote-tweet
    twitter delete <id>               # delete a tweet
    twitter like/unlike <id>          # like/unlike
    twitter bookmark/unbookmark <id>  # bookmark/unbookmark
    twitter retweet/unretweet <id>    # retweet/unretweet
    twitter follow/unfollow <handle>  # follow/unfollow
"""

from __future__ import annotations

import json
import logging
import mimetypes
import re
import sys
import time
import urllib.parse
from pathlib import Path
from typing import Any, Callable, Dict, List, Optional

import click
from click.shell_completion import get_completion_class
from rich.console import Console
from rich.table import Table
import yaml

from . import __version__, login as sign_in
from .api_v2 import OAuthReader
from .oauth import DEFAULT_PORT
from .article import article_markdown_to_content_state
from .auth import get_cookies, load_from_env
from .cache import resolve_cached_tweet, save_tweet_cache
from .exceptions import AuthenticationError, InvalidInputError, TwitterError
try:
    from .client import TwitterClient, _url_fetch
except ImportError:  # pragma: no cover - allows `twitter doctor` to run when runtime deps are missing
    TwitterClient = None  # type: ignore[assignment,misc]
    _url_fetch = None  # type: ignore[assignment]
from .config import _resolve_config_path, load_config
from .filter import filter_tweets
from .formatter import (
    article_to_markdown,
    print_filter_stats,
    print_article,
    print_tweet_detail,
    print_tweet_table,
    print_user_profile,
    print_user_table,
    set_time_style,
)
from .graphql import FALLBACK_QUERY_IDS, _QID_CACHE_TTL, _qid_cache_path, refresh_query_ids
from .models import Tweet, UserProfile
from .output import (
    default_structured_format,
    emit_error,
    emit_structured,
    ensure_utf8_streams,
    error_payload,
    structured_output_options,
    success_payload,
    use_rich_output,
)
from .serialization import (
    tweet_to_dict,
    tweets_from_json,
    tweets_to_data,
    tweets_to_compact_json,
    tweets_to_json,
    user_profile_to_dict,
    users_to_data,
)

ConfigDict = Dict[str, Any]
TweetList = List[Tweet]
FetchTweets = Callable[[int], TweetList]
OptionalPath = Optional[str]
StructuredMode = Optional[str]
WritePayload = Dict[str, Any]
WriteOperation = Callable[[TwitterClient], WritePayload]

logger = logging.getLogger(__name__)
console = Console(stderr=True)
FEED_TYPES = ["for-you", "following"]
SEARCH_PRODUCTS = ["Top", "Latest", "Photos", "Videos"]
SEARCH_HAS_CHOICES = ["links", "images", "videos", "media"]
SEARCH_EXCLUDE_CHOICES = ["retweets", "replies", "links"]
_COMPLETION_SHELLS = ("bash", "zsh", "fish")


def _agent_user_profile(profile: UserProfile) -> dict:
    """Normalize a Twitter/X profile for structured agent output."""
    data = user_profile_to_dict(profile)
    return {
        "id": data["id"],
        "name": data["name"],
        "username": data["screenName"],
        "screenName": data["screenName"],
        "bio": data["bio"],
        "location": data["location"],
        "url": data["url"],
        "followers": data["followers"],
        "following": data["following"],
        "tweets": data["tweets"],
        "likes": data["likes"],
        "verified": data["verified"],
        "profileImageUrl": data["profileImageUrl"],
        "createdAt": data["createdAt"],
    }


def _setup_logging(verbose):
    # type: (bool) -> None
    level = logging.DEBUG if verbose else logging.WARNING
    logging.basicConfig(
        level=level,
        format="%(levelname)s %(name)s: %(message)s",
        stream=sys.stderr,
    )


def _load_tweets_from_json(path):
    # type: (str) -> List[Tweet]
    """Load tweets from a JSON file (previously exported)."""
    file_path = Path(path)
    if not file_path.exists():
        raise RuntimeError("Input file not found: %s" % path)

    try:
        raw = file_path.read_text(encoding="utf-8")
        return tweets_from_json(raw)
    except (ValueError, OSError) as exc:
        raise RuntimeError("Invalid tweet JSON file %s: %s" % (path, exc))


def _read_client(config: ConfigDict, quiet: bool) -> TwitterClient | OAuthReader:
    return sign_in.active_reader() or _get_client(config, quiet=quiet)


def _get_client(config=None, quiet=False):
    # type: (Optional[Dict[str, Any]], bool) -> TwitterClient
    if sign_in.active_reader() is not None:
        raise InvalidInputError(
            "This command needs web login. Run twitter login --browser to switch accounts. "
            "OAuth supports status, whoami, user, user-posts and feed -t following."
        )
    return _web_client(config, quiet=quiet)


def _web_client(config=None, quiet=False):
    # type: (Optional[Dict[str, Any]], bool) -> TwitterClient
    """Create an authenticated API client."""
    if not quiet:
        console.print("\n🔐 Getting Twitter cookies...")
    cookies = get_cookies()
    rate_limit_config = (config or {}).get("rateLimit")
    return TwitterClient(
        cookies["auth_token"],
        cookies["ct0"],
        rate_limit_config,
        cookie_string=cookies.get("cookie_string"),
    )





def _error_code_from_exc(exc: Exception) -> str:
    """Extract structured error code from an exception."""
    return getattr(exc, "error_code", "api_error")


def _exit_with_error(exc: Exception) -> None:
    if emit_error(_error_code_from_exc(exc), str(exc)):
        sys.exit(1)
    console.print("[red]❌ %s[/red]" % exc)
    sys.exit(1)


def _run_guarded(action):
    # type: (Callable[[], Any]) -> Any
    try:
        return action()
    except (TwitterError, RuntimeError) as exc:
        _exit_with_error(exc)


def _resolve_fetch_count(max_count, configured):
    # type: (Optional[int], int) -> int
    """Resolve fetch count with bounds checks."""
    if max_count is not None:
        if max_count <= 0:
            raise RuntimeError("--max must be greater than 0")
        return max_count
    return max(configured, 1)


def _resolve_configured_count(config, max_count):
    # type: (dict, Optional[int]) -> int
    return _resolve_fetch_count(max_count, config.get("fetch", {}).get("count", 50))


def _normalize_tweet_id(value):
    # type: (str) -> str
    """Extract a numeric tweet ID from raw input or a full X/Twitter URL."""
    raw = value.strip()
    if not raw:
        raise InvalidInputError("Tweet ID or URL is required")

    parsed = urllib.parse.urlparse(raw)
    candidate = raw
    if parsed.scheme and parsed.netloc:
        path = parsed.path.rstrip("/")
        match = re.search(r"/(?:status|article)/(\d+)$", path)
        if not match:
            raise InvalidInputError("Invalid tweet URL: %s" % value)
        candidate = match.group(1)
    else:
        candidate = raw.rstrip("/").split("/")[-1]
        candidate = candidate.split("?", 1)[0].split("#", 1)[0]

    if not candidate.isdigit():
        raise InvalidInputError("Invalid tweet ID: %s" % value)
    return candidate


def _apply_filter(tweets, do_filter, config, rich_output=True):
    # type: (List[Tweet], bool, dict, bool) -> List[Tweet]
    """Optionally apply tweet filtering."""
    if not do_filter:
        return tweets
    filter_config = config.get("filter", {})
    original_count = len(tweets)
    filtered = filter_tweets(tweets, filter_config)
    if rich_output:
        print_filter_stats(original_count, filtered, console)
        console.print()
    return filtered


def _structured_mode(as_json: bool, as_yaml: bool) -> StructuredMode:
    return default_structured_format(as_json=as_json, as_yaml=as_yaml)


def _emit_mode_payload(payload: object, mode: StructuredMode) -> bool:
    if not mode:
        return False
    emit_structured(payload, as_json=(mode == "json"), as_yaml=(mode == "yaml"))
    return True


def _print_lines(lines: List[str], mode: StructuredMode) -> None:
    if mode:
        return
    for line in lines:
        console.print(line)


def _handle_structured_runtime_error(
    exc: Exception,
    *,
    mode: StructuredMode,
    details: Optional[Dict[str, Any]] = None,
) -> None:
    if _emit_mode_payload(
        error_payload(_error_code_from_exc(exc), str(exc), details=details),
        mode,
    ):
        raise SystemExit(1) from None
    _exit_with_error(exc)


def _run_write_command(
    *,
    as_json: bool,
    as_yaml: bool,
    operation: WriteOperation,
    progress_lines: Optional[List[str]] = None,
    success_lines: Optional[List[str]] = None,
    error_details: Optional[Dict[str, Any]] = None,
) -> Optional[WritePayload]:
    mode = _structured_mode(as_json=as_json, as_yaml=as_yaml)
    try:
        client = _get_client(load_config())
        _print_lines(progress_lines or [], mode)
        payload = operation(client)
    except (TwitterError, RuntimeError) as exc:
        _handle_structured_runtime_error(exc, mode=mode, details=error_details)
        return None

    if _emit_mode_payload(payload, mode):
        return payload

    _print_lines(success_lines or ["[green]✅ Done.[/green]"], mode)
    return payload


@click.group()
@click.option("--verbose", "-v", is_flag=True, help="Enable debug logging.")
@click.option("--compact", "-c", is_flag=True, help="Compact output (minimal fields, LLM-friendly).")
@click.option(
    "--time",
    "time_style",
    type=click.Choice(["relative", "absolute", "iso"]),
    default=None,
    help=(
        "Timestamp style in human-readable output: relative (14d ago), "
        "absolute (local datetime), or iso. Defaults to config display.time."
    ),
)
@click.version_option(version=__version__)
@click.pass_context
def cli(ctx, verbose, compact, time_style):
    # type: (Any, bool, bool, Optional[str]) -> None
    """twitter — Twitter/X CLI tool 🐦"""
    ensure_utf8_streams()
    _setup_logging(verbose and ctx.invoked_subcommand != "login")
    ctx.ensure_object(dict)
    ctx.obj["compact"] = compact
    if time_style is None:
        time_style = (load_config().get("display") or {}).get("time")
    set_time_style(time_style)


def _fetch_and_display(fetch_fn, label, emoji, max_count, as_json, as_yaml, output_file, do_filter, config=None, compact=False, full_text=False):
    # type: (Any, str, str, Optional[int], bool, bool, Optional[str], bool, Optional[dict], bool, bool) -> None
    """Common fetch-filter-display logic for timeline-like commands."""
    if config is None:
        config = load_config()
    rich_output = use_rich_output(as_json=as_json, as_yaml=as_yaml, compact=compact)
    try:
        fetch_count = _resolve_configured_count(config, max_count)
        if rich_output:
            console.print("%s Fetching %s (%d tweets)...\n" % (emoji, label, fetch_count))
        start = time.time()
        tweets = fetch_fn(fetch_count)
        elapsed = time.time() - start
        if rich_output:
            console.print("✅ Fetched %d %s in %.1fs\n" % (len(tweets), label, elapsed))
    except (TwitterError, RuntimeError) as exc:
        _exit_with_error(exc)

    filtered = _apply_filter(tweets, do_filter, config, rich_output=rich_output)

    if output_file:
        Path(output_file).write_text(tweets_to_json(filtered), encoding="utf-8")
        if rich_output:
            console.print("💾 Saved to %s\n" % output_file)

    if compact:
        click.echo(tweets_to_compact_json(filtered))
        return

    save_tweet_cache(filtered)

    if emit_structured(tweets_to_data(filtered), as_json=as_json, as_yaml=as_yaml):
        return

    print_tweet_table(
        filtered,
        console,
        title="%s %s — %d tweets" % (emoji, label, len(filtered)),
        full_text=full_text,
    )
    _print_show_hint()
    console.print()


def _print_news_table(stories, title="News stories"):
    # type: (List[dict], str) -> None
    """Print Explore News stories in a compact table."""
    table = Table(title=title, show_lines=False)
    table.add_column("#", justify="right", style="dim", width=4)
    table.add_column("Story", style="bold", overflow="fold")
    table.add_column("Context", overflow="fold")
    table.add_column("Posts", justify="right")

    for story in stories:
        count = story.get("post_count")
        table.add_row(
            str(story.get("rank", "")),
            str(story.get("title", "")),
            str(story.get("context", "") or story.get("category", "") or ""),
            f"{count:,}" if isinstance(count, int) and count > 0 else "",
        )
    console.print(table)
    console.print()


def _emit_timeline_structured(tweets, next_cursor, *, as_json, as_yaml):
    # type: (TweetList, Optional[str], bool, bool) -> bool
    """Emit timeline data with pagination metadata while keeping `data` a tweet list."""
    payload = success_payload(tweets_to_data(tweets))
    if next_cursor:
        payload["pagination"] = {"nextCursor": next_cursor}
    return emit_structured(payload, as_json=as_json, as_yaml=as_yaml)


def _run_bookmarks_command(
    max_count, as_json, as_yaml, output_file, do_filter, compact=False, full_text=False, cursor=None
):
    # type: (Optional[int], bool, bool, Optional[str], bool, bool, bool, Optional[str]) -> None
    """Fetch bookmarks with optional cursor-based pagination."""
    config = load_config()
    rich_output = use_rich_output(as_json=as_json, as_yaml=as_yaml, compact=compact)

    def _run():
        client = _get_client(config, quiet=not rich_output)
        fetch_count = _resolve_configured_count(config, max_count)
        if rich_output:
            console.print("🔖 Fetching bookmarks (%d tweets)...\n" % fetch_count)
        start = time.time()
        try:
            result = client.fetch_bookmarks(fetch_count, cursor=cursor, return_cursor=True)
        except TypeError:
            result = (client.fetch_bookmarks(fetch_count), None)
        if isinstance(result, tuple) and len(result) == 2:
            tweets, next_cursor = result
        else:
            tweets, next_cursor = result, None
        elapsed = time.time() - start
        if rich_output:
            console.print("✅ Fetched %d bookmarks in %.1fs\n" % (len(tweets), elapsed))

        filtered = _apply_filter(tweets, do_filter, config, rich_output=rich_output)

        if output_file:
            Path(output_file).write_text(tweets_to_json(filtered), encoding="utf-8")
            if rich_output:
                console.print("💾 Saved to %s\n" % output_file)

        if compact:
            click.echo(tweets_to_compact_json(filtered))
            return

        save_tweet_cache(filtered)

        if _emit_timeline_structured(filtered, next_cursor, as_json=as_json, as_yaml=as_yaml):
            return

        print_tweet_table(
            filtered,
            console,
            title="🔖 Bookmarks — %d tweets" % len(filtered),
            full_text=full_text,
        )
        _print_show_hint()
        console.print()

    _run_guarded(_run)


def _inherit_option(ctx, name, value):
    # type: (click.Context, str, Any) -> Any
    """Allow parent group options to flow into subcommands when omitted locally."""
    if value is not None:
        return value
    parent = getattr(ctx, "parent", None)
    if parent is None:
        return value
    return parent.params.get(name)


def _inherit_flag(ctx, name, value):
    # type: (click.Context, str, bool) -> bool
    parent = getattr(ctx, "parent", None)
    if parent is None:
        return value
    return bool(value or parent.params.get(name, False))


@cli.command()
@click.option(
    "--type",
    "-t",
    "feed_type",
    type=click.Choice(FEED_TYPES),
    default="for-you",
    help="Feed type: for-you (algorithmic) or following (chronological).",
)
@click.option("--max", "-n", "max_count", type=int, default=None, help="Max number of tweets to fetch.")
@click.option("--cursor", type=str, default=None, help="Pagination cursor for continuing a previous feed request.")
@structured_output_options
@click.option("--input", "-i", "input_file", type=str, default=None, help="Load tweets from JSON file.")
@click.option("--output", "-o", "output_file", type=str, default=None, help="Save filtered tweets to JSON file.")
@click.option("--filter", "do_filter", is_flag=True, help="Enable score-based filtering.")
@click.option("--full-text", is_flag=True, help="Show full tweet text in table output.")
@click.option(
    "--include-promoted/--no-include-promoted",
    default=False,
    help="Include promoted tweets when the timeline endpoint exposes them.",
)
@click.pass_context
def feed(ctx, feed_type, max_count, cursor, as_json, as_yaml, input_file, output_file, do_filter, full_text, include_promoted):
    # type: (Any, str, Optional[int], Optional[str], bool, bool, Optional[str], Optional[str], bool, bool, bool) -> None
    """Fetch home timeline with optional filtering."""
    compact = ctx.obj.get("compact", False)
    rich_output = use_rich_output(as_json=as_json, as_yaml=as_yaml, compact=compact)
    next_cursor = None  # type: Optional[str]
    config = load_config()
    try:
        if input_file:
            if rich_output:
                console.print("📂 Loading tweets from %s..." % input_file)
            tweets = _load_tweets_from_json(input_file)
            if rich_output:
                console.print("   Loaded %d tweets" % len(tweets))
        else:
            fetch_count = _resolve_configured_count(config, max_count)
            client = _read_client(config, quiet=not rich_output)
            label = "following feed" if feed_type == "following" else "home timeline"
            if rich_output:
                console.print("📡 Fetching %s (%d tweets)...\n" % (label, fetch_count))
            start = time.time()
            if feed_type == "following":
                tweets, next_cursor = client.fetch_following_feed(
                    fetch_count,
                    include_promoted=include_promoted,
                    cursor=cursor,
                    return_cursor=True,
                )
            else:
                tweets, next_cursor = client.fetch_home_timeline(
                    fetch_count,
                    include_promoted=include_promoted,
                    cursor=cursor,
                    return_cursor=True,
                )
            elapsed = time.time() - start
            if rich_output:
                console.print("✅ Fetched %d tweets in %.1fs\n" % (len(tweets), elapsed))
    except (TwitterError, RuntimeError) as exc:
        _exit_with_error(exc)

    filtered = _apply_filter(tweets, do_filter, config, rich_output=rich_output)

    if output_file:
        Path(output_file).write_text(tweets_to_json(filtered), encoding="utf-8")
        if rich_output:
            console.print("💾 Saved filtered tweets to %s\n" % output_file)

    if compact:
        click.echo(tweets_to_compact_json(filtered))
        return

    save_tweet_cache(filtered)

    if _emit_timeline_structured(filtered, next_cursor, as_json=as_json, as_yaml=as_yaml):
        return

    title = "👥 Following" if feed_type == "following" else "📱 Twitter"
    title += " — %d tweets" % len(filtered)
    print_tweet_table(filtered, console, title=title, full_text=full_text)
    _print_show_hint()
    console.print()


@cli.command()
@click.option("--max", "-n", "max_count", type=int, default=None, help="Max number of tweets to fetch.")
@structured_output_options
@click.option("--output", "-o", "output_file", type=str, default=None, help="Save tweets to JSON file.")
@click.option("--filter", "do_filter", is_flag=True, help="Enable score-based filtering.")
@click.option("--full-text", is_flag=True, help="Show full tweet text in table output.")
@click.pass_context
def favorites(ctx, max_count, as_json, as_yaml, output_file, do_filter, full_text):
    # type: (Any, Optional[int], bool, bool, Optional[str], bool, bool) -> None
    """Fetch bookmarked (favorite) tweets."""
    _run_bookmarks_command(
        max_count,
        as_json,
        as_yaml,
        output_file,
        do_filter,
        compact=ctx.obj.get("compact", False),
        full_text=full_text,
    )


@cli.group(name="bookmarks", invoke_without_command=True)
@click.option("--max", "-n", "max_count", type=int, default=None, help="Max number of tweets to fetch.")
@click.option("--cursor", type=str, default=None, help="Pagination cursor to continue a previous bookmarks fetch.")
@structured_output_options
@click.option("--output", "-o", "output_file", type=str, default=None, help="Save tweets to JSON file.")
@click.option("--filter", "do_filter", is_flag=True, help="Enable score-based filtering.")
@click.option("--full-text", is_flag=True, help="Show full tweet text in table output.")
@click.pass_context
def bookmarks(ctx, max_count, cursor, as_json, as_yaml, output_file, do_filter, full_text):
    # type: (Any, Optional[int], Optional[str], bool, bool, Optional[str], bool, bool) -> None
    """Fetch bookmarked tweets, or manage bookmark folders."""
    if ctx.invoked_subcommand is None:
        _run_bookmarks_command(
            max_count,
            as_json,
            as_yaml,
            output_file,
            do_filter,
            compact=ctx.obj.get("compact", False),
            full_text=full_text,
            cursor=cursor,
        )


@bookmarks.command(name="folders")
@click.argument("folder_id", required=False, default=None)
@click.option("--max", "-n", "max_count", type=int, default=None, help="Max tweets to fetch from folder.")
@click.option("--since", type=str, default=None, help="Only show tweets after this date (YYYY-MM-DD).")
@structured_output_options
@click.option("--output", "-o", "output_file", type=str, default=None, help="Save tweets to JSON file.")
@click.option("--filter", "do_filter", is_flag=True, help="Enable score-based filtering.")
@click.option("--full-text", is_flag=True, help="Show full tweet text in table output.")
@click.pass_context
def bookmarks_folders(ctx, folder_id, max_count, since, as_json, as_yaml, output_file, do_filter, full_text):
    # type: (Any, Optional[str], Optional[int], Optional[str], bool, bool, Optional[str], bool, bool) -> None
    """List bookmark folders, or fetch tweets from a folder.

    \b
    Examples:
        twitter bookmarks folders              # list all folders
        twitter bookmarks folders <id>         # tweets in folder
        twitter bookmarks folders <id> -n 50   # max 50 tweets
        twitter bookmarks folders <id> --since 2026-01-01
    """
    compact = ctx.obj.get("compact", False)
    max_count = _inherit_option(ctx, "max_count", max_count)
    as_json = _inherit_flag(ctx, "as_json", as_json)
    as_yaml = _inherit_flag(ctx, "as_yaml", as_yaml)
    output_file = _inherit_option(ctx, "output_file", output_file)
    do_filter = _inherit_flag(ctx, "do_filter", do_filter)
    full_text = _inherit_flag(ctx, "full_text", full_text)

    if folder_id is None:
        _run_list_bookmark_folders(as_json, as_yaml, compact, output_file)
    else:
        _run_bookmark_folder_timeline(
            folder_id, max_count, since, as_json, as_yaml, output_file, do_filter, compact, full_text,
        )


def _run_list_bookmark_folders(as_json, as_yaml, compact, output_file=None):
    # type: (bool, bool, bool, Optional[str]) -> None
    config = load_config()
    rich_output = use_rich_output(as_json=as_json, as_yaml=as_yaml, compact=compact)

    def _run():
        client = _get_client(config)
        if rich_output:
            console.print("\U0001f4c2 Fetching bookmark folders...\n")
        folders = client.fetch_bookmark_folders()
        if rich_output:
            console.print("\u2705 Found %d bookmark folders\n" % len(folders))

        from .serialization import bookmark_folders_to_data
        data = bookmark_folders_to_data(folders)

        if output_file:
            import json as _json
            Path(output_file).write_text(_json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")
            if rich_output:
                console.print("💾 Saved to %s\n" % output_file)

        if compact:
            import json as _json
            click.echo(_json.dumps(data, ensure_ascii=False, indent=2))
            return

        if emit_structured(data, as_json=as_json, as_yaml=as_yaml):
            return

        # Rich table output
        from rich.table import Table
        table = Table(title="\U0001f4c2 Bookmark Folders \u2014 %d folders" % len(folders))
        table.add_column("ID", style="dim")
        table.add_column("Name", style="bold")
        for folder in folders:
            table.add_row(folder.id, folder.name)
        console.print(table)
        console.print()

    _run_guarded(_run)


def _parse_since_date(since_str):
    # type: (str) -> Any
    """Parse a YYYY-MM-DD date string into a datetime for filtering."""
    from datetime import datetime, timezone
    try:
        return datetime.strptime(since_str, "%Y-%m-%d").replace(tzinfo=timezone.utc)
    except ValueError:
        raise RuntimeError("Invalid --since date format. Use YYYY-MM-DD (e.g. 2026-01-15).")


def _filter_tweets_since(tweets, since_str):
    # type: (List[Tweet], str) -> List[Tweet]
    """Filter tweets to only those created after the given date."""
    from email.utils import parsedate_to_datetime
    cutoff = _parse_since_date(since_str)
    filtered = []
    for tweet in tweets:
        if not tweet.created_at:
            continue
        try:
            tweet_dt = parsedate_to_datetime(tweet.created_at)
            if tweet_dt >= cutoff:
                filtered.append(tweet)
        except (ValueError, TypeError):
            continue
    return filtered


def _run_bookmark_folder_timeline(folder_id, max_count, since, as_json, as_yaml, output_file, do_filter, compact, full_text=False):
    # type: (str, Optional[int], Optional[str], bool, bool, Optional[str], bool, bool, bool) -> None
    config = load_config()

    def _run():
        client = _get_client(config)

        def fetch_fn(count):
            tweets = client.fetch_bookmark_folder_timeline(folder_id, count)
            if since:
                tweets = _filter_tweets_since(tweets, since)
            return tweets

        _fetch_and_display(
            fetch_fn,
            "bookmark folder %s" % folder_id,
            "\U0001f4c2",
            max_count,
            as_json,
            as_yaml,
            output_file,
            do_filter,
            config,
            compact=compact,
            full_text=full_text,
        )

    _run_guarded(_run)


@cli.command()
@click.argument("screen_name")
@structured_output_options
def user(screen_name, as_json, as_yaml):
    # type: (str, bool, bool) -> None
    """View a user's profile. SCREEN_NAME is the @handle (without @)."""
    screen_name = screen_name.lstrip("@")
    config = load_config()
    try:
        rich_output = use_rich_output(as_json=as_json, as_yaml=as_yaml)
        client = _read_client(config, quiet=not rich_output)
        if rich_output:
            console.print("👤 Fetching user @%s..." % screen_name)
        profile = client.fetch_user(screen_name)
    except (TwitterError, RuntimeError) as exc:
        _exit_with_error(exc)

    if not emit_structured(user_profile_to_dict(profile), as_json=as_json, as_yaml=as_yaml):
        console.print()
        print_user_profile(profile, console)


@cli.command("user-posts")
@click.argument("screen_name")
@click.option("--max", "-n", "max_count", type=int, default=None, help="Max number of tweets to fetch.")
@structured_output_options
@click.option("--output", "-o", "output_file", type=str, default=None, help="Save tweets to JSON file.")
@click.option("--full-text", is_flag=True, help="Show full tweet text in table output.")
@click.pass_context
def user_posts(ctx, screen_name, max_count, as_json, as_yaml, output_file, full_text):
    # type: (Any, str, int, bool, bool, Optional[str], bool) -> None
    """List a user's tweets. SCREEN_NAME is the @handle (without @)."""
    screen_name = screen_name.lstrip("@")
    compact = ctx.obj.get("compact", False)
    config = load_config()
    def _run():
        rich_output = use_rich_output(as_json=as_json, as_yaml=as_yaml, compact=compact)
        client = _read_client(config, quiet=not rich_output)
        if rich_output:
            console.print("👤 Fetching @%s's profile..." % screen_name)
        profile = client.fetch_user(screen_name)
        _fetch_and_display(
            lambda count: client.fetch_user_tweets(profile.id, count),
            "@%s tweets" % screen_name, "📝", max_count, as_json, as_yaml, output_file, False, config,
            compact=compact, full_text=full_text,
        )
    _run_guarded(_run)


@cli.command()
@click.argument("query", default="")
@click.option(
    "--type",
    "-t",
    "product",
    type=click.Choice(SEARCH_PRODUCTS, case_sensitive=False),
    default="Top",
    help="Search tab: Top, Latest, Photos, or Videos.",
)
@click.option("--from", "from_user", type=str, default=None, help="Only tweets from this user.")
@click.option("--to", "to_user", type=str, default=None, help="Only tweets directed at this user.")
@click.option("--lang", type=str, default=None, help="Filter by language (ISO code, e.g. en, fr, ja).")
@click.option("--since", type=str, default=None, help="Tweets since date (YYYY-MM-DD).")
@click.option("--until", type=str, default=None, help="Tweets until date (YYYY-MM-DD).")
@click.option(
    "--has",
    type=click.Choice(SEARCH_HAS_CHOICES, case_sensitive=False),
    multiple=True,
    help="Require content type (links, images, videos, media). Repeatable.",
)
@click.option(
    "--exclude",
    type=click.Choice(SEARCH_EXCLUDE_CHOICES, case_sensitive=False),
    multiple=True,
    help="Exclude content type (retweets, replies, links). Repeatable.",
)
@click.option("--min-likes", type=click.IntRange(min=0), default=None, help="Minimum number of likes.")
@click.option("--min-retweets", type=click.IntRange(min=0), default=None, help="Minimum number of retweets.")
@click.option("--max", "-n", "max_count", type=int, default=None, help="Max number of tweets to fetch.")
@structured_output_options
@click.option("--output", "-o", "output_file", type=str, default=None, help="Save tweets to JSON file.")
@click.option("--filter", "do_filter", is_flag=True, help="Enable score-based filtering.")
@click.option("--full-text", is_flag=True, help="Show full tweet text in table output.")
@click.pass_context
def search(ctx, query, product, from_user, to_user, lang, since, until, has, exclude, min_likes, min_retweets, max_count, as_json, as_yaml, output_file, do_filter, full_text):
    # type: (Any, str, str, Optional[str], Optional[str], Optional[str], Optional[str], Optional[str], tuple, tuple, Optional[int], Optional[int], int, bool, bool, Optional[str], bool, bool) -> None
    """Search tweets by QUERY string with optional advanced filters.

    QUERY is the search keywords (optional when using advanced filters).

    Advanced search examples:

    \b
      twitter search "python" --from elonmusk
      twitter search "AI" --lang en --since 2026-01-01
      twitter search "rust" --has links --min-likes 100
      twitter search --from bbc --exclude retweets
    """
    from .search import build_search_query

    try:
        composed_query = build_search_query(
            query,
            from_user=from_user,
            to_user=to_user,
            lang=lang,
            since=since,
            until=until,
            has=list(has) if has else None,
            exclude=list(exclude) if exclude else None,
            min_likes=min_likes,
            min_retweets=min_retweets,
        )
    except ValueError as exc:
        raise click.UsageError(str(exc)) from exc
    if not composed_query:
        raise click.UsageError("Provide a QUERY or at least one advanced filter (e.g. --from, --lang).")

    compact = ctx.obj.get("compact", False)
    config = load_config()
    def _run():
        rich_output = use_rich_output(as_json=as_json, as_yaml=as_yaml, compact=compact)
        client = _get_client(config, quiet=not rich_output)
        _fetch_and_display(
            lambda count: client.fetch_search(composed_query, count, product),
            "'%s' (%s)" % (composed_query, product), "🔍", max_count, as_json, as_yaml, output_file, do_filter, config,
            compact=compact, full_text=full_text,
        )
    _run_guarded(_run)


@cli.command()
@click.argument("screen_name")
@click.option("--max", "-n", "max_count", type=int, default=None, help="Max number of tweets to fetch.")
@structured_output_options
@click.option("--output", "-o", "output_file", type=str, default=None, help="Save tweets to JSON file.")
@click.option("--filter", "do_filter", is_flag=True, help="Enable score-based filtering.")
@click.option("--full-text", is_flag=True, help="Show full tweet text in table output.")
@click.pass_context
def likes(ctx, screen_name, max_count, as_json, as_yaml, output_file, do_filter, full_text):
    # type: (Any, str, int, bool, bool, Optional[str], bool, bool) -> None
    """Show tweets liked by a user. SCREEN_NAME is the @handle (without @).

    NOTE: Twitter/X made all likes private since June 2024. You can only view
    your own likes. Querying another user's likes will return empty results.
    """
    screen_name = screen_name.lstrip("@")
    compact = ctx.obj.get("compact", False)
    config = load_config()
    def _run():
        rich_output = use_rich_output(as_json=as_json, as_yaml=as_yaml, compact=compact)
        client = _get_client(config, quiet=not rich_output)
        if rich_output:
            console.print("👤 Fetching @%s's profile..." % screen_name)
        profile = client.fetch_user(screen_name)

        # Warn if querying another user's likes (Twitter made likes private since June 2024)
        try:
            me = client.fetch_me()
            is_other_user = (
                (me.id != profile.id)
                if (me.id and profile.id)
                else (me.screen_name.lower() != profile.screen_name.lower())
            )
            if is_other_user:
                if rich_output:
                    console.print(
                        "\n[yellow]⚠️  Twitter/X made all likes private since June 2024. "
                        "You can only view your own likes. "
                        "Querying @%s's likes will likely return empty results.[/yellow]\n" % profile.screen_name
                    )
                else:
                    logger.warning(
                        "Twitter/X made likes private (June 2024). "
                        "Only your own likes are visible. @%s's likes will likely be empty.",
                        profile.screen_name,
                    )
        except Exception:
            pass  # Don't block the command if whoami fails

        _fetch_and_display(
            lambda count: client.fetch_user_likes(profile.id, count),
            "@%s likes" % screen_name, "❤️", max_count, as_json, as_yaml, output_file, do_filter, config,
            compact=compact, full_text=full_text,
        )
    _run_guarded(_run)


@cli.command()
@click.argument("tweet_id")
@click.option("--max", "-n", "max_count", type=int, default=None, help="Max replies to fetch.")
@click.option("--cursor", type=str, default=None, help="Pagination cursor for continuing a thread fetch.")
@click.option("--full-text", is_flag=True, help="Show full reply text in table output.")
@structured_output_options
@click.pass_context
def tweet(ctx, tweet_id, max_count, cursor, full_text, as_json, as_yaml):
    # type: (Any, str, Optional[int], Optional[str], bool, bool, bool) -> None
    """View a tweet and its replies. TWEET_ID is the numeric tweet ID or full URL."""
    compact = ctx.obj.get("compact", False)
    tweet_id = _normalize_tweet_id(tweet_id)
    config = load_config()
    rich_output = use_rich_output(as_json=as_json, as_yaml=as_yaml, compact=compact)
    next_cursor = None  # type: Optional[str]
    try:
        client = _get_client(config, quiet=not rich_output)
        if rich_output:
            console.print("🐦 Fetching tweet %s...\n" % tweet_id)
        start = time.time()
        fetch_count = _resolve_configured_count(config, max_count)
        try:
            result = client.fetch_tweet_detail(
                tweet_id, fetch_count, cursor=cursor, return_cursor=True
            )
        except TypeError:
            result = (client.fetch_tweet_detail(tweet_id, fetch_count), None)
        if isinstance(result, tuple) and len(result) == 2:
            tweets, next_cursor = result
        else:
            tweets, next_cursor = result, None
        elapsed = time.time() - start
        if rich_output:
            console.print("✅ Fetched %d tweets in %.1fs\n" % (len(tweets), elapsed))
    except (TwitterError, RuntimeError) as exc:
        _exit_with_error(exc)

    _emit_tweet_detail(
        tweets, compact=compact, as_json=as_json, as_yaml=as_yaml, full_text=full_text, next_cursor=next_cursor
    )


def _emit_tweet_detail(tweets, compact, as_json, as_yaml, full_text, next_cursor=None):
    # type: (list, bool, bool, bool, bool, Optional[str]) -> None
    """Render tweet detail + replies in the requested output format."""
    if compact:
        click.echo(tweets_to_compact_json(tweets))
        return

    if _emit_timeline_structured(tweets, next_cursor, as_json=as_json, as_yaml=as_yaml):
        return

    if tweets:
        print_tweet_detail(tweets[0], console)
        if len(tweets) > 1:
            console.print("\n💬 Replies:")
            print_tweet_table(tweets[1:], console, title="💬 Replies — %d" % (len(tweets) - 1), full_text=full_text)
    console.print()


def _print_show_hint():
    # type: () -> None
    """Print a hint about the `show` command."""
    console.print("[dim]💡 Use `twitter show <N>` to view tweet #N from this list.[/dim]")


@cli.command()
@click.argument("index", type=click.IntRange(1))
@click.option("--max", "-n", "max_count", type=int, default=None, help="Max replies to fetch.")
@click.option("--full-text", is_flag=True, help="Show full reply text in table output.")
@click.option("--output", "-o", "output_file", type=str, default=None, help="Save tweet detail as JSON to file.")
@structured_output_options
@click.pass_context
def show(ctx, index, max_count, full_text, output_file, as_json, as_yaml):
    # type: (Any, int, Optional[int], bool, Optional[str], bool, bool) -> None
    """View tweet #INDEX from the last feed/search results."""
    compact = ctx.obj.get("compact", False)

    tweet_id, cache_size = resolve_cached_tweet(index)
    if tweet_id is None:
        if cache_size == 0:
            raise click.UsageError(
                "No cached results found. Run `twitter feed`, `twitter search`, "
                "`twitter bookmarks`, or another list command first."
            )
        raise click.UsageError(
            "Index %d is out of range (cache has %d tweets)." % (index, cache_size)
        )

    config = load_config()
    rich_output = use_rich_output(as_json=as_json, as_yaml=as_yaml, compact=compact)
    try:
        client = _get_client(config, quiet=not rich_output)
        if rich_output:
            console.print("🐦 Fetching tweet #%d (id: %s)...\n" % (index, tweet_id))
        start = time.time()
        tweets = client.fetch_tweet_detail(tweet_id, _resolve_configured_count(config, max_count))
        elapsed = time.time() - start
        if rich_output:
            console.print("✅ Fetched %d tweets in %.1fs\n" % (len(tweets), elapsed))
    except (TwitterError, RuntimeError) as exc:
        _exit_with_error(exc)

    if output_file:
        Path(output_file).write_text(tweets_to_json(tweets), encoding="utf-8")
        if rich_output:
            console.print("💾 Saved to %s\n" % output_file)

    _emit_tweet_detail(tweets, compact=compact, as_json=as_json, as_yaml=as_yaml, full_text=full_text)


@cli.command()
@click.argument("tweet_id")
@structured_output_options
@click.option("--markdown", "-m", "as_markdown", is_flag=True, help="Output article as Markdown.")
@click.option("--output", "-o", "output_file", type=str, default=None, help="Save article Markdown to file.")
@click.pass_context
def article(ctx, tweet_id, as_json, as_yaml, as_markdown, output_file):
    # type: (Any, str, bool, bool, bool, Optional[str]) -> None
    """Fetch a Twitter Article. TWEET_ID is the numeric tweet ID or full URL."""
    compact = ctx.obj.get("compact", False)
    if compact:
        raise click.UsageError("`twitter article` does not support --compact. Use --markdown or --output.")
    if as_markdown and (as_json or as_yaml):
        raise click.UsageError("Use only one of --markdown, --json, or --yaml.")

    tweet_id = _normalize_tweet_id(tweet_id)
    config = load_config()
    mode = _structured_mode(as_json=as_json, as_yaml=as_yaml)
    rich_output = (mode is None) and not as_markdown
    try:
        client = _get_client(config, quiet=not rich_output)
        if rich_output:
            console.print("📰 Fetching article %s...\n" % tweet_id)
        start = time.time()
        article_tweet = client.fetch_article(tweet_id)
        elapsed = time.time() - start
        if rich_output:
            console.print("✅ Fetched article in %.1fs\n" % elapsed)
    except (TwitterError, RuntimeError) as exc:
        _exit_with_error(exc)

    article_data = tweet_to_dict(article_tweet)
    markdown = article_to_markdown(article_tweet)
    if output_file:
        if as_markdown or mode is None:
            rendered_output = markdown
        elif mode == "json":
            rendered_output = json.dumps(article_data, ensure_ascii=False, indent=2)
        else:
            rendered_output = yaml.safe_dump(
                article_data,
                allow_unicode=True,
                sort_keys=False,
                default_flow_style=False,
            )
        Path(output_file).write_text(rendered_output, encoding="utf-8")
        if rich_output:
            console.print("💾 Saved article output to %s\n" % output_file)

    if as_markdown:
        click.echo(markdown, nl=False)
        return
    if emit_structured(article_data, as_json=as_json, as_yaml=as_yaml):
        return

    print_article(article_tweet, console)
    console.print()


@cli.command(name="article-publish")
@click.argument("markdown_file", type=click.Path(exists=True, dir_okay=False))
@click.option("--title", "-t", required=True, help="Article title.")
@click.option("--draft", is_flag=True, help="Create a draft without publishing.")
@structured_output_options
def article_publish(markdown_file, title, draft, as_json, as_yaml):
    # type: (str, str, bool, bool, bool) -> None
    """Publish an X Article from a Markdown file."""
    mode = _structured_mode(as_json=as_json, as_yaml=as_yaml)
    clean_title = title.strip()
    if not clean_title:
        _handle_structured_runtime_error(
            InvalidInputError("Article --title must not be empty."),
            mode=mode,
            details={"action": "article_publish", "draft": draft},
        )
        return

    try:
        markdown = Path(markdown_file).read_text(encoding="utf-8")
    except (OSError, UnicodeDecodeError) as exc:
        _handle_structured_runtime_error(
            InvalidInputError("Failed to read UTF-8 Markdown file %s: %s" % (markdown_file, exc)),
            mode=mode,
            details={"action": "article_publish", "title": clean_title, "draft": draft},
        )
        return

    if not markdown.strip():
        _handle_structured_runtime_error(
            InvalidInputError("Markdown file %s is empty." % markdown_file),
            mode=mode,
            details={"action": "article_publish", "title": clean_title, "draft": draft},
        )
        return

    content_state = article_markdown_to_content_state(markdown)

    def operation(client: TwitterClient) -> WritePayload:
        result = client.create_article(clean_title, content_state, publish=not draft)
        return {
            "success": True,
            "action": "article_publish",
            "id": result["id"],
            "title": result["title"],
            "url": result["url"],
            "published": result["published"],
        }

    action = "Creating article draft" if draft else "Publishing article"
    payload = _run_write_command(
        as_json=as_json,
        as_yaml=as_yaml,
        operation=operation,
        progress_lines=["📝 %s..." % action],
        success_lines=["[green]✅ Article %s![/green]" % ("draft created" if draft else "published")],
        error_details={"action": "article_publish", "title": clean_title, "draft": draft},
    )
    if payload and not mode:
        console.print("🔗 %s" % payload["url"])


@cli.command(name="list")
@click.argument("list_id")
@click.option("--max", "-n", "max_count", type=int, default=None, help="Max tweets to fetch.")
@click.option("--cursor", type=str, default=None, help="Pagination cursor for continuing a previous list request.")
@structured_output_options
@click.option("--filter", "do_filter", is_flag=True, help="Enable score-based filtering.")
@click.option("--full-text", is_flag=True, help="Show full tweet text in table output.")
@click.pass_context
def list_timeline(ctx, list_id, max_count, cursor, as_json, as_yaml, do_filter, full_text):
    # type: (Any, str, int, Optional[str], bool, bool, bool, bool) -> None
    """Fetch tweets from a Twitter List. LIST_ID is the numeric list ID."""
    compact = ctx.obj.get("compact", False)
    config = load_config()
    rich_output = use_rich_output(as_json=as_json, as_yaml=as_yaml, compact=compact)

    def _run():
        client = _get_client(config)
        try:
            fetch_count = _resolve_configured_count(config, max_count)
            if rich_output:
                console.print("📋 Fetching list %s (%d tweets)...\n" % (list_id, fetch_count))
            start = time.time()
            tweets, next_cursor = client.fetch_list_timeline(
                list_id,
                fetch_count,
                cursor=cursor,
                return_cursor=True,
            )
            elapsed = time.time() - start
            if rich_output:
                console.print("✅ Fetched %d list %s in %.1fs\n" % (len(tweets), list_id, elapsed))
        except (TwitterError, RuntimeError) as exc:
            _exit_with_error(exc)

        filtered = _apply_filter(tweets, do_filter, config, rich_output=rich_output)

        if compact:
            click.echo(tweets_to_compact_json(filtered))
            return

        save_tweet_cache(filtered)

        if _emit_timeline_structured(filtered, next_cursor, as_json=as_json, as_yaml=as_yaml):
            return

        print_tweet_table(
            filtered,
            console,
            title="📋 list %s — %d tweets" % (list_id, len(filtered)),
            full_text=full_text,
        )
        _print_show_hint()
        console.print()

    _run_guarded(_run)


def _fetch_and_display_users(
    screen_name: str,
    fetch_fn_name: str,
    label: str,
    max_count: Optional[int],
    as_json: bool,
    as_yaml: bool,
) -> None:
    """Shared fetch-and-display logic for followers/following commands."""
    screen_name = screen_name.lstrip("@")
    config = load_config()
    try:
        rich_output = use_rich_output(as_json=as_json, as_yaml=as_yaml)
        client = _get_client(config, quiet=not rich_output)
        if rich_output:
            console.print("👤 Fetching @%s's profile..." % screen_name)
        profile = client.fetch_user(screen_name)
        fetch_count = _resolve_configured_count(config, max_count)
        if rich_output:
            console.print("👥 Fetching %s (%d)...\n" % (label, fetch_count))
        start = time.time()
        users = getattr(client, fetch_fn_name)(profile.id, fetch_count)
        elapsed = time.time() - start
        if rich_output:
            console.print("✅ Fetched %d %s in %.1fs\n" % (len(users), label, elapsed))
    except (TwitterError, RuntimeError) as exc:
        _exit_with_error(exc)

    if emit_structured(users_to_data(users), as_json=as_json, as_yaml=as_yaml):
        return

    print_user_table(users, console, title="👥 @%s %s — %d" % (screen_name, label, len(users)))
    console.print()


@cli.command()
@click.argument("screen_name")
@click.option("--max", "-n", "max_count", type=int, default=None, help="Max users to fetch.")
@structured_output_options
def followers(screen_name, max_count, as_json, as_yaml):
    # type: (str, int, bool, bool) -> None
    """List followers of a user. SCREEN_NAME is the @handle (without @)."""
    _fetch_and_display_users(screen_name, "fetch_followers", "followers", max_count, as_json, as_yaml)


@cli.command()
@click.argument("screen_name")
@click.option("--max", "-n", "max_count", type=int, default=None, help="Max users to fetch.")
@structured_output_options
def following(screen_name, max_count, as_json, as_yaml):
    # type: (str, int, bool, bool) -> None
    """List accounts a user is following. SCREEN_NAME is the @handle (without @)."""
    _fetch_and_display_users(screen_name, "fetch_following", "following", max_count, as_json, as_yaml)


# ── Write commands ──────────────────────────────────────────────────────

_MAX_IMAGES = 4  # Twitter allows up to 4 images per tweet
_MAX_VIDEOS = 1  # X allows 1 video per tweet (or up to 4 images, not both)
_ALLOWED_IMAGE_MIMES = {"image/jpeg", "image/png", "image/gif", "image/webp"}
_ALLOWED_VIDEO_MIMES = {"video/mp4", "video/quicktime", "video/webm"}


def _validate_media_paths(image_paths, video_paths):
    # type: (tuple, tuple) -> None
    """Validate media counts, non-mixing, and MIME class before authenticating."""
    if len(image_paths) > _MAX_IMAGES:
        raise click.UsageError("Too many images: max %d, got %d" % (_MAX_IMAGES, len(image_paths)))
    if len(video_paths) > _MAX_VIDEOS:
        raise click.UsageError(
            "Too many videos: max %d, got %d (X allows 1 video per tweet)" % (_MAX_VIDEOS, len(video_paths))
        )
    if image_paths and video_paths:
        raise click.UsageError("Attach images OR a video, not both (X allows one media type per tweet)")
    for path in image_paths:
        mime = mimetypes.guess_type(path)[0] or ""
        if mime not in _ALLOWED_IMAGE_MIMES:
            raise click.UsageError(
                "Unsupported image format for --image %s: %s (supported: jpeg, png, gif, webp)"
                % (path, mime or "unknown")
            )
    for path in video_paths:
        mime = mimetypes.guess_type(path)[0] or ""
        if mime not in _ALLOWED_VIDEO_MIMES:
            raise click.UsageError(
                "Unsupported video format for --video %s: %s (supported: mp4, mov, webm)"
                % (path, mime or "unknown")
            )


def _upload_images(client, image_paths, video_paths=None, rich_output=True):
    # type: (TwitterClient, tuple, Optional[tuple], bool) -> list
    """Upload images or a video and return list of media_id strings."""
    image_paths = tuple(image_paths or ())
    video_paths = tuple(video_paths or ())
    if not image_paths and not video_paths:
        return []
    _validate_media_paths(image_paths, video_paths)
    media_ids = []
    total = len(image_paths) + len(video_paths)
    for i, path in enumerate(image_paths, 1):
        if rich_output:
            console.print("📤 Uploading image %d/%d: %s" % (i, total, path))
        media_ids.append(client.upload_media(path))
    for i, path in enumerate(video_paths, 1):
        if rich_output:
            console.print("🎥 Uploading video %d/%d: %s" % (i, total, path))
        media_ids.append(client.upload_media(path))
    return media_ids


def _normalize_tweet_id_guarded(tweet_id, *, mode, details):
    # type: (str, StructuredMode, Dict[str, Any]) -> Optional[str]
    """Normalize a tweet ID/URL, emitting structured errors on invalid input."""
    try:
        return _normalize_tweet_id(tweet_id)
    except (TwitterError, RuntimeError) as exc:
        _handle_structured_runtime_error(exc, mode=mode, details=details)
        return None


def _write_action(emoji, action_desc, client_method, tweet_id, as_json=False, as_yaml=False):
    # type: (str, str, str, str, bool, bool) -> None
    """Generic write action helper to reduce CLI command boilerplate.

    Emits structured JSON/YAML when piped or when OUTPUT env is set.
    """
    action_name = action_desc.lower().replace(" ", "_")
    mode = _structured_mode(as_json=as_json, as_yaml=as_yaml)
    normalized_id = _normalize_tweet_id_guarded(
        tweet_id,
        mode=mode,
        details={"action": action_name, "id": tweet_id},
    )
    if normalized_id is None:
        return

    def operation(client: TwitterClient) -> WritePayload:
        getattr(client, client_method)(normalized_id)
        return {"success": True, "action": action_name, "id": normalized_id}

    _run_write_command(
        as_json=as_json,
        as_yaml=as_yaml,
        operation=operation,
        progress_lines=["%s %s %s..." % (emoji, action_desc, normalized_id)],
        success_lines=["[green]✅ Done.[/green]"],
        error_details={"action": action_name, "id": normalized_id},
    )


@cli.command()
@click.argument("text")
@click.option("--reply-to", "-r", default=None, help="Reply to this tweet ID.")
@click.option("--image", "-i", "images", multiple=True, type=click.Path(exists=True, dir_okay=False), help="Attach image (up to 4). Repeatable.")
@click.option("--video", "-V", "videos", multiple=True, type=click.Path(exists=True, dir_okay=False), help="Attach video (max 1; mp4/mov/webm up to 512 MB).")
@structured_output_options
def post(text, reply_to, images, videos, as_json, as_yaml):
    # type: (str, Optional[str], tuple, tuple, bool, bool) -> None
    """Post a new tweet. TEXT is the tweet content.

    Attach images with --image / -i (up to 4), or one video with --video / -V:

    \b
      twitter post "Hello!" --image photo.jpg
      twitter post "Gallery" -i a.png -i b.png -i c.jpg
      twitter post "Clip:" --video clip.mp4
    """
    _validate_media_paths(images, videos)
    mode = _structured_mode(as_json=as_json, as_yaml=as_yaml)
    normalized_reply_to = None
    if reply_to:
        normalized_reply_to = _normalize_tweet_id_guarded(
            reply_to, mode=mode, details={"action": "post", "replyTo": reply_to}
        )
        if normalized_reply_to is None:
            return
    action = "Replying to %s" % normalized_reply_to if normalized_reply_to else "Posting tweet"
    rich_output = not mode

    def operation(client: TwitterClient) -> WritePayload:
        media_ids = _upload_images(client, images, video_paths=videos, rich_output=rich_output)
        tweet_id = client.create_tweet(text, reply_to_id=normalized_reply_to, media_ids=media_ids or None)
        return {"success": True, "action": "post", "id": tweet_id, "url": "https://x.com/i/status/%s" % tweet_id}

    payload = _run_write_command(
        as_json=as_json,
        as_yaml=as_yaml,
        operation=operation,
        progress_lines=["✏️  %s..." % action],
        success_lines=["[green]✅ Tweet posted![/green]"],
        error_details={"action": "post", "replyTo": normalized_reply_to},
    )
    if payload and not mode:
        console.print("🔗 %s" % payload["url"])


@cli.command(name="reply")
@click.argument("tweet_id")
@click.argument("text")
@click.option("--image", "-i", "images", multiple=True, type=click.Path(exists=True, dir_okay=False), help="Attach image (up to 4). Repeatable.")
@click.option("--video", "-V", "videos", multiple=True, type=click.Path(exists=True, dir_okay=False), help="Attach video (max 1; mp4/mov/webm up to 512 MB).")
@structured_output_options
def reply_tweet(tweet_id, text, images, videos, as_json, as_yaml):
    # type: (str, str, tuple, tuple, bool, bool) -> None
    """Reply to a tweet. TWEET_ID is the tweet to reply to, TEXT is the reply content."""
    _validate_media_paths(images, videos)
    mode = _structured_mode(as_json=as_json, as_yaml=as_yaml)
    normalized_id = _normalize_tweet_id_guarded(
        tweet_id, mode=mode, details={"action": "reply", "replyTo": tweet_id}
    )
    if normalized_id is None:
        return
    rich_output = not mode

    def operation(client: TwitterClient) -> WritePayload:
        media_ids = _upload_images(client, images, video_paths=videos, rich_output=rich_output)
        new_id = client.create_tweet(text, reply_to_id=normalized_id, media_ids=media_ids or None)
        return {
            "success": True,
            "action": "reply",
            "id": new_id,
            "replyTo": normalized_id,
            "url": "https://x.com/i/status/%s" % new_id,
        }

    payload = _run_write_command(
        as_json=as_json,
        as_yaml=as_yaml,
        operation=operation,
        progress_lines=["💬 Replying to %s..." % normalized_id],
        success_lines=["[green]✅ Reply posted![/green]"],
        error_details={"action": "reply", "replyTo": normalized_id},
    )
    if payload and not mode:
        console.print("🔗 %s" % payload["url"])


@cli.command(name="quote")
@click.argument("tweet_id")
@click.argument("text")
@click.option("--image", "-i", "images", multiple=True, type=click.Path(exists=True, dir_okay=False), help="Attach image (up to 4). Repeatable.")
@click.option("--video", "-V", "videos", multiple=True, type=click.Path(exists=True, dir_okay=False), help="Attach video (max 1; mp4/mov/webm up to 512 MB).")
@structured_output_options
def quote_tweet(tweet_id, text, images, videos, as_json, as_yaml):
    # type: (str, str, tuple, tuple, bool, bool) -> None
    """Quote-tweet a tweet. TWEET_ID is the tweet to quote, TEXT is the commentary."""
    _validate_media_paths(images, videos)
    mode = _structured_mode(as_json=as_json, as_yaml=as_yaml)
    normalized_id = _normalize_tweet_id_guarded(
        tweet_id, mode=mode, details={"action": "quote", "quotedId": tweet_id}
    )
    if normalized_id is None:
        return
    rich_output = not mode

    def operation(client: TwitterClient) -> WritePayload:
        media_ids = _upload_images(client, images, video_paths=videos, rich_output=rich_output)
        new_id = client.quote_tweet(normalized_id, text, media_ids=media_ids or None)
        return {
            "success": True,
            "action": "quote",
            "id": new_id,
            "quotedId": normalized_id,
            "url": "https://x.com/i/status/%s" % new_id,
        }

    payload = _run_write_command(
        as_json=as_json,
        as_yaml=as_yaml,
        operation=operation,
        progress_lines=["🔄 Quoting tweet %s..." % normalized_id],
        success_lines=["[green]✅ Quote tweet posted![/green]"],
        error_details={"action": "quote", "quotedId": normalized_id},
    )
    if payload and not mode:
        console.print("🔗 %s" % payload["url"])


@cli.command()
@click.option("--browser", is_flag=True, help="Open X in the system browser and verify on return.")
@click.option("--qrcode", is_flag=True, hidden=True)
@click.option("--oauth", is_flag=True, help="Use the official read-only X API (may incur API fees).")
@click.option("--client-id", envvar="TWITTER_CLIENT_ID", help="Public Native App ID for --oauth.")
@click.option("--port", type=click.IntRange(1024, 65535), help="OAuth callback port (default 8765).")
@click.option("--timeout", type=click.IntRange(1, 900), help="OAuth wait in seconds (default 180).")
@structured_output_options
def login(
    browser: bool, qrcode: bool, oauth: bool, client_id: str | None,
    port: int | None, timeout: int | None, as_json: bool, as_yaml: bool,
) -> None:
    """Verify web login, or explicitly select X's read-only OAuth API."""
    mode = _structured_mode(as_json=as_json, as_yaml=as_yaml)
    try:
        if qrcode:
            raise InvalidInputError("X has no native CLI QR flow. Use twitter login --browser.")
        if browser and oauth:
            raise InvalidInputError("Choose either --browser or --oauth.")
        if oauth:
            if not client_id:
                raise InvalidInputError("Set TWITTER_CLIENT_ID to your X Native App's Client ID.")
            if not mode:
                console.print("Authorize read access on X. X API charges may apply.")
            profile = sign_in.oauth_login(client_id, port or DEFAULT_PORT, timeout or 180)
            method = "oauth"
        else:
            client_opt = click.get_current_context().get_parameter_source("client_id")
            if port or timeout or client_opt == click.core.ParameterSource.COMMANDLINE:
                raise InvalidInputError("--client-id, --port and --timeout require --oauth.")
            has_env = bool(load_from_env())
            method = "environment" if has_env else "browser"

            def fetch_me() -> UserProfile:
                return _web_client(load_config(), quiet=True).fetch_me()

            try:
                profile = sign_in.web_login(fetch_me, open_browser=browser, has_env=has_env)
            except AuthenticationError:
                if browser or has_env or not sys.stdin.isatty():
                    raise
                profile = sign_in.web_login(fetch_me, open_browser=True, has_env=False)
    except (click.Abort, KeyboardInterrupt):
        _exit_with_error(AuthenticationError("Login cancelled."))
        return
    except TwitterError as exc:
        _exit_with_error(exc)
        return

    data = {"authenticated": True, "method": method, "user": _agent_user_profile(profile)}
    if not emit_structured(data, as_json=as_json, as_yaml=as_yaml):
        click.echo(f"Signed in as @{profile.screen_name} ({method}).", err=True)


@cli.command()
@structured_output_options
def logout(as_json: bool, as_yaml: bool) -> None:
    """Disconnect this CLI locally. Leave browser accounts and environment intact."""
    _structured_mode(as_json=as_json, as_yaml=as_yaml)
    _run_guarded(sign_in.logout)
    if not emit_structured({"logged_out": True}, as_json=as_json, as_yaml=as_yaml):
        click.echo("CLI signed out. Browser and X app permissions are unchanged.", err=True)


@cli.command(name="status")
@structured_output_options
def status(as_json, as_yaml):
    # type: (bool, bool) -> None
    """Check whether the current Twitter/X session is authenticated."""
    config = load_config()
    try:
        rich_output = use_rich_output(as_json=as_json, as_yaml=as_yaml)
        client = _read_client(config, quiet=not rich_output)
        profile = client.fetch_me()
    except (TwitterError, RuntimeError) as exc:
        payload = error_payload(_error_code_from_exc(exc), str(exc))
        if emit_structured(payload, as_json=as_json, as_yaml=as_yaml):
            sys.exit(1)
        _exit_with_error(exc)
        return

    payload = success_payload({"authenticated": True, "user": _agent_user_profile(profile)})
    if emit_structured(payload, as_json=as_json, as_yaml=as_yaml):
        return

    console.print("[green]✅ Authenticated.[/green]")
    console.print("👤 @%s" % profile.screen_name)


@cli.command(name="whoami")
@structured_output_options
def whoami(as_json, as_yaml):
    # type: (bool, bool) -> None
    """Show the currently authenticated user's profile."""
    config = load_config()
    try:
        rich_output = use_rich_output(as_json=as_json, as_yaml=as_yaml)
        client = _read_client(config, quiet=not rich_output)
        if rich_output:
            console.print("👤 Fetching current user...")
        profile = client.fetch_me()
    except (TwitterError, RuntimeError) as exc:
        if emit_structured(error_payload(_error_code_from_exc(exc), str(exc)), as_json=as_json, as_yaml=as_yaml):
            raise SystemExit(1) from None
        _exit_with_error(exc)

    if not emit_structured(success_payload({"user": _agent_user_profile(profile)}), as_json=as_json, as_yaml=as_yaml):
        console.print()
        print_user_profile(profile, console)


@cli.command(name="follow")
@click.argument("screen_name")
@structured_output_options
def follow_user(screen_name, as_json, as_yaml):
    # type: (str, bool, bool) -> None
    """Follow a user. SCREEN_NAME is the @handle (without @)."""
    screen_name = screen_name.lstrip("@")

    def operation(client: TwitterClient) -> WritePayload:
        user_id = client.resolve_user_id(screen_name)
        client.follow_user(user_id)
        return {"success": True, "action": "follow", "screenName": screen_name, "userId": user_id}

    _run_write_command(
        as_json=as_json,
        as_yaml=as_yaml,
        operation=operation,
        progress_lines=["👤 Looking up @%s..." % screen_name, "➕ Following @%s..." % screen_name],
        success_lines=["[green]✅ Now following @%s[/green]" % screen_name],
        error_details={"action": "follow", "screenName": screen_name},
    )


@cli.command(name="unfollow")
@click.argument("screen_name")
@structured_output_options
def unfollow_user(screen_name, as_json, as_yaml):
    # type: (str, bool, bool) -> None
    """Unfollow a user. SCREEN_NAME is the @handle (without @)."""
    screen_name = screen_name.lstrip("@")

    def operation(client: TwitterClient) -> WritePayload:
        user_id = client.resolve_user_id(screen_name)
        client.unfollow_user(user_id)
        return {"success": True, "action": "unfollow", "screenName": screen_name, "userId": user_id}

    _run_write_command(
        as_json=as_json,
        as_yaml=as_yaml,
        operation=operation,
        progress_lines=["👤 Looking up @%s..." % screen_name, "➖ Unfollowing @%s..." % screen_name],
        success_lines=["[green]✅ Unfollowed @%s[/green]" % screen_name],
        error_details={"action": "unfollow", "screenName": screen_name},
    )


@cli.command(name="delete")
@click.argument("tweet_id")
@click.confirmation_option(prompt="Are you sure you want to delete this tweet?")
@structured_output_options
def delete_tweet(tweet_id, as_json, as_yaml):
    # type: (str, bool, bool) -> None
    """Delete a tweet. TWEET_ID is the numeric tweet ID."""
    _write_action("🗑️", "Deleting tweet", "delete_tweet", tweet_id, as_json=as_json, as_yaml=as_yaml)


@cli.command()
@click.argument("tweet_id")
@structured_output_options
def like(tweet_id, as_json, as_yaml):
    # type: (str, bool, bool) -> None
    """Like a tweet. TWEET_ID is the numeric tweet ID."""
    _write_action("❤️", "Liking tweet", "like_tweet", tweet_id, as_json=as_json, as_yaml=as_yaml)


@cli.command()
@click.argument("tweet_id")
@structured_output_options
def unlike(tweet_id, as_json, as_yaml):
    # type: (str, bool, bool) -> None
    """Unlike a tweet. TWEET_ID is the numeric tweet ID."""
    _write_action("💔", "Unliking tweet", "unlike_tweet", tweet_id, as_json=as_json, as_yaml=as_yaml)


@cli.command()
@click.argument("tweet_id")
@structured_output_options
def retweet(tweet_id, as_json, as_yaml):
    # type: (str, bool, bool) -> None
    """Retweet a tweet. TWEET_ID is the numeric tweet ID."""
    _write_action("🔄", "Retweeting", "retweet", tweet_id, as_json=as_json, as_yaml=as_yaml)


@cli.command()
@click.argument("tweet_id")
@structured_output_options
def unretweet(tweet_id, as_json, as_yaml):
    # type: (str, bool, bool) -> None
    """Undo a retweet. TWEET_ID is the numeric tweet ID."""
    _write_action("🔄", "Undoing retweet", "unretweet", tweet_id, as_json=as_json, as_yaml=as_yaml)


@cli.command()
@click.argument("tweet_id")
@structured_output_options
def favorite(tweet_id, as_json, as_yaml):
    # type: (str, bool, bool) -> None
    """Bookmark (favorite) a tweet. TWEET_ID is the numeric tweet ID."""
    _write_action("🔖", "Bookmarking tweet", "bookmark_tweet", tweet_id, as_json=as_json, as_yaml=as_yaml)


@cli.command()
@click.argument("tweet_id")
@structured_output_options
def bookmark(tweet_id, as_json, as_yaml):
    # type: (str, bool, bool) -> None
    """Bookmark a tweet. TWEET_ID is the numeric tweet ID."""
    _write_action("🔖", "Bookmarking tweet", "bookmark_tweet", tweet_id, as_json=as_json, as_yaml=as_yaml)


@cli.command()
@click.argument("tweet_id")
@structured_output_options
def unfavorite(tweet_id, as_json, as_yaml):
    # type: (str, bool, bool) -> None
    """Remove a tweet from bookmarks (unfavorite). TWEET_ID is the numeric tweet ID."""
    _write_action("🔖", "Removing bookmark", "unbookmark_tweet", tweet_id, as_json=as_json, as_yaml=as_yaml)


@cli.command()
@click.argument("tweet_id")
@structured_output_options
def unbookmark(tweet_id, as_json, as_yaml):
    # type: (str, bool, bool) -> None
    """Remove a tweet from bookmarks. TWEET_ID is the numeric tweet ID."""
    _write_action("🔖", "Removing bookmark", "unbookmark_tweet", tweet_id, as_json=as_json, as_yaml=as_yaml)




@cli.command(name="news")
@click.option("--max", "-n", "max_count", type=click.IntRange(min=1), default=20, show_default=True, help="Max stories to return.")
@structured_output_options
def news(max_count, as_json, as_yaml):
    # type: (int, bool, bool) -> None
    """Fetch personalized stories from Explore > News."""
    config = load_config()

    def _run():
        rich_output = use_rich_output(as_json=as_json, as_yaml=as_yaml)
        client = _get_client(config, quiet=not rich_output)
        if rich_output:
            console.print("🗞️ Fetching Explore > News stories...\n")
        stories = client.fetch_explore_news(count=max_count)

        if emit_structured(stories, as_json=as_json, as_yaml=as_yaml):
            return

        _print_news_table(stories, title="🗞️ Explore News — %d stories" % len(stories))

    _run_guarded(_run)


@cli.command(name="completion")
@click.argument("shell", type=click.Choice(sorted(_COMPLETION_SHELLS)))
def completion(shell):
    # type: (str) -> None
    """Print a shell completion script for SHELL.

    \b
    bash:  twitter completion bash >> ~/.bashrc
    zsh:   twitter completion zsh  > "${fpath[1]}/_twitter"
    fish:  twitter completion fish > ~/.config/fish/completions/twitter.fish
    """
    completion_cls = get_completion_class(shell)
    if completion_cls is None:  # pragma: no cover - guarded by Choice
        raise click.ClickException("Shell completion is not supported for %r" % shell)
    click.echo(completion_cls(cli, {}, "twitter", "_TWITTER_COMPLETE").source())


@cli.command(name="doctor")
@click.option("--refresh", is_flag=True, help="Refresh cached GraphQL query IDs from live sources.")
@structured_output_options
def doctor(refresh, as_json, as_yaml):
    # type: (bool, bool, bool) -> None
    """Run local diagnostics for dependencies, config, auth presence, and caches.

    Never prints raw cookies or secrets.
    """
    checks = []  # type: List[Dict[str, Any]]

    # 1. Dependency versions
    try:
        import curl_cffi
        curl_ver = getattr(curl_cffi, "__version__", "unknown")
    except Exception:
        curl_ver = "missing"
    try:
        from importlib.metadata import version as _pkg_version
        xct_ver = _pkg_version("xclienttransaction")
    except Exception:
        xct_ver = "missing"
    deps_ok = curl_ver != "missing" and xct_ver != "missing"
    checks.append({
        "category": "deps",
        "status": "pass" if deps_ok else "error",
        "message": "curl_cffi=%s, xclienttransaction=%s" % (curl_ver, xct_ver),
    })

    # 2. Config resolution
    resolved_cfg = _resolve_config_path(None)
    checks.append({
        "category": "config",
        "status": "pass",
        "message": str(resolved_cfg) if resolved_cfg else "built-in defaults",
    })

    # 3. Auth presence (metadata only — never reveal cookie values)
    try:
        official = sign_in.active_reader()
    except TwitterError as exc:
        checks.append({"category": "auth", "status": "warning", "message": str(exc)})
    else:
        env_cookies = None if official else load_from_env()
        if official:
            message = "Read-only X OAuth authorization saved (not checked online)"
        elif env_cookies:
            source = "env:cookie_string" if env_cookies.get("cookie_string") else "env:tokens"
            message = "Credentials present (%s)" % source
        else:
            message = "No env credentials set; commands will attempt browser cookie extraction"
        checks.append({
            "category": "auth", "status": "pass" if official or env_cookies else "warning",
            "message": message,
        })

    # 4. Transaction cache status
    ct_path = Path(
        TwitterClient._ct_cache_path()
        if TwitterClient is not None
        else str(Path.home() / ".twitter-cli" / "transaction_cache.json")
    )
    if ct_path.exists():
        try:
            ct_payload = json.loads(ct_path.read_text(encoding="utf-8"))
            age_s = int(time.time() - float(ct_payload.get("created_at", 0)))
            fresh = age_s <= 3600
            checks.append({
                "category": "tx_cache",
                "status": "pass" if fresh else "warning",
                "message": "Transaction cache %s (age=%ds)" % ("fresh" if fresh else "expired", age_s),
            })
        except Exception as exc:
            checks.append({
                "category": "tx_cache",
                "status": "warning",
                "message": "Transaction cache unreadable: %s" % exc,
            })
    else:
        checks.append({
            "category": "tx_cache",
            "status": "warning",
            "message": "Transaction cache not initialized yet",
        })

    # 5. Query IDs cache / live refresh
    qid_path = _qid_cache_path()
    if refresh:
        if _url_fetch is None:
            checks.append({
                "category": "query_ids",
                "status": "error",
                "message": "Cannot refresh live queryIds: HTTP client dependencies are missing",
            })
        else:
            refreshed = refresh_query_ids(_url_fetch)
            checks.append({
                "category": "query_ids",
                "status": "pass" if refreshed else "warning",
                "message": "Refreshed %d live queryIds (fallback baseline: %d)" % (
                    len(refreshed), len(FALLBACK_QUERY_IDS)
                ),
            })
    else:
        if qid_path.exists():
            try:
                qid_payload = json.loads(qid_path.read_text(encoding="utf-8"))
                cached_count = len(qid_payload.get("query_ids", {}))
                age_s = int(time.time() - float(qid_payload.get("created_at", 0)))
                fresh = age_s <= _QID_CACHE_TTL
                checks.append({
                    "category": "query_ids",
                    "status": "pass" if fresh else "warning",
                    "message": "Fallback baseline=%d, disk cache=%d (%s, age=%ds)" % (
                        len(FALLBACK_QUERY_IDS),
                        cached_count,
                        "fresh" if fresh else "expired",
                        age_s,
                    ),
                })
            except Exception as exc:
                checks.append({
                    "category": "query_ids",
                    "status": "warning",
                    "message": "Query ID cache unreadable: %s" % exc,
                })
        else:
            checks.append({
                "category": "query_ids",
                "status": "pass",
                "message": "Fallback baseline=%d, disk cache=0" % len(FALLBACK_QUERY_IDS),
            })

    has_error = any(item["status"] == "error" for item in checks)
    if emit_structured({"checks": checks}, as_json=as_json, as_yaml=as_yaml):
        if has_error:
            sys.exit(1)
        return

    table = Table(title="🩺 twitter-cli doctor")
    table.add_column("Check", style="cyan")
    table.add_column("Status", style="bold")
    table.add_column("Details")
    for item in checks:
        icon = "✅" if item["status"] == "pass" else ("⚠️" if item["status"] == "warning" else "❌")
        table.add_row(item["category"], "%s %s" % (icon, item["status"]), item["message"])
    console.print(table)
    console.print()
    if has_error:
        sys.exit(1)


if __name__ == "__main__":
    cli()
