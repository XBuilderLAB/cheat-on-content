#!/usr/bin/env bash
set -euo pipefail

ADAPTER_DIR="$( cd -- "$( dirname -- "${BASH_SOURCE[0]}" )" &> /dev/null && pwd )"
TMP_ROOT="$(mktemp -d)"
trap 'rm -rf "$TMP_ROOT"' EXIT

FAKE_BIN="$TMP_ROOT/bin"
FAKE_HOME="$TMP_ROOT/home"
PROJECT="$TMP_ROOT/project"
VIDEO_FOLDER="$PROJECT/videos/sample_post"
SCRIPT_FILE="$PROJECT/scripts/sample.md"

mkdir -p "$FAKE_BIN" "$FAKE_HOME" "$PROJECT/scripts" "$VIDEO_FOLDER"
printf '{}\n' > "$PROJECT/.cheat-state.json"
printf 'My original X draft\n' > "$SCRIPT_FILE"

# Build a fake agent-browser CLI returning synthetic JSON payloads.
cat > "$FAKE_BIN/agent-browser" <<'FAKE_AB'
#!/usr/bin/env bash
set -euo pipefail

MODE="${FAKE_AB_MODE:-ok}"
# Strip global flags (--session <name>, --profile <path>, --headed)
ARGS=()
while [[ $# -gt 0 ]]; do
  case "$1" in
    --session|--profile)
      shift 2
      ;;
    --headed)
      shift
      ;;
    *)
      ARGS+=("$1")
      shift
      ;;
  esac
done

CMD="${ARGS[0]:-}"
SUB="${ARGS[1]:-}"

case "$CMD" in
  open)
    URL="${ARGS[1]:-}"
    mkdir -p "${TMPDIR:-/tmp}"
    printf '%s' "$URL" > "${FAKE_AB_STATE:-/tmp/fake_ab_url}"
    exit 0
    ;;
  wait|scroll|close)
    exit 0
    ;;
  get)
    if [[ "$SUB" == "url" ]]; then
      if [[ "$MODE" == "login_redirect" ]]; then
        printf '{"success":true,"data":{"url":"https://x.com/i/flow/login"},"error":null}\n'
      else
        URL="$(cat "${FAKE_AB_STATE:-/tmp/fake_ab_url}" 2>/dev/null || echo "https://x.com/alice/status/1890123456789012345")"
        printf '{"success":true,"data":{"url":"%s"},"error":null}\n' "$URL"
      fi
      exit 0
    fi
    ;;
  cookies)
    if [[ "$MODE" == "login_redirect" ]]; then
      printf '{"success":true,"data":{"cookies":[]},"error":null}\n'
    else
      printf '{"success":true,"data":{"cookies":[{"name":"auth_token","domain":".x.com","value":"fake"}]},"error":null}\n'
    fi
    exit 0
    ;;
  eval)
    cat >/dev/null || true
    if [[ "$MODE" == "fetch_fail" ]]; then
      printf '{"success":false,"data":null,"error":"simulated browser failure"}\n'
      exit 1
    fi
    URL="$(cat "${FAKE_AB_STATE:-/tmp/fake_ab_url}" 2>/dev/null || echo "")"
    if [[ "$URL" == *"/analytics" ]]; then
      printf '{"success":true,"data":{"result":"Impressions\\n15,000\\nEngagements\\n600\\nDetail expands\\n180\\nNew follows\\n12\\nProfile visits\\n95\\nLink clicks\\n33"},"error":null}\n'
    else
      cat <<'JSON'
{"success":true,"data":{"result":{"url":"https://x.com/alice/status/1890123456789012345","title":"Alice on X","tweetCount":2,"hasLoginBtn":false,"hasAccountSwitcher":true,"bodySnippet":"","main":{"tweet_id":"1890123456789012345","user":"alice","author":"Alice","handle":"@alice","text":"Hello from synthetic X post!","timestamp":"2026-05-01T10:00:00.000Z","url":"https://x.com/alice/status/1890123456789012345","raw_metrics":{"replies":"10","reposts":"25","likes":"300","bookmarks":"40","views":"12.5K"},"aria_labels":["10 replies, 25 reposts, 300 likes, 40 bookmarks, 12500 views"]},"items":[{"tweet_id":"1890123456789012345","user":"alice","author":"Alice","handle":"@alice","text":"Hello from synthetic X post!","timestamp":"2026-05-01T10:00:00.000Z","url":"https://x.com/alice/status/1890123456789012345","raw_metrics":{"replies":"10","reposts":"25","likes":"300","bookmarks":"40","views":"12.5K"},"aria_labels":[]},{"tweet_id":"1890123456789012999","user":"bob","author":"Bob","handle":"@bob","text":"Great synthetic insight!","timestamp":"2026-05-01T11:00:00.000Z","url":"https://x.com/bob/status/1890123456789012999","raw_metrics":{"replies":"1","reposts":"4","likes":"55","bookmarks":"0","views":""},"aria_labels":[]}]}},"error":null}
JSON
    fi
    exit 0
    ;;
esac
echo "unexpected fake agent-browser invocation: $*" >&2
exit 1
FAKE_AB
chmod +x "$FAKE_BIN/agent-browser"

EMPTY_PATH="$TMP_ROOT/empty-bin"
mkdir -p "$EMPTY_PATH"
for tool in bash dirname pwd mkdir rm cd cat; do
  if command -v "$tool" >/dev/null 2>&1; then
    ln -sf "$(command -v "$tool")" "$EMPTY_PATH/$tool"
  fi
