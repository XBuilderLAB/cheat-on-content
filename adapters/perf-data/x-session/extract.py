"""Pure parsing and normalization helpers for X (Twitter) posts and analytics.

All functions in this module are side-effect free and testable without a browser.
Supports both English and Chinese (Simplified/Traditional) X UI labels.
"""
from __future__ import annotations

import re
from typing import Any
from urllib.parse import urlparse

_ALLOWED_HOSTS = frozenset(
    {
        "x.com",
        "www.x.com",
        "mobile.x.com",
        "twitter.com",
        "www.twitter.com",
        "mobile.twitter.com",
    }
)

_STATUS_PATH_RE = re.compile(
    r"^/(?P<user>[A-Za-z0-9_]+)/status/(?P<id>\d+)(?:/|$)"
)
_I_STATUS_PATH_RE = re.compile(
    r"^/i/(?:web/)?status/(?P<id>\d+)(?:/|$)"
)

_COUNT_TOKEN_RE = re.compile(
    r"^\s*(?P<num>\d+(?:,\d{3})*(?:\.\d+)?|\d+(?:\.\d+)?)\s*(?P<unit>[KMBkmb]|千|万|萬|亿|億)?\s*$"
)
_UNIT_MULTIPLIERS: dict[str, int] = {
    "": 1,
    "k": 1_000,
    "m": 1_000_000,
    "b": 1_000_000_000,
    "千": 1_000,
    "万": 10_000,
    "萬": 10_000,
    "亿": 100_000_000,
    "億": 100_000_000,
}

# Bilingual aria-label patterns for public tweet action bar.
_ARIA_METRIC_PATTERNS: dict[str, tuple[re.Pattern[str], ...]] = {
    "replies": (
        re.compile(r"(?P<val>\d[\d.,]*\s*[KMBkmb千万萬亿億]?)\s*(?:repl(?:y|ies))\b", re.IGNORECASE),
        re.compile(r"(?P<val>\d[\d.,]*\s*[KMBkmb千万萬亿億]?)\s*(?:条|條|則)?\s*(?:回复|回覆)"),
    ),
    "reposts": (
        re.compile(r"(?P<val>\d[\d.,]*\s*[KMBkmb千万萬亿億]?)\s*(?:reposts?|retweets?)\b", re.IGNORECASE),
        re.compile(r"(?P<val>\d[\d.,]*\s*[KMBkmb千万萬亿億]?)\s*(?:次)?\s*(?:转帖|转推|轉貼|轉發|轉推)"),
    ),
    "likes": (
        re.compile(r"(?P<val>\d[\d.,]*\s*[KMBkmb千万萬亿億]?)\s*(?:likes?)\b", re.IGNORECASE),
        re.compile(r"(?P<val>\d[\d.,]*\s*[KMBkmb千万萬亿億]?)\s*(?:个|個)?\s*(?:喜欢|点赞|喜歡|讚)"),
    ),
    "bookmarks": (
        re.compile(r"(?P<val>\d[\d.,]*\s*[KMBkmb千万萬亿億]?)\s*(?:bookmarks?)\b", re.IGNORECASE),
        re.compile(r"(?P<val>\d[\d.,]*\s*[KMBkmb千万萬亿億]?)\s*(?:个|個)?\s*(?:书签|收藏|書籤)"),
    ),
    "views": (
        re.compile(r"(?P<val>\d[\d.,]*\s*[KMBkmb千万萬亿億]?)\s*(?:views?)\b", re.IGNORECASE),
        re.compile(r"(?P<val>\d[\d.,]*\s*[KMBkmb千万萬亿億]?)\s*(?:次)?\s*(?:查看|浏览|观看|瀏覽|觀看)"),
    ),
}

# Author-only /analytics page labels (English + Simplified/Traditional Chinese).
# Each entry: (key, tuple_of_labels)
ANALYTICS_METRICS: tuple[tuple[str, tuple[str, ...]], ...] = (
    ("impressions", ("Impressions", "Views", "展示次数", "曝光次数", "查看次数", "展示次數", "查看次數")),
    ("engagements", ("Total engagements", "Engagements", "总互动次数", "互动次数", "總互動次數", "互動次數")),
    ("detail_expands", ("Detail expands", "详情展开次数", "展开详情次数", "詳情展開次數")),
    ("new_follows", ("New follows", "New followers", "新增关注", "新增关注者", "新關注")),
    ("profile_visits", ("Profile visits", "个人资料访问次数", "主页访问次数", "個人資料造訪次數")),
    ("link_clicks", ("Link clicks", "链接点击次数", "連結點擊次數")),
    ("likes", ("Likes", "喜欢", "点赞", "喜歡")),
    ("reposts", ("Reposts", "Retweets", "转帖", "转推", "轉貼", "轉發")),
    ("replies", ("Replies", "回复", "回覆")),
    ("bookmarks", ("Bookmarks", "书签", "收藏", "書籤")),
)

