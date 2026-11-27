# Conversation state and the room text channel

Two problems that look unrelated but share a cause: nothing durable holds "who are we talking to,
and on which channel".

## Sticky design frame

State that must survive a brain restart lives in a file, not in a variable:

    ~/personality-builder/.frame.json   {"character": "Fartsworth", "personality": "unsorted/fartsworth"}

- Loaded at startup, before the model is built, and reported by `GET /` so the running process can
  be asked what frame it holds (`character`, `has_frame`, `prompt_chars`, `prompt_tail`).
- Written by one `_capture(tx)` routine shared by the audio loop and the HTTP turn handler.
- The injected line is authoritative in wording, not just in fact:

      CURRENT CHARACTER: <name> (library entry: <type>/<slug>). The name is SETTLED. Never ask for a
      name, never offer alternatives, and if an earlier turn mentions a different name, that turn is
      superseded - this one is correct.

### Name capture patterns

Order matters; the first match wins and the candidate is trimmed to <=4 words.

| Utterance | Pattern |
|---|---|
| "call him Barnaby", "name it Old Tom" | `\b(?:call|name)\s+(?:him|her|it|them|the character)\s+(\S.*)` |
| "his name is X", "the name will be X" | `\b(?:his|her|its|the)\s+name\s+(?:is|will be|should be)\s+(...)` |
| "he's called X" | `\bhe(?:'s| is)\s+called\s+(...)` |
| "fartsworth is fine", "Barnaby works" | `^\s*(word)\s+(?:is fine\|works\|is good\|sounds good\|it is\|then)\b` |
| bare answer | 1-3 words, only when the last thing the bot said was a name question |

The bare-answer rule must depend on `last_reply_asked_name` (set whenever a spoken reply matches a
name question) or every short utterance becomes the character's name. Reject generic words
(`that`, `this`, `it`, `which`, `anything`, `something`) after extraction.

### Why history must be cleared on capture

Before a name exists the bot offers candidates ("Fartsworth, Gribble, or Poot?"). Those turns sit in
`HISTORY` and the model treats them as facts later: asked "tell me about the character", it answers
"He's Blorps". A settled-name line in the system prompt does not beat ten turns of context. Clearing
`HISTORY` on capture and seeding one clean pair fixes both the invented name and the "Barnaby or
Fartsworth?" loop.

The transcript and the event log can both carry such noise from earlier tests. Purge by value
(`grep -i <candidate>`), keep a timestamped backup, and remember the log is also a rebuild source
(`_history_from_log`), so cleaning only `transcript.jsonl` re-imports the junk at next start.

### Make the naming moment a context boundary

Truncating the transcript is not enough: `_history_from_log` rebuilds from the JSONL event log and
re-imports every old candidate. Record a boundary when the frame is written and honour it in the
rebuild:

    .frame.json  {"character": "Fartsworth", "personality": "unsorted/fartsworth",
                  "started_at": 1795615363.15}

    cutoff = frame.get("started_at") or 0
    ...  mark = datetime.fromisoformat(rec["ts"]).timestamp()
         if cutoff and mark and mark < cutoff: continue

Starting a new frame therefore starts a clean conversation without deleting anything — preferable to
purging log lines by value, which only works until the next old turn is written.

### Supervision: the bridge belongs to the bot, not to the session

A chat bridge started by hand outlives or predeceases the bot: after a bot restart the brain's
`/turn` endpoint is down and the bridge sits retrying into nothing, and after a bridge crash nobody
notices. Start it from the same supervisor that runs the bot and reap it with the bot:

```
CHAT_ROOM="$ROOM" CHAT_NICK="${CHAT_NICK:-<bot>-chat}" \
  brain/venv/bin/python -u bot/chat_bridge.py >> "$REPO/logs/chat-bridge.log" 2>&1 &
CHAT_PID=$!
trap 'kill ${CHAT_PID:-0} 2>/dev/null' EXIT INT TERM
```

Log to a file, not to the terminal: the bridge's `-> reply` lines are the only evidence that a posted
message came from the brain rather than a stale queue.

## Command parity between voice and text

The bridge must not be a question-answering sidecar. Route text turns through one `_cmd_text(tx)`
helper (delete/save/publish/open/list/research) before the model is called, using the same regexes the
audio loop uses, and return its reply directly:

- **Arm destructive gates in the brain, not the transport.** `PENDING_DELETE` lives in the process, so
  "delete X" typed in chat and "confirm delete X" spoken in the room form one gate; the confirmation
  must repeat the name (normalise before comparing) and a mismatch clears the armed state.
- **Delete means archive.** Move to `_archive/<timestamp>-<slug>`, write `status: archived` into the
  state, and keep the frame file in step (clearing it if the deleted entry was the live character).
  Exclude `_archive` from `tree()` or soft-deleted entries are advertised as a library category.
- **Deterministic answers short-circuit the model**: name questions and library listings return the
  stored value so chat and voice cannot contradict each other.
- **Leave `publish` wired but untested by default.** It swaps the live persona; proving it needs a
  throwaway character, never the one the room is currently using.

## Room text chat over XMPP

The SIP leg cannot see chat: jigasi bridges audio into the conference, and MUC `groupchat` stanzas go
to XMPP occupants only. A bot that must read and post chat needs a second, chat-only XMPP client.

    brain  <-HTTP /turn->  chat_bridge.py  <-XMPP MUC (wss /xmpp-websocket)->  room

### Brain side

`POST /turn {"text": "...", "source": "chat"}` -> `{"reply": "..."}`, served from a thread inside
`listen()` on `127.0.0.1:8099`. It runs the same path as a spoken turn: capture, knowledge block,
persona guards, `HISTORY` append, transcript append, log event. Do not let the bridge import
`llm_reply` directly — separate process, separate history, contradictory bot.

Read-only questions are answered deterministically here too (name, library listing) before the model
is called, which keeps chat and voice consistent.

### Bridge side (`bot/chat_bridge.py`)

- Join the MUC as a distinct nick (`<bot>-chat`), `<history maxstanzas="0"/>`, display via `<nick/>`.
- Ignore own resource, ignore non-`groupchat` stanzas, dedupe normalised text for 15 s.
- Coalesce bursts (~0.6 s) into one turn; cap reply length (~400 chars) and rate (~one reply / 2 s).
- Reconnect with exponential backoff (1 s -> 60 s) and re-join; a dropped WS is normal, not fatal.
- Write the same JSONL event shape (`channel`, `kind`, `detail=chat_in|chat_out`) so one Kibana
  stream holds voice and text.

### Testing without a second human

Run the bridge, then drive a throwaway client in the same script: connect as `tester`, send
`rt.chat("...")`, and read the pump for a stanza whose resource is not your own. That proves
end-to-end delivery (bridge -> brain -> MUC) in under a minute, and it also surfaces persona leaks
("I'm not Bob") that only appear in the text path.

### Operational traps

- Relaunch the supervisor from a **script file**. A one-liner that both kills and starts
  `sip-supervisor.sh` contains the pattern in its own command line and SIGTERMs itself (exit -15).
- The brain's stdout log can be empty while the process is healthy; ask the process (`GET /`) instead
  of concluding the frame or the persona is missing.
- Assert where a scripted edit landed: `src.index(needle) > src.index('def listen(')` before
  restarting, then confirm the behaviour with a real request.