done

export HOME="$FAKE_HOME"
export CHEAT_PROJECT_ROOT="$PROJECT"
export FAKE_AB_STATE="$TMP_ROOT/fake_ab_url"

# 1. Missing arguments -> exit 1
set +e
bash "$ADAPTER_DIR/run.sh" >/dev/null 2>&1
status=$?
set -e
if [[ "$status" -ne 1 ]]; then
  echo "FAIL: expected exit 1 for missing args, got $status" >&2
  exit 1
fi

# 2. Missing agent-browser CLI -> exit 1
set +e
PATH="$EMPTY_PATH" bash "$ADAPTER_DIR/run.sh" "https://x.com/alice/status/1890123456789012345" "$VIDEO_FOLDER" >/dev/null 2>&1
status=$?
set -e
if [[ "$status" -ne 1 ]]; then
  echo "FAIL: expected exit 1 when agent-browser missing, got $status" >&2
  exit 1
fi

# 3. Missing .auth-x/ directory -> exit 2
rm -rf "$PROJECT/.auth-x"
printf 'stale\n' > "$VIDEO_FOLDER/report.md"
set +e
PATH="$FAKE_BIN:$PATH" bash "$ADAPTER_DIR/run.sh" "https://x.com/alice/status/1890123456789012345" "$VIDEO_FOLDER" >/dev/null 2>&1
status=$?
set -e
if [[ "$status" -ne 2 ]]; then
  echo "FAIL: expected exit 2 when .auth-x/ missing, got $status" >&2
  exit 1
fi
if [[ -e "$VIDEO_FOLDER/report.md" ]]; then
  echo "FAIL: stale report.md survived missing .auth-x/ failure" >&2
  exit 1
fi

# Create .auth-x/ for remaining tests
mkdir -p "$PROJECT/.auth-x"

# 4. Login wall redirect -> exit 2
set +e
FAKE_AB_MODE=login_redirect PATH="$FAKE_BIN:$PATH" bash "$ADAPTER_DIR/run.sh" "https://x.com/alice/status/1890123456789012345" "$VIDEO_FOLDER" >/dev/null 2>&1
status=$?
set -e
if [[ "$status" -ne 2 ]]; then
  echo "FAIL: expected exit 2 on login redirect, got $status" >&2
  exit 1
fi

# 5. Fetch/eval failure -> exit 3
printf 'stale\n' > "$VIDEO_FOLDER/report.md"
set +e
FAKE_AB_MODE=fetch_fail PATH="$FAKE_BIN:$PATH" bash "$ADAPTER_DIR/run.sh" "https://x.com/alice/status/1890123456789012345" "$VIDEO_FOLDER" >/dev/null 2>&1
status=$?
set -e
if [[ "$status" -ne 3 ]]; then
  echo "FAIL: expected exit 3 on fetch failure, got $status" >&2
  exit 1
fi
if [[ -e "$VIDEO_FOLDER/report.md" ]]; then
  echo "FAIL: stale report.md survived fetch failure" >&2
  exit 1
fi

# 6. Full success -> exit 0 + report.md written + debug dump saved
FAKE_AB_MODE=ok PATH="$FAKE_BIN:$PATH" bash "$ADAPTER_DIR/run.sh" "https://x.com/alice/status/1890123456789012345" "$VIDEO_FOLDER" "$SCRIPT_FILE" >/dev/null
REPORT="$VIDEO_FOLDER/report.md"
if [[ ! -f "$REPORT" ]]; then
  echo "FAIL: report.md not created on success" >&2
  exit 1
fi
grep -q "Alice (@alice)" "$REPORT"
grep -q "15,000" "$REPORT"
grep -q "300" "$REPORT"
grep -q "Hello from synthetic X post!" "$REPORT"
grep -q "My original X draft" "$REPORT"
grep -q "Great synthetic insight!" "$REPORT"
if [[ ! -f "$PROJECT/.cheat-cache/x-session-debug/post_1890123456789012345.json" ]]; then
  echo "FAIL: debug dump JSON not created in .cheat-cache/x-session-debug/" >&2
  exit 1
fi

# 7. Relative script_path with spaces from a different caller directory
CALLER_DIR="$TMP_ROOT/caller dir"
VIDEO_SPACE="$PROJECT/videos/post with spaces"
mkdir -p "$CALLER_DIR" "$VIDEO_SPACE"
printf 'Relative draft content with spaces\n' > "$CALLER_DIR/my draft.md"
(
  cd "$CALLER_DIR"
  FAKE_AB_MODE=ok PATH="$FAKE_BIN:$PATH" bash "$ADAPTER_DIR/run.sh" "https://x.com/alice/status/1890123456789012345" "$VIDEO_SPACE" "my draft.md" >/dev/null
)
grep -q "Relative draft content with spaces" "$VIDEO_SPACE/report.md"

# 8. Nonexistent CHEAT_PROJECT_ROOT -> exit 1 (not exit 2 checking /.auth-x)
set +e
CHEAT_PROJECT_ROOT="$TMP_ROOT/does-not-exist" PATH="$FAKE_BIN:$PATH" bash "$ADAPTER_DIR/run.sh" "1890123456789012345" "$VIDEO_FOLDER" >/dev/null 2>&1
status=$?
set -e
if [[ "$status" -ne 1 ]]; then
  echo "FAIL: expected exit 1 for nonexistent CHEAT_PROJECT_ROOT, got $status" >&2
  exit 1
fi

echo "x-session run.sh contract: all 8 checks passed"
