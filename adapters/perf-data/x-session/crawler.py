"""X (Twitter) post & analytics crawler backed by the `agent-browser` CLI.

Uses zero third-party Python packages (stdlib only). Login state is persisted
in `<project>/.auth-x/` via `agent-browser --profile <dir>` so cookies survive
across runs without interfering with other browser profiles or adapters.
"""
from __future__ import annotations

import datetime as dt
import json
import os
import re
import shutil
import subprocess
import time
import uuid
from pathlib import Path
from typing import Any

from extract import (
    normalize_and_sort_replies,
    normalize_post_url,
    parse_analytics_text,
    parse_public_metrics,
)
from paths import auth_dir, debug_dir

LOGIN_URL = "https://x.com/i/flow/login"

_LOGIN_URL_MARKERS = ("/i/flow/login", "/login", "/account/access")
_ANALYTICS_UNAVAILABLE_MARKERS = (
    "post analytics are only available",
    "analytics are only available",
    "something went wrong",
    "page doesn't exist",
    "this page doesn’t exist",
    "仅限你自己的帖子",
    "出错了",
    "页面不存在",
)

# Extracts the main tweet (matching targetId) and any visible reply articles.
_EXTRACT_THREAD_JS_TEMPLATE = r"""
(() => {
  const targetId = __TARGET_ID__;
  const articles = Array.from(document.querySelectorAll('article[data-testid="tweet"]'));

  function getStatusLink(article) {
    const links = Array.from(article.querySelectorAll('a[href*="/status/"]'));
    for (const a of links) {
      const href = a.getAttribute('href') || '';
      const m = href.match(/^\/([A-Za-z0-9_]+)\/status\/(\d+)(?:\/|$|\?)/);
      if (m && a.querySelector('time')) {
        return { user: m[1], id: m[2], href: href.split('?')[0] };
      }
    }
    for (const a of links) {
      const href = a.getAttribute('href') || '';
      const m = href.match(/^\/([A-Za-z0-9_]+)\/status\/(\d+)(?:\/|$|\?)/);
      if (m) {
        return { user: m[1], id: m[2], href: href.split('?')[0] };
      }
    }
    return { user: '', id: '', href: '' };
  }

  function getAuthorAndHandle(article, fallbackUser) {
    const userBlock = article.querySelector('[data-testid="User-Name"]');
    let author = '';
    let handle = fallbackUser ? '@' + fallbackUser : '';
    if (userBlock) {
      const lines = (userBlock.innerText || '')
        .split('\n')
        .map(s => s.trim())
        .filter(Boolean);
      if (lines.length > 0 && !lines[0].startsWith('@')) {
        author = lines[0];
      }
      for (const line of lines) {
        if (/^@[A-Za-z0-9_]+$/.test(line)) {
          handle = line;
          break;
        }
      }
    }
    return { author, handle };
  }

  function getTimestamp(article) {
    const timeEl = article.querySelector('time');
    if (!timeEl) return '';
    return timeEl.getAttribute('datetime') || (timeEl.innerText || '').trim();
  }

  function getMetricText(article, testId) {
    const btn = article.querySelector(`[data-testid="${testId}"]`);
    if (!btn) return '';
    return (btn.innerText || '').trim();
  }

  function getMetricAriaLabels(article) {
    const labels = [];
    const group = article.querySelector('[role="group"][aria-label]');
    if (group) {
      labels.push(group.getAttribute('aria-label') || '');
    }
    for (const testId of ['reply', 'retweet', 'like', 'bookmark']) {
      const btn = article.querySelector(`[data-testid="${testId}"]`);
      if (btn && btn.getAttribute('aria-label')) {
        labels.push(btn.getAttribute('aria-label'));
      }
    }
    const analyticsLink = article.querySelector('a[href$="/analytics"]');
    if (analyticsLink) {
      if (analyticsLink.getAttribute('aria-label')) {
        labels.push(analyticsLink.getAttribute('aria-label'));
      }
    }
    return labels.filter(Boolean);
  }

  function getViewText(article) {
    const analyticsLink = article.querySelector('a[href$="/analytics"]');
    if (analyticsLink) {
      const t = (analyticsLink.innerText || '').trim();
      if (t) return t;
    }
    const spans = Array.from(article.querySelectorAll('span'));
    for (let i = 0; i < spans.length; i++) {
      const txt = (spans[i].innerText || '').trim();
      if (/^(Views|查看|浏览|观看)$/i.test(txt) && i > 0) {
        const prev = (spans[i - 1].innerText || '').trim();
        if (prev) return prev;
      }
    }
    return '';
  }

  function serialize(article) {
    const link = getStatusLink(article);
    const { author, handle } = getAuthorAndHandle(article, link.user);
    const textEl = article.querySelector('[data-testid="tweetText"]');
    const text = textEl ? (textEl.innerText || '').trim() : '';
    const timestamp = getTimestamp(article);
    const url = link.id
      ? `https://x.com/${link.user && link.user !== 'i' ? link.user : 'i/web'}/status/${link.id}`
      : '';
    return {
      tweet_id: link.id,
      user: link.user,
      author,
      handle,
      text,
      timestamp,
      url,
      raw_metrics: {
        replies: getMetricText(article, 'reply'),
        reposts: getMetricText(article, 'retweet'),
        likes: getMetricText(article, 'like'),
        bookmarks: getMetricText(article, 'bookmark'),
        views: getViewText(article),
      },
      aria_labels: getMetricAriaLabels(article),
    };
  }

  const items = articles.map(serialize);
  const mainIndex = items.findIndex(it => it.tweet_id === targetId);
  const bodyText = (document.body && document.body.innerText) ? document.body.innerText.slice(0, 4000) : '';
  const hasLoginBtn = Boolean(
    document.querySelector('[data-testid="loginButton"]') ||
    document.querySelector('a[href="/i/flow/login"]')
  );
  const hasAccountSwitcher = Boolean(
    document.querySelector('[data-testid="SideNav_AccountSwitcher_Button"]')
  );

  return {
    url: window.location.href,
    title: document.title || '',
    main: mainIndex >= 0 ? items[mainIndex] : (items.length > 0 ? items[0] : null),
    items,
    tweetCount: items.length,
    hasLoginBtn,
    hasAccountSwitcher,
    bodySnippet: bodyText,
  };
})()
"""


