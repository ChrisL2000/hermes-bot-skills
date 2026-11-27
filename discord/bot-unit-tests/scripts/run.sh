#!/usr/bin/env bash
# Wrapper: run the Zeppo bot test suite as OS user 'zeppo' (reads zeppo's
# 0700 files) via the scoped sudo rule that permits /home/zeppo/.hermes/
# hermes-agent/venv/bin/*. The script itself lives in chrismok's skills dir,
# so it is fed via stdin.
set -euo pipefail
TIER="${1:-all}"
SCRIPT="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)/zeppo_bot_test.py"
test -f "$SCRIPT" || { echo "wrapper: missing $SCRIPT" >&2; exit 2; }
sudo -n -u zeppo /home/zeppo/.hermes/hermes-agent/venv/bin/python3 - "$TIER" < "$SCRIPT"