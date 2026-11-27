# Latency tuning that actually moved the number

Measured on the Jitsi voice bot (Chip), end-to-end per turn. Numbers are from the live log, not
estimates.

## What the budget looked like

    stt (whisper small, CPU)   1237 ms
    llm (free portal model)    2200–3200 ms
    tts (kokoro)                300–1500 ms
    plus endpoint chunk wait    up to 3500 ms
    ------------------------------------
    total                      ~5.1 s

## What was changed, and what it bought

| change | before | after | effect |
|---|---|---|---|
| whisper small → base | 1237 ms | 388 ms | −850 ms |
| prompt 54k → 19k chars | 2254 ms | 1812 ms | −440 ms |
| max_tokens 160 → 110 | — | — | shorter replies |
| hold-off 4 s → 2.5 s | 4 s dead air | 2.5 s | feels responsive |

End result: 2.6 s typical, 5.1 s worst case.

**Do not shorten the segment below ~3.5 s to buy latency.** 2.5 s chunks look like a free second and
cost the whole conversation: sentences arrive cut in half ("In all the day it cares up to a
percentage of the message"), the recogniser starts inventing stock phrases on the short clips, and
the bot answers fragments in kind — which the owner reports as babbling. The segment length is a
coherence setting that happens to affect latency; tune STT speed and prompt size instead.

Whisper `base` did mishear one proper noun in six seconds of test audio (Coliseum → Colosseum). That
is the trade: 4× faster for occasional name errors. Keep `small` for a persona where names matter.

## Prompt trimming without losing knowledge

The 54k-char prompt was mostly encyclopedic sections that are only needed occasionally. Move them to
`personas/_knowledge/<persona>/*.md` — outside the bundle, so `publish` does not concatenate them, but
inside the RAG roots, so `rag_lookup` retrieves them on demand. Leave a short index section in the
corpus that names the topics so the model knows to expect them. Verified after trimming: asked about
a lighthouse that now lives only in the notes, and the answer still carried the detail.

## Two bugs the tuning exposed

**Quiet SIP legs look like silence.** jigasi delivered normal speech at peak 0.0047–0.0212 while the
gate tested RMS against 0.010 — every real utterance was discarded as silence and the bot appeared
deaf while the call was CONFIRMED. Fix: normalise audio before transcription (scale peak to 0.7 when
peak > 0.0005), and gate on **peak** (< 0.004 = silence), not RMS. RMS is the wrong statistic when
AGC on the far side is unknown.

**Name capture eats sentence openers.** "So, ..." became a character name, which injected a bogus
`CURRENT CHARACTER: So` frame into the system prompt for every turn. Any capture regex needs a
stoplist of discourse markers (so, well, yeah, ok, anyway) plus a minimum length, and must never
accept the persona's own name.

## Participation is part of the feel

Latency that ends in silence reads as breakage. A hotword-only policy needs an *open* window — but
which event opens it is a product decision, and the two machines differ:

* "answer only when addressed, and for N seconds after it speaks" → set `ACTIVE_UNTIL = now + N` in
the **reply path only**; being named just triggers one reply.
* "a name-call opens N minutes" → also set it on the name hit.

Refresh on each of its own turns, keep a ~3 s cooldown so it does not answer the same sentence
twice, and log which rule opened the window (`conversation window: 90s after its own turn`) so the
behaviour is auditable without talking into the room.