class AgentBrowserMissingError(RuntimeError):
    """Raised when the `agent-browser` CLI binary is not available on PATH."""


class NotLoggedInError(RuntimeError):
    """Raised when `.auth-x/` is missing or X redirects to a login wall."""


class FetchError(RuntimeError):
    """Raised when navigating, waiting, or parsing via `agent-browser` fails."""


def _unwrap_json(stdout: str, context: str = "agent-browser") -> Any:
    """Parse `agent-browser --json` output envelope."""
    text = (stdout or "").strip()
    if not text:
        raise FetchError(f"{context} returned empty output.")
    try:
        payload = json.loads(text)
    except json.JSONDecodeError as exc:
        raise FetchError(f"{context} returned invalid JSON: {text[:240]}") from exc
    if isinstance(payload, dict) and "success" in payload:
        if not payload.get("success"):
            err = payload.get("error") or "unknown error"
            raise FetchError(f"{context} failed: {err}")
        return payload.get("data")
    return payload


def _is_login_url(url: str) -> bool:
    low = (url or "").lower()
    return any(marker in low for marker in _LOGIN_URL_MARKERS)


def _has_auth_cookie(cookies: list[dict[str, Any]] | None) -> bool:
    if not cookies:
        return False
    for c in cookies:
        if not isinstance(c, dict):
            continue
        name = str(c.get("name") or "")
        domain = str(c.get("domain") or "").lower()
        value = str(c.get("value") or "")
        if name == "auth_token" and value and ("x.com" in domain or "twitter.com" in domain):
            return True
    return False


def _is_analytics_unavailable(text: str) -> bool:
    low = (text or "").lower()
    return any(marker in low for marker in _ANALYTICS_UNAVAILABLE_MARKERS)


