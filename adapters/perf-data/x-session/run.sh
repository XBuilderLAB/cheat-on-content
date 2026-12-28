#!/usr/bin/env bash
#
# x-session adapter wrapper (powered by agent-browser CLI)
#
# Usage:
#   bash run.sh <tweet_url_or_id> <video_folder> [<script_path>]
#
# Output: writes report.md INTO <video_folder>.
# Exit codes:
#   0 = success (report.md written)
#   1 = usage error or missing dependency (agent-browser / python not installed)
#   2 = not logged in or session expired (.auth-x/ missing or redirected to login)
#   3 = fetch/parse failed (or report.md not produced)

set -uo pipefail

TWEET_TARGET="${1:-}"
VIDEO_FOLDER="${2:-}"
SCRIPT_PATH="${3:-}"

if [[ -z "$TWEET_TARGET" || -z "$VIDEO_FOLDER" ]]; then
  echo "Usage: bash run.sh <tweet_url_or_id> <video_folder> [<script_path>]" >&2
  exit 1
fi

# Resolve adapter source directory
ADAPTER_DIR="$( cd -- "$( dirname -- "${BASH_SOURCE[0]}" )" &> /dev/null && pwd )"

# Ensure video_folder exists and resolve absolute path portably (macOS/Linux)
mkdir -p "$VIDEO_FOLDER"
VIDEO_FOLDER_REAL="$( cd "$VIDEO_FOLDER" && pwd )"
REPORT_PATH="$VIDEO_FOLDER_REAL/report.md"

# Remove stale report and clean up partial output on failure
rm -f "$REPORT_PATH"
cleanup_report_on_failure() {
  local status=$?
  if [[ "$status" -ne 0 ]]; then
    rm -f "$REPORT_PATH"
  fi
}
trap cleanup_report_on_failure EXIT

# Check agent-browser CLI dependency
if ! command -v agent-browser >/dev/null 2>&1; then
  cat >&2 <<'EOF'
Error: agent-browser CLI is not installed.

Install it first:
  npm i -g agent-browser && agent-browser install

Then re-run this command.
EOF
  exit 1
fi

# Resolve project root:
#   1. explicit CHEAT_PROJECT_ROOT env var
#   2. nearest ancestor containing .cheat-state.json
#   3. fallback: two levels above <video_folder> (matching videos/<slug>/ layout)
find_project_root() {
  local dir="$VIDEO_FOLDER_REAL"
  while [[ "$dir" != "/" && -n "$dir" ]]; do
    if [[ -f "$dir/.cheat-state.json" ]]; then
      printf '%s\n' "$dir"
      return 0
    fi
    dir="$( dirname "$dir" )"
  done
  return 1
}

if [[ -n "${CHEAT_PROJECT_ROOT:-}" ]]; then
  if [[ ! -d "$CHEAT_PROJECT_ROOT" ]]; then
    echo "Error: CHEAT_PROJECT_ROOT directory does not exist: $CHEAT_PROJECT_ROOT" >&2
    exit 1
  fi
  PROJECT_ROOT="$( cd -- "$CHEAT_PROJECT_ROOT" && pwd )"
elif ! PROJECT_ROOT="$(find_project_root)"; then
  PROJECT_ROOT="$( dirname "$( dirname "$VIDEO_FOLDER_REAL" )" )"
fi

# Locate Python 3 (stdlib only — no venv required)
if [[ -n "${CHEAT_PYTHON:-}" ]]; then
  PYTHON="$CHEAT_PYTHON"
elif [[ -x "$PROJECT_ROOT/.venv/bin/python" ]]; then
  PYTHON="$PROJECT_ROOT/.venv/bin/python"
elif [[ -x "$PROJECT_ROOT/.venv/Scripts/python.exe" ]]; then
  PYTHON="$PROJECT_ROOT/.venv/Scripts/python.exe"
elif command -v python3 >/dev/null 2>&1; then
  PYTHON="python3"
elif command -v python >/dev/null 2>&1; then
  PYTHON="python"
else
  echo "Error: python3 not found — install Python 3.10+ first." >&2
  exit 1
fi

# Verify persistent login profile directory exists
if [[ ! -d "$PROJECT_ROOT/.auth-x" ]]; then
  cat >&2 <<EOF
Error: Not logged in to X (missing $PROJECT_ROOT/.auth-x/).

First-time login (one-shot):
  cd "$PROJECT_ROOT"
  $PYTHON "$ADAPTER_DIR/review.py" login

A browser window will open — log in to X.
Your session profile will be saved to .auth-x/ for future runs.
EOF
  exit 2
fi

# Resolve optional script path to an absolute path before changing cwd to PROJECT_ROOT
SCRIPT_PATH_REAL=""
if [[ -n "$SCRIPT_PATH" ]]; then
  if [[ -f "$SCRIPT_PATH" ]]; then
    SCRIPT_DIR="$( cd -- "$( dirname -- "$SCRIPT_PATH" )" && pwd )"
    SCRIPT_PATH_REAL="$SCRIPT_DIR/$( basename -- "$SCRIPT_PATH" )"
  else
    echo "Warning: script file not found: $SCRIPT_PATH" >&2
  fi
fi

cd "$PROJECT_ROOT"
export CHEAT_PROJECT_ROOT="$PROJECT_ROOT"
export CHEAT_VIDEOS_DIR="$( dirname "$VIDEO_FOLDER_REAL" )"
export CHEAT_OUTPUT_DIR="$VIDEO_FOLDER_REAL"
export PYTHONUTF8=1

echo "[x-session] fetching post=$TWEET_TARGET into $VIDEO_FOLDER_REAL"
if [[ -n "$SCRIPT_PATH_REAL" ]]; then
  "$PYTHON" "$ADAPTER_DIR/review.py" post "$TWEET_TARGET" --out "$VIDEO_FOLDER_REAL" --script "$SCRIPT_PATH_REAL"
  status=$?
else
  "$PYTHON" "$ADAPTER_DIR/review.py" post "$TWEET_TARGET" --out "$VIDEO_FOLDER_REAL"
  status=$?
fi

if [[ "$status" -ne 0 ]]; then
  exit "$status"
fi

if [[ ! -f "$REPORT_PATH" ]]; then
  echo "Error: report.md was not produced in $VIDEO_FOLDER_REAL" >&2
  exit 3
fi

echo "report.md written to $REPORT_PATH"
exit 0
