"""Tests for Twitter Article (long-form) Draft.js rich content parsing."""

from __future__ import annotations

from twitter_cli.parser import (
    _best_mp4_url,
    _extract_article_images,
    _extract_atomic_content,
    _normalize_article_entity_map,
    _parse_article,
    _render_article_text_block,
)


class TestRenderArticleTextBlock:
    def test_plain_text_unchanged(self):
        block = {"text": "hello world", "entityRanges": [], "inlineStyleRanges": []}
        assert _render_article_text_block(block, {}) == "hello world"

    def test_empty_text(self):
        assert _render_article_text_block({"text": "", "entityRanges": [], "inlineStyleRanges": []}, {}) == ""

    def test_bold_italic_code_strikethrough(self):
        block = {
            "text": "bold italic code strike",
            "entityRanges": [],
            "inlineStyleRanges": [
                {"offset": 0, "length": 4, "style": "Bold"},
                {"offset": 5, "length": 6, "style": "Italic"},
                {"offset": 12, "length": 4, "style": "Code"},
                {"offset": 17, "length": 6, "style": "Strikethrough"},
            ],
        }
        assert _render_article_text_block(block, {}) == "**bold** *italic* `code` ~~strike~~"

    def test_bold_and_link_mixed_non_overlapping(self):
        block = {
            "text": "Click here for more",
            "entityRanges": [{"key": 0, "offset": 6, "length": 4}],
            "inlineStyleRanges": [{"offset": 0, "length": 5, "style": "Bold"}],
        }
        entity_map = {"0": {"type": "LINK", "data": {"url": "https://example.com"}}}
        result = _render_article_text_block(block, entity_map)
        assert result == "**Click** [here](https://example.com) for more"

    def test_overlapping_style_and_link_preserves_link_without_corruption(self):
        block = {
            "text": "Read docs now",
            "entityRanges": [{"key": 0, "offset": 5, "length": 4}],
            "inlineStyleRanges": [{"offset": 5, "length": 4, "style": "Bold"}],
        }
        entity_map = {"0": {"type": "LINK", "data": {"url": "https://example.com"}}}
        result = _render_article_text_block(block, entity_map)
        assert result == "Read [docs](https://example.com) now"

    def test_out_of_bounds_style_ignored(self):
        block = {
            "text": "short",
            "entityRanges": [],
            "inlineStyleRanges": [{"offset": 0, "length": 100, "style": "Bold"}],
        }
        assert _render_article_text_block(block, {}) == "short"


class TestExtractAtomicContent:
    def test_divider(self):
        block = {"entityRanges": [{"key": 0, "length": 1, "offset": 0}]}
        entity_map = {"0": {"type": "DIVIDER", "data": {}}}
        assert _extract_atomic_content(block, entity_map) == ["---"]

    def test_embedded_tweet(self):
        block = {"entityRanges": [{"key": 0, "length": 1, "offset": 0}]}
        entity_map = {"0": {"type": "TWEET", "data": {"tweetId": "123456"}}}
        result = _extract_atomic_content(block, entity_map)
        assert result == ["> [Embedded Tweet](https://x.com/i/status/123456)"]

    def test_markdown_block(self):
        block = {"entityRanges": [{"key": 0, "length": 1, "offset": 0}]}
        entity_map = {"0": {"type": "MARKDOWN", "data": {"markdown": "# Heading"}}}
        assert _extract_atomic_content(block, entity_map) == ["# Heading"]


