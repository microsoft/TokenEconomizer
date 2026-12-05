#!/bin/sh
set -eu

REPO_URL="${TOKENECONOMIZER_REPO:-https://github.com/microsoft/TokenEconomizer.git}"
SCRIPT_DIR=""
case "$0" in
  */*|*.sh)
    if [ -f "$0" ]; then
      case "$0" in
        */*) script_parent=${0%/*} ;;
        *)   script_parent=. ;;
      esac
      SCRIPT_DIR=$(CDPATH= cd -P "${script_parent:-/}" 2>/dev/null && pwd -P)
    fi
    ;;
esac

if [ -n "$SCRIPT_DIR" ] && [ -f "$SCRIPT_DIR/scripts/install_antigravity.py" ]; then
  exec python3 "$SCRIPT_DIR/scripts/install_antigravity.py" "$@"
fi

if ! command -v git >/dev/null 2>&1; then
  echo "Error: git is required to download TokenEconomizer." >&2
  exit 1
fi
if command -v python3 >/dev/null 2>&1; then
  PYTHON=python3
elif command -v python >/dev/null 2>&1; then
  PYTHON=python
else
  echo "Error: Python 3.10 or newer is required." >&2
  exit 1
fi

TMP_DIR=$(mktemp -d "${TMPDIR:-/tmp}/tokeneconomizer-install.XXXXXX")
trap 'rm -rf "$TMP_DIR"' EXIT INT TERM
git clone --depth 1 -- "$REPO_URL" "$TMP_DIR/repo"
"$PYTHON" "$TMP_DIR/repo/scripts/install_antigravity.py" "$@"
