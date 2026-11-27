# "The bot is mute" — ordered diagnosis

Work down this list. Each step has a signature that rules a layer in or out, so you stop guessing.
Do not restart anything until the layer is identified; fixing the wrong layer first has made outages
worse more than once.

## 1. Is it in the room, and is the call up?

    curl -s http://127.0.0.1:8096/status | jq '.bots[]|{persona,call_state_text,jigasi_legs}'
    curl -s http://127.0.0.1:8096/state          # sip.bot.state=stable|strt|trans|shut|error

A `CONFIRMED` call with 1 leg means the SIP side is fine — the fault is above it.

## 2. Is audio arriving? Measure the wav peaks, never the log line

    brain/venv/bin/python - <<'PY'
    import glob, wave, numpy as np, os
    for f in sorted(glob.glob(os.path.expanduser("~/.jitsi_work_<bot>/seg_*.wav")), key=os.path.getmtime)[-10:]:
        w = wave.open(f); a = np.frombuffer(w.readframes(w.getnframes()), dtype=np.int16)
        print(os.path.basename(f), round(float(np.abs(a).max())/32768, 4))
    PY

| peak | meaning |
|---|---|
| exactly 0.0000 on every segment | inbound media is dead — nothing is reaching the leg |
| 0.001-0.01 | real but very quiet SIP audio; normalisation handles it |
| > 0.05 | speech is arriving; the fault is downstream |

"silence (energy gate)" in the log is the same information, less precisely — look at the numbers.

## 3. Dead inbound media → jigasi, not the bot

Signature in `docker logs <jigasi>`:

    SEVERE  Unable to handle format: LINEAR, 48000.0 Hz, 16-bit, Mono, LittleEndian, Signed
    SEVERE  Failed to prefetch: net.sf.fmj.media.ProcessEngine
    SEVERE  RTPConnectorOutputStream.send: No active socket

One set per dial attempt. FMJ refuses the stream, so jigasi neither accepts audio from the SIP leg
nor sends any to it. Restart jigasi, and confirm with step 2 (peaks return) rather than with the
absence of the log line — the same error also appears benignly on some calls.
Also check first: `host-unknown "This server does not serve guest.meet.jitsi"` — a missing guest vhost
makes jigasi fail to connect at all and every call clears ~40 s after the ACK.

## 4. Speech transcribed but no reply → the model path, not the media

If the log shows `seg_NNNN.wav: '<text>' (stt=...)` followed by `replying` and then nothing, the LLM
call is hanging. Check the endpoint before touching the bot:

    tailscale status | grep -i <inference-host>      # 'offline, last seen …' is the answer
    curl -s -m 8 -o /dev/null -w '%{http_code}\n' http://<host>:11434/api/tags
    curl -s http://<host>:11434/api/ps               # size_vram 0.0 GB = model on CPU, will crawl

A host that is simply powered off blackholes the SYN: the call sits in connect for the full timeout
and the ~120 s SIP clear always beats it. The bot then looks mute while transcribing perfectly.
Fix the calling code once (see local-llm-providers/references/failover.md), then bring the host back.

## 5. Model answers are empty → thinking mode

Qwen3.8-class models return `content: null` with the answer in `reasoning` unless thinking is
disabled. A client that only checks "did the request succeed" sends empty strings to TTS and shows
silence. Confirm with one request each way and always send
`chat_template_kwargs={"enable_thinking": false}` for voice turns.

## 6. It answers, but as the wrong character

    grep 'frame:' ~/.jitsi_brain_<bot>.log

`~/personality-builder/.frame.json` holds persona-builder state (`{"character": "Chip", ...}`) and is
prepended to the system prompt. A stale frame overrides the persona name and produces replies like
"I'm not Bob, I'm Chip". Clear the frame when the bot should be a published persona, not a draft.

## 7. Latency, once it is answering

Read `[timing]` lines: `stt`, `llm`, `tts`, `total`. The audio chunk length is a latency floor that
never appears in that line — `chunk_secs` is added to every turn. Measured budgets: stt 0.45-0.55 s,
llm 0.3-1.6 s, tts 0.7-3.6 s depending on reply length. TTS scales with `max_tokens`, so shortening
replies is the cheapest latency win; `chunk_secs` is the second.
