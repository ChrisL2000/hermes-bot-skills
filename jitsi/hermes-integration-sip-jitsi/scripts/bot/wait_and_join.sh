#!/bin/sh
# wait_and_join.sh <room> [bot_key] [max_secs] [wait_secs]
#
# The bot can only JOIN an existing room (Prosody forbids guest room creation),
# so there is nothing to dial until a human opens the meeting. This waits for the
# room to appear in Jicofo and then starts the bot. Use it after any prosody
# recreate, which drops every client and the room with it.
set -u
ROOM="${1:?usage: wait_and_join.sh <room> [bot_key] [max_secs] [wait_secs]}"
BOT="${2:-bob}"
MAX="${3:-1800}"
WAIT="${4:-900}"
HERE=$(cd "$(dirname "$0")" && pwd)
SSH_TARGET="${PRESENCE_SSH:-chrismok@100.83.185.118}"
JICOFO="${JICOFO_CONTAINER:-jitsi-migrate-11248-jicofo-1}"

lower=$(printf '%s' "$ROOM" | tr '[:upper:]' '[:lower:]')
deadline=$(( $(date +%s) + WAIT ))
echo "[wait] waiting up to ${WAIT}s for $lower to exist"
while [ "$(date +%s)" -lt "$deadline" ]; do
  out=$(ssh -o BatchMode=yes -o ConnectTimeout=5 "$SSH_TARGET" \
        "sudo docker exec $JICOFO curl -s localhost:8888/debug/conferences" 2>/dev/null)
  case "$out" in
    *"$lower@muc.meet.jitsi"*)
      echo "[wait] room is live -> starting bot"
      exec "$HERE/../venv/bin/python" "$HERE/sip_bot.py" converse "$ROOM" "$BOT" "$MAX"
      ;;
  esac
  sleep 5
done
echo "[wait] gave up: $lower never opened within ${WAIT}s" >&2
exit 1
