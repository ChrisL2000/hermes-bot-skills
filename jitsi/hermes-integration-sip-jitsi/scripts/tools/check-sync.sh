#!/bin/sh
# The live bot/brain sources are canonical at ~/src/jitsi-hermes-bot.
# This skill ships copies under scripts/. Run this before cutting a release:
#   scripts/tools/check-sync.sh [SRC_DIR]
set -e
SRC="${1:-$HOME/src/jitsi-hermes-bot}"
HERE=$(cd "$(dirname "$0")/../.." && pwd)
rc=0
for pair in "bot/sip_bot.py:scripts/bot/sip_bot.py" "brain/brain.py:scripts/brain/brain.py"; do
  a="$SRC/${pair%%:*}"; b="$HERE/${pair##*:}"
  if diff -q "$a" "$b" >/dev/null 2>&1; then
    echo "OK      $a"
  else
    echo "DRIFT   $a != $b"; rc=1
  fi
done
exit $rc
