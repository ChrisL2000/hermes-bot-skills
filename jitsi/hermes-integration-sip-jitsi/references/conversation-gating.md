# Conversation gating and provider switching (Jitsi SIP bot)

Depth for the `converse` path: when the bot answers, what it answers with, and how
it announces room changes. Everything here was verified on the live bot.

## 1. Which LLM the brain talks to

The brain is endpoint-agnostic. It reads, at import time:

    BRAIN_LLM_URL       full chat/completions URL (default http://localhost:8081/v1/chat/completions)
    BRAIN_LLM_MODEL     model id (default Qwen3.8-27B)
    BRAIN_LLM_KEY       literal bearer token, optional
    BRAIN_LLM_KEY_FILE  JSON credential file, optional; wins over BRAIN_LLM_KEY
    BRAIN_LLM_KEY_PROVIDER  provider key inside that JSON (default `nous`)
    BRAIN_WAKE_MODE     loose | strict
    BRAIN_VOICE / BRAIN_SPEAKER  defaults for one-shot synthesis (announcements)

`converse` forwards `jitsi.bots.<key>.llm_url`, `.llm_key_file` and `.model` into
the brain subprocess environment.

### Whitelist pitfall (cost a 404 round-trip)

`load_config()` builds the cfg dict from an explicit WHITELIST of bot-block keys.
A key present in config.yaml but absent from that dict is silently dropped, and
the symptom is confusing: persona.json (which carries `model`) applies correctly,
so the log shows the right model id, while the URL is still the local default and
every reply fails with

    [brain.live] reply error: 404 Client Error: Not Found for url: http://localhost:8081/v1/chat/completions

When any new bot-block key has no effect, add it to the whitelist in
`load_config()` FIRST and only then debug the provider.

### OAuth providers (Nous Portal)

Portal credentials live in `~/.hermes/auth.json` under
`providers.<name>.access_token` / `.agent_key`, with `expires_at` ~1h out. Point
`BRAIN_LLM_KEY_FILE` at that file; the brain re-reads it per request and shells
out to `hermes auth refresh <provider>` when less than 5 minutes remain. That
couples a long-running bot to the CLI being installed and signed in — for an
unattended bot prefer a long-lived API key.

Endpoint and model list: `https://inference-api.nousresearch.com/v1/models`
(bearer = access_token/agent_key). It is OpenRouter-shaped: 400+ entries, each
with `pricing.prompt` / `pricing.completion` as per-token decimal strings, so
free models are exactly the entries where BOTH parse to 0. Do not trust model
names or "flash" branding; filter on pricing, then measure.

Benchmark before choosing (persona system prompt + one real meeting question,
`max_tokens` ~120, measure wall time and non-empty content):

- A small non-reasoning chat model answered in ~1.2 s with 31 tokens.
- Models with `reasoning.default_enabled` true, or `reasoning.mandatory` true,
  burned the ENTIRE 120-token budget on hidden reasoning and returned EMPTY
  content at 2.5-2.9 s — unusable for voice at brain's 160-token cap.

## 2. Wake gating

Two gates run before the LLM, in this order: energy, then name.

### Energy gate

faster-whisper emits confident hallucinations on near-silence ("Bob's your
uncle", "Welcome, Bob. My name is Bob."). With a name that starts with the wake
word, those lines trigger real replies, which reads to the user as the bot
answering nobody. `vad_filter=True` does not fix this: it filters speech, not
hallucination.

Compute RMS on the decoded chunk before transcribing:

    import numpy as np
    rms = float(np.sqrt(np.mean(np.square(audio))))
    silent = rms < 0.006          # ~ -44 dBFS; tune per deployment

On silence: write an empty `.txt`, mark the chunk processed, skip STT entirely.
Verified: a synthetic all-zero WAV gates out; real speech does not.

### Name gate

`addressed(transcript, name)` matches by TOKEN OFFSET, not by joining words:

    for start in range(0, min(3, len(words))):
        accumulate tokens from start until normalized(name) matches
        loose  -> match anywhere at start <= 2
        strict -> also require every token before `start` to be a greeting

Greeting set: hey/hi/hello/yo/ok/okay/so/uh/um/good/morning/afternoon/evening.

Behaviour table (name = Bob, strict):

    "Bob, can you hear me?"      True
    "hey Bob what's up"          True
    "good morning Bob"           True       (multi-token greeting)
    "Bob and Alice went"         True       (name leads; not a false positive)
    "the bobcat ran away"        False
    "I told Bob already"         False      (offset 2, but prefix is not a greeting)
    "Welcome, Bob. My name is Bob." False   (hallucinated ambient line)

Unit-test the gate by importing brain.py and setting `brain.WAKE_MODE='strict'`
before calling `addressed()` — the module default is `loose`, so a naive import
test reports the wrong answers.

## 3. Presence announcements

Jicofo exposes per-room membership on its container-local debug port:

    GET localhost:8888/debug/conference/<room-lower>%40muc.meet.jitsi

Response: `chat_room.members` keyed by occupant id, values with `stats_id`,
`role`, `jid`, `is_jigasi`, `is_jibri`, `is_transcriber`.

Wiring used by the bot:

1. Daemon thread polls every `presence_poll_secs` (default 15) over
   `presence_ssh` (`<user>@<jitsi-host>` -> `sudo docker exec <jicofo> curl -s …`).
2. First successful poll is the BASELINE — announce nothing for people already in
   the room, or the bot greets everyone on join.
3. Diff occupant id sets; queue `("join"|"leave", label)` events.
4. Main loop drains the queue at chunk boundaries, synthesizes the template
   (`announce_join` / `announce_leave`, `{name}` substituted) via
   `brain.py reply out.wav "text"`, and plays it with `PJMEDIA_FILE_NO_LOOP`.

Pitfalls:

- Filter self by stats_id prefix, not by the flags: this build reports the jigasi
  participant as `is_jigasi: false`. Skip `^(jigasi|jibri|recorder|transcriber)[-_]`.
- No display names in this payload — only `stats_id` ("Scarlett-wdZ"). Strip the
  trailing `-XYZ` for a readable label; do not promise the user's typed nickname.
- Polling must not run inline: the ssh round-trip is ~1 s and would punch a hole in
  the recording. Thread + queue, speak at chunk boundaries.
- Templates in config.yaml: `hermes config set` refuses values that START with `{`
  (it parses them as YAML flow mappings). Quoting produces literal quote characters
  in the stored string. Write these two keys directly into config.yaml with a
  timestamped backup, then re-read the file to confirm the parsed value.

## 4. Restarting the bot after a config/model change

Config is read once per process; a running `converse` keeps the old model and old
wake mode forever.

1. Find the real python pid (`ps -eo pid,args | awk '/bot\/venv\/bin\/python bot\/sip_bot.py converse/'`).
   `pkill -f sip_bot.py` can match your own shell — target the pid.
2. `kill -TERM <pid>`; then check `fs_cli -x "show channels"` on the registrar. It
   must reach `0 total`. If it does not, the process is wedged: `kill -9`, then
   `uuid_kill <uuid>` for each bridge.
3. The flock in `/tmp/jitsi_sip_bot.lock` is released on exit; launching while an
   old process still holds it fails immediately with "another bot is already
   running". Confirm no `sip_bot.py` process remains before relaunching.
4. After relaunch, verify in the brain log — first line names the model, and the
   wake mode is visible through behaviour, not config:
   `[brain.live] model loaded (name=…, voice=…, model=…)`.
5. Presence works only after a successful call: look for
   `[presence] baseline: N human(s) [...]` before expecting announcements.
