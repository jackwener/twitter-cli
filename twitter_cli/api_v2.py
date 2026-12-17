"""Read-only X API used only after explicit native-app OAuth authorization."""

from __future__ import annotations

import re
from typing import Any

from .exceptions import (
    AuthenticationError,
    InvalidInputError,
    NetworkError,
    NotFoundError,
    RateLimitError,
    TwitterAPIError,
)
from .models import Author, Metrics, Tweet, UserProfile
from .oauth import SCOPES

_USER_FIELDS = "created_at,description,location,profile_image_url,public_metrics,url,verified"
_TWEET_FIELDS = (
    "author_id,conversation_id,created_at,entities,in_reply_to_user_id,lang,"
    "note_tweet,possibly_sensitive,public_metrics,referenced_tweets"
)


def _request(
    path: str,
    *,
    token: str = "",
    params: dict[str, str] | None = None,
    form: dict[str, str] | None = None,
) -> dict[str, Any]:
    from curl_cffi import requests

    # Use the official origin exclusively. No web client, cookies or redirects.
    url = "https://api.x.com/2/" + path
    try:
        if form is not None:
            response = requests.post(url, data=form, timeout=15, allow_redirects=False)
        else:
            response = requests.get(
                url,
                headers={"Authorization": f"Bearer {token}"},
                params=params,
                timeout=15,
                allow_redirects=False,
            )
    except requests.RequestsError:
        raise NetworkError("Cannot reach the X API.") from None
    if response.status_code != 200:
        # Never echo the authorization response or an arbitrary remote error body.
        if response.status_code == 401:
            raise AuthenticationError("X authorization expired. Run twitter login --oauth.")
        if response.status_code == 429:
            raise RateLimitError("X API rate limit reached. Try again later.")
        raise TwitterAPIError(response.status_code, "X declined the request. Check app access.")
    try:
        data = response.json()
    except ValueError:
        raise NetworkError("X returned an invalid response.") from None
    if not isinstance(data, dict):
        raise NetworkError("X returned an invalid response.")
    return data


def exchange(form: dict[str, str]) -> tuple[str, int]:
    """Exchange a code just once. No client secret or offline access is requested."""
    response = _request("oauth2/token", form=form)
    token = response.get("access_token")
    seconds = response.get("expires_in")
    scopes = response.get("scope", SCOPES)
    if (
        not isinstance(token, str)
        or not token
        or not token.isascii()
        or not token.isprintable()
        or " " in token
        or str(response.get("token_type", "")).lower() != "bearer"
        or isinstance(seconds, bool)
        or not isinstance(seconds, int)
        or seconds <= 0
        or not isinstance(scopes, str)
        or set(scopes.split()) != set(SCOPES.split())
    ):
        raise AuthenticationError("X did not grant the requested read-only authorization.")
    return token, seconds


def _count(metrics: dict[str, Any], field: str) -> int:
    value = metrics.get(field)
    return value if isinstance(value, int) else 0


def _post(row: dict[str, Any], users: dict[str, Any]) -> Tweet:
    author_id = str(row.get("author_id", ""))
    owner = users.get(author_id, {})
    metrics = row.get("public_metrics") or {}
    note = row.get("note_tweet") or {}
    links = (note.get("entities") or row.get("entities") or {}).get("urls", [])
    references = {r["type"]: str(r["id"]) for r in row.get("referenced_tweets", [])}
    return Tweet(
        id=str(row["id"]),
        text=note.get("text") or row["text"],
        author=Author(
            id=author_id,
            name=owner.get("name", ""),
            screen_name=owner.get("username", ""),
            verified=bool(owner.get("verified")),
            profile_image_url=owner.get("profile_image_url", ""),
        ),
        metrics=Metrics(
            likes=_count(metrics, "like_count"),
            retweets=_count(metrics, "retweet_count"),
            replies=_count(metrics, "reply_count"),
            quotes=_count(metrics, "quote_count"),
            views=_count(metrics, "impression_count"),
            bookmarks=_count(metrics, "bookmark_count"),
        ),
        urls=[link["expanded_url"] for link in links if link.get("expanded_url")],
        created_at=row.get("created_at", ""),
        lang=row.get("lang", ""),
        is_retweet="retweeted" in references,
        conversation_id=row.get("conversation_id"),
        in_reply_to_status_id=references.get("replied_to"),
        in_reply_to_user_id=row.get("in_reply_to_user_id"),
        possibly_sensitive=bool(row.get("possibly_sensitive")),
    )