class AgentBrowserClient:
    """Minimal Python stdlib wrapper around the `agent-browser` CLI."""

    def __init__(
        self,
        profile_dir: Path,
        session: str | None = None,
        timeout_s: int = 45,
        binary: str | None = None,
    ) -> None:
        resolved = binary or shutil.which("agent-browser")
        if not resolved:
            raise AgentBrowserMissingError(
                "agent-browser CLI not found on PATH. "
                "Install it with: npm i -g agent-browser && agent-browser install"
            )
        self.binary = resolved
        self.profile_dir = Path(profile_dir).expanduser().resolve()
        self.session = session or f"x-session-{os.getpid()}-{uuid.uuid4().hex[:6]}"
        self.timeout_s = timeout_s
        self._opened = False

    def __enter__(self) -> "AgentBrowserClient":
        return self

    def __exit__(self, exc_type: Any, exc: Any, tb: Any) -> None:
        self.close()

    def _run(
        self,
        args: list[str],
        stdin_text: str | None = None,
        timeout_s: int | None = None,
        check: bool = True,
    ) -> subprocess.CompletedProcess[str]:
        cmd = [self.binary, "--session", self.session, *args]
        try:
            proc = subprocess.run(
                cmd,
                input=stdin_text,
                capture_output=True,
                text=True,
                encoding="utf-8",
                errors="replace",
                timeout=timeout_s or self.timeout_s,
                check=False,
            )
        except FileNotFoundError as exc:
            raise AgentBrowserMissingError(
                "agent-browser CLI not found on PATH. "
                "Install it with: npm i -g agent-browser && agent-browser install"
            ) from exc
        except subprocess.TimeoutExpired as exc:
            raise FetchError(f"agent-browser command timed out: {' '.join(args[:3])}") from exc

        if check and proc.returncode != 0:
            detail = (proc.stderr or proc.stdout or "").strip()[:300]
            raise FetchError(
                f"agent-browser exited {proc.returncode} on {' '.join(args[:3])}: {detail}"
            )
        return proc

    def open(self, url: str, headed: bool = False) -> None:
        self.profile_dir.mkdir(parents=True, exist_ok=True)
        args = ["--profile", str(self.profile_dir)]
        if headed:
            args.append("--headed")
        args.extend(["open", url])
        self._opened = True
        self._run(args, timeout_s=max(self.timeout_s, 60))

    def wait_ms(self, ms: int) -> None:
        self._run(["wait", str(int(ms))])

    def scroll_down(self, px: int = 1200) -> None:
        self._run(["scroll", "down", str(int(px))], check=False)

    def get_url(self) -> str:
        proc = self._run(["get", "url", "--json"], check=False)
        if proc.returncode != 0:
            return ""
        try:
            data = _unwrap_json(proc.stdout, "get url")
        except FetchError:
            return ""
        if isinstance(data, dict):
            return str(data.get("url") or "")
        return ""

    def get_cookies(self) -> list[dict[str, Any]]:
        proc = self._run(["cookies", "get", "--json"], check=False)
        if proc.returncode != 0:
            return []
        try:
            data = _unwrap_json(proc.stdout, "cookies get")
        except FetchError:
            return []
        if isinstance(data, dict):
            cookies = data.get("cookies")
            return cookies if isinstance(cookies, list) else []
        return data if isinstance(data, list) else []

    def eval_js(self, script: str, timeout_s: int | None = None) -> Any:
        proc = self._run(
            ["eval", "--stdin", "--json"],
            stdin_text=script,
            timeout_s=timeout_s,
        )
        data = _unwrap_json(proc.stdout, "eval")
        if isinstance(data, dict) and "result" in data:
            return data["result"]
        return data

    def close(self) -> None:
        if not self._opened:
            return
        try:
            self._run(["close"], timeout_s=15, check=False)
        except (FetchError, AgentBrowserMissingError):
            pass
        finally:
            self._opened = False


