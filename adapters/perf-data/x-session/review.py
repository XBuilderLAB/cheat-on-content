"""CLI entry point for the X (Twitter) perf-data adapter.

Usage:
    python review.py login [--timeout 300]
    python review.py post <url_or_id> [--out <dir>] [--script <path>] [--max-replies N] [--headed]
    python review.py video <url_or_id> [script_path]   # alias for `post`

Exit codes:
    0 = success
    1 = usage error / invalid tweet URL or ID / agent-browser missing
    2 = not logged in / session expired
    3 = fetch or parse failed
"""
from __future__ import annotations

import argparse
import sys
from pathlib import Path

import crawler
import renderer
from paths import output_dir, videos_dir


EXIT_OK = 0
EXIT_USAGE_OR_DEP = 1
EXIT_NOT_LOGGED_IN = 2
EXIT_FETCH_FAILED = 3


def _build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="review.py",
        description="Fetch X (Twitter) post metrics & top replies into report.md using agent-browser.",
    )
    sub = parser.add_subparsers(dest="command", required=True)

    p_login = sub.add_parser("login", help="Open X login in a headed browser and save .auth-x/ profile")
    p_login.add_argument(
        "--timeout",
        type=int,
        default=300,
        help="Seconds to wait for login completion (default: 300)",
    )

    for cmd_name in ("post", "video"):
        p_post = sub.add_parser(cmd_name, help="Fetch a single X post and render report.md")
        p_post.add_argument("target", help="Tweet URL (x.com/twitter.com) or bare numeric tweet ID")
        p_post.add_argument("script_positional", nargs="?", help="Optional path to original script")
        p_post.add_argument("--out", dest="out_dir", help="Target output directory for report.md")
        p_post.add_argument("--script", dest="script_path", help="Optional path to original script")
        p_post.add_argument(
            "--max-replies",
            type=int,
            default=50,
            help="Maximum number of replies to collect (default: 50)",
        )
        p_post.add_argument(
            "--headed",
            action="store_true",
            help="Show the browser window during fetching",
        )
    return parser


def _cmd_login(timeout_s: int) -> int:
    try:
        ok = crawler.login(timeout_s=timeout_s, headed=True)
    except crawler.AgentBrowserMissingError as exc:
        print(f"Error: {exc}", file=sys.stderr)
        return EXIT_USAGE_OR_DEP
    except crawler.FetchError as exc:
        print(f"Error: {exc}", file=sys.stderr)
        return EXIT_FETCH_FAILED
    return EXIT_OK if ok else EXIT_NOT_LOGGED_IN


def _cmd_post(
    target: str,
    out_arg: str | None,
    script_arg: str | None,
    max_replies: int,
    headed: bool,
) -> int:
    script = ""
    if script_arg:
        sp = Path(script_arg).expanduser()
        if sp.is_file():
            script = sp.read_text(encoding="utf-8", errors="ignore")
            print(f"[x-session] Loaded script: {sp.name} ({len(script)} chars)")
        else:
            print(f"[x-session] Warning: script file not found: {sp}", file=sys.stderr)

    print(f"[x-session] Fetching post: {target}")
    try:
        post = crawler.fetch_post(
            target,
            headed=headed,
            max_replies=max(1, max_replies),
        )
    except ValueError as exc:
        print(f"Error: {exc}", file=sys.stderr)
        return EXIT_USAGE_OR_DEP
    except crawler.AgentBrowserMissingError as exc:
        print(f"Error: {exc}", file=sys.stderr)
        return EXIT_USAGE_OR_DEP
    except crawler.NotLoggedInError as exc:
        print(f"Error: {exc}", file=sys.stderr)
        return EXIT_NOT_LOGGED_IN
    except crawler.FetchError as exc:
        print(f"Error: {exc}", file=sys.stderr)
        return EXIT_FETCH_FAILED
    except Exception as exc:  # noqa: BLE001
        print(f"Error: unexpected failure: {exc}", file=sys.stderr)
        return EXIT_FETCH_FAILED

    if out_arg:
        target_dir = Path(out_arg).expanduser().resolve()
    elif (env_out := output_dir()) is not None:
        target_dir = env_out
    else:
        active_videos_dir = videos_dir()
        active_videos_dir.mkdir(parents=True, exist_ok=True)
        target_dir = renderer.output_dir_for(post, active_videos_dir)

    target_dir.mkdir(parents=True, exist_ok=True)
    if script:
        (target_dir / "script.txt").write_text(script, encoding="utf-8")

    md = renderer.render_report(post, script)
    report_path = target_dir / "report.md"
    report_path.write_text(md, encoding="utf-8")
    print(f"[x-session] report.md written to {report_path}")
    return EXIT_OK


def main(argv: list[str] | None = None) -> int:
    parser = _build_parser()
    try:
        args = parser.parse_args(argv)
    except SystemExit as exc:
        code = exc.code if isinstance(exc.code, int) else EXIT_USAGE_OR_DEP
        return EXIT_OK if code == 0 else EXIT_USAGE_OR_DEP

    if args.command == "login":
        return _cmd_login(timeout_s=args.timeout)

    if args.command in ("post", "video"):
        script_arg = args.script_path or args.script_positional
        return _cmd_post(
            target=args.target,
            out_arg=args.out_dir,
            script_arg=script_arg,
            max_replies=args.max_replies,
            headed=args.headed,
        )

    parser.print_help()
    return EXIT_USAGE_OR_DEP


if __name__ == "__main__":
    raise SystemExit(main())
