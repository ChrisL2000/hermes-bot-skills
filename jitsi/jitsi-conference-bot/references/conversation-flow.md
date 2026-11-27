# Conversation flow, identity split and ghost-free teardown

How a Jitsi voice bot decides to speak, how the same persona answers in text chat, and how to stop
bots-without-heads piling up in a room. All values are the ones running on zeppo for `chip.turkey`.

## Who speaks when (brain.brain._should_participate)

| condition | result |
|---|---|
| **host window hot** (`HOST_WINDOW`, 15 s after its own turn) | speak — no name, topic or speaker test |
| name/hotword in the turn | speak, always (cooldown still applies) |
| same participant as the live thread | speak while the window is warm — no vocabulary test |
| warm window, first follow-up | speak even with zero shared words |
| warm window, other participant | needs `THREAD_MIN_OVERLAP` shared terms, or a follow-up cue plus ≥1 term |
| cold window | only name, or `INTERJECT_PROB` |

The **host window is the primary gate**; the lexical thread rules below it exist for slow, drifting
conversation and never run while the host window is hot. `_host_arm()` fires on every reply and every
answered turn re-arms it, so an active exchange stays hot indefinitely; `HOST_WINDOW` seconds of
silence lapses it and `_session_reset()` drops `HISTORY`, the thread and spent themes — the SIP call,
the MUC membership and the meeting hold are untouched, so "new session" never means "rejoin".

**A hot window must outrank the cooldown.** The gate can return "speak" while the reply is still
skipped: `would speak (host window hot (11s left)) but within cooldown (6s); skipping`. Inside the
window the only remaining limit is a ~0.5 s anti-double-fire floor — anything larger reads as the bot
ignoring a direct follow-up.

State that makes it work:

- `THREAD_TERMS` — content words of the exchange, seeded by the turn that got attention, extended by
  the bot's own replies, capped at 60.
- `THREAD_PEOPLE` — everyone in the conversation. Membership is the "willing participant" signal and
  is what stops the bot answering a bystander just because the clock is warm.
- the first follow-up must require **nothing**: a person who was just answered rarely reuses the
  bot's words, and a lexical test there kills the conversation before it starts.

### Window decay ("long to start, shorter as it goes")

    conversation_window 120 · window_decay 0.70 · window_floor 18
    120 → 84 → 59 → 41 → 29 → 20 → 18 s

`_effective_window()` must be applied where the window is *renewed after a reply* too, not only in
the gate — otherwise every reply resets it to full and the decay never happens.

### Pace to the room

`LAST_SPOKE_AT` is stamped in `synth()` (every utterance). The gap to the next participant turn feeds
a 6-sample median: ≤8 s brisk, ≥18 s patient, no samples brisk.

    brisk    named 2 s · unprompted 6 s · mid-continuation 1 s
    patient  never below the configured 8 s / 15 s

## Identity split: voice bot vs text nick

The chat bridge joins the MUC as its own occupant, so the text identity is separate from the SIP leg:

- `CHAT_NICK` is derived from `persona.json` name → `Turkey` speaks in chat as **Turkey-chat**.
- `chat_bridge.py` must be pointed at the brain, and the brain's port is not its default: export
  `BRAIN_HTTP="http://127.0.0.1:${BRAIN_HTTP_PORT}"`. Without it the bridge silently posts to :8099
  and every chat mention vanishes while voice keeps working.
- the brain's `/turn` endpoint only binds while the bot is in a call (`_serve_turns` is started inside
  `listen`), so an idle bot answering nothing in chat is expected, not broken.

### Renaming a bot without touching its persona

A rename is an identity change, not a persona change — the corpus, voice, model and every conversation
knob stay exactly as they are. Three fields move together:

    1. personas/<bot>/persona.json   "name" -> the new display name. Do NOT hand-maintain
                                     "hotwords": they default to the first word of the name.
    2. config jitsi.bots.<key>.name  -> the same name (sip_bot passes it into the brain)
    3. restart the unit              -> the launcher recomputes CHAT_NICK from the bundle at start,
                                        so a rename without a restart leaves the OLD chat nick in place

The wake word derives from the name (`_hotwords_for`): first word, lowercased, so "Bob" -> `bob` and
"Bob the Builder" -> `bob`. An explicit `hotwords` list is *extended* with the name, never replaced —
keep it only for nicknames the user also answers to. Renaming therefore needs no wake-word edit at
all; leaving a stale explicit list is what makes a renamed bot answer to its old name.

A rename restarts the leg, and a rejoin **loses moderator**: whoever is already in the room holds
ownership, so the bot comes back as PARTICIPANT and the meeting hold silently disarms. Re-grant
moderator after any rename, or wait until the room is empty so the bot dials in first and takes
ownership.

