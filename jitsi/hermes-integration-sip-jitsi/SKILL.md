---
name: hermes-integration-sip-jitsi
description: "Recreate the Hermes-FreeSWITCH-Jigasi-Jitsi voice gateway."
version: 0.4.2
author: chrismok, Hermes Agent
license: MIT
platforms: [linux]
metadata:
  hermes:
    tags: [jitsi, sip, freeswitch, jigasi, webrtc, pjsua2, voice, meetings]
---

# Hermes -> SIP -> Jitsi gateway

## When to Use

Use when you need to recreate, extend, or debug the SIP voice path that lets a
Hermes agent call into a named meet.dobbscloud.com conference as a participant.
Covers all three pieces (FreeSWITCH registrar, Jigasi gateway, pjsua2 bot
client), their build steps, and the gotchas that break them.

A voice path that lets a Hermes agent place a call into a named conference on
meet.dobbscloud.com as a native participant. The bot registers as a SIP user to
a FreeSWITCH registrar, dials the `jigasi` extension, and Jigasi (Jitsi's own
SIP gateway) bridges that call into the target room with the bot appearing as
getBotType()==='jigasi'.

Topology is THREE physical pieces + one client, chained. Nothing here encrypts
or fabricates audio intelligence — the whole path only moves PCM/RTP. STT/LLM/TTS
lives in a separate brain process (see jitsi-conference-bot skill for the
ears-and-mouth/brain split).

Companion skills: `jitsi-operations` (meet.dobbscloud.com policy, room cap,
front door, admin plane) and `jitsi-identity-admin-plane` (CA chain, mTLS console,
settings applier).

## Component inventory

| # | Piece | Host | Tailnet IP | What it is |
|---|-------|------|------------|------------|
| 1 | FreeSWITCH registrar | robertdobbs | 100.120.245.25 | SIP server; authenticates jigasi + bot users, B2BUA bridge |
| 2 | Jigasi | dobbscloudeast (same box as Jitsi) | 100.83.185.118 | Jitsi SIP gateway; registers to FreeSWITCH, joins room on inbound call |
| 3 | bot SIP client | zeppo (Hermes host) | 100.93.126.10 | pjsua2/Python; registers as `bot`, dials jigasi with X-Room-Name |

Signal flow (call): bot INVITE -> FreeSWITCH (bridge dialplan) -> jigasi
(200/registered contact) -> jigasi reads X-Room-Name -> joins room@muc.meet.jitsi.
Media flows bot<->FreeSWITCH<->jigasi<->JVB. FreeSWITCH is the B2BUA: it anchors
both media legs over the Tailnet.

## Decision: join-existing, NOT create-on-demand

jigasi joins the conference as a GUEST (`jigasi@guest.<domain>`), so it can JOIN an already-open
room but cannot CREATE one (creation is refused with `not-allowed — Room creation is restricted`).
This is also the security-cleanest choice and matches the root invariant: the bot never
creates/controls rooms; a human moderator starts the meeting, the bot joins it.

That invariant now survives a JWT deployment: with `AUTH_TYPE=jwt` the gate moves to jicofo, a
tokenless join lands in "Waiting for a moderator…", and the bot still dials second. Anything that
changes room-creation policy or auth mode belongs to the `jitsi-identity-admin-plane` skill
(its room-auth-and-control reference) — change it there, not by editing the bot.

## Component 1 — FreeSWITCH registrar

Image `safarov/freeswitch:latest`, `network_mode: host`, config bind-mounted at
`/home/chrismok/sip/freeswitch:/etc/freeswitch`. Build with
`scripts/freeswitch/configure_fs.py` (idempotent; reads `sip-creds.txt` with
two `name:password` lines — `jigasi` and `bot`). Verify with
`scripts/freeswitch/sip_register_test.py <user> <pw>` expecting `401` then
`200 OK`.

Key settings the script applies:
- domain + external_sip_ip + external_rtp_ip + rtp-ip/sip-ip all pinned to the
  Tailnet IP 100.120.245.25 (never the public interface).
- RTP window 16384–16484 (audio-only, 1 bridged call).
- acl.conf.xml allows 100.64.0.0/10 (Tailnet CGNAT) for inbound SIP.
- external.xml / external-ipv6.xml / internal-ipv6.xml profiles deleted.
- Two directory users: `jigasi` + `bot` (digest auth, user_context=default).
- Dialplan `00_hermes_bridge.xml` written to the **public** context
  (`dialplan/public/`), NOT default. The internal SIP profile uses
  context=public (internal.xml line ~87), so inbound calls from a registered
  user are dialplan'd in `public`; a file under dialplan/default/ is silently
  never matched and every call ends NORMAL_CLEARING -> 480.

CRITICAL dialplan content (the room-header forwarding):

    <extension name="hermes_sip_bridge" continue="false">
      <condition field="destination_number" expression="^(jigasi|bot)$">
        <action application="export" data="dialed_extension=$1"/>
        <action application="export" data="sip_h_X-Room-Name=${sip_h_X-Room-Name}"/>
        <action application="export" data="sip_h_X-Domain-Base=${sip_h_X-Domain-Base}"/>
        <action application="set" data="hangup_after_bridge=true"/>
        <action application="bridge" data="user/${dialed_extension}@$${domain}"/>
      </condition>
    </extension>

After any config change run `fs_cli -x reloadxml` (or inside the container
`docker exec sip-freeswitch fs_cli -x reloadxml`).

## Component 2 — Jigasi on the live docker-jitsi-meet stack

Layered into the running `jitsi-migrate-11248` compose via
`scripts/jigasi/jigasi-host.yml` (`docker compose -f docker-compose.yml -f
jigasi-host.yml up -d jigasi`). Full file in scripts/.

Rules that bit once and will bite again:
- Image tag MUST mirror the running core stack. Live = `stable-11248`; the repo
  yml pins `stable-9457-2` which is DEAD on ghcr. `docker manifest inspect`
  before trusting any pinned tag.
- Run jigasi with `network_mode: host` so its SIP Contact + RTP source the
  Tailnet IP (100.83.185.118) the registrar can reach. Default bridge networking
  advertises the unreachable container IP and every INVITE/media dies.
- Under host networking the docker DNS name `xmpp.meet.jitsi` stops resolving,
  and prosody ships with `expose:` (docker-network only) NOT `ports:`. So nothing
  listens on the host at 127.0.0.1:5222. Fix: add
  `ports: ['127.0.0.1:${XMPP_PORT:-5222}:5222']` to the prosody service and set
  jigasi env `XMPP_SERVER=127.0.0.1`, `XMPP_PORT=5222`. Verify `ss -ltnp | grep 5222`.
- The `.env` additions (JIGASI_SIP_URI/SERVER/PASSWORD/PORT/TRANSPORT +
  JIGASI_XMPP_USER + JIGASI_PORT_MIN/MAX) change prosody's config hash because
  prosody pass-throughs JIGASI_XMPP_*, so `up -d <svc>` RECREATES prosody too.
  Adding jigasi therefore briefly drops meeting signaling. Confirm prosody is
  `Running` (not `Restarting (1)`) before closing.
- The migrated stack added a `${CONFIG}/storage/prosody:/var/lib/prosody` bind
  mount that the older project lacked. On first recreate Docker auto-creates a
  missing host path as root:root, and prosody runs as uid 1000 -> init aborts
  "not writable by the container user". Pre-fix with
  `chown -R 1000:1000` + `chmod 770` on the storage dir before the up that
  mounts it.
- Firewall (ufw, deny-incoming default): jigasi's 5060/udp and 20000–20050/udp
  must be reachable from the Tailnet but NOT the public eth0. Add:
      sudo ufw allow in on tailscale0 to any port 5060 proto udp
      sudo ufw allow in on tailscale0 to any port 20000:20050 proto udp

Verification (component 2 alive): jigasi log shows
`SipGateway ... Registered` (SIP) AND
`Joined call control room: jigasibrewery@internal-muc.meet.jitsi` (XMPP).
FreeSWITCH `sofia status profile internal reg` shows jigasi contact
`sip:jigasi@100.83.185.118:5060` with Ping-Status Reachable.

## Component 3 — bot SIP client (pjsua2/Python on zeppo)