class OAuthReader:
    """Only implement commands covered by the two requested read scopes."""

    def __init__(self, access_token: str, account_id: str = "") -> None:
        self._token = access_token
        self._account_id = account_id

    def _profile(self, path: str) -> UserProfile:
        result = _request(path, token=self._token, params={"user.fields": _USER_FIELDS})
        data = result.get("data")
        if (
            not isinstance(data, dict)
            or not isinstance(data.get("username"), str)
            or not re.fullmatch(r"[a-zA-Z0-9_]{1,15}", data["username"])
            or not re.fullmatch(r"[1-9][0-9]*", str(data.get("id", "")))
        ):
            raise NotFoundError("No user profile returned by X.")
        metrics = data.get("public_metrics") or {}
        if not isinstance(metrics, dict):
            raise NetworkError("X returned invalid profile metrics.")
        return UserProfile(
            id=str(data["id"]),
            name=data.get("name", ""),
            screen_name=data["username"],
            bio=data.get("description", ""),
            location=data.get("location", ""),
            url=data.get("url", ""),
            profile_image_url=data.get("profile_image_url", ""),
            created_at=data.get("created_at", ""),
            verified=bool(data.get("verified")),
            followers_count=_count(metrics, "followers_count"),
            following_count=_count(metrics, "following_count"),
            tweets_count=_count(metrics, "tweet_count"),
            likes_count=_count(metrics, "like_count"),
        )

    def fetch_me(self) -> UserProfile:
        profile = self._profile("users/me")
        if self._account_id and profile.id != self._account_id:
            raise AuthenticationError("X did not confirm the expected account.")
        return profile

    def fetch_user(self, screen_name: str) -> UserProfile:
        if not re.fullmatch(r"[a-zA-Z0-9_]{1,15}", screen_name):
            raise InvalidInputError("Expected an X handle.")
        return self._profile("users/by/username/" + screen_name)

    def _posts(
        self, path: str, count: int, cursor: str | None = None
    ) -> tuple[list[Tweet], str | None]:
        if not 1 <= count <= 100:
            raise InvalidInputError("Use --max 1–100 for one X API page.")
        params = {
            "max_results": str(max(5, count) if path.endswith("/tweets") else count),
            "tweet.fields": _TWEET_FIELDS,
            "expansions": "author_id",
            "user.fields": _USER_FIELDS,
        }
        if cursor:
            params["pagination_token"] = cursor
        result = _request(path, token=self._token, params=params)
        if not result.get("data") and result.get("errors"):
            raise TwitterAPIError(200, "No posts available. Check your app's read permissions.")
        try:
            rows = result.get("data")
            if rows is None and result.get("meta", {}).get("result_count") == 0:
                return [], None
            if not isinstance(rows, list):
                raise NetworkError("X returned an invalid timeline.")
            users = {str(u["id"]): u for u in result.get("includes", {}).get("users", [])}
            posts = [_post(row, users) for row in rows[:count]]
            return posts, result.get("meta", {}).get("next_token")
        except (KeyError, TypeError, AttributeError):
            raise NetworkError("X returned an invalid timeline.") from None

    def fetch_user_tweets(self, user_id: str, count: int = 20) -> list[Tweet]:
        if not user_id.isdecimal():
            raise InvalidInputError("Expected a numeric X account ID.")
        return self._posts(f"users/{user_id}/tweets", count)[0]

    def fetch_following_feed(
        self, count: int, *, include_promoted: bool, cursor: str | None, return_cursor: bool
    ) -> tuple[list[Tweet], str | None]:
        if include_promoted:
            raise InvalidInputError("X API timelines do not support --include-promoted.")
        return self._posts(
            f"users/{self._account_id}/timelines/reverse_chronological", count, cursor
        )

    def fetch_home_timeline(self, *args: Any, **kwargs: Any) -> Any:
        raise InvalidInputError("Use twitter feed -t following with X API authorization.")