The SIP user stays as it is (`sip:<olduser>@<pbx>` with a new display name) — renaming the SIP
account means touching FreeSWITCH registration, and a display name is what the room actually shows.
After the restart, verify three strings, not one: the registration line (`[register] "NewName"`), the
brain's `hotwords:` line, and `CHAT_NICK` in the bridge's environment.

## One-word state for a menu bar

`scripts/sip_state.py` collapses systemd state and bot-status into exactly one word —
`stable | strt | trans | shut | error` — writes `~/.hermes/state/sip.bot.state` (plus a JSON twin with
`since`), and runs from a 5 s user timer. The panel serves the same string at `/state`.

- A live leg **is** the evidence. If bot-status has not parsed a call state yet (it re-reads logs on
  restart) but a jigasi leg is present, call it `stable` — reporting `strt` for a healthy call teaches
  the operator to ignore the indicator.
- `since` must only move when the word changes, so a consumer can show duration without extra logic.
- Map `unit failed` and *unreachable for N consecutive polls* to `error`; a single missed poll is not
  an error, it is a stale read.

## Ghost prevention (bot without a head)

The SIP leg belongs to `sip_bot.py`; the brain is a child process. Three rules keep the room clean:

1. **Head watchdog** — poll `swap_state["proc"].poll()` and a TCP probe of the brain port. On loss,
   restart the brain in place (the call never drops). After two consecutive losses, hang up and exit
   so the supervisor re-dials a fresh head. Do not probe for 90 s after dial or before the first
   successful probe; a starting brain looks dead.
2. **Wait for the BYE** — after `hangup()`, pump `ep.libHandleEvents()` for up to ~8 s and only then
   `os._exit`. Exiting straight after hangup aborts the SIP transaction and FreeSWITCH keeps the
   bridge, which is exactly the leg that stays in the room with no head.
3. **Never rmtree the workdir on dial.** It deleted the published persona every time, so the bot
   came back with config defaults and every conversation knob reverted. Clear `seg_*` only, and let
   the published bundle win over config keys (`setdefault`, not `update`).

Symptoms mapped: repeated identical `stats_id` in the member list = stale jigasi presence, not extra
processes; and restarting jigasi does not clear it, only Prosody does (its MUC storage is `memory`,
so the room is destroyed too — everyone must rejoin).

## Transcription on the SIP leg

Audio arrives 20-40 dB down through jigasi, and VAD discards quiet speech as silence: a segment at
peak 0.49 that transcribes to "Hey Bob" without VAD comes back empty *with* `vad_filter=True`. So
`transcribe()` must normalise to ~0.7 peak, run with VAD, and if that yields nothing **retry once
with `vad_filter=False`** before declaring the segment silence.

Before blaming the model for a mute bot, check the actual audio: peak below ~0.02 across the recent
`seg_*.wav` files means nothing is reaching the bot, while healthy peaks with empty transcripts mean
a transcription-filter problem. Two filters eat real speech and are worth knowing: the confidence
guard (`no_speech_prob > 0.6`, `avg_logprob < -1.0`) and `_looks_invented`, whose stock-phrase list
includes "thank you", "mm hmm" and "okay" — a human saying those is indistinguishable from Whisper's
filler and will be dropped.

## Prompt-size trap

A bundle that keeps both the section files and a merged copy of them sends the corpus twice
(observed 51,524 chars vs 25,866). The model then truncates and answers in fragments — the log shows
`reply: 'not'`. `_load_corpus` now skips a file whose body is contained in one already loaded, and any
reply under three words is regenerated once with an explicit "answer in complete sentences" nudge, in
both the text and voice paths.

## Reaping dead bots without killing live ones

A collector that reaps orphan bots/supervisors by process parentage will eventually kill a healthy
bot: between dial attempts the supervisor is up while its child does not exist yet, which looks
identical to an orphan for a few seconds.

- Protect every PID owned by an **active systemd unit** (`systemctl show -p MainPID --value <unit>`)
  plus that PID's children. Identity comes from the unit, never from process shape.
- Remove a lock file only when no bot or supervisor is alive; a stale-lock sweep during startup
  steals the lock from the process that is about to take it.
- Keep the newest instance of a persona and reap the rest — with one-iteration-per-tick collection,
  a duplicate is almost always the older orphan.
- Reap MUC presence separately from processes. Stale occupants are cleared only by a Prosody restart
  (memory-backed MUC), so a janitor must refuse while humans are present and run when the room is
  empty; killing jigasi does not remove them.