_ANALYTICS_LABEL_LOOKUP: dict[str, str] = {
    label.casefold(): key
    for key, labels in ANALYTICS_METRICS
    for label in labels
}


def normalize_post_url(url_or_id: str) -> tuple[str, str]:
    """Parse a tweet URL or bare numeric ID into ``(tweet_id, canonical_url)``.

    Supports:
    - Bare numeric ID: ``"1890123456789012345"``
    - ``https://x.com/<user>/status/<id>`` (with optional ``/analytics``, query string)
    - ``https://twitter.com/<user>/status/<id>`` (including ``www.`` / ``mobile.``)
    - ``https://x.com/i/web/status/<id>`` / ``https://x.com/i/status/<id>``

    Raises ``ValueError`` for invalid inputs or non-X URLs.
    """
    raw = (url_or_id or "").strip()
    if not raw:
        raise ValueError("Empty tweet URL or ID.")

    if raw.isdigit():
        return raw, f"https://x.com/i/web/status/{raw}"

    candidate = raw
    if not re.match(r"^[a-zA-Z][a-zA-Z0-9+.-]*://", candidate):
        if candidate.startswith(("x.com/", "twitter.com/", "www.", "mobile.")):
            candidate = f"https://{candidate}"
        else:
            raise ValueError(f"Unrecognized X post URL or tweet ID: {raw!r}")

    parsed = urlparse(candidate)
    host = (parsed.hostname or "").lower()
    if host not in _ALLOWED_HOSTS:
        raise ValueError(f"Unsupported host {host!r}; expected x.com or twitter.com.")

    path = parsed.path or ""
    m_i = _I_STATUS_PATH_RE.match(path)
    if m_i:
        tweet_id = m_i.group("id")
        return tweet_id, f"https://x.com/i/web/status/{tweet_id}"

    m = _STATUS_PATH_RE.match(path)
    if m:
        user = m.group("user")
        tweet_id = m.group("id")
        if user.lower() in {"i", "web"}:
            return tweet_id, f"https://x.com/i/web/status/{tweet_id}"
        return tweet_id, f"https://x.com/{user}/status/{tweet_id}"

    raise ValueError(f"Could not extract tweet ID from URL: {raw!r}")


def extract_tweet_id(url_or_id: str) -> str:
    """Extract the numeric tweet ID from a URL or bare ID string."""
    tweet_id, _ = normalize_post_url(url_or_id)
    return tweet_id


def parse_count(value: Any) -> int | None:
    """Parse X shorthand counts into an int.

    Examples:
    - ``"1,234"`` -> ``1234``
    - ``"1.2K"`` -> ``1200``
    - ``"3.4M"`` -> ``3400000``
    - ``"5.6万"`` -> ``56000``
    - ``"1.2亿"`` -> ``120000000``
    - ``""`` / ``"-"`` / ``"n/a"`` -> ``None``
    """
    if value is None or isinstance(value, bool):
        return None
    if isinstance(value, int):
        return value if value >= 0 else None
    if isinstance(value, float):
        if value != value or value < 0:  # NaN or negative
            return None
        return int(round(value))

    text = str(value).strip()
    if not text:
        return None
    text = text.replace("\u00a0", " ").replace("\u202f", " ").strip()
    m = _COUNT_TOKEN_RE.fullmatch(text)
    if not m:
        return None
    num_str = m.group("num").replace(",", "")
    unit = (m.group("unit") or "").lower()
    mult = _UNIT_MULTIPLIERS.get(unit)
    if mult is None:
        return None
    try:
        return int(round(float(num_str) * mult))
    except ValueError:
        return None


def parse_public_metrics(
    raw: dict[str, Any] | None = None,
    aria_labels: list[str] | None = None,
) -> dict[str, int | None]:
    """Normalize public post metrics from DOM counters and/or aria-labels."""
    keys = ("replies", "reposts", "likes", "bookmarks", "views")
    result: dict[str, int | None] = {k: None for k in keys}

    if raw:
        for k in keys:
            if k in raw:
                result[k] = parse_count(raw.get(k))

    if aria_labels:
        for label in aria_labels:
            if not label:
                continue
            for key, patterns in _ARIA_METRIC_PATTERNS.items():
                if result[key] is not None:
                    continue
                for pat in patterns:
                    m = pat.search(label)
                    if m:
                        parsed = parse_count(m.group("val"))
                        if parsed is not None:
                            result[key] = parsed
                            break

    return result


