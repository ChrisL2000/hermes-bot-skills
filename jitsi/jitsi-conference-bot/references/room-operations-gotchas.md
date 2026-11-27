# Room-bot operational gotchas

Failures that look like model problems but are not. Each cost a debugging session.

## A new persona needs a bot block in config

`sip_bot.load_config(key)` falls back to `default_bot` (bob) when `jitsi.bots.<key>` is missing, with
no warning — the bot then registers under the wrong display name no matter what the persona bundle
says. Creating a persona is two steps, not one:

    hermes config set jitsi.bots.<key>.name <Display> --force
    hermes config set jitsi.bots.<key>.room <room> --force
    hermes config set jitsi.bots.<key>.sip.user/sip.server/sip.bind_ip/sip_port ... --force

Verify with `[register] "<Display>" <sip:bot@...>: code=200` in the supervisor log.

## Launch the brain with -u

Without `-u` its stdout is block-buffered into a 0-byte `/tmp/jitsi_brain_listener.log`, so every
"why didn't it answer" is undiagnosable. The supervisor spawns it; keep `-u` in that argv.

## Silent segments mean dead inbound media, not a deaf model

SIP can show `state=CONFIRMED`, re-register 200 OK, and still deliver no audio. Check the segment
file, not the SIP state:

    rms of the newest /tmp/jitsi_bot_work/seg_*.wav   (peak < 0.01 = silence)

All-silent segments after a rejoin = one-way media on that leg; a clean restart of the SIP leg fixes
it. The newest segment is usually mid-write and raises "not a WAVE file" — read the previous one.

## Hold-off can starve real turns

The brain sets `last_reply_at = now + estimated_speech_duration`, and the estimate runs long, so
log lines such as `hold-off (-8.5s of 1s after own speech)` mean it believed it was still talking.
Cap the estimate (6 s) and only let a turn be suppressed when it echoes the last spoken line or the
audio genuinely has not finished.

## The text bridge belongs to the supervisor

`bot/chat_bridge.py` must be spawned and reaped by `sip-supervisor.sh` (trap on EXIT), not started by
hand — otherwise it outlives or predeceases the audio bot and the two identities drift apart.
