# Turkey live profile (fast local conversational configuration)

What is actually deployed for `chip.turkey` on zeppo as of 2026-11-26, why each value is what it is,
and where each one has to be written for it to survive a dial.

## Where the values must live

    <repo>/personas/<bot>/persona.json     ← the bundle. sip_bot copies it into the workdir on EVERY
                                              dial, so tuning anything else is overwritten.
    <repo>/personas/<bot>/corpus/*.md      ← the character
    ~/.hermes/config.yaml jitsi.bots.<bot> ← SIP, room, endpoint, chunk_secs, whisper_threads
    workdir (BOT_WORKDIR)                  ← derived; audio scratch lives here, do not author here

`persona-swap.sh` now publishes to the bundle AND the workdir for this reason. Tuning the
`personality-builder` version directory alone changes nothing at runtime — that is the source for
publishing, not the source the bot reads.

## The configuration

| key | value | why |
|---|---|---|
| `model` | dolphin-ashhlimarp:q4-32k | local 7B on aireenpc, ~54 tok/s, 13 GB, the conversational voice |
| `llm_url` | http://aireenpc:11434/v1/chat/completions | primary |
| `llm_fallback_*` | http://zeppo:8081/v1 · Qwen3.8-27B | only when the 7B is gone |
| `wake_mode` | name | speak when addressed, not to the room |
| `max_tokens` | 100 | short spoken turns; the old 140 produced monologues and slower TTS |
| `history_turns` | 6 | smaller prompt, faster prompt-eval, still enough continuity |
| `conversation_window` | 120 | starts long |
| `window_decay` / `window_floor` | 0.70 / 18 s | 120 → 84 → 59 → 41 → 29 → 20 → 18 |
| `thread_min_overlap` → `_max` | 1 → 2, tighten every 3 turns | the gate hardens as the thread matures |
| `cooldown` | 2.0 | addressed turns answered immediately (brisk pace still shortens this) |
| `reply_prob` / `interject_prob` | 0 | no random interjections |
| `min_words` | 3 | ignore fragments |
| `chunk_secs` (config) | 2.5 | hard floor on reply latency: the brain only sees a finished chunk |
| `whisper_threads` (config) | 8 | CPU has 12; cuts STT on the small model |

## Measured live

    voice turn   stt 568-586 ms · llm 295-945 ms · tts 704-1869 ms · total 1758-2743 ms
    text turn    2.3-2.4 s round trip, 25-33 word replies
    corpus       25,866 chars (dedupe active — a doubled bundle produced fragments)

## Levers, in the order they pay off

1. `chunk_secs` — dominates perceived latency. 3.5 → 2.5 removed ~1 s. Below ~2 s the segmenter
   starts cutting speech and the brain retries partial wavs.
2. `max_tokens` — shorter reply, shorter TTS; TTS was 1.9 s on a long line vs 0.7 s on a short one.
3. `history_turns` — every turn is prompt tokens on a 7B; 8 → 6 is free.
4. Whisper model size — `base` would save ~300 ms of STT at a real accuracy cost; not taken.
5. Model swap — the 27B is more faithful but slower per token; wrong trade for a live voice room.

## Promoting a persona to gold

A persona that has been verified live is **frozen** as gold, not edited further: the next change is a
new version, so gold always means "this exact configuration worked".

1. In `personas/<bot>/persona.json` add `status: "gold"`, `gold_since: <YYYY-MM-DD>`, `gold_reason`
   (what was verified, not praise), `gold_model`, `gold_fallback`. Mirror the same keys into the
   personality-builder version directory so the publishing source agrees with the deployed bundle.
2. Append a block to the persona library's `VERSIONS.md`: model, measured latency, flow values,
   identity split, and what was verified.
3. `personas/` is a git **submodule** — commit and tag INSIDE it (`gold-<persona>-<date>`), then bump
   the pointer from the parent repo. A tag made in the parent records nothing about the persona.

Claim gold only on evidence: the gate cases pass, replies are full sentences on the live model, there
is one SIP leg and no ghost occupants, and latency comes from the brain log's `[timing]` lines rather
than from a text probe (the text path skips STT and TTS and always looks faster than the room does).