`pjproject` is NOT on PyPI and the `pjsua2` PyPI package is stale/unsupported.
Build the Python bindings from pjsip 2.16 source:

    sudo apt install -y swig libasound2-dev libopus-dev
    git clone --depth 1 --branch 2.16 https://github.com/pjsip/pjproject.git
    ./configure --enable-shared --with-opus --disable-video --disable-sdl \
        --disable-ffmpeg --disable-openh264 --disable-libwebrtc --disable-v4l2
    make dep && make -j"$(nproc)"
    # swig wrap + build (system python lacks distutils) — run swig by hand:
    cd pjsip-apps/src/swig/python
    swig -I../../../../pjlib/include -I../../../../pjlib-util/include \
        -I../../../../pjmedia/include -I../../../../pjsip/include \
        -I../../../../pjnath/include -c++ -w312 -threads -doxygen -python \
        -o pjsua2_wrap.cpp ../pjsua2.i
    <botvenv>/bin/python setup.py build && <botvenv>/bin/python setup.py install
    sudo cp pjsip/{pjlib,pjlib-util,pjnath,pjmedia,pjsip,third_party}/lib/*.so* \
        /usr/local/lib/ && sudo ldconfig

    # venv needs `setuptools` first
    python3 -m venv venv && ./venv/bin/pip install --upgrade pip setuptools

Runtime gotchas that cost real time:
- Do NOT pass `--disable-sound` (old habit): that removes pjsip's null-audio
  device and makeCall() fails PJMEDIA_EAUD_NODEFDEV on a headless box.
- Headless: call `ep.audDevManager().setNullDev()` after libInit(), before
  libStart(). Otherwise makeCall() fails PJMEDIA_EAUD_SYSERR trying to open a
  default ALSA device that doesn't exist.
- Custom INVITE headers: `prm.txOption.headers` is a SipHeaderVector, NOT a
  string: `h=pj.SipHeader(); h.hName='X-Room-Name'; h.hValue=room;
  prm.txOption.headers.push_back(h)`.
- If the bot omits X-Room-Name, jigasi hangs up with
  "No JVB room name provided in INVITE header" -> the 480 you'll see at the bot.
- WIDEBAND CODEC IS NOT OPTIONAL: build with `--with-opus` (needs `libopus-dev`)
  and set `ep.codecSetPriority("opus/48000", 255)` after libInit(). The default
  pjsua2 order puts PCMU/PCMA (8 kHz = ~4 kHz of real audio) first; whisper on
  that hallucinates badly, but on an Opus/48000 leg it transcribes word-perfect.
  jigasi's SIP leg already prefers opus/48000 and FreeSWITCH has mod_opus, so the
  bot leg is the only thing that pins everything back to narrowband. Use pjsip's
  canonical codec IDs — `opus/48000`, `G722/16000`, `PCMU/8000`, `PCMA/8000`.
  `G722/8000` is NOT a valid ID and `codecSetPriority` silently no-ops with
  PJ_ENOTFOUND (a stray `setCodecPriority(G722/8000) failed` in the log is
  harmless iff opus/48000 already won; still, drop bogus tokens). Verify the fix
  in jigasi's log: `SIP call format used: rtpmap:-1 opus/48000/2`. Signal flow:
  bot must offer Opus, FreeSWITCH (B2BUA) bridges, jigasi negotiates Opus — if
  ANY of the two legs stays PCMU the whole path is narrowband.
- Call teardown: `thisown = False` is necessary but NOT sufficient. Verified root
  cause on 2026-11-23: an UNCAUGHT `call.getInfo()` after the INVITE session ends
  (PJSIP_ESESSIONTERMINATED, e.g. a 486) unwinds `main()`; at interpreter shutdown
  the Endpoint destructor runs `libDestroy()` while the Python Call proxy is still
  alive, the SWIG director re-enters Python and hits
  `pjsua_call_set_user_data: Assertion 'call_id < max_calls'` -> SIGABRT/134.
  What actually works (all three):
  (a) wrap `getInfo()` in try/except for logging (`_last_status()`);
  (b) `destroy()` sets `TEARING_DOWN` so `onCallState` returns immediately, then
      hangs up and pumps events;
  (c) when a Call object exists, send the BYE and then `os._exit(0)` — do NOT
      call `libDestroy()` with live Python Call subclasses. Keep
      `thisown=False` + `libDestroy()` for the no-call paths (`register`).
  PITFALL that follows from (c): `os._exit()` skips Python's buffer flush, so when
  stdout is redirected to a log file every `print()` still sitting in the buffer is
  silently lost — the run looks like it did nothing between the last C-level pjsua
  line and teardown. Flush `sys.stdout` / `sys.stderr` immediately before
  `os._exit(0)`, or pass `flush=True` on the prints that matter.
  Treat exit 134 as a teardown bug, never as a call failure — the useful work
  has already happened by then. Regression: every subcommand must exit 0.
- SIGTERM wind-down is only as good as the pid you signal. Killing the SHELL
  wrapper that launched the bot leaves the Python child alive holding the
  FreeSWITCH bridge (ghost bot).  Signal the python process; the handler flips
  STOP_REQUESTED, pumps unwind, BYE goes out and `show channels` returns to
  `0 total` in ~3 s. `_start_stop_watchdog()` gives a 6 s last resort.
  PITFALL: `pkill -f "brain.py listen"` (or any busy `pkill -f` pattern) matches the
  SHELL running it, because the pattern is part of that shell's own command line —
  the terminal call dies with exit -15 and you cannot tell what survived. Collect
  pids first, then kill: `ps -eo pid,args | awk '/<pat>/ && !/bash -c/ {print $1}' |
  while read p; do kill -TERM $p; done`, adding `exec` to launchers so the tracked
  pid IS the python process rather than a wrapper.
- Guard the long-lived `converse`/`dial` entry points with an `flock` lockfile
  (`fcntl.flock(fd, LOCK_EX|LOCK_NB)`) so a second bot cannot double-dial the
  same room. This is the first symptom to check when a user reports "two bots in
  the room": `fs_cli -x "show channels"` lists every open bridge with its
  created_epoch, and `fs_cli -x "uuid_kill <uuid>"` tears down an orphan cleanly
  from the server side when the bot process is already gone.

MEDIA CLOCK: also set `epc.medConfig.clockRate = 48000` and
`sndClockRate = 48000` in the endpoint config. PJSIP's default 16 kHz conference
clock caps the whole path at ~8 kHz of bandwidth, so the bot sounds muffled and
STT degrades even though the SIP leg negotiated opus/48000. The recorder then
writes 48 kHz chunks; brain.py must resample them to 16 kHz for whisper (box
average when `rate % 16000 == 0`, linear otherwise). Both sides of that contract
must hold or speech arrives 3x fast/slow.

Client code is `scripts/bot/sip_bot.py` (register/dial/call/play/converse
subcommands). Bind SIP to the Tailnet IP only. The `dial <room>` path is the full
gateway exercise: REGISTER 200 OK -> INVITE with X-Room-Name -> jigasi reads it ->
jigasi joins room@muc.meet.jitsi.

LIVE CODE vs SKILL SNAPSHOTS: the working tree is `~/src/jitsi-hermes-bot`
(`bot/sip_bot.py`, `bot/venv`, `brain/brain.py`, `brain/venv`, `brain/voices`,
`brain/kokoro`), not this skill's `scripts/` copies. The copies fall behind
silently — measured drift was the 48 kHz clock, `PJMEDIA_FILE_NO_LOOP` on the
cue player, tolerant `rec.stopTransmit` when the far end already hung up, and the
kokoro/voice-studio TTS routing. Before quoting or rebuilding from `scripts/`,
`diff` it against the working tree; the working tree wins and the sync direction
is working tree -> skill, never the reverse.

DISPLAY NAME (participant name in Jitsi): the bot's SIP identity `idUri` is what
sets the Jitsi participant name. Default shows the bare SIP user `bot` because
`idUri = sip:bot@…` carries no display name. Fix = embed a display name in the
identity: `idUri = '"Bob" <sip:bot@server>'` (build_account_cfg: `display =
cfg.get('display_name') or cfg.get('name') or cfg['user']`). This becomes
FreeSWITCH `cid_name` (verify: `fs_cli -x 'show channels'` -> inbound and
outbound-to-jigasi legs both show `Bob,bot,...` in the cid_name/cid_num columns)
and Jigasi forwards it as the Jitsi participant name. The registrar's `Contact`
header may still show an empty display name ("" <sip:bot@…>) — that is normal and
irrelevant; the cid_name field is what matters, NOT the reg-table Contact.

AVATAR + NAME TEXT SIZE are NOT controllable from the bot/FreeSWITCH/Jigasi
config. Jigasi/SIP participants get Jitsi's default phone-icon avatar and a
client-side tile label whose font size is set by the Jitsi web frontend CSS.
No per-participant knob exists in a stock docker-jitsi-meet deployment — a custom
avatar or larger name would require a custom Jitsi web client override (affects
the whole UI, not one participant).

Bot config now lives in the HERMES config, not only sip.json. Namespace is a
top-level `jitsi:` section in `~/.hermes/config.yaml` (mirrors how `discord:`/
`slack:`/`telegram:` each own a top-level block). Shape:

    jitsi:
      default_bot: yourmom            # bot used when no --name/arg given
      bots:
        yourmom:                      # one block per SIP endpoint/persona
          name: yourmom               # wake name (also the persona key)
          room: BotTesting            # optional default room
          system_prompt: "..."        # persona identity for the brain LLM
          voice: en_US-lessac-high    # piper voice basename (without .onnx)
          model: Qwen3.8-27B          # LLM model id
          sip:
            user: bot
            server: 100.120.245.25
            server_port: 5060
            bind_ip: 100.93.126.10
            sip_port: 5080

Secrets do NOT go in config.yaml: the SIP password is `JITSI_SIP_SECRET` in
`~/.hermes/.env` (`.env` is where Hermes keeps secrets). `load_config(bot_name)`
in sip_bot.py resolves: explicit bot key > `default_bot` > the only bot > first;
`secret`/`server`/`user`/`bind_ip` fall back to `JITSI_SIP_SECRET`/
`JITSI_SIP_SERVER`/`JITSI_SIP_USER`/`JITSI_SIP_BIND_IP` env vars; if `jitsi:`
is absent or unreadable it falls back to the legacy `sip.json`. Set values with
`hermes config set jitsi.bots.<key>.name value` (dots split into nested YAML;
`hermes config unset jitsi.bots.<key>` removes one). The bot venv needs
`pyyaml` (`bot/venv/bin/pip install pyyaml`) to read config.yaml.

`converse <room> [bot_key] [max_secs]`: the optional 2nd arg is now the BOT KEY
(persona block name), which loads that block's name/system_prompt/voice/model and
doubles as the default wake name; room still overrides config. The persona is
written to `/tmp/jitsi_bot_work/persona.json` before the brain starts, and
`brain.py listen` reads it (system_prompt/voice/model), falling back to module
defaults when absent.

SPINNING UP A SECOND PERSONA (a different character in a different room) is config
only — no FreeSWITCH work:

    hermes config set jitsi.bots.hunter.name "Hunter"
    hermes config set jitsi.bots.hunter.room "SomeRoom"
    hermes config set jitsi.bots.hunter.system_prompt "You are <character> on a live\
voice call. Short spoken sentences, one or two per turn, never narrate actions, never\
mention being an AI."
    hermes config set jitsi.bots.hunter.model "Qwen3.8-27B"
    hermes config set jitsi.bots.hunter.llm_url "http://localhost:8081/v1/chat/completions"
    pip install pyyaml   # in bot/venv, only if config.yaml reading fails
    bot/venv/bin/python bot/sip_bot.py converse <Room> hunter 3600

- The SIP `user`/`server`/`bind_ip` can be the SAME `bot` account when no other bot
  is registered — `fs_cli -x list_users` showing `error/user_not_registered` means
  the extension is free. Two bots running at once need distinct `sip_port` values
  and their own SIP extension.
- `hermes config set` prints "not a recognized config key" for every `jitsi.bots.*`
  path. That warning is cosmetic: `load_config()` reads config.yaml as raw YAML, so
  the value takes effect. `hermes config unset jitsi.bots.<key>.<field>` removes one.
- YAML EATS "off" AND "none": `hermes config set … reasoning_effort off` stores the
  boolean `false` and `none` stores `null`, so a brain doing
  `(persona.get(key) or default)` falls straight back to the default and thinking stays
  ON while the config looks set. Use a plain word that survives YAML (`disabled`) and
  treat off/none/disabled/false/0/"" as the off case in code. Read back with
  `hermes config get jitsi.bots.<key>.<field>` — a printed `false` or `null` means the
  value did NOT survive.
- `max_tokens`, `cooldown`, `reply_prob` and `reasoning_effort` are per-bot keys
  (defaults 160 / 15 s / 0.55 / "low"). Every one must be added to BOTH the
  `load_config()` whitelist and the `persona.json` writer or it silently does
  nothing — same trap as `llm_url`. After any such change, `cat
  /tmp/jitsi_bot_work/persona.json` and confirm the key is present before blaming
  the brain.
- Verify by reading the brain's first line (`model loaded (name='X', voice='…',
  model='…')`) plus the room roster (`meeting_ctl.py room <room>`); a registered SIP
  leg with no roster entry means jigasi never joined.

## Turn memory: the difference between a conversation and a slot machine

A bot that answers each `seg_NNNN` chunk in isolation produces non-sequiturs — every
reply reacts to the last 3 seconds with the nearest keyword, so the room hears random
lines even though each line is locally coherent. This is the root cause of "it says
random stuff", and it is a memory bug, not a prompt bug.

Fix: keep a rolling transcript inside `brain.py listen` and send it with every turn.

    HISTORY = []                      # [(role, content)]
    HISTORY_TURNS = int(persona.get("history_turns") or 8)
    ...
    reply = llm_reply(tx, ..., history=HISTORY[-(HISTORY_TURNS*2):])
    HISTORY += [("user", tx), ("assistant", reply)]
    del HISTORY[:max(0, len(HISTORY) - HISTORY_TURNS*2)]

`llm_reply(..., history=[…])` prepends the pairs between the system prompt and the new
user message (cap ~16 entries so a long meeting cannot blow the context). Add
`history_turns` to BOTH the `load_config()` whitelist and the `persona.json` writer or
it silently does nothing.

Verify the mechanism without a live call — script three connected turns against the local
model and read the answers: "where to eat tonight" -> "Thai place, cash only" -> "the
wait was two hours" must produce replies that reference the earlier turns. Then restart
the bot so it picks up the new brain.

PITFALL: the listener hears the conference as ONE mixed stream. There is no diarization,
so with several people talking the history is a flat user/assistant list and the bot can
answer the wrong speaker. Say this out loud before promising per-person awareness; the
fix is speaker diarization, not prompt tuning.

## Live tools: search, wiki, weather, news, time

A voice bot answers from model priors unless it is given a tool layer, so it will
correctly report that it cannot reach the internet. `brain/room_tools.py` (urllib only,
no keys, no new deps) plus a tool loop gives it real data:

    search(query)   Bing RSS: https://www.bing.com/search?q=<q>&format=rss&count=N
    wiki(topic)     https://en.wikipedia.org/api/rest_v1/page/summary/<topic>
    weather(place)  https://wttr.in/<place>?format=j1  (empty place = geolocated)
    news(topic)     Google News RSS; with no topic use /rss?hl=en-US&gl=US&ceid=US:en
    time()          local date/time

Protocol: `room_tools.DESCRIPTIONS` is appended to the system prompt, the model replies
with ONLY `TOOL: name(argument)`, `llm_reply_tools()` runs it, feeds back
`TOOL RESULT from <name>: …` and asks for the spoken answer (max 2 rounds). Strip any
stray `TOOL:` line from the final text before TTS. Enable per bot with `tools: true`
(again: whitelist + persona writer + `USE_TOOLS` in the listener).

Endpoint notes that cost time:
- DuckDuckGo's HTML endpoint now returns a ~15 KB bot-challenge page with zero
  `result__a` nodes, and public SearXNG instances answer 429 or non-JSON. Do not build
  search on them; keep DDG only as a fallback.
- Bing's RSS endpoint accepts keyword queries but IGNORES tight operators — treat its
  results as topical, not precise, and prefer `news(topic)` for anything current.
- Google News `/rss` without a query 404s; always pass `q=` or the bare feed URL.
- Each tool round is an extra LLM call: a tool-using turn measured 5.3 s end to end
  versus ~3 s without. If that reads as slow in conversation, have the bot answer from
  memory and reach for a tool only on explicit factual/current questions.
- `time`/`weather` return short plain text sized for speech on purpose — these results
  are spoken, not read. Do not paste long search results into the TTS path.

## Persona prompt: participant, not preacher

A persona prompt that demands sermon structure makes the bot deliver a monologue to every
utterance. Keep two separate things: the CHARACTER (voice, vocabulary, attitude) and the
INTERACTION rules (one or two spoken sentences, follow the thread, ask a short question
back, never narrate actions, never explain the joke). When the user says "stop saying
random stuff" and "carry on a conversation", the missing piece is usually turn memory
(above) plus a prompt that grants permission to just talk.

Hard limits worth keeping in any persona: no slurs, no harassment of named real people,
nothing illegal. Everything beyond that is tone, and tone should be tuned in the bot block,
not baked into the corpus.

## Audio brain (ears + mouth + STT/LLM/TTS)

The bot's audio in/out hangs off pjsua2's media graph — NOT the sound device, so
it works headless despite `setNullDev()`:
- Mouth (speak): `player = pj.AudioMediaPlayer(); player.createPlayer(wav);
  player.startTransmit(call.getAudioMedia(-1))`. Feed a mono 16-bit PCM WAV
  (ffmpeg: `-ar 8000 -ac 1 -c:a pcm_s16le` is fine — the bridge resamples it
  whichever way the leg negotiated). This is the socket the TTS output plugs into.
- Ears (listen): `rec = pj.AudioMediaRecorder(); rec.createRecorder(wav);
  call.getAudioMedia(-1).startTransmit(rec)` records inbound RTP to a WAV; then
  `rec.stopTransmit(...)` and pump `libHandleEvents` a few more ticks so the WAV
  header flushes before reading the file.

Brain is `scripts/brain/brain.py` (a separate venv, `python3 -m venv brain/venv`)
with `faster-whisper` (STT, CPU int8), `piper-tts` (TTS, local CPU), `requests`
(LLM). LLM is the local Qwen at http://localhost:8081/v1/chat/completions,
model name "Qwen3.8-27B", OpenAI-compatible. Identity/system_prompt come from
persona.json (jitsi.bots.<key>.system_prompt), never hardcoded — the brain falls
back to a default only when the persona file is absent.

HOSTED LLM INSTEAD OF THE LOCAL vLLM: the brain is endpoint-agnostic, driven by
env so no code edit is needed — `BRAIN_LLM_URL` (full chat/completions URL),
`BRAIN_LLM_MODEL`, `BRAIN_LLM_KEY` (bearer), or `BRAIN_LLM_KEY_FILE` (a JSON file
the provider writes; see below). `converse` forwards `jitsi.bots.<key>.llm_url` /
`.llm_key_file` / `.model` into the brain subprocess's environment.
- PITFALL: `load_config()` builds cfg from a WHITELIST of bot-block keys. Adding
  `llm_url`/`llm_key_file` to config.yaml does nothing until they are also added to
  that dict — the symptom is a healthy transcript and then `reply error: 404 ...
  http://localhost:8081/v1/chat/completions` from the brain, i.e. it silently kept
  the local default while the model id (which travels via persona.json) looked
  correct. When a new bot-block key has no effect, check the whitelist first.
- OAuth-backed providers (Nous Portal) mint ~1h access tokens. With
  `BRAIN_LLM_KEY_FILE` the brain re-reads the token and shells out to
  `hermes auth refresh <provider>` when expiry is under 5 minutes. That makes the
  bot depend on the `hermes` CLI being installed and signed in for that user —
  prefer a long-lived API key if the bot must survive unattended.
- REASONING MODELS: check the template before assuming you must disable thinking.
  A hybrid reasoning model (e.g. the local Qwen3.8-27B) puts the answer in
  `message.reasoning` and returns `content: null` while it burns the token budget,
  so with thinking ON and a small `max_tokens` the bot synthesizes nothing and every
  turn costs the full timeout. Read what the served model actually accepts first:
  `docker exec <vllm> sh -c 'grep -n reasoning_effort -A3 -B3 /models/checkpoint/chat_template.jinja'`.
  Qwen3.8 accepts `chat_template_kwargs: {"reasoning_effort": "xhigh|medium|low"}`
  (default xhigh) alongside `enable_thinking`; other templates accept only the
  boolean. Then pick deliberately:
  * `enable_thinking: false` — fastest, 0.9 s/LLM turn measured. Default for a
    voice bot unless the user asks for reasoning.
  * `enable_thinking: true` + `reasoning_effort: "low"` — the lowest thinking
    setting; measured 2.9-5.1 s per turn versus 0.9 s off, because even "low"
    spends 100-200 tokens before the spoken line. Only use when the user asks for it.
  Either way, in `llm_reply()` fall back to `message.reasoning` when `content` is
  empty rather than returning "", and verify with a raw curl before wiring it in.
- THINKING EATS THE SPOKEN BUDGET: `max_tokens` caps reasoning + answer together, so
  a 70-token cap with thinking on returns ONLY reasoning and then leaks the analysis
  into speech. When thinking is enabled set `max_tokens` ~400 and trim what is spoken
  separately (`_speakable()`: collapse whitespace, drop leading "The user wants me
  to…" analysis, keep at most ~2 sentences / 260 chars). Bound the spoken length
  with the trimmer, never with `max_tokens`.
- Pointing a bot at the LOCAL vLLM after it ran on a hosted provider: set
  `llm_url` to `http://localhost:8081/v1/chat/completions`, `model` to the served
  id (`Qwen3.8-27B`), and `hermes config unset jitsi.bots.<key>.llm_key_file` —
  leaving the key file set keeps the brain minting and sending a bearer from
  `auth.json` for an endpoint that needs none. Then restart the bot; a running
  converse process keeps the old URL until it is replaced.
- MEASURED, same box, persona prompt, one turn (`max_tokens` 70): local
  Qwen3.8-27B via vLLM on :8081 = 0.46-0.74 s LLM; a hosted free-tier small model =
  1.2-2.2 s. Prefer local for a voice bot — the network hop, not the model size, is
  most of the difference. End-to-end reply was ~3.5-4 s of which LLM was under 1 s,
  so tune TTS and `chunk_secs` before shopping for a faster model.
- Verified pattern on a hosted free tier: a small non-reasoning model answered in
  ~1.2s with a 31-token reply; two "flash" models that reason by default produced 0
  content at 2.5-2.9s. Measure with the persona system prompt and a
  real meeting question, then pick by measured latency + non-empty content.
- Verify a model swap by reading the first line of the brain log
  (`[brain.live] model loaded (... model='<id>')`) plus one `brain.py gated` run —
  the config value alone proves nothing, since stale processes keep the old model.
  Restart the bot (SIGTERM the converse process, confirm `show channels` -> 0,
  then re-run `converse`) rather than assuming it re-reads config.

### Sizing the brain (measured, not estimated)

Measured on the live box with a 3.3 s clip through `WhisperModel(... device="cpu",
compute_type="int8")`, timing the FULL generator consumption (see pitfall below):

| model | cpu_threads | wall | RTF |
|---|---|---|---|
| small | 4 (default) | 1.67 s | 0.50 |
| small | 6 | 0.95 s | 0.29 |
| base  | 4 | 0.40 s | 0.12 |
| base  | 6 | 0.37 s | 0.11 |

- **Always pass `cpu_threads` explicitly.** faster-whisper defaults to 4; on a
  6-physical-core box that costs ~1.7x wall time on `small`. Set it to PHYSICAL
  cores (6), never `nproc` — hyperthread oversubscription buys nothing on these
  CT2/ONNX models.
- `base` is ~4x faster than `small` at equal threads and transcribes clean
  meeting audio identically in spot checks; the trade is accuracy on noisy or
  accented speech, so change it only with the user's own recordings as the judge.
  Expose it as `jitsi.bots.<key>.whisper_model` / `.whisper_threads`
  (`BRAIN_WHISPER_MODEL` / `BRAIN_WHISPER_THREADS`) instead of editing code.
- PITFALL: `model.transcribe()` returns a GENERATOR — timing the call alone
  reports absurd figures (0.01 s) because no work has happened until it is
  consumed. Time `" ".join(s.text for s in segs)` and then compare models.
- TTS (kokoro) measured 0.55-0.66 s per 1-3 s reply; piper ~0.18 RTF. Neither is
  the bottleneck.
- The rolling chunk is the dominant term: `chunk_secs` (default 6) is a hard floor
  on reply latency. Dropping 6 -> 3 s plus 6 STT threads took measured
  `end_of_speech_to_play` from ~7.1 s to ~3.7 s. Below ~2 s fixed chunks start
  cutting words; the real fix is VAD endpointing, not smaller chunks.
- Emit per-stage timings (`stt`, `llm`, `tts`, and `end_of_speech_to_play`) in the
  logs before tuning anything — the LLM number in particular swings 0.7-2.8 s on a
  hosted provider, so a single sample proves nothing.

Continuous named listener (the real conversational mode): `sip_bot.py converse
<room> [bot_key] [max_secs]`. Default bot = `jitsi.default_bot` from config;
max_secs default 180. It is NOT a fixed listen-window one-shot:
- bot dials in and STAYS in the room;
- starts `brain.py listen <name> <workdir>` as a persistent subprocess (keeps
the whisper model loaded, watches /tmp/jitsi_bot_work for `seg_*.wav`);
- the bot records rolling ~6s chunks to workdir/seg_NNNN.wav, and drops a
  `seg_NNNN.wav.done` marker AFTER stopping + flushing the recorder;
- the brain transcribes each chunk -> seg_NNNN.txt, and ONLY when the transcript
also contains the name (case/space/punct-insensitive: `BobDobbs` matches
"Bob Dobbs", "bobdobbs", "Bob-Dobbs") does it LLM->piper a reply into
seg_NNNN.reply.wav;
- the bot polls for new *.reply.wav and speaks them, stays silent otherwise.
Name gate is `addressed(transcript, name)` in brain.py, and it has TWO modes
(`wake_mode` on the bot block -> persona.json -> `BRAIN_WAKE_MODE`):

- `any` — the name anywhere in the chunk counts. DEFAULT for short (2-3 s) chunks:
  with a 3 s window people rarely front-load the name, and `strict` silently
  ignored a plainly addressed line ("so basically the idea here is Bob").
- `always` — answer ANY non-silent chunk, no name required. This is what users
  actually mean by "have a bot with a personality join the room": without it the
  bot looks dead in a busy room. Pair it with a short `max_tokens` (~70) and a
  small `cooldown` (5 s) or it monopolizes the conversation.
- `participate` — the mode to reach for when the user asks for a bot that "carries
  on conversations without a hot word, but doesn't have to reply every time". Same
  loop as `always` plus a participation filter in `_should_participate(tx, name)`:
  ignore chunks under ~3 words, ignore pure filler (`yeah`/`ok`/`thanks`/`mm-hmm`…
  from a `FILLERS` set), always answer when the name appears, otherwise reply with
  probability `reply_prob` (0.55 default, per-bot key). Pair with `cooldown` ~6 s so
  unprompted turns cannot chain into a monologue. `always` alone answers everything
  and reads as a bot that will not shut up; `participate` reads as a participant.
  Sanity-check the gate before a live call by importing it directly:
  `brain._should_participate("yeah", "Hunter")` -> False, `(..., "hunter what do you
  think")` -> True, `(..., "the quarterly numbers came in lower")` -> ~55% True.
  PITFALL: `any` does NOT mean "reply to everything" — it only relaxes WHERE the
  name may appear, so a room that never says the name gets total silence while the
  logs look healthy ("seg_0016.wav: 'What are you doing, dude?'" and no reply).
  When the user says the bot "isn't responding", check the mode before the model.
- `loose` — the name anywhere in the first three words.
- `strict` — the utterance must OPEN with the name, optionally preceded by up to
two greeting tokens (`hey`/`hi`/`hello`/`good morning`/...). Use this only when
false triggers matter more than missed ones: `"Bob, can you hear me?"` and
`"good morning Bob"` fire; `"the bobcat ran away"` and `"I told Bob already"` do not.

Implementation detail that matters: match by TOKEN OFFSET, not by joining the
first N words. Walk `start` in `0..2`, accumulate tokens from `start` until the
normalized name matches, and in strict mode additionally require every preceding
token to be a greeting. A joined-substring test cannot distinguish "I told Bob"
from "Bob told me".

ENERGY GATE MUST PRECEDE STT: faster-whisper hallucinates whole sentences on
near-silent audio ("Bob's your uncle…"), and a hallucinated line that happens to
start with the wake name makes the bot answer a room that was not talking to it.
Compute RMS on the chunk (`numpy.sqrt(mean(audio**2))`) and treat < ~0.006 as
silence — write an empty `.txt`, mark processed, transcribe nothing. This is the
single highest-value fix for "it replied at random"; `vad_filter=True` inside
whisper is NOT enough because it filters speech, not hallucination.

PITFALL: the watch glob must EXCLUDE `*.reply.wav` (`if ".reply." not in f.name`),
or the brain re-transcribes its own replies on the next poll and can loop forever
if the reply restates the name.

Full recipe, thresholds and presence-announcement wiring:
`references/conversation-gating.md`.

Mandatory rules for the rolling-chunk loop, each one bit hard:
- Gate the brain on a `.done` marker, not on file existence. The brain polls
  every ~0.25s, so it sees `seg_NNNN.wav` the instant the recorder STARTS it,
  while it's still near-silent; it transcribes that silence, marks the name
  `processed`, and never re-reads the completed file -> every chunk yields
  empty/"no speech". Require `os.path.exists(path+".done")` in the watch filter
  and write the marker only AFTER `rec.stopTransmit` + `del rec` + a few
  `libHandleEvents` ticks, so a chunk is transcribed exactly once, whole.
- Do NOT implement "write to `seg.wav.part` then rename" as the done-signal.
  pjsua2's `createRecorder` infers the file format from the file EXTENSION, and
  `.wav.part` / `.part` is unrecognized -> `PJ_ENOTSUP` ("unable to determine file
  format") and the recorder fails before recording anything. The `.done` marker
  above is the extension-safe replacement.
- Launch the persistent brain with `stdout=open(logfile,'w')`, never
  `stdout=subprocess.PIPE` left unread. An unread pipe silently hides the
  brain's errors (so a stuck transcript is undiagnosable) and deadlocks once the
  pipe buffer fills. A log file keeps errors visible and unbounded.
- Suppress reply floods with BOTH a client-side and a brain-side guard, or a
  burst of same-name chunks stacks into a backlog that all plays out at once
  "at the end" (replies lag 1-2 chunks behind recording, so three quick
  "hey BobDobbs" utterances -> three queued answers -> a wall of speech). Rule:
  (a) the bot speaks the NEWEST UNPLAYED `.reply.wav` and then marks only the
  replies up to and including that one as delivered; (b) the brain enforces a
  reply COOLDOWN (e.g. 8s) — a name hit inside the cooldown window is transcribed
  but not re-answered. Garbled STT can still produce a string of useless "I didn't
  catch that" replies, but never a backlog of them.

  PITFALL that silences the bot outright: "mark every currently-present reply as
  delivered" is only safe when replies are SLOWER than speech. A short `max_tokens`
  (70) generates in 0.5-2 s while the mouth needs 4-10 s to say the previous line,
  so each pass sees several fresh `.reply.wav` files, plays the newest, and marks the
  ones that arrived DURING playback as already spoken. The queue then drains and
  never refills: the brain keeps answering (`[brain.live] reply: …`, new
  `seg_NNNN.reply.wav`) while `[mouth] speaking` stops forever. Implement it as
  `pending = [r for r in replies if r.name not in printed_reply]`, play
  `pending[-1]`, then add only those names. Diagnose in one look: if reply files
  keep appearing in `/tmp/jitsi_bot_work` and the bot log has no new
  `[mouth] speaking` line, it is the queue, not the LLM, jigasi, or the room.

TTS ROUTING — `synth()` dispatches on the voice name, so the bot block's `voice`
is not piper-only:
- `am_*` / `af_*` / `bm_*` / `bf_*` (e.g. `am_michael`) -> Kokoro HTTP server at
  `http://127.0.0.1:7863/synth`, JSON `{text, voice}` -> audio/wav at 24 kHz.
  Prefer this over piper for meeting voices: materially more natural, and the
  model is already resident in the container.
- `xtts:<profile>` -> voice-studio clone API at `http://127.0.0.1:7862/api/synthesize`.
- anything else -> local piper with `brain/voices/<voice>.onnx`.
A `speaker:` field is only meaningful for multi-speaker voices; on a
single-speaker kokoro voice it is silently ignored, so do not treat it as proof
that speaker selection is wired.

RENDER TTS AT THE CONFERENCE CLOCK: synth output must be resampled to 48 kHz mono
before playback (`_resample_wav()` in brain.py). Kokoro returns 24 kHz; feeding
that into a 48 kHz bridge makes pjmedia resample inline and the result sounds
thin/muffled — the first thing to fix when the user says the voice sounds bad.
Do this in the synth path (all three backends) rather than at the player, so every
caller gets it.

A/B a voice by joining a live room once per candidate and playing the SAME
sentence (`sip_bot.py play <room> scratch/ab_<voice>.wav`), then asking the user
which to keep. Generate the candidates first (`brain.py reply out.wav "..."` with
`BRAIN_VOICE=<voice>`), verify each is 48 kHz with `wave`, and tell the user the
order — three separate joins are expected and are not a bug.

TTS = piper-tts (local, CPU, ~114MB voice model, no GPU):
    brain/venv/bin/pip install piper-tts
    # one-time voice download, from rhasspy/piper-voices on HF:
    curl -sL -o brain/voices/en_US-lessac-high.onnx \
        https://huggingface.co/rhasspy/piper-voices/resolve/main/en/en_US/lessac/high/en_US-lessac-high.onnx
    curl -sL -o brain/voices/en_US-lessac-high.onnx.json \
        https://huggingface.co/rhasspy/piper-voices/resolve/main/en/en_US/lessac/high/en_US-lessac-high.onnx.json
    # synth: echo "text" | brain/venv/bin/piper -m <model> -c <json> -f out.wav

VOICE CHOOSER: `sip_bot.py voices` lists installed voices (brain/voices/*.onnx)
plus the full rhasspy/piper-voices English catalog (name/quality/size/speakers);
`sip_bot.py set-voice <name> [bot_key]` downloads the voice (if missing) and
writes `jitsi.bots.<key>.voice` via `hermes config set`. VoICe files live in
`brain/voices/` as `<name>.onnx` + `<name>.onnx.json`; the catalog is
https://huggingface.co/rhasspy/piper-voices/resolve/main/voices.json (flat map
keyed by voice name, each entry `files` = relpath -> {size_bytes, md5_digest};
onnx download URL = base + relpath). Gotcha: `json.load` on a DECODED string
fails ('str' has no attribute 'read') — use `json.loads(r.read().decode())`.

SPEAKER SELECTION (multi-speaker voices): several piper voices embed MANY
speakers — `en_US-libritts_r-medium` (904), `en_US-libritts-high` (904),
`en_GB-vctk-medium` (109), `en_US-arctic-medium` (18). The `.onnx.json` carries
`speaker_id_map` = {speaker_name: id (0..n-1)} and `num_speakers`; trust the
MODEL's map, not the catalog's `num_speakers` (catalog metadata for libritts_r
says 2306, the model says 904 — the model wins). piper CLI selects with
`-s <id>`. Commands: `sip_bot.py random-speaker [bot_key]` picks a random id from
the bot's current voice's map and writes `jitsi.bots.<key>.speaker`;
`sip_bot.py set-speaker <id> [bot_key]` sets an explicit id (range-checked
0..n-1). A `speaker` field on the bot block flows cfg -> persona.json ->
`brain.py listen` -> `synth(..., speaker=N)` -> piper `-s N`. Single-speaker
voices have an empty speaker_id_map: `random-speaker`/`set-speaker` refuse with a
'choose a multi-speaker voice first' message (set-voice en_US-libritts_r-medium).

CUSTOM VOICE (clone vs train — distinct things): the voice-cloning skill is
Coqui XTTS v2 = ZERO-SHOT CLONE from ~6s reference audio; it does NOT train a
model, and it is CUDA-targeted (this host is Intel Arc, no CUDA -> XTTS would
run CPU-only and fight whisper/LLM/piper for CPU). To get the user's OWN voice
into piper, the real path is FINE-TUNING a piper/VITS model on 30-60min of
clean speech, which emits an .onnx that drops into brain/voices/ and works with
the existing synth() unchanged. Do not conflate "clone from 6s sample" (XTTS)
with "train a custom model" (VITS fine-tune) — ask the user which they mean.
For the fine-tune path see the `piper-voice-training` skill.
Why piper and NOT XTTS/NeuTTS on THIS host: the box is Intel Arc XPU (no CUDA)
with vLLM holding ~28GB of the ~31GB VRAM. XTTS (Coqui `TTS`) is CUDA-only ->
CPU-only here and a fragile pip install on py3.13; NeuTTS (PyPI 1.4.1) pulls
`torchtune`/`torchao` with a broken version skew (`torchao` renamed NF4Tensor, so
`import neutts` crashes). piper is the robust, tiny, CPU-native choice. The
listening cue (`scripts/bot/cue_listen.wav`): a ~0.5s two-tone beep, played into
the room right before the record window opens, so the human knows exactly when
to speak (the caller otherwise cannot tell when the fixed window opens).

TTS COST BUDGET — measured on the live box, same sentence:

| path | wall |
|---|---|
| piper en_US-ryan-high | 2.4 s |
| piper medium voice | ~1.95 s |
| voice_studio / XTTS v2 on CPU | 7.74 s |

The host GPU is NOT available for TTS: vLLM holds `--gpu-memory-utilization 0.965`
(~31.5 GB of ~32 GB, ~1.2 GB free), which fits neither XTTS (2-3 GB) nor comfortably
much else. voice_studio's own `/api/health` reports `device: cpu`, so "move TTS to the
GPU" is a bigger change than it sounds. Order of attack when the voice feels slow:
(1) shorten what is spoken (TTS time scales with length; trim to one or two sentences),
(2) use a medium-quality voice, (3) only then book GPU by lowering vLLM to ~0.90
(frees ~2.2 GB, KV cache 294k -> ~250k tokens) for a small model like Kokoro.

faster-whisper + PyAV version skew: WHISPER_MODEL.decode decodes via `av.open(...
metadata_errors=...)`, but the `av` fork present on Debian 13 (basswood v19.x)
does not accept `metadata_errors`, so transcribe() crashes. Sidestep `av`
entirely — decode the WAV with stdlib `wave` into a float32 numpy array
(`np.frombuffer(pcm, np.int16).astype(np.float32)/32768.0`) and pass that array
to `model.transcribe()`. No `av` in the STT path.

## Presence announcements (join/leave)

The bot is a SIP participant, so it sees no XMPP presence. Read Jicofo's
per-room debug instead and diff the human occupant set:

    ssh <host> "sudo docker exec <jicofo-container> curl -s \
      'localhost:8888/debug/conference/<room-lowercased>%40muc.meet.jitsi'"

Shape: `chat_room.members` is a map keyed by occupant id; each value carries
`stats_id`, `role`, `jid`, `is_jigasi`, `is_jibri`, `is_transcriber`. Poll it from
a daemon thread (never inline — the ssh round-trip blocks the recorder), queue
events, and speak them at chunk boundaries.

PITFALL: this build reports the jigasi participant with `is_jigasi: false`; the
only reliable tell is the stats_id prefix (`jigasi-547703842`). Filter on
`^(jigasi|jibri|recorder|transcriber)[-_]` or the bot announces itself joining.
Display names are NOT in this payload (only `stats_id` like `Scarlett-wdZ`), so
announcements can say "Scarlett joined", not the nickname the person typed.

## Voice persona: do not sound canned

A meeting bot with no turn memory reuses a stock opener on every greeting ("hey
there, what's on the agenda?") and the user hears it as a prerecorded response.
Fix all three together, they are cheap:

- System prompt must forbid it explicitly: answer the specific chunk, never ask
  what the meeting is about, never reuse a line already used, and if the input is
  only a greeting reply briefly and differently.
- Add `frequency_penalty` ~0.4 and `presence_penalty` ~0.3 and raise temperature
  to ~0.8 alongside `max_tokens` 160. Penalties alone help; the prompt rule is
  what actually stops the template.
- Judge the result by reading successive replies in the brain log, not by one
  sample: repetition across two greetings is the tell.

## Announcements, cooldown and anti-repeat guards

- Templates: `announce_join: "{name} just joined the meeting."`, same for
  `announce_leave`; render with `str(tmpl).replace("{name}", label)`.
- PITFALL: `hermes config set` rejects a value that starts with `{` as invalid
  YAML and, if you quote it, stores the QUOTES as part of the string. Write the
  two announce_* lines directly into config.yaml (back it up first).
- Reply COOLDOWN (15 s default) plus an echo guard that drops a transcript
  containing the bot's own last reply; both live in `brain.py listen`.
- Duplicate brains are a real failure mode: killing the shell wrapper leaves the
  python child alive, and an orphaned `brain.py listen` keeps consuming the same
  `/tmp/jitsi_bot_work` — the symptom is transcripts and replies that look
  inconsistent or vanish. Run the brain with `BRAIN_SUPERVISED=1` so it exits when
  reparented to init, and verify exactly one brain process after any hard kill.

## Room profiling before and during a call

The bot reads the room BEFORE dialing and keeps a registry while it is in the
call: participants, roles, codecs, mute state, display names, join/leave events,
and best-effort client IP evidence. Two service-side enablers make this possible
(see `jitsi-operations` for their deployment):

- **mod_roominfo** (Prosody) — the ONLY source of the meeting SUBJECT (title) and
the occupant display NICKNAMES. Jicofo's debug payload has no subject and no
nicks (verified: `subject: None`), only `stats_id`.
- **nginx `cf=$http_cf_connecting_ip`** — meet.dobbscloud.com is Cloudflare-
proxied, so the web access log otherwise records the EDGE address (104.x /
172.68-71.x / 162.158.x), never the participant.

Procedure: `bot/room_profile.py` (`room_snapshot()` + `web_client_ips()` +
`media_peer_addresses()`), called by `_prejoin_snapshot()` immediately before the
dial, writing `/tmp/jitsi_bot_work/room_profile.json` and appending to
`~/jitsi-rooms/<room>-<date>.jsonl`. The presence watcher appends one event per
join/leave with the full participant record.

RULES:
- Never label an address as a participant's IP without the CF header. Tag every
  record with `source` + `attribution`; edge addresses must say so. JVB media
  socket peers are real IPs but are NOT attributable to a participant.
- Match participants across sources by `stats_id`, not by nickname: the MUC nick
  and the Jicofo `stats_id` are different identifiers.
- Snapshot BEFORE dialing: once the bot joins, its own jigasi participant pollutes
  the roster.

Depth (field map, IP attribution limits, module contract):
`references/room-profiling.md`. The collector lives in the working tree at
`~/src/jitsi-hermes-bot/bot/room_profile.py` (run
`scripts/tools/check-sync.sh` before copying it here); this skill ships
`scripts/bot/wait_and_join.sh`.

## Waiting for a room to exist

The bot can only JOIN (guests cannot create rooms), so after a Prosody restart or
before a moderator opens the meeting there is nothing to dial. `scripts/bot/wait_and_join.sh
<room> [bot_key] [max_secs] [wait_secs]` polls Jicofo every 5 s and execs the bot
when the room appears — use it instead of hand-polling after any prosody recreate,
which drops every client and the room with it.

## Voice corpus mode (building a training set in the room)

`sip_bot.py corpus <room> [count]` records a TTS training corpus: the bot speaks a
prompt, the human repeats it, and each take is trimmed and saved as its own wav.

    layout      ~/jitsi-corpus/wavs/corpus_NNNN.wav
                ~/jitsi-corpus/metadata.csv        (name|transcript, LJSpeech-ish)
                ~/jitsi-corpus/sessions.jsonl      (one start/end line per run)
    prompts     bot/corpus_prompts.txt — the 1965 Harvard phonetically balanced
                sentences (745 lines). Appending is safe: resume matches on TEXT.
    resume      a re-run skips every prompt already in metadata.csv, so a session
                can be stopped at any time and picked up later
    status      sip_bot.py corpus-status   (takes, minutes, prompts done, next missing)
    export      sip_bot.py corpus-export [dest]  (copy + metadata + README for the
                piper-voice-training skill)

Rates measured on this box: ~10 s per prompt (2-3 s TTS prompt + 5.5 s record +
overhead), takes land at 2.0-3.5 s, rms 0.03-0.06. 745 prompts ≈ 2 h of sitting
≈ 30-40 min of audio, which is the range a VITS fine-tune needs.

PITFALLS that each cost a run:
- REJECT empty takes: trim leading/trailing silence, then require >= 0.4 s and
  RMS >= 0.008 and print the reason instead of writing a dead row. Silently saving
  silence poisons a trainer far worse than a missing sentence, and a session where
  the human stopped speaking otherwise looks like a successful run.
- The recording is the conference MIX at opus ~30 kbps, not a clean mic.
  Acceptable for a fine-tune, never for a reference sample — say so before
  promising fidelity, and prefer a direct mic path when quality matters.
- The human is the session clock: when the moderator leaves, the room ends and
  jigasi drops the call, so the loop must detect `not call.answered` and stop
  cleanly while keeping finished takes.
- The recorder must be destroyed AFTER pjmedia writes the WAV header, or every take
after the first is headerless (`wave.Error: not a WAVE file`). Stop transmitting,
pump `libHandleEvents` ~20 times, `del rec`, then poll the file until `wave.open`
succeeds and `getnframes() > 0`.
- Take names must be monotonic (max existing + 1). Numbering from the filtered
list index overwrites earlier audio on resume and produces metadata with one file
listed under two transcripts.
- `numpy` is required in the BOT venv (the trim/resample path imports it); without
it every take raises ModuleNotFoundError inside the loop.
- `os._exit(0)` in `destroy()` skips Python's stdio flush: prints made while stdout
  is redirected vanish. `sys.stdout.flush()` before exiting, and add `flush=True` on
  progress prints, or a failed run looks like a silent one.
- THE ROOM MUST ALREADY BE OPEN. The bot cannot create rooms, so a closed room ends
  the run in seconds with `FATAL: call not answered (is the room open?)` right after
  a `200 OK` registration. Confirm before starting:
  `meeting_ctl.py room <room>` returns occupants AND
  `docker exec <jicofo> curl -s localhost:8888/debug/conferences` is non-empty. The
  user closing the room mid-session stops the loop cleanly and keeps every
  finished take, so a stop is never a loss.
- Killing the launcher shell leaves the python child recording. Kill the python
  PID, verify none remain, and remember a second instance is refused twice over:
  `/tmp/jitsi_sip_bot.lock` (`another bot is running/joining`) plus an explicit
  `pgrep` guard. When writing such a guard, PARSE the pid field of `pgrep -af`
  output — a substring test like `f" {pid} " in line` never matches the
  `PID args` format, so the guard flags itself and refuses to start.
- Duplicate metadata rows are the signature of a run that started twice: rows >
  wav files with the same file listed under the SAME text (harmless, dedupe) is
  different from the same file under DIFFERENT texts (never train on it). Audit
  with `scripts/tools/corpus_qa.py [--dedupe]` before spending CPU; see
  `references/corpus-qa.md` for what each check means and the healthy ranges.

## "The bot keeps disconnecting" — prove it before changing anything

When the user reports the bot leaving the room after each line, read the CALL
LIFECYCLE first: the SIP leg outlives individual prompts unless the process
crashed. Evidence that settles it in one pass:

    ps -eo pid,etime,args | awk '/sip_bot.py/ && !/awk/ {print $1,$2}'   # uptime
    ssh <jitsi-host> 'sudo docker logs --since 20m <jigasi> 2>&1 | \
      grep -E "Incoming call received|SIP call ended" | tail -12'
    <bot>/venv/bin/python bot/meeting_ctl.py room <room>   # roster, repeated 4x/5s

Interpretation: a POSTED `Incoming call received` with no matching
`SIP call ended` after it = one continuous call, so what the user sees is SILENCE
between prompts (the record window), not a reconnect. Each `SIP call ended`
(NORMAL_CLEARING) pairs with a crashed run — count them, they name the failing
attempts. A roster that is stable over 20 s while the process is alive settles it.

### Who ended the call: order the evidence before blaming the bot

`converse` exits **1** when its call ends — normal clearing, not a crash. Decide
who ended it from the ORDERING of teardowns, then stop debugging the layer below:

1. Bot log: `grep -a '\[call\]' <botlog>` -> `state=6 (DISCONNECTED) lastStatus=200`
   = the far end sent a normal BYE.
2. Jigasi, seconds later: `docker logs --since 15m <jigasi> | grep -E "Member left|Removed session|Jingle : OFF"`.
3. Prosody: `docker logs --since 25m <prosody> | grep -iE "disconnect|closed"` plus its
   uptime. A single `Client disconnected: connection closed` aligned with jigasi's
   teardown is **jigasi's own client**, not a prosody fault — do not chase it.
4. Jicofo: uptime, then `debug/conference/<room>` for the roster.
5. FreeSWITCH (on robertdobbs): uptime, then
   `grep -rniE "session_timeout|sched_hangup" /etc/freeswitch/dialplan/`.

If the SIP BYE lands BEFORE jigasi's XMPP teardown and jicofo's focus leaves the MUC
right after, the conference itself ended. Jitsi counts only humans, so a brief presence
blip on the moderator's side (tab reload, sleep, network drop) destroys the meeting,
jigasi hangs up its SIP leg, and the bot exits — there is nothing to fix in the bot.
Confirm the shape afterwards: a fresh conference exists with just the human as OWNER and
`jigasi-*` absent from the roster.

PITFALL: FreeSWITCH's in-container file log can be weeks stale while `docker ps` says
`Up 2 weeks`. Verify the timestamps of the lines you are reading are from today, or you
will diagnose a call from a previous week.

The bot has NO auto-redial: when its call ends the process exits, so a room drop leaves
it down until `converse` is started again. Say that plainly rather than reporting a
"crash", and only restart after the jicofo roster shows a human still in the room.

Ghost participants left behind by crashed runs pollute the room AND the audio mix:
kick them through the control plane (`meeting_ctl.py kick <room> <nick>`, HTTP 200)
before recording, keeping only the human and the live bot.

## Room hygiene: ghosts, reaping, hot persona swap

Four rules that keep a long-lived persona bot from filling a room with copies of itself.

**1. Duplicate tiles are usually stale MUC presence, not duplicate processes.** Check
`pgrep -c 'sip_bot.py converse'` first; if there is one bot and jicofo's roster shows the same
`stats_id` repeated, the extras are presence entries in Prosody. Restarting jigasi does NOT clear
them (its SIP sessions are already gone); only a prosody restart does, and that drops the humans
too. Decide which one you are looking at before restarting anything.

**2. Stop the bot with SIGINT, not SIGTERM.** pjsua must send a real BYE or jigasi keeps the
occupant. Set `KillSignal=SIGINT` + `TimeoutStopSec=25` on the bot unit; the default SIGTERM kills
the process before it can unregister and manufactures exactly the ghost in rule 1.

**3. A reap must never touch a live unit.** A supervisor whose bot is still dialing has no child
process for a few seconds and looks exactly like an orphan — trusting process parentage killed a
live bot once. Resolve `systemctl --user show -p MainPID --value <unit>` for every active unit and
protect those PIDs and their children; only reap supervisors whose unit is inactive/failed, and
only delete a lock when no bot or supervisor is alive at all.

**4. Swap the persona in place; never restart the call to change a personality.** The SIP leg and
room presence belong to pjsua/jigasi. Re-read `persona.json` + `corpus/` inside the running process
(SIGUSR1 plus a 2 s mtime watcher) so the personality changes mid-conversation with no re-dial.
Signal the PYTHON child — `MainPID` is the bash supervisor and bash's default action for SIGUSR1 is
to die, taking the whole tree with it. An idle bot (empty room) has no process to reload; say so
rather than reporting a dropped call — the next dial reads the new bundle anyway.

Janitor, collector and swap script, with the safety rules and verification:
`references/room-hygiene-and-swap.md`.

## Training a voice from the corpus

    ./scripts/tools/train-voice.sh chris-v1 45   # name, epochs

Prerequisites on this host: `~/piper-tts-training/venv` (piper1-gpl editable
install, torch 2.5.1 CPU), base checkpoint
`~/src/piper/checkpoints/lessac-medium-base.ckpt`, and an
either `corpus-export` run or a `metadata.csv` in `~/jitsi-corpus/export`.

Measured costs (i7-8700K, CPU only — no CUDA, so turbo is the binding constraint):
- 66 takes = 6 batches = 36 s/epoch; 132 takes = 14 batches = 115 s/epoch
- a 45-epoch run on 132 takes is ~1.5 h and lands a listenable (if rough) voice
- below ~10 min of audio the result sounds phasey/metallic no matter the epoch count;
  the fix is more speech, not more training

PITFALL: piper1-gpl's `_default_callbacks()` adds a `ModelCheckpoint(monitor="val_mos")`
that assumes a missing metric warns and skips. On Lightning 2.x it raises
`MisconfigurationException` at the end of epoch 1 and aborts the whole run whenever
UTMOS returns no scores (which it does for tiny corpora). Locally patched out in
`~/piper-tts-training/piper1-gpl/src/piper/train/__main__.py`; `val_mel` and
`last.ckpt` checkpoints are unaffected.

PITFALL: stopping a corpus run means killing the **python** process, not the shell
wrapper returned by `$!` — otherwise it keeps recording, a second run stacks on top,
and every prompt ends up recorded twice (132 takes / 66 unique prompts is the
signature). Duplicates are harmless for training but the counts look wrong in status.

PITFALL: the same wrapper trap applies to TRAINING. Killing `piper.train fit` by the
launcher's pid leaves the python trainer alive, and three orphaned trainers at ~390%
CPU each drove load to 18 on a 12-thread box and stretched epochs from 2 min to 6.
Before and after any restart:
`ps -eo pcpu,pid,args --sort=-pcpu | grep "[p]iper.train fit"` and kill every pid
except the current run's.

PITFALL: never derive epoch progress from tqdm output. Each bar rewrite emits
fragments that inflate any count (`epoch 52/45` is the tell). Read the checkpoint
directory instead — `ls -l --time-style=+%H:%M <out>/lightning_logs/version_*/checkpoints/`
— where `last.ckpt` moves every epoch and `epoch=N-val_mel=…` files appear only when
the top-5 improves, so a gap between mtimes means "no new best", not "stalled".

EXPORT AND A/B: export both the best-`val_mel` checkpoint and `last.ckpt`
(`piper.train.export_onnx --checkpoint … --output-file …`), copy the lessac json
next to each onnx, synth the SAME sentence with both, and play both into a live room
(`sip_bot.py play <room> <wav>`) before asking which to keep. The fully annealed run
can sound cleaner than the best val_mel one. Never judge a model exported mid-anneal:
an early checkpoint with the LR still high sounds metallic no matter how good the
loss looks.

## WebRTC-native path (dropping SIP) — read before promising it

SIP is a transport choice, not a Jitsi requirement: a native client joins Prosody over
XMPP (WebSocket or BOSH), answers Jicofo's Jingle `session-initiate`, and speaks
DTLS-SRTP to JVB. Design doc lives at `~/specs/webrtc-native-bot/SPEC.md`, spike at
`~/src/webrtc-spike/`, and the verified-vs-unverified facts plus the path comparison
(A browser / B Python+aiortc / C Go+pion / D Node / E Colibri-only) are in
`references/webrtc-native-client.md`.

Two facts that invalidate most naive plans on THIS deployment: the MUC component is
`muc.meet.jitsi` (there is no `conference.meet.jitsi`), and a guest cannot create a room
(`Room creation is restricted`), so a native bot still needs a moderator-opened room
exactly like jigasi.

### Token auth and the moderator seat (replaces ops_seat once JWT is on)

The password-based c2s seat (`ops@meet.jitsi` on 5222) cannot survive `AUTH_TYPE=jwt`.
The replacement is `ws_seat.py` in the spike tree (`~/src/webrtc-spike/ws_seat.py`):
connect to `wss://<host>/xmpp-websocket?token=<jwt>` with subprotocol `xmpp`, send
`<open>` / SASL `ANONYMOUS` / `<open>` / bind, then send MUC presence carrying
`<x xmlns='http://jabber.org/protocol/muc'><history maxstanzas='0'/></x>`. From there
roster (muc#admin `affiliation="member"`), kick (`role="none"` + `<reason>`) and
`<subject>` renames all work on a room that already exists.

- VERIFIED: this authenticates as `<uuid>@meet.jitsi/seat` and reaches `muc.meet.jitsi`.
- The JID is a RANDOM UUID, not the token's `sub`, so a named identity added to
  Prosody's `admins` list never matches and `restrict_room_creation` still refuses a new
  room. Moderation of live rooms works; germinating one does not — see `jitsi-operations`
  for the two remaining paths (`token_affiliation`, or relaxing the MUC restriction).
- Mint the token in `universal-services-sandbox` (`POST /tokens/jitsi`), never inside the
  bot: the HMAC secret stays server-side and the bot holds only a short-lived token.
- Probe the WS endpoint from Python (`websocket-client`), not curl: a browserless curl of
  `/xmpp-websocket` answers 501/000 and proves nothing about token auth.

STATUS IS SPLIT — never report the path as done: signalling is proven end to end
(WS + SASL ANONYMOUS + bind + MUC join + `disco#info`, Jicofo's `session-initiate`
received and parsed, aiortc's `session-accept` accepted by JVB with our DTLS fingerprint
and `Start ICE connectivity establishment` in its log), while ICE pairing and audio flow
are NOT. Four pitfalls that each cost a full debugging cycle:
- the MUC nick must be an 8-hex endpoint id, and a fresh one per run (a human name gets
  `Invalid resource`; a reused one means a ghost still holds it and no invite arrives);
- answer Jicofo's `disco#info` IQ from `<room>@muc.meet.jitsi/focus` or the offer often
  never comes — that is the "flaky invites" symptom;
- map Jingle `senders='both'` to `a=sendrecv`, not `recvonly`: a recvonly offer makes
  aiortc answer `inactive` and the ICE agent stays in `new` forever;
- Jicofo strips inline candidates out of `session-accept`, so our candidates must follow
  in a separate `transport-info`, and BUNDLE must list only the contents that are
  actually in our answer.
Full sequence, the bidirectional-UDP verification recipe (do this BEFORE touching any
firewall — the media path was measured working in both directions, and the failure is
candidate-delivery ordering, not routing), and the per-step failure modes are in
`references/webrtc-native-client.md`. The transport module `brain/jitsi_rtc.py` exists and
self-tests offline (`python3 jitsi_rtc.py`) but must not be described as a working bot
until ICE pairs and Opus frames arrive.

## Conversational gotchas found live (2026-11-24)

- **`converse` needs `brain/` on the path or it refuses to spawn.** Without it the bot exits
  immediately with `[spawn] DENIED: No module named 'spawn_gate'` and the room never sees a
  participant:

      PYTHONPATH="$PWD/brain" bot/venv/bin/python -u bot/sip_bot.py converse <room> <bot_key> 3600

- **The wake-name test must run BEFORE the length filter.** `_should_participate` counted words
  first, so `"Hey Bob."` (two words) was binned as `too short` and ignored — the exact phrase a person
  uses to get a bot's attention was the one phrase it dropped. Evidence: the brain logged
  `seg_0006.wav: 'Hey Bob.'` and then silence. `addressed(tx, name)` now returns before any other
  filter.
- **A name-addressed turn must also bypass the reply cooldown.** With `cooldown` at 15 s the brain
  logged `would speak (addressed by name) but within cooldown (15s); skipping` for
  `"Sleep last night, Bob."` — the human finished a sentence and got nothing back. Named turns now
  use a 2 s floor; the full cooldown applies only to unprompted turns.
- **Timing tests want echo mode, not the model.** `BRAIN_ECHO=1` makes the brain repeat the
  transcript verbatim with `llm=0`, so `[timing] seg=… wall=… stt=… llm=… tts=… total=…` measures the
  audio path alone (measured: stt ~885 ms + tts ~328 ms = ~1.2 s end to end). Caveat: the
  echo-of-own-reply guard drops a transcript that matches the bot's previous line, so in echo mode
  the same phrase twice is swallowed — use a different phrase per utterance, or read
  `[brain.live] echo of own reply, ignoring` as the explanation.
- The brain's per-segment reasoning lives in `/tmp/jitsi_brain_listener.log`, not the sip_bot log:
  every `seg_NNNN.wav` line says what STT heard and why it did or did not speak (`too short`,
  `not addressed`, `within cooldown`, `echo of own reply`). Read that file first when the user says
  the bot "said nothing" — in every case this session the transcript was there and a gate ate it.

## "It isn't responding": check the room, the call, then the brain — in that order

Four layers produce the same complaint, so climb before editing anything:

1. **Room exists?** Jicofo `debug/conference/<room>@muc.meet.jitsi` -> `members: []` means the
   conference is gone; the supervisor exits when the room is empty, so the bot is not running at all.
   Restarting JVB or Jigasi drops every participant (including the human) and creates exactly this
   state.
2. **Call up?** `grep 'state=' <botlog>` -> `state=5 (CONFIRMED)` is a real call; `state=6` with
   `lastStatus=486` means jigasi refused the INVITE (it was still restarting), so redial only after
   jigasi logs `Joined call control room`.
3. **Media flowing?** Check segment `peak`, not just "silence (energy gate)", then read jigasi for
   `Unable to handle format: LINEAR, 48000 Hz` / `Failed to send a packet ... No active socket` to
   the JVB container IP — that is server-side media, not the bot. Restart JVB first, then Jigasi, then
   re-dial.
4. **Only then the brain.** `/tmp/jitsi_brain_listener.log` names the gate that ate each turn.

ANTI-PATTERN: changing the LLM, re-publishing the persona or restarting the brain to fix a silence
that started at the media layer. Each restart also opens another 486 window. Full ladder:
`references/deaf-bot-triage.md`.

## What this release does NOT yet do

- Still missing: VAD endpoint-based turn detection (the rolling ~6s chunk is a
  hard latency floor), speaker diarization (the listener hears one mixed stream, so
  turn history cannot attribute who spoke), and barge-in handling (the bot records
  while it speaks, so its own TTS can be re-transcribed; a reply-echo guard exists but
  is heuristic). Turn memory (`history_turns`) and live tools (search/wiki/weather/
  news/time) DO exist — see those sections above.
  Meeting-only lifetime: it hangs up on remote disconnect or after `max_secs`.
  Wake gating (strict name-opens-utterance + energy gate) and join/leave
  announcements now exist; see above and `references/conversation-gating.md`.
- PATH B (parked for later, do NOT start without the user asking): make each SIP
  persona a REAL Hermes PROFILE (`hermes profile create <name>`), and have the
  bot brain fork `hermes -p <profile>` instead of the fixed STT->LLM->TTS
  pipeline — so each endpoint gets its own agent memory, tools, model routing.
  Current Path A is a lightweight inline persona (system_prompt/voice/model in
  `jitsi.bots.<key>`); the `persona.json` seam already leaves room for a future
  `profile:` key in the bot block to point at a profile name. Decision recorded:
  Path A shipped, Path B = future exploration.

## Live state (audited 2026-11-23)

Verified end to end on the real host, not from memory:

- FreeSWITCH `sip-freeswitch` on robertdobbs 100.120.245.25 — up 2 weeks, healthy,
  single `internal` profile on `sip:mod_sofia@100.120.245.25:5060`.
- `sofia status profile internal reg` shows `jigasi@100.83.185.118:5060`
  Ping-Status Reachable. The bot user registers on demand (no permanent contact).
- `show channels` = `0 total` at rest: any non-zero count means a ghost bridge; find
  the uuid and `uuid_kill` it.
- Jigasi `jitsi-migrate-11248-jigasi-1` runs `network_mode: host` with
  `XMPP_SERVER=127.0.0.1`, `XMPP_PORT=5222`; prosody publishes `127.0.0.1:5222`.
  Success line is `Joined call control room: jigasibrewery@internal-muc.meet.jitsi`.
- `dialplan/public/` holds `00_hermes_bridge.xml` (ours) plus the stock
  `00_inbound_did.xml` (DID 5551212 -> 1000). Only the bridge file matters.
- UFW on dobbscloudeast allows 5060/udp and 20000:20050/udp **on tailscale0 only**.

ACCESS MODEL: `chrismok` on robertdobbs (RobertDobbs, 100.120.245.25) now logs in with the
dedicated agent key `~/.ssh/id_ed25519_robertdobbs` (ssh alias `robertdobbs`) and has
passwordless sudo — the grant lives in `/etc/sudoers` line `chrismok ALL=(ALL:ALL) NOPASSWD:ALL`
(there is no `/etc/sudoers.d/chrismok`). It is also in group `docker`, so both
`docker exec sip-freeswitch fs_cli …` and `sudo journalctl/apt` work.

Host specifics that surprise people: `ufw` is NOT installed (firewall is nftables with
Tailscale `ts-input`/`ts-forward` chains and Docker chains; host INPUT policy is ACCEPT),
and there is no `/var/log/freeswitch` on the host — FreeSWITCH logs inside the container,
and the only bind mount is `/home/chrismok/sip/freeswitch -> /etc/freeswitch`.

Admin/CA concerns (who may change the site, certs, bans) are out of scope here and
live in the `jitsi-identity-admin-plane` skill; user-facing policy and the 3-room cap
live in `jitsi-operations`.

## Verification loop (fastest order, non-intrusive first)

0. Sources are canonical at `~/src/jitsi-hermes-bot`. Run
   `scripts/tools/check-sync.sh`; it exits non-zero if these skill copies drifted.

The point of this order is that steps 1-3 need NO live meeting, so every layer
below the conference can be proven without joining someone's call.

1. `bot/venv/bin/python bot/sip_bot.py register` -> log line
   `"<Name>" <sip:bot@SERVER>: registration success, status=200`.
2. SIGNALLING PROBE without touching a real room: `sip_bot.py call <room-that-does-not-exist> 8`.
   Expect INVITE carrying `X-Room-Name`, then 100 -> 180 -> **486 Busy Here**, because
   jigasi joins as a guest and cannot create rooms. Getting 486 (not 480, not a
   timeout) proves registrar auth, the dialplan bridge, header forwarding and the
   jigasi hop in one shot. Cross-check jigasi's log for the room name and the
   caller as `Name <bot@server>`.
3. BRAIN without the network: synth a prompt with the TTS endpoint, then
   `brain/venv/bin/python brain/brain.py gated in.wav out.wav <Name>`. Healthy run
   prints `transcript: ...`, `reply: ...`, `wrote out.wav` in ~6s total. This
   isolates STT/name-gate/LLM/TTS from pjsua entirely.
4. `sip_bot.py play <room> <wav>` into a room a moderator has open -> you HEAR the bot.
5. `sip_bot.py converse <room> <bot_key> <secs>` -> speak; expect
   `/tmp/jitsi_bot_work/seg_NNNN.txt` transcripts, and `seg_NNNN.reply.wav` only
   for name-addressed utterances. Silence in the room should produce EMPTY txt
   files (VAD filter working), not hallucinated text.
6. `docker exec sip-freeswitch fs_cli -x "show channels"` -> back to `0 total` after
   hangup; non-zero means a ghost bridge (`uuid_kill <uuid>`).
7. Exit code: `0` is the target. A `134` after a successful call is the teardown
   bug described in Component 3, not a call failure — do not re-debug SIP for it.
8. Routing/logs: `fs_cli -x "fsctl loglevel 7"`, then read FreeSWITCH's log INSIDE
   the container (`docker logs sip-freeswitch`) — there is no host `/var/log/freeswitch`.
   On robertdobbs `docker` and `sudo` both work for this account.