def parse_analytics_text(text: str | None) -> dict[str, int | None]:
    """Parse author-only X ``/analytics`` page innerText into normalized metrics.

    Handles:
    - Inline form: ``"Impressions 12,345"`` or ``"展示次数：1.2万"``
    - Label followed by value on the next line
    - Value followed by label on the next line
    """
    out: dict[str, int | None] = {key: None for key, _ in ANALYTICS_METRICS}
    if not text:
        return out

    lines = [line.strip() for line in text.splitlines() if line.strip()]
    inline_sep_re = re.compile(r"^(.+?)(?:\s*[:：]\s*|\s+)(\d[\d.,]*\s*[KMBkmb千万萬亿億]?)$")
    inline_rev_re = re.compile(r"^(\d[\d.,]*\s*[KMBkmb千万萬亿億]?)\s+(.+)$")

    # Pass 1: exact inline "Label Value" and "Value Label" lines.
    for line in lines:
        m = inline_sep_re.match(line)
        if m:
            label_key = _ANALYTICS_LABEL_LOOKUP.get(m.group(1).strip(" :：\t").casefold())
            if label_key and out[label_key] is None:
                val = parse_count(m.group(2))
                if val is not None:
                    out[label_key] = val
                    continue
        m_rev = inline_rev_re.match(line)
        if m_rev:
            label_key = _ANALYTICS_LABEL_LOOKUP.get(m_rev.group(2).strip(" :：\t").casefold())
            if label_key and out[label_key] is None:
                val = parse_count(m_rev.group(1))
                if val is not None:
                    out[label_key] = val

    # Pass 2: label on its own line; look at next line first, then previous line.
    for i, line in enumerate(lines):
        label_key = _ANALYTICS_LABEL_LOOKUP.get(line.strip(" :：\t").casefold())
        if not label_key or out[label_key] is not None:
            continue
        if i + 1 < len(lines):
            val = parse_count(lines[i + 1])
            if val is not None:
                out[label_key] = val
                continue
        if i - 1 >= 0:
            val = parse_count(lines[i - 1])
            if val is not None:
                out[label_key] = val

    return out


def _normalize_handle(handle: Any) -> str:
    raw = str(handle or "").strip()
    if not raw:
        return ""
    if not raw.startswith("@"):
        return f"@{raw}"
    return raw


def normalize_and_sort_replies(
    raw_replies: list[dict[str, Any]] | None,
    main_tweet_id: str = "",
    max_replies: int = 50,
) -> list[dict[str, Any]]:
    """Deduplicate replies, exclude the main tweet, and sort by likes descending."""
    if not raw_replies:
        return []

    main_id = str(main_tweet_id or "").strip()
    seen_ids: set[str] = set()
    seen_keys: set[tuple[str, str]] = set()
    cleaned: list[dict[str, Any]] = []

    for item in raw_replies:
        if not isinstance(item, dict):
            continue
        tweet_id = str(item.get("tweet_id") or "").strip()
        if main_id and tweet_id == main_id:
            continue

        text = str(item.get("text") or "").strip()
        if not text:
            continue

        author = str(item.get("author") or "").strip()
        handle = _normalize_handle(item.get("handle"))
        norm_text = re.sub(r"\s+", " ", text).casefold()
        dedup_key = (handle.casefold(), norm_text)

        if tweet_id:
            if tweet_id in seen_ids:
                continue
            seen_ids.add(tweet_id)
        else:
            if dedup_key in seen_keys:
                continue
        if dedup_key in seen_keys:
            continue
        seen_keys.add(dedup_key)

        likes = parse_count(item.get("likes"))
        replies = parse_count(item.get("replies"))
        reposts = parse_count(item.get("reposts"))
        url = str(item.get("url") or "").strip()
        if not url and tweet_id:
            user_part = handle.lstrip("@") or "i/web"
            url = f"https://x.com/{user_part}/status/{tweet_id}"

        cleaned.append(
            {
                "tweet_id": tweet_id,
                "author": author,
                "handle": handle,
                "text": text,
                "timestamp": str(item.get("timestamp") or "").strip(),
                "url": url,
                "likes": likes if likes is not None else 0,
                "replies": replies if replies is not None else 0,
                "reposts": reposts if reposts is not None else 0,
            }
        )

    cleaned.sort(
        key=lambda r: (r["likes"], r["reposts"], r["replies"]),
        reverse=True,
    )
    if max_replies > 0:
        return cleaned[:max_replies]
    return cleaned
