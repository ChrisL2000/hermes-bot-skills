# Wiring a persona brain over the native WebRTC transport

Recipe for the most useful bot shape: a character that hears the room, answers in voice, and never
touches SIP, Jigasi, or a gateway adapter. Transport is the native Jingle/aiortc client; the brain
is whisper STT + local LLM + piper TTS.

## Shape

    room audio (48 kHz float32 from audio_in())
      -> energy gate + trailing-silence segmentation   (one STT call per utterance, not per chunk)
      -> faster-whisper transcribe
      -> non-speech guard
      -> local LLM with the persona system prompt (room tools available)
      -> piper TTS to WAV
      -> resample to 48 kHz s16 mono, push into PcmTrack

Keep segmentation client-side. Sending every 20 ms chunk to STT is both expensive and useless: you
cannot answer a half-syllable, and the LLM call dominates latency anyway.

## Persona definition

One JSON file per character, e.g. `brain/persona/<key>.json`:

    {"name": "Bob", "wake_name": "Bob", "voice": null,
     "reasoning_effort": "off",
     "system_prompt": "You are <character>, speaking out loud in a live voice meeting. ..."}

Rules that belong in every voice persona prompt:

- Say plainly it is speech, not writing: no lists, no markdown, no stage directions, no emoji.
- Cap length ("at most two sentences unless asked to expand") — TTS length is the user's patience.
- Forbid meta-talk ("never mention being an AI/bot"), and answer what was actually said rather than
  declaiming at random.
- Keep the abuse aimed at abstractions, never at the person speaking, if the character is profane.

## Silence must be "no packets", not "zero samples"

A bot that streams digital silence continuously is audible: Opus encodes zeros as tiny comfort-noise
payloads roughly 50 times a second, which decodes as a low buzz. The tell is diagnostic: the buzz
exists only while the bot is connected and vanishes the moment it leaves.

Correct mechanism: block inside the track's `recv()` when the queue is empty, so the sender emits
**no RTP at all**. In aiortc:

    while chunk is None:
        try:    chunk = await asyncio.wait_for(self._queue.get(), timeout=1.0)
        except asyncio.TimeoutError: continue      # still idle: emit nothing

Keep the old behaviour behind an env flag (`JITSI_IDLE_FRAMES=1`) for A/B testing, never as the
default. Do not reach for `sender.replaceTrack(None)` to silence a bot: it removes the sender the
accept declared a `<source>` for, and it is not needed once `recv()` blocks.

Prove which side the noise is on with a receive-only participant: join with no outbound track the
accept declares no `<source>` for. If the human reports silence with that bot present, the audio came
from your stream, not their capture chain.

## Level gate calibration

Voice rooms are quieter than test tones. Speech at -60 dBFS with occasional near-full-scale bursts
is normal for a laptop mic, so a gate tuned by ear drops every utterance and the bot looks deaf.

- Start the gate around 0.002 float RMS (-54 dBFS) and tune from measurement.
- Log the observed peak RMS every few seconds, inside the receive loop. Without it you cannot
  distinguish "nobody spoke" from "the gate is too high", and you will debug the transport when the
  real problem is a threshold.

## Whisper hallucinates words from hums and tones

Continuous low-frequency audio comes back as `"MMMMMMMMMM"`, `"aaaaaa"`, or a repeated syllable, and
a persona bot will happily answer it. Guard before the LLM: require at least one 2+ letter word, more
than two distinct letters when the string is long, and a plausible vowel fraction.

## Local-model pitfalls that look like dead pipelines

- **Conversation history must be `(role, content)` tuples**, not dicts, if the brain module unpacks
  it as such: dicts iterate their keys, the request body becomes `role="role"`, and vLLM answers
  400 Bad Request. A 400 on the first reply is this, not auth.
- **Thinking leaks into `content` on some local stacks.** With reasoning enabled the model emits an
  analysis of what it is about to say, and that is what gets spoken. Set the persona's
  `reasoning_effort` to `off` and confirm by a raw call that `content` is a spoken line.
- **`replaceTrack` is synchronous in aiortc**; awaiting it raises `TypeError: object NoneType can't
  be used in 'await' expression`, which surfaces as a chatty `[say] failed` line and no audio.

