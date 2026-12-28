"""Unit tests for x-session adapter (synthetic fixtures only, no real user data).

Run:
    python3 -m unittest adapters/perf-data/x-session/test_extract.py -v
"""
from __future__ import annotations

import json
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

ADAPTER_DIR = Path(__file__).resolve().parent
if str(ADAPTER_DIR) not in sys.path:
    sys.path.insert(0, str(ADAPTER_DIR))

import crawler  # noqa: E402
import extract  # noqa: E402
import paths  # noqa: E402
import renderer  # noqa: E402
import review  # noqa: E402


class UrlNormalizationTests(unittest.TestCase):
    def test_bare_numeric_id(self) -> None:
        tid, url = extract.normalize_post_url("1890123456789012345")
        self.assertEqual(tid, "1890123456789012345")
        self.assertEqual(url, "https://x.com/i/web/status/1890123456789012345")

    def test_x_and_twitter_urls_with_analytics_and_query(self) -> None:
        tid, url = extract.normalize_post_url(
            "https://x.com/alice_dev/status/1890123456789012345/analytics?s=20"
        )
        self.assertEqual(tid, "1890123456789012345")
        self.assertEqual(url, "https://x.com/alice_dev/status/1890123456789012345")

        tid2, url2 = extract.normalize_post_url(
            "https://mobile.twitter.com/bob/status/9876543210987654321/"
        )
        self.assertEqual(tid2, "9876543210987654321")
        self.assertEqual(url2, "https://x.com/bob/status/9876543210987654321")

    def test_i_web_status_url(self) -> None:
        tid, url = extract.normalize_post_url(
            "https://x.com/i/web/status/1234567890123456789"
        )
        self.assertEqual(tid, "1234567890123456789")
        self.assertEqual(url, "https://x.com/i/web/status/1234567890123456789")

    def test_invalid_urls_raise_value_error(self) -> None:
        for bad in ("", "not-a-tweet", "https://example.com/user/status/123", "https://x.com/home"):
            with self.subTest(bad=bad):
                with self.assertRaises(ValueError):
                    extract.extract_tweet_id(bad)


class ParseCountTests(unittest.TestCase):
    def test_english_and_chinese_shorthand(self) -> None:
        cases = [
            ("0", 0),
            ("1,234", 1234),
            ("12,345,678", 12345678),
            ("1.2K", 1200),
            ("3.4M", 3_400_000),
            ("1.5B", 1_500_000_000),
            ("2.5k", 2500),
            ("5.6万", 56_000),
            ("1.2亿", 120_000_000),
            ("3.4千", 3_400),
            ("2萬", 20_000),
            (42, 42),
            (19.6, 20),
        ]
        for raw, expected in cases:
            with self.subTest(raw=raw):
                self.assertEqual(extract.parse_count(raw), expected)

    def test_invalid_counts_return_none(self) -> None:
        for bad in (None, "", "-", "n/a", "abc", True, False, -5):
            with self.subTest(bad=bad):
                self.assertIsNone(extract.parse_count(bad))


class PublicMetricsTests(unittest.TestCase):
    def test_raw_metrics_and_en_aria_fallback(self) -> None:
        metrics = extract.parse_public_metrics(
            raw={"replies": "12", "reposts": "", "likes": "1.2K", "bookmarks": None, "views": ""},
            aria_labels=[
                "12 replies, 34 reposts, 1200 likes, 89 bookmarks, 45.6K views",
            ],
        )
        self.assertEqual(metrics["replies"], 12)
        self.assertEqual(metrics["reposts"], 34)
        self.assertEqual(metrics["likes"], 1200)
        self.assertEqual(metrics["bookmarks"], 89)
        self.assertEqual(metrics["views"], 45600)

    def test_zh_aria_labels(self) -> None:
        metrics = extract.parse_public_metrics(
            aria_labels=[
                "15 条回复，8 次转帖，2.3万 个喜欢，420 个书签，12.5万 次观看",
            ],
        )
        self.assertEqual(metrics["replies"], 15)
        self.assertEqual(metrics["reposts"], 8)
        self.assertEqual(metrics["likes"], 23000)
        self.assertEqual(metrics["bookmarks"], 420)
        self.assertEqual(metrics["views"], 125000)


