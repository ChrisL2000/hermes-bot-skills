# Voice selection and non-speech hearing

Two runtime capabilities that make a persona feel seated rather than generated.

## Auditioning voices

`bot/voice_picker.py` speaks a sample of each available voice **through the bot itself** — it writes
`seg_9NNN.reply.wav` into the brain workdir, which is the exact file the SIP bot plays — so what the
user hears is what the persona will sound like, not a browser approximation.

    --list                  Kokoro (am_*/bm_*), Piper (en_US-*), XTTS clones (xtts:<profile>)
    --play [--only 1,3,5]   speaks each sample with the voice name announced first
    --set <voice>           writes persona.json, republishes the bundle, sets jitsi.bots.<key>.voice

Pitfalls learned the hard way:

* the bot speaks only the **newest** pending `seg_*.reply.wav`, so queue one at a time and wait
  duration + 1.6 s before the next;
* killing the wrapper of a piped command (`... | tail`) leaves the Python picker alive, and it keeps
  queueing samples — the room talks for another minute after `kill`. Install SIGTERM/SIGINT handlers
  that delete the queue, and clear `seg_9*.reply.wav` in the relaunch script.
* a voice set must land in three places or a publish reverts it: the library `persona.json`, the
  published bundle, and `jitsi.bots.<key>.voice` in config.

## Hearing noise

Whisper cannot recognise non-speech: with VAD on it returns nothing, with VAD off it hallucinates a
word (claps and a chord both came back as "You"). Measured on the real model, not assumed.

YAMNet (ONNX, 521 AudioSet classes, ~6 ms per 3.5 s segment) supplies the missing sense in
`brain/noise.py`. Run it **only when whisper returns empty**, so speech turns never pay for it.

* react: laughter family and music above 0.35, in character, never naming the detection
* log only: everything else — a pure tone classifies as "Telephone 0.99 / Alarm 0.97" and a bot that
  answers the phone is worse than one that stays quiet
* cooldowns: laughter 45 s, music 240 s, or music in the room becomes a monologue
* every classification goes to the reasoning channel as `kind=noise`, so the log shows what it heard
  even when it said nothing