class TestNormalizeAndParseArticle:
    def test_list_and_dict_entity_map(self):
        assert _normalize_article_entity_map([{"key": "0", "value": {"type": "DIVIDER"}}]) == {
            "0": {"type": "DIVIDER"}
        }
        assert _normalize_article_entity_map({"0": {"type": "DIVIDER"}}) == {"0": {"type": "DIVIDER"}}

    def test_parse_article_divider_and_image(self):
        tweet_data = {
            "article": {
                "article_results": {
                    "result": {
                        "title": "Test Article",
                        "content_state": {
                            "blocks": [
                                {"type": "unstyled", "text": "Intro", "entityRanges": [], "inlineStyleRanges": []},
                                {"type": "atomic", "text": " ", "entityRanges": [{"key": 0, "length": 1, "offset": 0}]},
                                {"type": "atomic", "text": " ", "entityRanges": [{"key": 1, "length": 1, "offset": 0}]},
                            ],
                            "entityMap": [
                                {"key": "0", "value": {"type": "DIVIDER", "data": {}}},
                                {
                                    "key": "1",
                                    "value": {
                                        "type": "MEDIA",
                                        "data": {"caption": "Diagram", "mediaItems": [{"mediaId": "111"}]},
                                    },
                                },
                            ],
                        },
                        "media_entities": [
                            {
                                "media_id": "111",
                                "media_info": {"original_img_url": "https://pbs.twimg.com/media/test.jpg"},
                            }
                        ],
                    }
                }
            }
        }
        result = _parse_article(tweet_data)
        assert result["article_title"] == "Test Article"
        assert "---" in result["article_text"]
        assert "![Diagram](https://pbs.twimg.com/media/test.jpg)" in result["article_text"]

    def test_videos_and_gifs_link_to_the_best_mp4(self):
        def media(media_id, info):
            poster = {"original_img_url": "https://pbs.twimg.com/media/%s.jpg" % media_id}
            return {"media_id": media_id, "media_info": {"preview_image": poster, **info}}

        def entity(key, data):
            return {"key": key, "value": {"type": "MEDIA", "data": data}}

        result = {
            "title": "T",
            "content_state": {
                "blocks": [
                    {"type": "atomic", "text": " ", "entityRanges": [{"key": key, "length": 1, "offset": 0}]}
                    for key in (0, 1, 2)
                ],
                "entityMap": [
                    entity("0", {"caption": "Demo", "mediaItems": [{"mediaId": "1"}]}),
                    entity("1", {"mediaItems": [{"mediaId": "2"}]}),
                    entity("2", {"mediaItems": [{"mediaId": "3"}]}),
                ],
            },
            "media_entities": [
                media(
                    "1",
                    {
                        "__typename": "ApiVideo",
                        "variants": [
                            {"bit_rate": 256000, "content_type": "video/mp4", "url": "https://v.test/low.mp4"},
                            {"content_type": "application/x-mpegURL", "url": "https://v.test/pl.m3u8"},
                            {"bit_rate": 832000, "content_type": "video/mp4", "url": "https://v.test/high.mp4"},
                        ],
                    },
                ),
                media(
                    "2",
                    {
                        "__typename": "ApiGif",
                        "variants": [{"bit_rate": 0, "content_type": "video/mp4", "url": "https://v.test/gif.mp4"}],
                    },
                ),
                media(
                    "3",
                    {
                        "__typename": "ApiVideo",
                        "variants": [{"content_type": "application/x-mpegURL", "url": "https://v.test/pl.m3u8"}],
                    },
                ),
            ],
        }
        parsed = _parse_article({"article": {"article_results": {"result": result}}})
        assert parsed["article_text"].split("\n\n") == [
            "[![Demo](https://pbs.twimg.com/media/1.jpg)](https://v.test/high.mp4)",
            "[![](https://pbs.twimg.com/media/2.jpg)](https://v.test/gif.mp4)",
            "![](https://pbs.twimg.com/media/3.jpg)",
        ]


def test_mp4_variants_ignore_bad_rows_and_compare_rates_numerically():
    variants = [
        None,
        {"content_type": "video/mp4", "url": 123},
        {"content_type": "video/mp4", "url": "https://v.test/a", "bit_rate": "bad"},
        {"content_type": "video/mp4", "url": "https://v.test/b", "bit_rate": 90},
        {"content_type": "video/mp4", "url": "https://v.test/c", "bit_rate": "100"},
    ]
    assert _best_mp4_url(variants, "bit_rate") == "https://v.test/c"
    assert _best_mp4_url({"unexpected": 1}, "bitrate") is None


def test_article_video_can_have_an_inline_poster_or_no_poster():
    block = {"entityRanges": [{"key": 0}]}
    data = {"mediaItems": [{"mediaId": "v"}], "caption": "Demo [2]"}
    entities = {"0": {"type": "MEDIA", "data": data}}
    videos = {"v": "https://v.test/a(b).mp4"}
    assert _extract_article_images(block, entities, {}, videos) == [
        r"[Demo \[2\]](https://v.test/a%28b%29.mp4)"
    ]
    data["original_img_url"] = "https://pbs.twimg.com/poster.jpg"
    assert _extract_article_images(block, entities, {}, videos) == [
        r"[![Demo \[2\]](https://pbs.twimg.com/poster.jpg)](https://v.test/a%28b%29.mp4)"
    ]