class AnalyticsParsingTests(unittest.TestCase):
    def test_english_analytics_vertical_and_inline(self) -> None:
        sample = """
        Post Analytics
        Impressions
        125,400
        Engagements
        4,200
        Detail expands
        1,100
        New follows 38
        Profile visits: 290
        Link clicks
        145
        Likes
        820
        Reposts
        95
        Replies
        64
        Bookmarks
        210
        """
        parsed = extract.parse_analytics_text(sample)
        self.assertEqual(parsed["impressions"], 125400)
        self.assertEqual(parsed["engagements"], 4200)
        self.assertEqual(parsed["detail_expands"], 1100)
        self.assertEqual(parsed["new_follows"], 38)
        self.assertEqual(parsed["profile_visits"], 290)
        self.assertEqual(parsed["link_clicks"], 145)
        self.assertEqual(parsed["likes"], 820)
        self.assertEqual(parsed["reposts"], 95)
        self.assertEqual(parsed["replies"], 64)
        self.assertEqual(parsed["bookmarks"], 210)

    def test_chinese_analytics_value_before_label_and_inline(self) -> None:
        sample = """
        帖子分析
        5.6万
        展示次数
        总互动次数：2,340
        详情展开次数
        780
        新增关注 19
        个人资料访问次数
        160
        链接点击次数
        42
        """
        parsed = extract.parse_analytics_text(sample)
        self.assertEqual(parsed["impressions"], 56000)
        self.assertEqual(parsed["engagements"], 2340)
        self.assertEqual(parsed["detail_expands"], 780)
        self.assertEqual(parsed["new_follows"], 19)
        self.assertEqual(parsed["profile_visits"], 160)
        self.assertEqual(parsed["link_clicks"], 42)

    def test_empty_analytics_returns_all_none(self) -> None:
        parsed = extract.parse_analytics_text("")
        self.assertTrue(all(v is None for v in parsed.values()))


class ReplyNormalizationTests(unittest.TestCase):
    def test_deduplicates_excludes_main_and_sorts_by_likes_desc(self) -> None:
        raw = [
            {"tweet_id": "100", "author": "Main", "handle": "main", "text": "Original post", "likes": 999},
            {"tweet_id": "201", "author": "Low", "handle": "@low", "text": "Nice", "likes": 5, "reposts": 1},
            {"tweet_id": "202", "author": "High", "handle": "high", "text": "Great breakdown!", "likes": "1.2K", "reposts": 20},
            {"tweet_id": "202", "author": "High", "handle": "@high", "text": "Great breakdown!", "likes": 1200, "reposts": 20},
            {"tweet_id": "203", "author": "Mid", "handle": "@mid", "text": "Agree", "likes": 40, "reposts": 2},
            {"tweet_id": "204", "author": "Empty", "handle": "@empty", "text": "   ", "likes": 99},
        ]
        replies = extract.normalize_and_sort_replies(raw, main_tweet_id="100", max_replies=10)
        self.assertEqual([r["tweet_id"] for r in replies], ["202", "203", "201"])
        self.assertEqual(replies[0]["handle"], "@high")
        self.assertEqual(replies[0]["likes"], 1200)


