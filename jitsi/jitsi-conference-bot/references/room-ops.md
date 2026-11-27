# Operating the bot in a live room

Hard-won rules from running a SIP/voice bot in a real Jitsi room. Each one cost an outage or a
restart loop to find.

## Ghost occupants: the bot appears N times

Symptom: jicofo shows several members with the **same stats_id**, all `jigasi-…`, while locally there
is exactly one `sip_bot.py`.

- The ghost is a **MUC presence entry**, not a process. Restarting jigasi does not clear it; restarting
  Prosody does, and that drops every human in the room too.
- Cause: the bot process was killed before pjsua sent BYE, so jigasi keeps the conference open and the
  next dial adds another occupant.
- Prevention: in the bot's systemd unit set `KillSignal=SIGINT` + `TimeoutStopSec=25`, so the signal
  reaches the handler that calls `hangup()`.
- Reaper: `scripts/ghost-janitor.py` compares jigasi legs against actual bot processes per room and
  restarts Prosody **only when ghosts exist and no human is present**, then re-dials. Dry-run by default.

Count check: `curl localhost:8888/debug/conference/<room>@muc.meet.jitsi` in the jicofo container.

## Process reaping: never trust parentage alone

A supervisor whose bot is mid-dial has no child for a few seconds and looks exactly like an orphan.
`scripts/bot-gc.py` therefore protects every PID that is the MainPID of an active unit plus its
children, and only removes lock files when no bot or supervisor is alive. Getting this wrong killed a
live bot once.

## Restart order after touching Prosody

Prosody restart → jvb restart → jicofo restart, in that order, or jicofo keeps a cached dead bridge and
every join fails with `Unexpected error returned by the bridge` while all containers look healthy.

MUC storage is `memory`: a Prosody restart destroys every room. With `restrict_room_creation = true`
and no human account in `auth.meet.jitsi`, nobody can recreate it — not the user, not the bot — and the
site looks dead while returning HTTP 200. Either keep room creation open or have a moderator token
ready before restarting Prosody.

## Editing Prosody config on stable-11248

The container rootfs is read-only, so `docker cp` fails with `container rootfs is marked read-only` and
`sed -i` inside it fails on the temp file. The bind mount is editable from the host:

    /root/.jitsi-meet-cfg/prosody/config/conf.d/jitsi-meet.cfg.lua

That file is **not regenerated** on restart, so host-side edits persist. `AUTH_TYPE` changes do go
through `.env` + `docker compose up -d` (recreates prosody and jicofo, leaves web alone).

## Hot persona swap (no dropped call)

The SIP leg belongs to pjsua/jigasi, not to the persona. `brain.listen()` re-reads `persona.json` +
corpus in place on SIGUSR1 and via a 2 s mtime watcher, so publishing a new bundle into the workdir
swaps the personality mid-conversation.

- Signal the **sip_bot child**, never `MainPID` — the main process is the bash supervisor, whose default
  SIGUSR1 action is to die, taking the whole tree with it.
- When the room is empty there is no bot process to reload; the next dial picks the new bundle up, so
  report that instead of claiming a dropped call.
- Knobs re-read on swap: system prompt, voice, hotwords, model, llm_url, conversation window, thread
  gate. Anything else needs a restart.

## Chat bridge and the brain endpoint

The text endpoint (`/turn`) only binds while the bot is in a call, because it is started inside
`listen()`. An idle probe returns `http=000` — that is expected, not a fault.

The bridge defaults to `127.0.0.1:8099` while the brain binds `BRAIN_HTTP_PORT` (8097). If the launcher
exports the port but not `BRAIN_HTTP`, room chat is silently dropped while voice keeps working. Derive
`BRAIN_HTTP` from the port, and set `CHAT_NICK="<persona name>-chat"` so the text identity matches the
voice persona.

## Conversation gating (who gets answered)

Three independent gates, in order:

1. **address** — name/hotword wins over everything; answer fast (2 s).
2. **thread** — inside the warm window, the people already in the conversation keep the floor. Nobody
   else gets in without sharing a thread term.
3. **pace** — median time the room takes to answer the bot: ≤8 s brisk (cooldowns collapse to 2 s / 6 s /
   1 s), ≥18 s patient (never below the configured 8 s / 15 s). No samples = brisk.

The window opens full on the reply and decays per exchange (0.72, floor 15 s); the first follow-up needs
**no** shared vocabulary, then 1 term, then 2. Requiring vocabulary on the first follow-up is the single
easiest way to kill a conversation before it starts.