## Who is speaking: voiceprints + roster

JVB mixes the room into one stream, so attribution has to come from the audio itself. Recipe that
works offline on CPU with no torch:

- Embeddings: `pip install sherpa-onnx`, model `3dspeaker_speech_campplus_sv_zh-cn_16k-common.onnx`
  (~27 MB, 192-d). API differs by version: 1.x `extractor.compute_embedding(stream)`, 2.x
  `extractor.compute(stream)` — try both rather than pinning a version.
- Feed 16 kHz mono float32. Decode anything (48 kHz TTS, room WAV) through `av.AudioResampler`.
- Normalise the vector, match by cosine, threshold ~0.62 for CAM++. Same voice across turns scores
  near 1.0 on a re-embed and 0.1 against a different speaker — check both before trusting a
  threshold.
- Keep a running average per profile (not every utterance), plus nicks, MUC sessions, first/last
  heard, turns, and a decaying rudeness score (exponential, half-life ~30 min). Persist to JSON beside
  the brain so identities survive restarts.
- Minimum ~1 s of audio to enrol; shorter utterances match unreliably and pollute the average.
- Naming: a brand-new voice cannot be named from audio. Pass a nick hint only when exactly one human
  occupant is present; with several humans the profile is tracked but stays unnamed until it is seen
  again unambiguously.

Roster, which is the other half:

- Parse MUC `<presence from="room@muc/<resource>">` and read
  `<nick xmlns="http://jabber.org/protocol/nick">`. Store
  `occupants[resource] = {"nick": display or None}`; `type="unavailable"` removes.
- **Capture presence in BOTH the session-initiate wait loop and the steady-state I/O loop.** Occupant
  presence arrives immediately after our own join, while the join loop is still draining the socket
  looking for `session-initiate`; anything not handled there is discarded and the roster stays empty
  even though the room is populated.
- `nick=None` is load-bearing: `focus` (Jicofo) is an occupant with no nick element. Treating its
  resource as a human breaks the "exactly one human" test and disables naming for real users.
- A participant's IP is not obtainable this way or any other way from the bot's vantage point: media
  is relayed by the bridge, so the only addresses visible belong to the bridge itself.

## Mood as a state machine

```
MOODS = {"chill": (prompt_line, None),          # default, re-rolled freely
         "philosophic": (prompt_line, (120, 240)),
         "up": (prompt_line, (60, 180)),
         "down": (prompt_line, (60, 180))}
```

Roll with `random.choices` over weights on each turn when `now > mood_until`, log `[mood]`, and put the
mood's line in the prompt after the persona body. Unpack the tuple (`desc, life = MOODS[mood]`) so a
table edit cannot shift an index. Keep the default mood dominant (roughly 3/4 of turns) — a character
whose rarer moods fire often reads as broken rather than interesting, and the user will say
"it's too one-sided" or "it's crazy now", not "adjust the weights".

## Debug ladder — in this order

1. `[level] peak_rms=... started=...` — are frames arriving at all, and does anything cross the gate?
2. `[heard] <text>` — did STT produce words (not a hum)?
3. `[speaker] <profile>` — who did the voiceprint match; is it a new profile on a voice you have
   already heard (threshold too strict, or too little audio to enrol)?
4. `[mood] <name>` — did the state machine run, or did the turn die before it?
5. `[say] <text>` / `[mute] <reason>` / `[quiet]` / `[patience]` — which branch decided the turn?
6. Ask the human whether they heard it. Connection state cannot tell you this.
7. No output at all after a working run: grep the log for a crash line. A dead `converse` task looks
   exactly like a connected, silent bot.

Run every long-lived instance with `python -u` and flush per line. A `nohup ... > log 2>&1`
redirect block-buffers stdout, so a working bot and a dead one look identical for as long as the
buffer holds — and you will "diagnose" a bug that is only a log you cannot see.

## Before acting on a live test, measure the state

Messages queued by the user carry no timestamp; you can order them but cannot tell whether an
instruction is seconds or minutes old. For any live audio test, re-derive the state before claiming
it is still valid: `date`, the process's elapsed time, and the room's membership from Jicofo. Two
bots in one room, a bot the user has already killed, or an empty room all invalidate a conclusion
that otherwise looks clean.