class RendererTests(unittest.TestCase):
    def test_render_report_with_analytics_script_and_replies(self) -> None:
        post = {
            "tweet_id": "1890123456789012345",
            "url": "https://x.com/alice/status/1890123456789012345",
            "author": "Alice",
            "handle": "@alice",
            "published_at": "2026-05-01T12:00:00.000Z",
            "fetched_at": "2026-05-04 10:00 UTC",
            "text": "Synthetic post body for testing.",
            "metrics": {"views": 10000, "likes": 500, "replies": 50, "reposts": 100, "bookmarks": 80},
            "analytics": {
                "impressions": 12000,
                "engagements": 900,
                "detail_expands": 300,
                "new_follows": 15,
                "profile_visits": 120,
                "link_clicks": 40,
            },
            "analytics_available": True,
            "replies": [
                {
                    "author": "Bob",
                    "handle": "@bob",
                    "timestamp": "2026-05-01T13:00:00.000Z",
                    "text": "Super helpful!",
                    "likes": 42,
                    "reposts": 3,
                }
            ],
        }
        md = renderer.render_report(post, script="Original draft script.")
        self.assertIn("# Alice (@alice) 的 X 帖子", md)
        self.assertIn("| 浏览量（Views / Impressions） | 12,000 |", md)
        self.assertIn("| 点赞（Likes） | 500 |", md)
        self.assertIn("| 总互动次数（Engagements） | 900 |", md)
        self.assertIn("| 详情展开（Detail expands） | 300 |", md)
        self.assertIn("| 新增关注（New follows） | 15 |", md)
        self.assertIn("点赞率（Like / View）：4.17%", md)
        self.assertIn("互动率（Engagement Rate）：7.50%", md)
        self.assertIn("Synthetic post body for testing.", md)
        self.assertIn("Original draft script.", md)
        self.assertIn("[❤️42 🔁3] Bob (@bob)", md)
        self.assertIn("Super helpful!", md)

    def test_render_report_public_fallback_without_analytics(self) -> None:
        post = {
            "tweet_id": "111",
            "url": "https://x.com/i/web/status/111",
            "metrics": {"views": 1000, "likes": 50, "replies": 10, "reposts": 5, "bookmarks": 5},
            "analytics": {},
            "analytics_available": False,
            "replies": [],
        }
        md = renderer.render_report(post)
        self.assertIn("公开指标（未获取到作者后台分析", md)
        self.assertIn("互动率（Engagement Rate）：7.00%", md)
        self.assertNotIn("详情展开（Detail expands）", md)
        self.assertIn("（未提供）", md)


class PathsTests(unittest.TestCase):
    def test_env_overrides(self) -> None:
        with tempfile.TemporaryDirectory() as proj, tempfile.TemporaryDirectory() as vids, tempfile.TemporaryDirectory() as out:
            env = {
                "CHEAT_PROJECT_ROOT": proj,
                "CHEAT_VIDEOS_DIR": vids,
                "CHEAT_OUTPUT_DIR": out,
            }
            self.assertEqual(paths.runtime_project_root(env=env), Path(proj).resolve())
            self.assertEqual(paths.auth_dir(env=env), Path(proj).resolve() / ".auth-x")
            self.assertEqual(
                paths.debug_dir(env=env),
                Path(proj).resolve() / ".cheat-cache" / "x-session-debug",
            )
            self.assertEqual(paths.videos_dir(env=env), Path(vids).resolve())
            self.assertEqual(paths.output_dir(env=env), Path(out).resolve())


class CrawlerHelperAndCliTests(unittest.TestCase):
    def test_unwrap_json_envelope(self) -> None:
        raw = json.dumps({"success": True, "data": {"url": "https://x.com/home"}, "error": None})
        self.assertEqual(crawler._unwrap_json(raw), {"url": "https://x.com/home"})

        err = json.dumps({"success": False, "data": None, "error": "boom"})
        with self.assertRaises(crawler.FetchError):
            crawler._unwrap_json(err)

    def test_auth_cookie_detection(self) -> None:
        self.assertTrue(
            crawler._has_auth_cookie([{"name": "auth_token", "domain": ".x.com", "value": "tok"}])
        )
        self.assertFalse(
            crawler._has_auth_cookie([{"name": "auth_token", "domain": ".example.com", "value": "tok"}])
        )
        self.assertFalse(
            crawler._has_auth_cookie([{"name": "ct0", "domain": ".x.com", "value": "csrf"}])
        )

    def test_review_exit_codes(self) -> None:
        with mock.patch.object(crawler, "fetch_post", side_effect=crawler.NotLoggedInError("expired")):
            self.assertEqual(review.main(["post", "1234567890"]), 2)
        with mock.patch.object(crawler, "fetch_post", side_effect=crawler.FetchError("timeout")):
            self.assertEqual(review.main(["post", "1234567890"]), 3)
        with mock.patch.object(crawler, "fetch_post", side_effect=crawler.AgentBrowserMissingError("missing")):
            self.assertEqual(review.main(["post", "1234567890"]), 1)
        with mock.patch.object(crawler, "fetch_post", side_effect=ValueError("bad url")):
            self.assertEqual(review.main(["post", "https://example.com/nope"]), 1)


if __name__ == "__main__":
    unittest.main()