def login(timeout_s: int = 300, headed: bool = True) -> bool:
    """Open X login in a headed persistent browser profile and wait for login."""
    profile = auth_dir()
    profile.mkdir(parents=True, exist_ok=True)
    with AgentBrowserClient(profile_dir=profile) as client:
        print(f"[x-session] Opening {LOGIN_URL} with persistent profile: {profile}")
        client.open(LOGIN_URL, headed=headed)
        print(
            f"[x-session] Complete X login in the browser window "
            f"(waiting up to {timeout_s}s)..."
        )
        start = time.monotonic()
        while time.monotonic() - start < timeout_s:
            cookies = client.get_cookies()
            url = client.get_url()
            has_cookie = _has_auth_cookie(cookies)
            on_home = bool(
                re.match(r"^https?://(?:www\.|mobile\.)?(?:x|twitter)\.com/home\b", url, re.I)
            )
            has_switcher = False
            if not has_cookie and not on_home and url and not _is_login_url(url):
                try:
                    has_switcher = bool(
                        client.eval_js(
                            'Boolean(document.querySelector(\'[data-testid="SideNav_AccountSwitcher_Button"]\'))'
                        )
                    )
                except FetchError:
                    has_switcher = False
            if has_cookie or on_home or has_switcher:
                elapsed = int(time.monotonic() - start)
                print(f"[x-session] Login detected ({elapsed}s). Saving profile to {profile} ...")
                time.sleep(2)
                return True
            time.sleep(2)
        print("[x-session] Timed out waiting for X login.")
        return False


def _extract_thread_snapshot(client: AgentBrowserClient, tweet_id: str) -> dict[str, Any]:
    js = _EXTRACT_THREAD_JS_TEMPLATE.replace("__TARGET_ID__", json.dumps(str(tweet_id)))
    result = client.eval_js(js)
    return result if isinstance(result, dict) else {}


def _reply_record_from_dom(item: dict[str, Any]) -> dict[str, Any]:
    pub = parse_public_metrics(item.get("raw_metrics"), item.get("aria_labels"))
    return {
        "tweet_id": item.get("tweet_id") or "",
        "author": item.get("author") or "",
        "handle": item.get("handle") or "",
        "text": item.get("text") or "",
        "timestamp": item.get("timestamp") or "",
        "url": item.get("url") or "",
        "likes": pub.get("likes") or 0,
        "replies": pub.get("replies") or 0,
        "reposts": pub.get("reposts") or 0,
    }


def _fetch_analytics(
    client: AgentBrowserClient,
    canonical_url: str,
) -> tuple[dict[str, int | None], str, bool]:
    """Attempt to read author-only `<post_url>/analytics` metrics.

    Returns ``(parsed_metrics, raw_text, available)``. Never raises for
    unavailable/non-author analytics pages.
    """
    analytics_url = f"{canonical_url.rstrip('/')}/analytics"
    try:
        client.open(analytics_url, headed=False)
        client.wait_ms(3000)
        cur_url = client.get_url()
        if _is_login_url(cur_url):
            return {}, "", False
        if "/analytics" not in cur_url.lower():
            return {}, "", False
        raw_text = client.eval_js("document.body ? document.body.innerText : ''")
        if not isinstance(raw_text, str):
            raw_text = ""
        if _is_analytics_unavailable(raw_text):
            return {}, raw_text, False
        parsed = parse_analytics_text(raw_text)
        available = any(v is not None for v in parsed.values())
        return parsed, raw_text, available
    except FetchError:
        return {}, "", False


def _save_debug_dump(tweet_id: str, payload: dict[str, Any]) -> Path:
    dbg = debug_dir()
    dbg.mkdir(parents=True, exist_ok=True)
    path = dbg / f"post_{tweet_id}.json"
    path.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
    return path


