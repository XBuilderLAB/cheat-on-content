"""Render fetched X (Twitter) post data into a Markdown report.md."""
from __future__ import annotations

import datetime as dt
from pathlib import Path
from typing import Any


def _fmt_num(n: int | None) -> str:
    if n is None:
        return "-"
    return f"{n:,}"


def _ratio(num: int | None, den: int | None) -> str:
    if num is None or not den or den <= 0:
        return "-"
    return f"{num / den * 100:.2f}%"


def _pick_metric(primary: int | None, fallback: int | None) -> int | None:
    return primary if primary is not None else fallback


def render_report(post: dict[str, Any], script: str = "") -> str:
    tweet_id = str(post.get("tweet_id") or "").strip()
    url = str(post.get("url") or f"https://x.com/i/web/status/{tweet_id}").strip()
    author = str(post.get("author") or "").strip()
    handle = str(post.get("handle") or "").strip()
    if handle and not handle.startswith("@"):
        handle = f"@{handle}"
    published_at = str(post.get("published_at") or "").strip()
    fetched_at = str(post.get("fetched_at") or dt.datetime.now().strftime("%Y-%m-%d %H:%M")).strip()
    body = str(post.get("text") or "").strip()

    metrics = post.get("metrics") or {}
    analytics = post.get("analytics") or {}
    analytics_available = bool(post.get("analytics_available"))
    replies_list = post.get("replies") or []

    views = _pick_metric(analytics.get("impressions"), metrics.get("views"))
    likes = _pick_metric(metrics.get("likes"), analytics.get("likes"))
    replies_count = _pick_metric(metrics.get("replies"), analytics.get("replies"))
    reposts = _pick_metric(metrics.get("reposts"), analytics.get("reposts"))
    bookmarks = _pick_metric(metrics.get("bookmarks"), analytics.get("bookmarks"))

    if author and handle:
        title = f"{author} ({handle}) 的 X 帖子"
    elif author or handle:
        title = f"{author or handle} 的 X 帖子"
    else:
        title = f"X 帖子 {tweet_id}"

    lines: list[str] = []
    lines.append(f"# {title}")
    lines.append("")
    lines.append(f"- 帖子 ID：`{tweet_id}`")
    if author or handle:
        who = f"{author} ({handle})" if (author and handle) else (author or handle)
        lines.append(f"- 作者：{who}")
    if published_at:
        lines.append(f"- 发布时间：{published_at}")
    lines.append(f"- 链接：{url}")
    lines.append(f"- 抓取时间：{fetched_at}")
    lines.append(
        "- 数据来源："
        + (
            "公开指标 + 作者后台分析（/analytics）"
            if analytics_available
            else "公开指标（未获取到作者后台分析，可能是他人帖子或页面不可用）"
        )
    )
    lines.append("")

    lines.append("## 数据快照")
    lines.append("")
    lines.append("| 指标 | 数值 |")
    lines.append("| --- | ---: |")
    lines.append(f"| 浏览量（Views / Impressions） | {_fmt_num(views)} |")
    lines.append(f"| 点赞（Likes） | {_fmt_num(likes)} |")
    lines.append(f"| 回复（Replies） | {_fmt_num(replies_count)} |")
    lines.append(f"| 转帖（Reposts） | {_fmt_num(reposts)} |")
    lines.append(f"| 书签（Bookmarks） | {_fmt_num(bookmarks)} |")

    author_only_rows = (
        ("总互动次数（Engagements）", analytics.get("engagements")),
        ("详情展开（Detail expands）", analytics.get("detail_expands")),
        ("新增关注（New follows）", analytics.get("new_follows")),
        ("主页访问（Profile visits）", analytics.get("profile_visits")),
        ("链接点击（Link clicks）", analytics.get("link_clicks")),
    )
    for label, val in author_only_rows:
        if val is not None:
            lines.append(f"| {label} | {_fmt_num(val)} |")
    lines.append("")

    total_public_engagements: int | None = None
    if any(v is not None for v in (likes, replies_count, reposts, bookmarks)):
        total_public_engagements = sum(v or 0 for v in (likes, replies_count, reposts, bookmarks))
    engagement_num = _pick_metric(analytics.get("engagements"), total_public_engagements)

    lines.append("派生比率（相对浏览量 / 展示量）：")
    lines.append(f"- 点赞率（Like / View）：{_ratio(likes, views)}")
    lines.append(f"- 回复率（Reply / View）：{_ratio(replies_count, views)}")
    lines.append(f"- 转帖率（Repost / View）：{_ratio(reposts, views)}")
    lines.append(f"- 书签率（Bookmark / View）：{_ratio(bookmarks, views)}")
    lines.append(f"- 互动率（Engagement Rate）：{_ratio(engagement_num, views)}")
    lines.append("")

    lines.append("## 帖子正文")
    lines.append("")
    lines.append(body if body else "（未抓到正文）")
    lines.append("")

    lines.append("## 原始稿子")
    lines.append("")
    lines.append(script.strip() if script.strip() else "（未提供）")
    lines.append("")

    lines.append(f"## 热门回复（按点赞降序，共 {len(replies_list)} 条）")
    lines.append("")
    if not replies_list:
        lines.append("（未抓到回复，可能暂无回复或评论区未加载）")
    else:
        for r in replies_list:
            r_text = str(r.get("text") or "").replace("\n", " ").strip()
            r_author = str(r.get("author") or "").strip()
            r_handle = str(r.get("handle") or "").strip()
            r_time = str(r.get("timestamp") or "").strip()
            r_likes = r.get("likes", 0)
            r_reposts = r.get("reposts", 0)
            who_parts = [p for p in (r_author, f"({r_handle})" if r_handle else "") if p]
            who = " ".join(who_parts)
            meta_parts = [p for p in (who, r_time) if p]
            prefix = f"[❤️{r_likes} 🔁{r_reposts}]"
            if meta_parts:
                lines.append(f"- {prefix} {' · '.join(meta_parts)}: {r_text}")
            else:
                lines.append(f"- {prefix} {r_text}")
    lines.append("")

    return "\n".join(lines)


def slugify(text: str, max_len: int = 30) -> str:
    """Create a filesystem-safe short slug."""
    bad = '<>:"/\\|?*\n\r\t@'
    out = "".join("_" if ch in bad else ch for ch in text).strip()
    return out[:max_len] or "untitled"


def output_dir_for(post: dict[str, Any], root: Path) -> Path:
    tweet_id = str(post.get("tweet_id") or "").strip()
    date = dt.datetime.now().strftime("%Y-%m-%d")
    handle = str(post.get("handle") or post.get("author") or "x").strip()
    slug = slugify(handle or tweet_id or "x")
    return root / f"{date}_{tweet_id}_{slug}".rstrip("_")
