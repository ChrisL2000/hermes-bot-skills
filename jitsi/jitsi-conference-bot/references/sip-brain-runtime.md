# SIP brain runtime — wake modes, latency, teardown

How the pjsua2/jigasi bot's brain process behaves, how to configure it, and how to measure it.
Applies to `bot/sip_bot.py` spawning `brain/brain.py listen <name> <workdir>`; the same brain module
serves the native-WebRTC persona path.

## Process split

    sip_bot.py          pjsua2 SIP leg; writes segments to <workdir>/seg_NNNN.wav (+ .done markers),
                        spawns the brain, plays <seg>.reply.wav back into the call
    brain.py listen     watches the workdir: energy gate -> STT -> decide -> LLM -> TTS -> reply.wav

Everything interesting is in the brain child's log (`/tmp/jitsi_brain_listener.log` by default), NOT
in sip_bot's output, which is pjsua2 `conference.c` / `wav_writer.c` noise. Triage order:
`[register] ... code=200` → jigasi's member present in Jicofo → the brain log.

## Wake modes

| `wake_mode` | behaviour |
|---|---|
| `any` | the bot's name may appear anywhere in the chunk |
| `participate` | answer substantive turns with probability `reply_prob` |
| `always` | answer every non-silent chunk — the real "no wake word" mode |

"Open, no wake word" is `always`. `any` still requires the name and is the usual source of "I
configured it and it still ignores me". A name-address is checked BEFORE any length/filler gate, so
"Hey Bob." is answerable.

## Configuration precedence (source of two lost hours)

Three writers exist for the same knobs:

1. `bot/sip.json` → `bot.get("wake_mode")` etc. → written into `<workdir>/persona.json` and into the
   brain child's environment.
2. `<workdir>/persona.json` → read by `brain.listen()` and applied over module defaults.
3. Environment (`BRAIN_WAKE_MODE`, `BRAIN_REPLY_PROB`, `BRAIN_COOLDOWN`, `BRAIN_ECHO`, …).

An explicit environment value must WIN over 1 and 2, otherwise a one-off run cannot override shipped
persona config and the flag looks ignored. After changing it, prove what the running child actually
got:

    B=$(pgrep -f "[b]rain/brain.py" | head -1)
    tr '\0' '\n' < /proc/$B/environ | grep -E 'BRAIN_(WAKE_MODE|REPLY_PROB|COOLDOWN|ECHO)'

A shell that exported the value proves nothing about the child; a child spawned with a copied
environment shows exactly what the process will use.

## Reply gating, in order

1. energy gate (silence segments carry no transcript)
2. mic-echo guard: a transcript matching the bot's own last reply is discarded
3. speak decision (`_should_participate`): name-address first, then length/filler filters, then
   `participate` probability
4. cooldown: full `REPLY_COOLDOWN` for unprompted turns, ~2 s for a name-address
5. LLM → `_speakable` → TTS → `reply.wav`

Read the log against this list — every refusal prints its reason (`too short`, `not addressed`,
`within cooldown`, `echo of own reply`), so "it said nothing" is always one specific gate.

## Latency rig (echo mode)

    PYTHONPATH="$PWD/brain" BRAIN_ECHO=1 BRAIN_WAKE_MODE=always BRAIN_REPLY_PROB=1.0 \
      BRAIN_COOLDOWN=1 bot/venv/bin/python -u bot/sip_bot.py converse <room> <persona> 1800

`BRAIN_ECHO=1` repeats the transcript instead of calling the model and logs `llm=0`, so
`[timing] seg=… wall=… stt=… llm=0 tts=… total=…ms` measures the audio path alone.

- Disable the mic-echo guard while echoing (every reply IS the previous utterance, so repeats get
  filtered and the run stalls after one measurement).
- Treat a segment that cannot be parsed as a WAVE file as "pjsua still flushing" and skip it quietly;
  a half-written segment is not a bug worth a retry inside the same second.
- Baseline on this host: STT ~0.9–1.0 s, TTS ~0.3–0.5 s, total ~1.2–1.5 s. Anything slower is the
  model or the network, not the media path — measure before swapping models.

## Teardown

`pjsua_call_set_user_data: Assertion 'call_id < max_calls' failed` (SIGABRT, exit 134) is
`libDestroy()` walking a call slot a Python `Call` subclass once occupied. It fires even when no call
is currently active, so a guard conditioned on "a call is live" does not protect it. Set a module
flag in the `Call` subclass `__init__`, and after the BYE is on the wire: flush stdout/stderr and
`os._exit(0)` instead of calling `libDestroy()`. A supervisor that restarts on crash is a workaround,
not the fix.

## Persona knobs worth knowing

- `system_prompt`, `voice`, `model`, `speaker`, `cooldown`, `reply_prob`, `max_tokens`, `wake_mode`,
  `reasoning_effort`, `history_turns`, `tools` — all read from `persona.json`.
- Keep spoken replies short (`max_tokens` ~160, or a 70-token cap for always-on) and the cooldown
  non-zero, or an always-on bot monopolises the room.
- A reasoning model whose thinking leaks into `content` speaks an analysis of its answer; set
  `reasoning_effort` off and verify with one raw completion.
