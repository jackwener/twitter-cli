"""Tests for reading the user's own Lists."""

from __future__ import annotations

import pytest

from twitter_cli.client import TwitterClient
from twitter_cli.exceptions import TwitterAPIError


def _item(list_id, mode="Public"):
    raw = {"id_str": list_id, "name": "L%s" % list_id, "mode": mode, "member_count": 2}
    return {"item": {"itemContent": {"__typename": "TimelineTwitterList", "list": raw}}}


def _cursor(value):
    return {"entryId": "cursor-bottom-1", "content": {"cursorType": "Bottom", "value": value}}


def _page(*instructions):
    timeline = {"timeline": {"instructions": list(instructions)}}
    return {"data": {"viewer": {"list_management_timeline": timeline}}}


def _client(pages):
    client = TwitterClient.__new__(TwitterClient)
    client.seen = []

    def _graphql_get(operation_name, variables, features, field_toggles=None):
        client.seen.append((operation_name, variables.get("cursor")))
        return pages[len(client.seen) - 1]

    client._graphql_get = _graphql_get
    return client


def test_fetch_lists_skips_suggestions_and_reads_every_page():
    client = _client(
        [
            _page(
                {"type": "TimelineClearCache"},
                {
                    "type": "TimelineAddEntries",
                    "entries": [
                        {"entryId": "list-to-follow-module-1", "content": {"items": [_item("99")]}},
                        {
                            "entryId": "owned-subscribed-list-module-0",
                            "content": {"items": [_item("1"), _item("2", "Private")]},
                        },
                        _cursor("next"),
                    ],
                },
            ),
            _page(
                {
                    "type": "TimelineAddToModule",
                    "moduleEntryId": "owned-subscribed-list-module-0",
                    "moduleItems": [_item("2"), _item("3")],
                },
                {"type": "TimelineAddEntries", "entries": [_cursor("next")]},
            ),
        ]
    )

    lists = client.fetch_lists()

    assert [(item.id, item.private) for item in lists] == [("1", False), ("2", True), ("3", False)]
    assert lists[0].member_count == 2
    assert client.seen == [
        ("ListsManagementPageTimeline", None),
        ("ListsManagementPageTimeline", "next"),
    ]


def test_fetch_lists_reports_an_unknown_response():
    with pytest.raises(TwitterAPIError):
        _client([{"data": {}}]).fetch_lists()


def test_lists_stop_when_an_earlier_cursor_returns():
    pages = [_page({"entries": [_cursor(token)]}) for token in ("a", "b", "a")]
    client = _client(pages)
    assert client.fetch_lists() == []
    assert [cursor for _, cursor in client.seen] == [None, "a", "b"]


def test_lists_cap_distinct_pages():
    client = _client([_page({"entries": [_cursor(str(i))]}) for i in range(10)])
    assert client.fetch_lists() == []
    assert len(client.seen) == 10


@pytest.mark.parametrize("instruction", [None, {"entries": [None]}, {"entries": [_cursor({})]}])
def test_malformed_list_page_is_an_api_error(instruction):
    with pytest.raises(TwitterAPIError):
        _client([_page(instruction)]).fetch_lists()


def test_lists_keep_ids_as_strings_and_normalize_counts():
    item = _item("9007199254740993", "private")
    raw = item["item"]["itemContent"]["list"]
    raw.update(member_count="1,300", subscriber_count="21")
    page = _page({"moduleEntryId": "owned-subscribed-list-module-0", "moduleItems": [item]})
    result = _client([page]).fetch_lists()[0]
    assert result.id == "9007199254740993" and result.private
    assert (result.member_count, result.subscriber_count) == (1300, 21)