def fetch_post(
    url_or_id: str,
    headed: bool = False,
    max_replies: int = 50,
    max_scrolls: int = 8,
) -> dict[str, Any]:
    """Fetch a single X post (public metrics, optional author analytics, top replies)."""
    tweet_id, canonical_url = normalize_post_url(url_or_id)
    profile = auth_dir()
    if not profile.is_dir():
        raise NotLoggedInError(
            f"Not logged in to X: profile directory not found at {profile}. "
            "Run `python review.py login` first."
        )

    with AgentBrowserClient(profile_dir=profile) as client:
        client.open(canonical_url, headed=headed)
        client.wait_ms(2500)

        current_url = client.get_url()
        if _is_login_url(current_url):
            raise NotLoggedInError(
                f"X redirected to login ({current_url}). Session expired — re-run `python review.py login`."
            )

        # Wait up to ~20s for tweet articles to render.
        snapshot: dict[str, Any] = {}
        for _ in range(10):
            snapshot = _extract_thread_snapshot(client, tweet_id)
            snap_url = str(snapshot.get("url") or current_url)
            if _is_login_url(snap_url):
                raise NotLoggedInError(
                    f"X redirected to login ({snap_url}). Session expired — re-run `python review.py login`."
                )
            if snapshot.get("tweetCount", 0) > 0:
                break
            body_low = str(snapshot.get("bodySnippet") or "").lower()
            if "this page doesn't exist" in body_low or "this page doesn’t exist" in body_low:
                raise FetchError(f"Post {tweet_id} not found or deleted.")
            if not snapshot.get("hasAccountSwitcher") and snapshot.get("hasLoginBtn"):
                if "sign in to x" in body_low or "log in to x" in body_low:
                    raise NotLoggedInError(
                        "X displayed a login wall. Re-run `python review.py login`."
                    )
            client.wait_ms(2000)

        main_item = snapshot.get("main")
        if not isinstance(main_item, dict):
            cookies = client.get_cookies()
            if not _has_auth_cookie(cookies):
                raise NotLoggedInError(
                    "No X `auth_token` cookie detected and post failed to render. "
                    "Re-run `python review.py login`."
                )
            raise FetchError(f"Timed out waiting for post {tweet_id} DOM ([data-testid=\"tweet\"]).")

        resolved_url = str(main_item.get("url") or canonical_url)
        public_metrics = parse_public_metrics(
            main_item.get("raw_metrics"),
            main_item.get("aria_labels"),
        )

        # Collect replies by scrolling down.
        collected_raw: list[dict[str, Any]] = []
        seen_ids: set[str] = set()

        def ingest_items(items: list[Any]) -> int:
            added = 0
            for raw_it in items:
                if not isinstance(raw_it, dict):
                    continue
                rid = str(raw_it.get("tweet_id") or "")
                if rid == tweet_id:
                    continue
                if rid and rid in seen_ids:
                    continue
                if rid:
                    seen_ids.add(rid)
                collected_raw.append(_reply_record_from_dom(raw_it))
                added += 1
            return added

        ingest_items(snapshot.get("items") or [])

        stagnant_rounds = 0
        for _ in range(max_scrolls):
            if len(collected_raw) >= max_replies:
                break
            client.scroll_down(1400)
            client.wait_ms(1500)
            step = _extract_thread_snapshot(client, tweet_id)
            added = ingest_items(step.get("items") or [])
            if added == 0:
                stagnant_rounds += 1
                if stagnant_rounds >= 2:
                    break
            else:
                stagnant_rounds = 0

        # Attempt author-only /analytics page; fall back silently if inaccessible.
        analytics_metrics, analytics_raw_text, analytics_available = _fetch_analytics(
            client, resolved_url
        )

    replies = normalize_and_sort_replies(
        collected_raw,
        main_tweet_id=tweet_id,
        max_replies=max_replies,
    )

    fetched_at = dt.datetime.now(dt.timezone.utc).strftime("%Y-%m-%d %H:%M UTC")
    post: dict[str, Any] = {
        "tweet_id": tweet_id,
        "url": resolved_url,
        "author": str(main_item.get("author") or "").strip(),
        "handle": str(main_item.get("handle") or "").strip(),
        "published_at": str(main_item.get("timestamp") or "").strip(),
        "text": str(main_item.get("text") or "").strip(),
        "metrics": public_metrics,
        "analytics": analytics_metrics,
        "analytics_available": analytics_available,
        "replies": replies,
        "fetched_at": fetched_at,
    }

    _save_debug_dump(
        tweet_id,
        {
            "post": post,
            "main_raw": main_item,
            "raw_reply_count": len(collected_raw),
            "analytics_available": analytics_available,
            "analytics_raw_text": analytics_raw_text,
        },
    )
    return post
