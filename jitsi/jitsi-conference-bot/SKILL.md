---
name: jitsi-conference-bot
description: "Build headless AI bots that join Jitsi Meet conferences."
version: 1.0.0
author: chrismok, Hermes Agent
license: MIT
platforms: [linux, macos, windows]
metadata:
  hermes:
    tags: [jitsi, webrtc, voice, xmpp, sip, conferences, meeting-bot]
---

# Jitsi Conference Bot

## When to Use

Use when building a bot or agent that must join a Jitsi Meet conference as a speaking/listening
participant — a meeting assistant, a transcription or presence bot, or a Hermes agent bridged
into a room on meet.dobbscloud.com or any Jitsi deployment.

Build an AI agent that joins a named Jitsi Meet conference as a first-class
participant — hears the room, answers when addressed, speaks its reply into
the same conference (e.g. a Hermes agent on meet.dobbscloud.com).

## Decide the join method first — do NOT build on lib-jitsi-meet headless

lib-jitsi-meet is a BROWSER SDK, not a Node library. It ships as TypeScript
source meant to be webpack'd into a page (the npm package is deprecated with
"use the source"), and it calls browser globals directly — unqualified
`new RTCPeerConnection(...)` and `navigator.mediaDevices.getUserMedia(...)`.
A headless-Node bot built on top of it must shim that entire browser WebRTC
surface; that is rebuilding a browser runtime for a library never meant to
leave one. Do not plan around it. Pick one of the three viable join methods
instead:

- Jigasi (SIP gateway) + a SIP/RTP client (pjsua2 in Python, or Asterisk).
  Jitsi's own bot path — the participant shows up with getBotType()==='jigasi'.
  CRITICAL: Jigasi is NOT a SIP server — it is a SIP CLIENT that REGISTERs to
  a SIP server (JIGASI_SIP_URI/SERVER/PASSWORD) and is called THROUGH it.
  So the P1 topology is THREE pieces, not two: SIP server (registrar/B2BUA)
  + Jigasi + the bot SIP client. Jigasi's docker compose ships separately as
  jigasi.yml (layered via `-f`), is absent from the main stack by default,
  and needs both JIGASI_XMPP_PASSWORD (pre-staged in .env) AND the
  JIGASI_SIP_* account set. Verify the SIP server exists before promising P1.
  Best-supported if (and only if) a SIP server is already available; otherwise
  the extra registrar component erases the "least custom code" win.
- A minimal native client speaking XMPP/Jingle + Colibri directly, media via
  werift (Node) or aiortc (Python). Most control, most code. This is what the
  "Sangam" native Jitsi client does — no lib-jitsi-meet involved.
- Headless Chromium driving the real JitsiMeetJS page (Puppeteer/Playwright),
  audio via virtual device (snd-aloop / Pulse null sink). Battle-tested,
  heaviest runtime.

The historical node-webrtc (`wrtc`) shim is unmaintained and its native build
is fragile on current Node; `werift` provides the right primitives but is only
a fit as the media layer of the native-Jingle path, never a drop-in for
lib-jitsi-meet's browser-global assumptions.

## Native Jingle client (aiortc — no SIP, no browser)

Signalling works long before media does. The one rule that explains almost every failure here:
**`session-accept` must declare everything the bridge has to route** — candidates *and* media
sources. Anything left to a later stanza is a bug, not a shortcut.

- **The session-accept must carry the ICE candidates.** Jicofo forwards the accept to the bridge
  and the bridge starts connectivity checks the moment it arrives. Candidates sent afterwards in
  `transport-info` arrive too late: the bridge logs `Start ICE connectivity establishment` with
  an empty candidate list and the pair fails. Emit `<candidate/>` elements INSIDE the accept's
  `<transport>` (ufrag/pwd/fingerprint alone is not enough), and keep `transport-info` only for
  later trickle updates. Share one candidate-serialisation helper between the two so they cannot
  drift apart.
- **The session-accept must also declare the outbound `<source ssrc=…>`.** Symptoms of getting
  this wrong are asymmetric and confusing: ICE completes, the bot hears the room, and the room
  hears nothing. The bridge's `conference-modify` for the endpoint shows an empty `<sources/>`, so
  it configures a receive-only endpoint and drops the bot's RTP on arrival. Fix: put
  `<source xmlns="urn:xmpp:jingle:apps:rtp:ssma:0" ssrc="…">` with `cname`/`msid`/`mslabel`/
  `label` parameters inside the audio `<description>`, and take the SSRC from the sender that will
  actually stamp the packets. Verified tell on success: the bridge logs `media-source type="audio"`
  for the endpoint instead of an empty list.
- **aiortc: read the SSRC from `pc.getSenders()`, not `pc.senders`.** The latter does not exist on
  `RTCPeerConnection` (1.16 era); the sender's `_ssrc` is what aiortc stamps on RTP, so declaring
  anything else means the bridge waits for an SSRC that never arrives.
- **Pin the advertised candidate IP** when the bot host has several interfaces (tailnet plus LAN):
  filter SDP candidates to the address the bridge can actually reach, or the offer advertises an
  unreachable one and checks fail for reasons that look like firewall problems. Expect the bridge
  to pair on a *peer-reflexive* address learned from the bot's STUN rather than the advertised
  host candidate — harmless, but it is why `ice4j` prints `MessageIntegrityAttribute.encode`
  retransmission warnings during a perfectly healthy session.
- **Preflight the interpreter.** Run the probe with the venv that actually holds `aiortc`, and
  confirm `numpy` imports there too — `audio_in()` goes through `frame.to_ndarray()`, so aiortc
  alone is not enough to exercise the audio path.
- **Prove the accept offline before touching a room**: `scripts/accept-candidate-check.py`
  builds a synthetic SDP, asserts one candidate per SDP line lands in the accept, and checks
  transport-info still builds. Seconds, no network, catches the serialisation bug every time.
  For the stronger version — Jicofo-shaped Jingle in, aiortc's real SDP parser in the middle,
  accept out — plus the live probe that prints ICE state, inbound RMS and outbound chunks every
  second, see `references/native-jingle-media.md`.
- **A guest cannot create a room.** On a deployment with `restrict_room_creation`, Jicofo sends
  `session-initiate` only for a room that already exists, so a live test needs a moderator to open
  the room first. The symptom is `no Jingle session-initiate (is the room open?)` — that is a
  precondition, not a signalling bug, and no amount of client-side retrying fixes it.
- **A climbing send counter does not mean anything is on the wire.** Feed a tone, then poll
  `getStats()` for `outbound-rtp.packetsSent` and compare against the same track on two local
  aiortc peers (~44–50/s at 20 ms ptime). A large gap means the producer is fine and the room path
  is throttling or dropping — do not keep "fixing" the track. Details and the ordered causes in
  `references/native-jingle-media.md`.
- **Get independent ears before trusting the bot's own view.** Where a jigasi/SIP path exists, dial
  a silent monitor participant in through it and record what it receives (`sip_bot.py monitor
  <room> <secs> <out.wav>`); the WAV is the room's mix. Digital silence there while the bot reports
  `connected` and inbound audio is conclusive: the room is not hearing the bot. It also answers
  "is it clipping?" with peak/RMS numbers instead of opinions.
- **`invalid value encountered in sqrt` on an RMS is int16 overflow, not corrupt audio.** Squaring
  int16 samples overflows the type and `sqrt` returns NaN while the audio is fine. Normalise at the
  source: `audio_in()` converts int16 → float32/32768 (and `nan_to_num`s genuine float non-finites),
  which is the contract STT/VAD want anyway. A meter printing NaN is a dtype bug until proven
  otherwise.
- **A tone that "buzzes" or "clips" is usually your test signal, not the media path.** Generating
  each 20 ms frame with the sine restarting at phase 0 leaves a step at every boundary (220 Hz ×
  20 ms = 4.4 cycles), which is heard as a 50 Hz buzz with harmonics; and writing decoded 48 kHz
  *stereo* frames as mono halves the playback rate (220 Hz reads back as 110 Hz). Keep one phase
  across frames, downmix stereo with `arr.mean(axis=1)`, and confirm the generator by FFT on the raw
  pushed samples before blaming the bridge. Recipes in `references/native-jingle-media.md`.
- **An idle bot that streams digital silence is audible.** Zeros are not "nothing": Opus encodes
  them as tiny comfort-noise payloads ~50×/s, which decodes as a low buzz — heard only while the bot
  is connected, gone the instant it leaves. Silence by emitting NO packets: block in the track's
  `recv()` while its queue is empty instead of returning a zero-filled 20 ms frame. Prove the source
  with a receive-only participant that declares no `<source>`; if the room goes quiet, the noise was
  yours. Wiring, persona shape and the level/STT guards: `references/webrtc-persona-pipeline.md`.
- **Never call blocking I/O inside a coroutine that shares the loop with the media stack.** A
  synchronous socket read with a timeout (websocket-client's `recv()`) froze the loop for up to that
  timeout per iteration, so aiortc pulled ~3 frames/s instead of 50, the bridge logged inactivity and
  Jicofo expired the endpoint at ~60 s. Run it in a worker thread
  (`await loop.run_in_executor(None, self._recv)`). When a sender looks slow, time one pull+encode
  cycle and then the encoder alone before blaming the bridge: a ~1000 ms cycle around a 0.4 ms
  encoder localises the fault to the loop, not the media path.
- **Have a human in the room and ask them what they hear.** ICE state cannot distinguish "media
  flows" from "media is audible": the bot can report `connected`, receive real inbound RMS, and
  still be silent to everyone else (the missing-source case). Ask; the answer reroutes the
  debugging in one step.
- **Measure session durability without contaminating it.** A soak run only means something if the
  other participants stay put: when the human's endpoint churns (tab reload, rejoin), Jicofo expires
  the endpoints around it and the bot dies too, which looks exactly like a bot timeout. Correlate
  the bot's death with the other endpoints' `expire="true"` / `Completed to Terminated` lines
  before drawing a conclusion, and tell the human explicitly not to touch the tab.
- **Durability needs a supervisor, not a longer timeout.** Expose a `closed` event
  (session-terminate, ICE/DTLS failure, pc closed, WS loss), then loop join → wait on `closed` →
  clean up → retry with backoff, treating `no Jingle session-initiate` as "room not open yet" rather
  than an error. Default policy is *sticky*: while the bot is connected it keeps the conference
  alive, so the room no longer empties and the bot never leaves because the humans did; a *polite*
  variant needs MUC presence counting. Prove reconnection by injecting a drop (close the pc after
  N seconds) and asserting join #1 → drop → join #2 → drop → join #3.
- **Kill the child PID, not the shell wrapper.** `kill <wrapper>` leaves the python process alive and
  invisible, and two bots in one room sound like loud buzzing because two unsynchronised tones beat
  against each other. Confirm `ps -eo pid,args | grep <probe>` shows zero before re-testing, and
  default probes to silence with an opt-in tone (`TONE=1`) so an unattended run is not noise.
- **Never `pkill -f <pattern>` from a command whose own command line contains that pattern.** The
  shell running the command matches itself and the call dies with SIGTERM (exit -15) before doing
  anything, which reads as "the tool is broken" rather than "I shot myself". Resolve the listener by
  port (`ss -ltnp 'sport = :PORT'`) or sidestep it: run the new build on a spare port and test there
  while the live one keeps serving.
- **Flush log lines in anything long-running.** `print` into a pipe (`| tee`, a captured
  background process) is block-buffered, so the interesting line — `session terminated by
  focus` — is still sitting in the buffer when the run looks silent. Flush per line (or run
  `python -u`); diagnostics that only appear on exit are diagnostics you do not have. `nohup cmd >
  log 2>&1` is the same trap with no pipe in sight — a healthy bot and a dead one look identical
  until the buffer flushes, so never conclude "no inbound media" from an empty buffered log.

Audio endpoints (publishing the bot's audio to Voicemeeter/VB-Cable, or consuming a virtual device
as its microphone) are covered in `references/audio-endpoints.md`. Session-lifetime behaviour —
what expires an endpoint, and how to soak-test without the measurement lying to you — is in
`references/native-jingle-media.md`. Customising the browser client participants actually use —
toolbar links to control surfaces, a chat overlay, attachments — is in
`references/meeting-web-client.md`; the hosting page must pass options the deployed bundle supports,
and some controls (`muteEveryone`, tile view) are JS API commands with no XMPP equivalent.

## Architecture: split ears-and-mouth from brain

Two processes separated by a language boundary, bridged by PCM + events:

- ears-and-mouth (the join-method language): joins the conference, receives
  remote audio and emits PCM out one channel, accepts PCM in another and sends
  it as the local audio track, emits conference events. No intelligence here.
- brain (Python): VAD + turn boundary (addressability/politeness), STT →
  language model → TTS, reply PCM back to ears-and-mouth.

Split this way because the Jitsi client is JS but STT/LLM/TTS are Python
(faster-whisper, XTTS/NeuTTS, the local Qwen via Hermes). Only ears-and-mouth
depends on the chosen join method.

## Signaling facts that shape the design

- Media flows participant ↔ JVB (jitsi-videobridge), never through Jicofo.
  Jicofo only coordinates the conference and allocates the JVB channel.
- Prosody is the XMPP signaling server. The bot needs an XMPP presence there
  (an account, or guest/JWT auth), and can be walled by lobby/moderator gating.
- The bot must never mutate server-side state (room creation, focus control,
  JVB allocation) — that is Prosody/Jicofo's job and the bot has no business
  asking for it.

## Probe a deployment before building against it

`config.js` at the web root exposes the hosts/BOSH/websocket/auth mode and
tells you whether guest access is on:

    curl -s https://HOST/config.js | grep -iE 'hosts|bosh|websocket|tokenAuth'

- No JWT/tokenAuthUrl in config.js = guest access on.
- Stock docker-jitsi-meet: BOSH at /http-bind, websocket at /xmpp-websocket,
  internal domain "meet.jitsi".

## Deploy the SIP gateway (FreeSWITCH registrar + Jigasi)

Full recipe, commands, and validation loop: `references/jigasi-sip-gateway-deploy.md`.
For the live two-host deployment (FreeSWITCH on robertdobbs, Jigasi + the 3-room cap +
admin/CA plane on dobbscloudeast) read `hermes-integration-sip-jitsi`,
`jitsi-operations` and `jitsi-identity-admin-plane` first — they record what actually
runs, including that the main MUC forbids room creation so the bot can only JOIN.
Rules that hold on any host:

- Layering a new service into a RUNNING docker-jitsi-meet stack with `up -d <svc>`
  recreates EVERY service whose config hash changed — prosody included, because
  prosody pass-throughs `JIGASI_XMPP_*` into its environment. Any `up` that touches
  `.env` therefore risks dropping meeting signaling. After the `up`, confirm prosody
  is `Running` (not `Restarting (1)`) before closing the ticket.
- docker-jitsi-meet prosody runs as uid 1000. A bind mount Docker auto-creates
  (e.g. a newly-added `/var/lib/prosody` storage path that the running stack did not
  have) comes up `root:root`, and prosody's init aborts with "not writable by the
  container user". `chown -R 1000:1000` + `chmod 770` the host path before the `up`
  that will mount it.
- Mirror the RUNNING stack's image version; never trust the tag pinned in a
  reference yml. On ghcr.io/jitsi the older tag is dead while the live stack's
  `stable-*` tag exists — `docker manifest inspect` both before planning media
  behavior. Mixing jigasi at a stale version with a newer core stack breaks auth.
- For a cross-host registrar (FreeSWITCH on another Tailnet host), run jigasi with
  `network_mode: host` so its SIP contact + RTP source the Tailnet IP the registrar
  can reach — default bridge networking advertises the unreachable container IP,
  so the registrar's INVITE and media both fail. Under host networking the docker
  DNS name `xmpp.meet.jitsi` stops resolving: override `XMPP_SERVER` to the
  host-published prosody address and confirm the port is actually published
  (`ss -ltnp`) rather than assuming — refusal on 127.0.0.1:5222 means it is not.
  docker-jitsi-meet's prosody uses `expose:` (docker-network only), NOT `ports:` —
  `expose` does not map to the host, so a host-networked jigasi cannot reach it at
  127.0.0.1:5222 even though the internal c2s listens there. Fix: add an explicit
  `ports: ['127.0.0.1:${XMPP_PORT:-5222}:5222']` to the prosody service (bind 127.0.0.1
  only, keeps it off the public interface), then recreate prosody + jigasi. Verify with
  `ss -ltnp | grep 5222` and jigasi's log showing `Joined call control room:
  jigasibrewery@internal-muc.meet.jitsi` (the definitive XMPP-success line).

## Build the bot SIP client (pjsua2 in Python)

Build-from-source recipe, the null-audio-device requirement for headless
makeCall, and the custom-header API: `references/pjsua2-sip-client.md`. Key rules:

- There is no `pip install pjproject` — `pip` reports "no matching distribution";
  build pjproject 2.16 from source and install the swig'd `pjsua2` module into
  the project venv with setuptools, then copy the `.so*` to `/usr/local/lib` + `ldconfig`.
- A headless bot must build WITH sound (`libasound2-dev`) AND call
  `ep.audDevManager().setNullDev()` after libInit, or `makeCall` dies with
  `PJMEDIA_EAUD_NODEFDEV` / `PJMEDIA_EAUD_SYSERR`.
- The room goes in a custom `X-Room-Name` SIP header via `prm.txOption.headers`
  (a `SipHeaderVector`), never a string property; there is no `headerParams`.

## Component 3: bot SIP client (pjsua2/Python on zeppo)

`pjsproject` is NOT on PyPI and `pjsua2` (PyPI) is stale/unsupported. Build the
Python bindings from the pjsip 2.16 source tree:

    sudo apt install -y swig libasound2-dev
    git clone --depth 1 --branch 2.16 https://github.com/pjsip/pjproject.git
    ./configure --enable-shared --disable-video --disable-sdl --disable-ffmpeg \
        --disable-openh264 --disable-libwebrtc --disable-v4l2
        # do NOT pass --disable-sound: that removes pjsip's null-audio device,
        # and makeCall() then fails with PJMEDIA_EAUD_NODEFDEV on a headless box
    make dep && make -j12
    # swig: cd pjsip-apps/src/swig && make python  (falls over on system python
    #  lacking distutils -- instead run swig by hand then build with a venv python)
    swig -I.../pjlib/include -I.../pjmedia/include ... -c++ -threads -python \
        -o pjsua2_wrap.cpp ../pjsua2.i
    <venv>/bin/python setup.py build && <venv>/bin/python setup.py install
    # copy *.so* from pjsip/pjmedia/pjnath/pjlib/pjlib-util/third_party lib
    # dirs to /usr/local/lib && sudo ldconfig  (else ImportError libpjsua2.so.2)

Runtime gotchas that cost real time (the build commands in the section above are the same recipe —
follow those, do not re-derive a second copy):
- The bot MUST send `X-Room-Name` in the INVITE or jigasi hangs up with
  "No JVB room name provided in INVITE header" (WaitForJvbRoomNameThread).
- jigasi joins the conference as a GUEST (`jigasi@guest.<domain>`), and the main
  MUC has `restrict_room_creation = true` with `muc_access_whitelist` limited to
  `focus@auth.<domain>`: so jigasi can JOIN an existing room but cannot CREATE
  one ("Room creation is restricted", not-allowed). Decide join-existing vs
  create-on-demand before promising a bot that spins up arbitrary rooms.

### Operate the SIP bot (jigasi path)

```
PYTHONPATH="$PWD/brain" BRAIN_WAKE_MODE=participate BRAIN_REPLY_PROB=0.9 \
  bot/venv/bin/python -u bot/sip_bot.py converse <room> <persona_key> <seconds>
```

- **`PYTHONPATH=brain` or it refuses to dial.** `sip_bot.py` imports `spawn_gate` from `brain/`, and
  without it the run ends at `[spawn] DENIED: No module named 'spawn_gate'` — which looks like a
  policy refusal, not an import error, so read past the DENIED.
- **The SIP brain runs as a child process with its own log.** `sip_bot.py` prints
  `[brain] persistent listener started ... -> /tmp/jitsi_brain_listener.log`; every segment, the STT
  result, and the reason it did or did not reply are in that file, not in the sip_bot output (which is
  mostly pjsua2 `conference.c`/`wav_writer.c` noise). Triage order: `[register] ... code=200`, then
  jigasi's resource in Jicofo's member list, then that log. **That file only fills if the child was
  spawned with `python -u`.** `Popen([venv_py, brain_py, ...], stdout=open(log, "w"))` block-buffers,
  so a perfectly healthy brain leaves a 0-byte log and every "it went silent" investigation starts
  blind — put `-u` in the argv and check the file is growing before trusting or dismissing it.
- **Wake modes are tokens, not adjectives.** `any` = the name may appear anywhere in the chunk;
  `participate` = answer substantive turns with probability `reply_prob`; `always` = answer every
  non-silent chunk (the true "no wake word" setting). Asking for "open, no wake word" means
  `always`, not `any` — mix those up and the bot still waits to be named while looking configured.
- **An exported `BRAIN_*` must beat the generated config, or you will be debugging the wrong
  layer.** `sip_bot.py` writes `persona.json` into the workdir AND sets `BRAIN_WAKE_MODE` in the
  brain child's environment, so an exported value can be silently replaced by the bot config
  (`wake_mode: "any"` shipped that way) and the run behaves as if the export never happened. Give
  explicit env precedence in both writers, then prove it from the running process rather than the
  shell: `tr '\0' '\n' < /proc/<brain-pid>/environ | grep BRAIN_`.
- **The reply cooldown must not swallow a name-addressed turn.** A flat cooldown (15 s here) drops
  "…sleep last night, Bob." because the previous reply landed 12 s earlier, and the log line
  `would speak (addressed by name) but within cooldown` is the only evidence. Scope it: unprompted
  turns wait the full cooldown, a name-address waits only a second or two (enough to stop one
  sentence firing twice).
- **A segment budget of `silence (energy gate)` is normal** — the room is quiet between turns. The
  interesting line is a transcript followed by no reply.
- **Every segment silent while registered and CONFIRMED is dead inbound media, not a quiet room.**
  Rotating ~3.5 s segments measuring `rms ~0.0001, peak < 0.01` mean no audio reaches the SIP leg even
  though `[register] ... code=200` and `[call] state=5 (CONFIRMED)` look healthy: one-way audio after a
  rejoin is invisible from the signalling side. Measure the newest *complete* segment (skip the file
  pjsua is still writing, or `wave.open` raises `not a WAVE file`). Give it a settle window of ~2 min
  before re-dialing: fresh dials come up one-way for a few minutes and the media then starts flowing
  on its own — the brain logs `possible one-way audio` after ~20 consecutive silent segments, and the
  user confirming "it works now" with nothing changed is the same signal. Still all-silence after the
  window? Re-dial a fresh leg: kill the supervisor and relaunch; jigasi needs nothing. Never chase the persona, the frame or the model for a
  bot that heard nothing: the user reports "no response" and the audio proves it was deaf.
- **`exit 1` after a clean teardown is a normal call end, not a crash.** The sequence
  `[call] state=6 (DISCONNECTED) lastStatus=200` → `Hangup all calls` → PJSUA destroyed means the far
  end sent BYE: Jigasi hangs up its SIP leg when the conference is torn down (the last human left,
  or Jicofo's focus left the MUC). Do not debug the bot for it — follow the BLAME ORDER instead:
  SIP leg first (`pjsua` disconnect), then Jigasi's XMPP teardown, then Jicofo's `Member left:
  OWNER focus`. Whatever happens first owns the failure. Check the registrar's side too: an absent
  `session_timeout`/`sched_hangup` in the FreeSWITCH dialplan rules out a call-length timer, so a
  ~hour-long call that dies is a conference event, not a limit.
- **Keep the bot in the room with a supervisor that re-dials only when a human is there.** A bot that
  exits when its call ends is correct but useless after a drop, and a naive `while true` loop dials
  into empty rooms. Loop `run bot → capture exit → query Jicofo's member list → sleep 20 s → retry`,
  counting a human as any `stats_id` that is not `jigasi-*`/`hermes-*`/`focus`; stop when the room is
  empty, and reset the attempt counter after a long call so a genuine fault still gives up (cap ~10
  consecutive short-lived tries). Run it under `env -u BRAIN_LLM_URL -u BRAIN_LLM_MODEL -u
  BRAIN_LLM_KEY_FILE` so only the persona bundle chooses the endpoint. **A bot meant to occupy the
  room must opt out of the empty-room exit** (`BOT_STAY=1`): otherwise it is dialled in and thrown out
  every ~80 s, and the resulting "it says nothing" is a residency bug, not a media or STT one — the
  segments in that state are codec noise (peak ~0.04, ZCR ~0.18, Whisper empty with VAD off) and
  jigasi logs `MemberListener.left` for the leg while SIP still reports CONFIRMED.
- **The head can die while the call lives — that is what a headless bot IS.** The brain is a child of
  `sip_bot.py`, so when it exits the SIP leg and MUC presence stay up. Poll the child and its turn
  port; restart it in place on loss, and after two consecutive losses hang up and exit so the
  supervisor re-dials. After any `hangup()` pump `ep.libHandleEvents()` ~8 s before `os._exit`, or the
  aborted BYE leaves the bridge (and the leg) behind. Never `rmtree` the workdir on dial — it deletes
  the published persona, and config then silently beats the bundle on every knob. Measured behaviour,
  symptom table and the ghost-clearing consequences: `references/conversation-flow.md`.

- **pjsua2 teardown aborts when a call slot is merely stale.** `pjsua_call_set_user_data:
  Assertion 'call_id < max_calls' failed` (SIGABRT / exit 134) comes out of `libDestroy()` walking a
  slot a Python `Call` subclass once occupied — including when no call is active any more, which is
  exactly when an existing "only exit early if a call is live" guard does not fire. Key the guard on
  "a call was ever created in this process" (set a module flag in the subclass `__init__`), then
  flush and `os._exit(0)` after the BYE instead of calling `libDestroy()`.
  - **Keep the SIP secret outside pruned scratch directories.** A registrar password file kept in a
  24h-pruned cache silently vanishes; the outage only shows up at the NEXT re-dial as a 403 on
  REGISTER, which reads like a server-side auth change. Persist secrets under a durable path
  (e.g. `~/.hermes/secrets/`) and point the unit at the file, never at the pruned workspace.

  ### Measure latency with an echo persona

To time the audio pipeline without the model in the way, run the brain with `BRAIN_ECHO=1`: it
repeats the transcript verbatim and reports `llm=0`, so `[timing] stt=… tts=… total=…` is
pipe-only. Two things break that measurement if left alone: the mic-echo guard (which discards a
transcript matching the bot's own last reply — in echo mode every turn looks like an echo) must be
disabled while echoing, and segments must be skipped rather than errored when pjsua is still
flushing them (`not a WAVE file`). Measured floor on this host: STT ~0.9–1.0 s, TTS ~0.3–0.5 s,
so ~1.2–1.5 s end to end before any model is added — quote that when someone asks why replies feel
slow rather than blaming the LLM. Full rig, including the persona-tuning knobs:
`references/sip-brain-runtime.md`.

Tone belongs in the persona's `system_prompt`; rules that must actually hold belong in code, because a
chatty model will ignore "stop talking" in prose.

- `mode: participate` + `reply_prob: 1.0` — talk to whoever is in the room, not only when named.
- **Pipe-down is code-enforced**: `_is_quiet_command()` matches polite stop requests ("pipe down",
"hush", "wrap it up"). Voice commands are short and blunt, so also accept a bare "stop" — but only
in an utterance of ~7 words or fewer, with a negation guard (`don't / do not / never / can't stop` is
not an instruction to stop). On a hit the bot gives ONE gracious line, then stays silent for
`quiet_seconds` (default 180) until named or told to resume (`_is_resume_command()`).
- **Rudeness is a ledger, not a reflex** (`_is_rude()` detects contempt aimed at the bot). A single
sharp remark gets "noted, patience remains": stay calm, answer the substance. Only when the decayed
per-speaker score crosses a threshold (~2.5, half-life ~30 min) does the reply turn uppity, snotty
and profane — and an earned turn ends any quiet period. Never let a polite "pipe down" be classified
as contempt; that inverts the whole behaviour.
- **Swearing is a room switch first, a prompt flag second.** A prompt-only `swearing: "on"` drifts and
  cannot be turned off mid-call. Implement the toggle as a command intercepted **before** the model
  (matched in voice and chat), persisted per persona (`~/logs/bot/.swear_<persona>.json`), with the
  constraint appended to every generation and enforced on the way out (regenerate once, then censor).
  Concrete examples beat "be crude": give the model lines that sound right and an anti-pattern ("if it
  would sound fine coming from a customer-service chatbot, it is the wrong line"). Keep slurs and hate
  speech out, aim it at whoever earned it, never at the room — and never quote the confirmation line
  in the persona corpus, or the model parrots that string at unrelated questions.
  Pattern and pitfalls: `references/conversation-quality.md` §5.

### Mood, identity and patience

A character that is "sometimes manic, mostly calm" is a STATE MACHINE, not a prompt line — a model
told to vary its mood is uniform forever.

- **Mood is sampled, not instructed.** Table of `{mood: (prompt_line, lifetime_seconds)}` plus weights
  (e.g. chill .78 / philosophic .17 / up .03 / down .02); roll on each turn when the current mood has
  expired, log `[mood] <name> for <n>s`, and append the mood's line to the prompt. Swings get short
  lifetimes (60-240 s) so a manic minute does not become a manic session; the default mood carries no
  lifetime and re-rolls constantly. Keep the character's self-description OUT of the prompt — a mood
  the bot explains or apologises for is a mood it is performing.
- **Identify speakers by voice, because JVB mixes the audio.** A bot receives one combined stream and
  cannot tell who spoke; only a speaker embedding recovers that. Store each utterance's profile:
  embedding, running average, nicks and MUC sessions seen, first/last heard, turn count, and the
  rudeness ledger keyed to it. Details in `references/webrtc-persona-pipeline.md`.
- **Participants' IP addresses are not observable.** Media is relayed by the bridge, so the only
  addresses on the wire are the bridge's. Identity here is voiceprint + nick + MUC resource — say so
  rather than promising IP tracking.
- **Build the roster from MUC presence, and keep `nick=None` for server occupants.** Jicofo (`focus`)
  has no `<nick/>` element; treating its resource as a person breaks the "exactly one human here"
  test used to name an unknown voice.
- **Hook occupant presence into EVERY read loop, including the join wait.** The MUC broadcasts the
  occupant list immediately after your own presence, i.e. while the client is still blocking for
  `session-initiate`. That loop usually discards anything not matching its needle, so presence parsed
  only in the steady-state pump yields a permanently empty roster (and an empty roster silently
  disables single-human speaker naming). Parse presence in the connect/wait loop AND the pump, and
  log `[roster] +<resource> (<nick>)` / `-<resource>` so an empty roster is visible instead of
  inferred.

## Native WebRTC transport with a persona brain (no SIP)

`~/src/jitsi-hermes-bot/brain/webrtc_persona.py` joins a room over the native XMPP+WebRTC client
(`brain/jitsi_rtc.py`, `brain/durable_rtc.py`) and runs the full persona loop: room audio ->
`brain.transcribe` (faster-whisper) -> `brain.llm_reply_tools` (local Qwen :8081, room tools) ->
`brain.synth` (piper) -> RTP back into the room.

```
JITSI_CANDIDATE_IP=<tailnet-ip> brain/venv/bin/python -u brain/webrtc_persona.py <room> <persona_key> <secs>
```

Persona definitions live in `brain/persona/<key>.json` (`name`, `wake_name`, `voice`,
`reasoning_effort`, `system_prompt`).

### Rules that cost real debugging time

- **Always run `python -u`.** A `nohup ... > log` redirect block-buffers stdout; an empty log looks
exactly like "no frames arriving" and leads to false conclusions about the media path.
- **`brain.llm_reply_tools` history is `(role, content)` tuples, not dicts.** Dicts unpack to their
keys and vLLM answers 400.
- **Set `reasoning_effort: off` for spoken personas.** The local Qwen stack leaks thinking text into
`content`, so the bot reads its own reasoning aloud.
- **Never stream digital silence.** Opus encodes zeros as comfort-noise payloads ~50x/s and decoders
render a low buzz. Idle must mean *no RTP at all*: block in `PcmTrack.recv` (the default now);
`JITSI_IDLE_FRAMES=1` restores the buzzing behaviour for comparison.
- **Do not detach the sender to silence it.** `replaceTrack(None)` is synchronous in aiortc (awaiting
it raises `TypeError`), and detaching the sender whose SSRC the accept declared is the wrong lever —
the declared `<source>` and the live sender must stay in step. Silence belongs in `recv()` (no
packets); leave the sender attached. Do not conclude "detaching breaks inbound media" from an empty
log: the log is buffered by default and an empty file proves nothing about frames.
- **Display name is not the resource.** The roster label comes from
`<nick xmlns="http://jabber.org/protocol/nick">` in the presence; the MUC resource can stay a hash.
Pass `display=` to `JitsiRTC`/`DurableJitsiRTC`. Jicofo's debug view shows only `stats_id`, so the
label can only be confirmed in a client.
- **Lower the RMS gate for quiet rooms** (`RMS_GATE = 0.002`): speech in this room sits near -60 dBFS.
- **Distinguish "left" from "zombie" by reading the whole log before diagnosing.** A human's client
reconnect ends the conference, the bot's transport closes, and the durable supervisor rejoins within
seconds — the lines appear *after* a `tail` taken at the wrong moment, which reads as a silent
exit. `pc=closed → room ended → dropped → joined` in the log means the supervisor worked; absence of
any of it means a real problem. A watchdog (`durable_rtc._watchdog`, polls `pc.connectionState` every
10 s, forces a rejoin on `failed`/`closed` or 30 s of `disconnected`) covers the case where Jicofo
expires the endpoint without a session-terminate.
- **Re-derive live state before asserting it; the transcript has no timestamps.** Messages queue
  while a command runs, so "the bot is in the room" or "the test is still running" can be minutes
  stale by the time it is read — an instruction that arrived mid-run may already be moot. Before
  claiming anything about a live process or room, measure it in the same breath: `date`, process
  elapsed time (`pgrep -af`), Jicofo's member list, and the tail of the log. When a queued message
  might have overtaken an action, say so and re-check rather than acting on either assumption.
- **Never `pkill -f <pattern>` when the pattern appears in your own command line** — it kills the
shell running the call (exit -15) and looks like the tool failing. Use the bracket trick:
`pgrep -f "[w]ebrtc_persona.py"`.
- **Whisper transcribes hums as words** ("MMMMMMMMMM"); gate transcripts with a vowels/word-shape check
  before replying. Short, quiet or clipped segments are worse: the model invents fluent stock phrases
  (`"Okay, seconds. Very good."`, `"Thanks for watching."`) and the bot answers them as if someone
  spoke. Filter on the model's own confidence — drop a segment when
  `seg.no_speech_prob > 0.6` or `seg.avg_logprob < -1.0` — then on a stock-phrase/≤2-filler-word
  test. Keep segments at ~3.5 s: at 2.5 s sentences arrive cut in half and the transcript degrades
  into fragments, which is a chunking bug that reads as a broken model.
- **A re-join makes the bot deaf unless the listener re-binds.** `_listen_once` must compare
`self.rtc` identity on every frame: an async iterator taken from the pre-drop transport never yields
again, so the bot looks connected (and Jicofo lists it) while hearing nothing. Same class of bug:
`brain._should_participate` returns `(speak, reason)` — testing the tuple's truthiness always speaks;
unpack it, and guard the arity (`len(decision) > 1`) before touching `[1]`. And **test name-address
BEFORE any length/filler filter**: the phrase people actually use to get a voice bot's attention is
"Hey Bob." — two words — so a word-count gate placed first silently discards the one utterance that
mattered, while the transcript sits in the log looking like the bot chose not to answer.
- **An exception inside the main loop leaves a silent, healthy-looking bot.** A crash in the
`converse` task is never re-raised: the supervisor keeps the room, the process stays up, and the bot
simply never speaks again. Attach a done-callback that prints the exception WITH its traceback
(`traceback.print_exception(..., file=sys.stdout)`) — the type alone ("IndexError") sends you looking
in the wrong place. First suspect when "it worked a minute ago, now it says nothing": check the log
for a crash line before re-testing the media path.
- **Tuple shapes drift when a table is edited.** Indexing a `(description, lifetime)` entry as `[2]`
raises `IndexError: tuple index out of range` on the first turn after the change. Index by meaning
(unpack `desc, life = MOODS[mood]`), not by a number you remember.

### Giving the bot tools, the internet and local knowledge

A spoken persona with no tool path will tell the user "I can't search the internet" — accurately,
because a capability that is not switched on, or never actually invoked, does not exist. The gate is
default-on, opt-out: `USE_TOOLS = room_tools is not None and persona.get("tools", True) is not False`,
and the publisher `setdefault("tools", True)`. Verify from the generated workdir `persona.json`, not
just the bundle.

- **Call tools natively; do not invent a text protocol.** Asking the model for one line
  `TOOL: name(arg)` produced **zero** invocations across an entire log — small models do not emit
  home-grown formats, so the tool layer looks wired and never runs. Send `tools=[...]` schemas, execute
  `choices[0].message.tool_calls`, append `{"role": "tool", "tool_call_id", ...}`, loop, and keep the
  text protocol only as a fallback for backends that reject `tools`.
- **Some local builds have no tool-call parser, and fail silently.** A vLLM server started without
  `--enable-auto-tool-choice --tool-call-parser <name>` accepts a `tools` array and answers with
  empty content and no `tool_calls`; the bot then denies a capability it was just given. Probe the
  endpoint directly before trusting schemas (`POST` with one trivial tool and read
  `message.tool_calls`), and when there is no parser, dispatch the obvious machine questions
  (`disk`, `uptime`, `containers`, `whoami`) deterministically before the model is called and inject
  the result as `LIVE FROM THIS MACHINE`. Same shape for a verbose refusal: a model that says "I
  can't run scripts" is reporting what the backend did, not what the code can do.
- **A backend that returns empty content under `tools` needs the thinking switch, not a retry loop.**
  Retry once with `chat_template_kwargs: {enable_thinking: false}`; if it is still empty and still
  no `tool_calls`, fall back to the plain reply path rather than looping.
- **Say it has tools, and that announcing is banned.** Schemas alone get narration ("let me check that
  for you… calling the weather tool"). The prompt must say: call it, never tell the user to run the
  command themselves, never claim you cannot access the machine, never announce the call, then answer
  in one or two spoken sentences.
- **A silent import failure disables every tool.** A module-level dict that references a function
  defined lower in the file raises `NameError` at import; the caller's `try/except` turns that into
  `room_tools = None`, `USE_TOOLS` false, and a bot that truthfully denies file access with nothing in
  the log. Register late-defined callables after their definition, assert `room_tools is not None` at
  startup, and never swallow the import without printing one line.
- **Local scripts are an allowlist, not a shell.** A fixed manifest (`disk`, `uptime`, `whoami`,
  `bot_status`, `docker_ps`, `top_cpu`) run with `subprocess.run(list, shell=False, timeout=20)`, no
  arguments accepted from the room. File reads stay inside `FILE_ROOTS` — widen deliberately (bot repo,
  `~/logs`), never `/home/*`.
- **Weather must geocode or it answers for the caller's city.** wttr.in silently falls back to the
  caller IP (asked about Fort Bragg, California it reported rain in Casablanca). Geocode with
  Open-Meteo, report the resolved place, prefer the character's own state on ambiguous names, and say
  `unknown: no place called X` rather than a confident wrong city.
- **Wire the capability into every reply path.** A persona/builder mode has its own canned
  acknowledgement branch that never reaches the LLM, so in that room the bot denies tools no matter
  how well they work; grep every place a reply is produced (`llm_reply`, `llm_reply_tools`,
  `_builder_reply`, `/turn`, chat bridge) before declaring the feature done.

- **Search results must carry URLs, and the bot needs a fetcher to follow them.** A snippet-only
  search leaves the model able to paraphrase but not to read; emit `- {title}: {snippet} [{url}]`
  and provide `read_url(url)`, which fetches, strips `<script|style|noscript|svg>` and then tags, and
  returns a capped text window.
- **`read_url` is an SSRF primitive unless it refuses private space.** Allow only `http`/`https` and
  reject loopback, link-local, RFC1918, `169.254.169.254` and metadata hostnames — parse the host as an
  IP too, because string prefixes miss forms. Prove it by fetching a real page AND being refused on
  `http://127.0.0.1:<model-port>/v1/models` — the bot must never be able to probe the host or the LAN.
- **Local retrieval: SQLite FTS5 (BM25) before any embedding model** when the corpus is the
  operator's own prose about their systems — exact identifiers (`jigasi`, `step-ca`, room names) rank
  better than a small embedding would, with no download and a ~2 s full rebuild. Chunk ~1200 chars / 200
  overlap, key the table on `(mtime, size)` for incremental rebuilds, drop rows for deleted files, and
  sanitise user text into quoted OR-joined terms before it reaches `MATCH` (raw sentences raise FTS5
  syntax errors).
- **Make reindex a tool the bot can call** (`rag_reindex()`); incremental cost is ~0 s when nothing
  changed, so an index is never stale for long.
- **Prove tools with a real invocation, not a printed menu:** ask something unanswerable from weights
  and read `[brain.live] tool call: rag(...)` plus its result in the log. If the tool fires but the
  answer is poor, the data source is at fault, not the plumbing — name which.

Tool table, SSRF guard, RAG schema, query sanitiser and the measured index numbers:
`references/bot-tools-and-rag.md`.

### Changing the personality without dropping the call

The process holding the SIP/RTP leg is not the process holding the character, so a persona change is a
**brain swap under a live call** — a call cannot be migrated between processes, but the character under
it can change in place. Prefer the in-place reload: the running listener re-reads `persona.json` +
`corpus/` on SIGUSR1 or on a 2 s mtime change, so the SIP leg, the registration and the MUC presence
are never touched and no ghost occupant can appear. Restarting a separate listener is the fallback for
architectures where the brain really is its own process. **Signal the `sip_bot.py` child, never
`MainPID`** — that is the bash supervisor, whose default SIGUSR1 action is to die and take the call
with it. Their character lives in a versioned bundle
(`personas/<bot>/persona.json` + `corpus/*.md`, git-tagged), copy it into the scratch workdir at start
and on every swap, and keep `transcript.jsonl` in the bundle (via `state_dir`) so the replacement
It resumes the conversation instead of greeting a stranger.

**A knob read by the turn predicate must be a real module global, and the reload must set it.**
`global X` declared LATER in the enclosing function makes `X` module-scoped for the whole function,
so a nested `nonlocal X` is a `SyntaxError: no binding for nonlocal` — the unit restarts forever and
the log shows only a traceback, not a bot. Equally silent: assigning the persona value to a plain
local leaves the module default (0) in force, so a configured 90 s window never applies and the
feature looks unimplemented. Declare the name global once, write it via `globals()[...]` inside the
reload function, and print the effective value at startup (`thread gate: 1 shared term(s)`) so the
next question is answered by the log.

Swap by control files in the workdir: `.announce` (text the **brain** synthesises to
`seg_announce*.reply.wav`, because only the call-owning process can play it), then `.reload` (the brain
logs and exits), then restart against the re-copied bundle and announce that it is back — with a
rollback that restores the previous `persona.json` if the new listener dies. Half of this is easy to
forget: if the brain does not handle its own `.announce`/`.reload`, the stand-by line is never spoken
and the old brain has to be killed on a timeout. **Select the bundle by the key the operator typed**
(`BOT_BUNDLE`, else the bot key), never by the bot's display name, or `converse <room> builder` loads
`personas/bob` while every log line still says the bundle and corpus loaded.

**Identity is single-sourced in the persona bundle — never keep a second copy in config.**
Identity parameters living in both `jitsi.bots.<key>` and `personas/<key>/persona.json` drift, and
the bot then wears two names in one room (SIP tile "Bob", chat "Chip-chat"). Fix a mismatch by
parameterising, not by copying the value into the other file: the bot resolves
`name = display_name override > bundle persona name > config name > bot key`, and that one resolved
value must feed ALL surfaces — the SIP `From:` identity, the brain wake word, and the chat bridge
nick (`<name>-chat`). Remove the config copy (`hermes config unset jitsi.bots.<key>.name`) so the
bundle is the only place the name exists; config fields then only fill gaps for bots without a
bundle. Renaming a persona is: edit `personas/<key>/persona.json` (name + system_prompt), commit the
personas repo, restart the unit. Then verify the whole chain, not one surface: the SIP `From:` line
in the supervisor journal, the panel display, the bridge `joined MUC … as <name>-chat` line, and the
brain `hotwords:` line. An explicit `jitsi.bots.<key>.display_name` still overrides for a one-off
identity.

**Clear the design frame when loading a character for real.** A leftover
`~/personality-builder/.frame.json` from a builder session injects `CURRENT CHARACTER: <old name>` into
the new persona's prompt, so the published character starts out believing it is mid-design on someone
else. Write `{}` before the swap, then confirm `has_frame: false` on `GET /`.

**Cloning a persona is a rename plus an identity block, not a copy.** Copy the tree, then replace the
old character name through EVERY corpus section (`\bChip\b` / `\bchip\b` → the new name) and add a
short `<name> — who you are` identity section that sorts first. Without it the clone introduces itself
in the original's terms ("this weird fake religion Chip is into"), because the biggest text wins.
When the source corpus is written in an encyclopedic, outsider voice ("a parody religion that
satirises…"), the model adopts that dismissal as its own opinion — rewrite those lines in the
character's believing voice, and repeat the hard constraint ("never call it a parody") at the TOP of
`system_prompt`, which outranks corpus size for small models. Check with three questions whose
answers are in the corpus, not one.
Bundle layout, swap protocol, builder mode (conversation → draft → publish → swap), the personality
library tree with its publish gate and timed fallback to the interviewer, and the verification list:
`references/persona-bundle-and-hot-swap.md`. That reference also records where the character's
behaviour really comes from — corpus files outrank the persona prompt, identity recitals need a
code-level guard rather than a prompt rewrite, the reasoning channel must never be spoken, and
idle nudges / hot-word commands are gated per persona.

## Conversation state and the room text channel

Text chat is a different transport from the audio leg, and conversation state must survive both a
restart and a second channel. Rules that cost real debugging time:

- **Jigasi bridges audio only.** MUC `groupchat` messages never reach a SIP-attached bot, so "can it
  read the room chat?" is answered by adding an XMPP participant, not by changing the SIP client.
  Reuse `brain/jitsi_rtc.py` (guest SASL over `/xmpp-websocket` + `chat()`), add inbound `<message>`
  parsing, and give it its own nick (`<bot>-chat`) so the roster shows audio and text separately.
- **One conversation, one turn path.** Expose `POST /turn {text}` from the brain and have the bridge
  call it. A bridge that calls `llm_reply` itself forks the history: the bot forgets what it said out
  loud, and voice/chat disagree about the same character. Two silent-failure rules: derive the URL
  from ONE variable (`export BRAIN_HTTP="http://127.0.0.1:${BRAIN_HTTP_PORT}"`) — a launcher that
  exports only the port leaves the bridge on its compiled-in default (8099) and every chat mention is
  dropped with no error anywhere while voice keeps working; and the endpoint binds only while the bot
  process runs (it is started inside the listener), so a connection refused while the room is empty, or in the first seconds
  after a brain (re)start, is expected, not a bridge fault.
- **Memory is three stores, and "it never learns" is the third one missing.** Turn history lives in
  `transcript.jsonl` (loaded at start — prove it with the `resumed N prior turns` startup line), the
  repeat guard needs `recent_replies.json` or it resets on every supervisor restart and re-asks the
  same question, and durable facts need their own appended file re-injected every turn. **Pin that
  facts file to the bot workdir, never the per-persona state dir** — republishing or swapping the
  persona moves the state dir and the room's facts vanish, which the user experiences as "it never
  learns" even though the write path is correct. Call the capture from every reply path (voice loop,
  `/turn`, chat bridge) and confirm with a new fact, a service restart, then the recall question.
  Verify by restarting the service and asking what it was told; an in-process answer proves nothing. Details and
  the question-fatigue rule: `references/conversation-quality.md` §1c.
- **Extract the sticky state into a file, not a variable.** The design frame (`{character,
  personality}`) belongs in `~/personality-builder/.frame.json` (or the bundle's `state.json`) and is
  re-read at startup; a pointer held only in the process is gone after every restart, and the bot
  re-opens the interview and re-asks for a name it already has.
- **Capture the name on every path that accepts input** — the audio loop AND the HTTP turn handler,
  through one `_capture()` shared by both. Capture that lives only inside `if BUILDER:` never fires
  in an always-on room where nobody says a hot word, and `.frame.json` is never written at all.
  Never capture the persona's own name: "hey chip, …" is someone addressing this character, not
  naming a new one, and a captured own-name writes a frame that tells the bot it is mid-design on
  itself (symptom: `GET /` reports `character: "chip"` for a persona called Chip). Compare the
  candidate against `persona["name"]` and the address words (you/me/here/that) before accepting.
- **Reset history when a name is captured.** The prompt saying "the name is settled" does not
  outvote the last ten turns full of candidate names; the model re-invents one as fact ("He's
  Blorps"). Clear `HISTORY` and seed one clean turn (`user: Call him X.` / `assistant: X it is.`).
- **Give the text path the same grammar as the voice path, from one implementation.** A chat bridge
  that only answers questions is a different bot: `delete`, `save`, `publish` typed in chat must reach
  the same command handler the audio loop uses. Arm the destructive gate in the brain process, not in
  the transport, so "delete X" in chat and "confirm delete X" spoken in the room still form one
  two-step gate; keep the second step requiring the name repeated, and always archive rather than
  destroy (`_archive/<ts>-<slug>`) so a mistaken delete is recoverable. Exclude `_archive` from the
  library listing or soft-deleted entries reappear as a category.
- **Answer state questions from state, not from the model.** A direct "what is his name?" or "list
  the personalities" returns the stored value; routing it through a stochastic model is how the bot
  contradicts its own frame file.
- **Append the frame line AFTER `system_prompt` is assembled.** A block inserted above the
  `system_prompt = persona.get(...) or SYSTEM_PROMPT` assignment is silently overwritten, and the
  bot looks like it ignores the frame while the file is provably correct.
- **Verify placement of scripted edits, not just syntax.** A fuzzy anchor (`model = _load_model()`)
  matched inside `transcribe()`/`_load_model()` and produced a block that parsed fine but never ran.
  Assert the insertion index is greater than the index of `def <target_function>(`, and prefer a
  debug endpoint over a log file: `GET /` returning `character`, `has_frame`, `prompt_chars`,
  `prompt_tail` answers "is it in the prompt?" in one call when the brain's stdout log is empty.
- **Write the patch script to a FILE, never through a shell heredoc.** `bash -c <<'PY'` mangling is
  silent and expensive: a `"\0"` literal reaches the target as a real NUL byte (`ast.parse` →
  `source code string cannot contain null bytes`) and `\n` inside a replacement string becomes a
  physical newline, producing an unterminated string literal in the file you were editing. Use
  write_file for the patch script, run it, then `python -c "import ast;ast.parse(open(f).read())"`
  on every touched file before restarting anything. If a write is refused for indentation, do not
  re-guess the anchor — read the region with read_file and repair the exact lines.

Room text channel design, bridge loop and its tests: `references/conversation-state-and-chat.md`.
Repeat, fixation, starvation, deafness and toggle-guard behaviour with the log signatures that
identify each: `references/conversation-quality.md`. STT hearing non-speech, YAMNet event tagging and
the voice-audition pitfalls: `references/voice-and-noise.md`. Capturing the bot's own audio for
review or fine-tuning, read-only and turn-aligned: `references/audio-capture-for-training.md`.

## Hearing what is not speech, and choosing the voice

STT is a speech recogniser, not an ear: it either strips non-speech or invents words from it. Measure
before believing anything else — the same three-second wav through the same model:

    white noise    vad=on -> ''      vad=off -> ''
    440 Hz tone    vad=on -> ''      vad=off -> ''
    clap impulses  vad=on -> ''      vad=off -> 'You'
    tonal chord    vad=on -> ''      vad=off -> 'You'

- **Add a second, cheap sense for audio events.** YAMNet (AudioSet, 521 classes) as ONNX on
  onnxruntime CPU costs ~6 ms per 3.5 s segment and gives `Music 0.50`, `Laughter 0.8`, `Telephone
  0.99`. Run it ONLY when the transcript came back empty, so speech turns never pay for it, and log
  every classification to the reasoning channel (`kind=noise`) whether or not the bot reacts.
- **React to laughter and music; log everything else.** A pure tone classifies as
  `Telephone 0.99 / Alarm 0.97`, so answering doors, phones and alarms means the bot talks to the
  room's equipment. Gate reactions on class family + score (~0.35), enforce per-family cooldowns
  (laugh ~45 s, music ~4 min), and never let the reply name the detection ("I heard a laugh") — react
  as if it simply happened.
- **Audition voices through the bot's own playback path.** Synthesize each candidate to a wav, copy
  it into the workdir as `seg_<n>.reply.wav`, and the SIP bot speaks it into the room exactly as it
  will speak the persona — the only honest test of what the character will sound like. Play ONE at a
  time (the mouth speaks only the newest pending reply) and wait `duration + ~1.5 s` before queueing
  the next.
- **A tool that feeds another process must clean up on signal.** A killed voice picker left samples
  queued and the room kept talking after the user had chosen; install SIGTERM/SIGINT handlers that
  delete the queued `seg_9*.reply.wav` files, remove the slot in a `finally`, and have the relaunch
  script clear stale audition wavs. Same class: kill the process GROUP (`kill -- -PGID`, or the
  process tool's stop), never the pipeline's shell — the python child survives and keeps producing.
- **Set the voice in three places at once**: the persona source (`personality-builder/<type>/<slug>/
  persona.json`), the published bundle (`personas/<key>/persona.json`), and
  `jitsi.bots.<key>.voice` in config. Changing only the bundle reverts on the next publish; changing
  only config is ignored because the bundle wins.

Voice catalog enumeration, the YAMNet fetch and thresholds, and the measured classification table:
`references/audio-senses-and-voice.md`. Ready-made audition tool: `scripts/voice-picker.py`
(`BOT_REPO` / `BOT_WORKDIR` / `BOT_PERSONA` env, `--list | --play | --set`).

## One-word replies ("I", "hi") are not a broken model

Check these three first — all are silent, and all reproduce identically:

1. **An inherited env var beat the persona bundle.** `BRAIN_LLM_URL` / `BRAIN_LLM_MODEL`
   exported in the operator's shell (a hosted provider, or leftovers from another bot) override the
   bundle, so a local bot asks a cloud endpoint for its own model id. Read what the process
   actually got, not what the file says:
   `tr '\0' '\n' < /proc/<brain-pid>/environ | grep ^BRAIN_`. Launch the supervisor with
   `env -u BRAIN_LLM_URL -u BRAIN_LLM_MODEL -u BRAIN_LLM_KEY_FILE` so only the bundle decides, and
   print the resolved endpoint + model at brain startup so the next person can see it.
2. **Poisoned resume history.** A transcript full of `assistant: "I"` turns pattern-locks the
   model harder than any system prompt: the same prompt and endpoint answer correctly with
   `history=None` and degenerate with the history loaded. Reject such turns in `_transcript_load`
   (<3 chars, or hi/hey/hello/yes/no/ok/hmm/uh) and archive the bad transcript rather than
   deleting it.

3. **The corpus is loaded TWICE.** A bundle carrying both the section files and a merged aggregate of
   them sends the same text in twice (25,866 → 51,524 chars); a 32k-context model truncates and
   answers in fragments (`reply: 'not'`). Dedupe in the loader by containment and log
   `corpus: skipping duplicate <file>` plus the final char count at startup.

Settling diagnostic: call the bot's own `llm_reply` and `llm_reply_tools` with `history=None`, then
with the loaded history, and compare (`env -u BRAIN_LLM_*`, `sys.path.insert(0, "brain")`).

## Turn-taking: the bot must yield the floor

A voice bot that answers fragments talks over people and re-prompts instantly. Four rules, all
needed together:

- **Length gate before the wake check.** In `always` wake mode an `addressed()`-style helper returns
  true for *any* text, so a length check placed after it never fires and every segmenter fragment
  ("I", "uh", "nice") becomes a turn. Check word count first; only a bare name call
  ("Bob?") may be shorter than the minimum.
- **Hold-off after own speech.** Stamp the cooldown from when the *audio finishes*, not when the
  reply text was generated: measure the reply wav with `wave` and add its duration. Otherwise the
  bot answers its own TTS tail and reverb seconds after starting to talk.
- **Name-addressed floor measured in human time** — 2 s reads as interrupting; 8 s is a pause.
  A 12 s floor for unprompted turns stops it monopolising the room.
- **Never append degenerate turns to history.** One `user: "I" -> assistant: "I'm"` pair teaches
  the model to answer in syllables; the pattern beats any system prompt. Filter both sides before
  appending, and treat one-word replies as degenerate.
- **Validate the OUTBOUND reply too, on every channel.** A spoken turn that survives the input gate
  can still be emitted as half a sentence ("I'm not", "He's Blorps,") — observed verbatim in the
  room and in chat. Regenerate once when the reply is under ~3 words, matches the degenerate test,
  or ends on a comma/conjunction, with an explicit "answer in one complete sentence" instruction;
  if the retry is no better, drop the turn rather than speak the fragment.
- **Exclusive-room mode is a four-gate change, and they must move together:** persona flag
  `exclusive_room: true` means any utterance with words wakes the bot (no name needed), min_words 1,
  hold-off ~1.5 s, cooldown ~1.5 s. Change one and leave the others and the mode is a lie — the
  usual symptom is the bot replying to fragments while still ignoring the name-less question.
  Keep it per-personality, never global: a published character in a real meeting stays in shared
  mode. Skip pure breath noise (`uh`, `um`, `mm`, `hmm`, `er`, `ah`) even then — those are
  transcription artifacts, not someone talking to the bot.
- **A direct question outranks both the hold-off and the cooldown.** With hold-off active the bot
  ignored "can you hear me?" twice and the user read it as deaf (it had just heard and answered).
  Echo of its own voice is already caught by the similarity test against recent replies, so the
  hold-off only needs to cover the TTS tail (~0.6 s); and utterances matching `hear me`, `you there`,
  `are you there`, `are you with me`, `anyone there`, `hello`, or addressed by name must bypass both
  timers entirely. Log the reason (`hold-off (0.2s of 2s after own speech); waiting`) or this
  failure looks like dead inbound media. Cap the future stamp too (`min(wav_seconds, 6)`): a long reply
  wav pushes the speech-end estimate many seconds ahead (a `since` of -8.5 s), and then every genuine
  turn reads as premature regardless of how short the hold-off is. A turn may only be suppressed when
  it is similar to our own recent line or the audio has not finished (<1 s).

- **A bot answers to its persona name only; extra wake words are a LIST, not a rename.** When the
  operator wants the bot to answer to a new word (a SIP identity like `chipoo`) while keeping the
  character (Chip), do not rename the persona: the name is the character's identity in the roster and
  in its own speech. Add `hotwords: ["chipoo"]` to the persona/config and make the address matcher test
  the name AND every hotword. Prove it at the predicate, not in the room: with
  `HOTWORDS=['chipoo']` and name `Chip`, `addressed("hey chipoo you around", "Chip")` must be True
  while a neutral sentence stays False. A config key nothing reads is the usual outcome of stopping
  after the config edit.

- **The conversation window opens when the bot SPEAKS, not when it is named.** "Answer when
  addressed, plus 90 s after it speaks" is a literal rule: a name-address produces a reply that then
  opens `ACTIVE_UNTIL = now + window`, while a bare name hit with no reply does not. Refreshing the
  window on the name instead keeps the bot permanently open in a chatty room; never refreshing it on
  its own turns makes it go deaf mid-conversation. Verify with the unit-level predicate:
  cold+no name → `(False, 'not addressed')`, named → `(True, 'addressed by name')`, inside window →
  `(True, 'continuing conversation (89s left)')`, expired → `(False, 'not addressed')`.

- **A warm window is not consent — require topical overlap.** A window that answers ANY turn for 90 s
  makes the bot reply across the room to remarks meant for someone else, which users report as
  "answers randomly". Keep a `THREAD_TERMS` set of content words (stopwords and ≤2-char fragments
  removed) seeded by the turn that got its attention and extended by its own replies; inside the
  window, require ≥`thread_min_overlap` (default 1) shared terms or stay quiet and log
  `topic drifted (0/N shared terms)`. Cap the set (~60 terms) so a long chat does not become
  self-similar. Test the predicate, not the room: related follow-ups speak, an unrelated household
  remark and a different-topic question do not. Also give the knob a module-level default AND a
  per-persona value that the hotspot reload re-reads, or a swap keeps the old window.

Knobs (env or persona.json): `BRAIN_MIN_WORDS` (3), `BRAIN_HOLD_OFF` (4 s),
`BRAIN_NAMED_COOLDOWN` (8 s), `BRAIN_COOLDOWN` (12 s).

## Internet and knowledge for every personality

Tools must be a property of the bot, not the bundle: `USE_TOOLS = room_tools is not None and
persona.get("tools", True) is not False`, and any publisher sets `tools: true`. A character that
loses the tool path goes silent on anything outside its corpus.

Retrieval per turn beats a tool the model may never call: build a `knowledge_block(text)` and
merge it into the SINGLE system message (a second system turn makes vLLM return HTTP 400 for the
Qwen template). Rules learned the hard way:

- **Gate relevance on the BODY, not the whole result.** `rag.query()` echoes the query in its
  header (`LOCAL NOTES for '<query>'`), so a substring test always passes and every turn gets
  unrelated specs injected. Require ~45% of the query's content terms in the text below the header.
- **Only go to the web for information-seeking phrasing** (`what is`, `look up`, `explain`,
  `latest`…). A bare `how`/`today` match drags casual chat into a search that costs seconds, and a
  broad pattern like `what are` fires on "what are you up to tonight". Require two content words
  (stopwords and pronouns removed) before searching at all.
- **Gate what the web RETURNS exactly like the notes.** Search engines answer a vague query with home
  pages and marketing copy; injecting that verbatim is the most common cause of a bot that answers
  with unrelated nonsense. Run the cleaned web text through the same ~45% content-term overlap test
  and drop the block when it fails — the model's own knowledge is a better answer than SEO junk.
- **Strip provenance before injecting.** File paths, `- name.md (/path):` lines and URL scaffolding
  are what make a model narrate ("I have some local notes about…"). Feed plain facts.
- **No bullet lines.** `- item` text gets read aloud as a list; emit prose instead.
- **Drop meta sentences, but never the answer.** Strip "from the notes…"/"the retrieved
  knowledge…" only when at least ~5 words of real answer survive.
- **Skip the tool loop when facts are already injected** (latency and narration both), and retry
  once with `enable_thinking: false` when a reply comes back empty because thinking ate the budget.
- `rag.py` snippets are token-truncated: 18 tokens yields fragments, 40 still misses a table that
  sits mid-file, 120 is the working window. Judge the injected string, not the hit:
  `brain.knowledge_block('<the actual question>')` returns exactly what the model sees, so assert
  the decisive number is in it before calling a corpus done.
- **Exclude persona bundles from the RAG index.** Indexing `personas/*/corpus/*.md` alongside the
  notes means one character's corpus answers another's questions (`who is avert` returned avert's own
  persona file to Turkey) and the always-on prompt text buries the real notes in the ranking. Those
  files are already in that persona's prompt; index only `personas/_knowledge/**`, `~/notes` and the
  specs, then confirm the hit path is a `_knowledge` note before believing the retrieval.
- **A fact that must never be wrong belongs in the always-on prompt, not only in RAG.** The
  two-tier split (small always-on corpus + deep `_knowledge/` notes retrieved on demand) is what
  keeps the prompt at ~19k instead of ~54k, but retrieval is a second chance, not the only one:
  duplicate the handful of decisive facts (channel numbers, legal limits, key names) into an index
  section. Splitting such a note per jurisdiction also matters — one file contrasting two countries
  chunks so the second country's table never ranks. Prompt-trimming procedure and the measured
  latency wins: `references/latency-tuning.md`.
- **A small quantised model can ignore facts that are literally in its prompt.** Before blessing a
  model for a corpus persona, ask one question whose answer sits in the injected block and watch
  whether it uses it: a 7B Q4 roleplay tune answered a channel question with the wrong channel twice
  — once with the full corpus, once with a 2.4k index containing the right line — while the 27B
  answered correctly from the same text. Fast and in-voice is not grounded; keep fact-heavy personas
  on the larger model and use small ones for chatter.

## More than one bot on one host

A second bot for a second OS user fails on global state, never on SIP: the shared join lock, the shared
scratch workdir, the shared brain log and the brain's turn-API port are single-instance by default, and
each death looks like something else (`FATAL: another bot … is already running`, a `PermissionError`
from `rmtree(workdir)` right after `CONFIRMED`, or `Errno 98` inside the brain log while the SIP leg
stays healthy). Make all four per-user from `Path.home()` or an env override before debugging anything
else, and check the lock message's path — it names the file that proved it. Give each bot its own
registrar account (password from `JITSI_SIP_SECRET`, never config.yaml), `presence_enabled: false` if it
is meant to occupy an empty room, and a `systemctl --user` unit plus `loginctl enable-linger` so a user
with no sudo still has a durable service. Full recipe, including mirroring a Hermes install to a new
OS user (copy `tools/`, rewrite absolute paths, `hermes pm repair`): `references/multi-bot-one-host.md`.

Once two bots exist you also need to SEE them: a read-only status service that merges the process
table, each bot's systemd journal (that is where `[register]` and `[call] state=` print — not the brain
log) and jicofo membership, and flags ghost jigasi legs when the room has more legs than bots. Never
answer "which rooms have bots" by reading logs by hand. Recipe and failure modes:
`references/multi-bot-one-host.md`.

## Documenting the estate

When the ask is "analyse the whole estate/project and produce a report with visuals", read the live
systems (container inventories, prosody domains, Jicofo membership, logstash pipelines, model
endpoints) instead of describing the repo, and put the findings before the inventory. Renders are
orientation aids, not evidence: every claim needs a command output behind it. Recon commands, report
structure and the three.js orthographic scene rules that keep a host/container diagram legible are in
`references/estate-audit-and-renders.md`.

## Freezing a working state (gold checkpoint)

When the ask is "save this setup as a gold checkpoint", the deliverable is a restorable, verifiable
snapshot — not a description of one:

1. Commit the persona bundle repo FIRST (its convention: `<key>/<persona>: gold` in the message),
then the main repo — the main commit carries the submodule pointer, so committing main first freezes
a stale persona.
2. Write a dated note pair `~/notes/<estate>-gold-<date>.md` plus a machine-readable `.json`:
both commit hashes, the full run chain INCLUDING files that live outside the repo (systemd unit,
launcher script, secret path), the identity-resolution rule, what was verified live (SIP `From:`
line, panel fields, bridge join line, hotword line, voice/text confirmed by the user), known-benign
behaviours, and exact restore commands (`git checkout <hash>` + unit restart). State which older
best-known note it supersedes.
3. Point the estate's durable memory at the new note (update or invalidate+re-remember the
best-known-state entry). Mnemosyne quirk: `mnemosyne_update`/batch can answer not_found for a
session-scoped working memory that `mnemosyne_get` happily returns — the fallback is
`mnemosyne_invalidate` plus a fresh `mnemosyne_remember` carrying the corrected content.
4. Report the single biggest risk the checkpoint exposes (e.g. a persona swap that silently removed
the local LLM fallback) — freezing a state with a hidden single point of failure is part of the
snapshot, not a footnote.

Leave the service running: a checkpoint is a snapshot, not a maintenance window.

## Decision ordering

Settle join method first, then the LLM-invoke seam (webhook vs long-lived
session vs gateway platform adapter) and the addressing policy (name/wake-word
vs always-on vs VAD politeness). A meeting bot's single hardest UX problem is
not talking over people — default to "answer only when addressed by name or a
wake word" unless the user says otherwise.

ASK WHICH POLICY WHEN THE REQUEST IS A CHARACTER, NOT A TOOL. "Have a bot with
a personality join this room" means an always-on participant, not a voice
assistant waiting to hear its name: a name-gated bot in a room that never says
the name produces total silence, and the user reports it as broken, not as
correctly gated. Implement both and pick by intent — three modes (name anywhere
to relax position, name-first strict, and an always-on "answer any non-silent
chunk") are documented in `hermes-integration-sip-jitsi`. Always-on needs a
short reply cap (~70 tokens) plus a few-second cooldown or the bot monopolizes
the conversation.

MODEL CHOICE IS A SILENCE RISK, NOT A QUALITY CHOICE. A model that emits hidden
reasoning puts its answer in a side channel and returns empty content while it
consumes the whole small `max_tokens` budget, so the bot synthesizes nothing and
every turn eats the full timeout. Either pick a non-reasoning chat model or
shell the server's thinking switch (`chat_template_kwargs` with
`enable_thinking: false` on vLLM); when content still comes back empty, retry with thinking turned
off and treat a second empty reply as no reply — never speak the reasoning field, which is private
analysis and sometimes echoes the instruction verbatim ("I need to offer exactly ONE suggestion"). Prove it with a raw request before wiring it in, then measure
real end-to-end latency with the persona prompt — STT, the chunk window and TTS
usually dominate, so a model swap rarely fixes a slow bot on its own. On some local stacks the thinking text lands in
`content` rather than a side channel, so the spoken line is an analysis of the answer; set the
persona's reasoning effort to off and verify with a raw call that `content` is something a person
and if the brain module unpacks history as `(role, content)` pairs, pass tuples — dicts
iterate their keys and the provider answers 400 Bad Request.

MODEL-SPECIFIC KNOBS ARE PART OF THE PERSONA, NOT AN AFTERTHOUGHT. Temperature, repeat/penalty,
`num_ctx`, `max_tokens` and the thinking switch differ per model and per turn type (voice vs factual);
the measured values for the local 7B (Ollama `options`) and the 27B (vLLM `chat_template_kwargs`) are in
`references/model-tuning.md`, together with the ceiling that makes `num_ctx` above the trained window a
silent no-op.

CHANGING THE MODEL IS TWO SETTINGS, NOT ONE. The model id alone does not move an
inference into a different place: the base URL is inherited from the environment, so
switching a persona to a local endpoint can leave `BRAIN_LLM_URL` pointing at a hosted
provider and the run sends a local model id to a server that has never heard of it. Let
the persona bundle carry `llm_url` as well as `model` and make the bundle win over an
inherited env var, then prove it from the log (`llm endpoint from bundle: …`) or the
request will fail in a way that looks like the local server rejecting the model.

A PRIMARY ENDPOINT NEEDS A FALLBACK, AND THE FALLBACK BELONGS IN THE BRAIN. A 7B on a
laptop that idles out, or a container that restarts, silences the bot with no SIP-level
symptom — the leg stays CONFIRMED while every turn fails. Carry `llm_fallback_url` +
`llm_fallback_model` in the persona and post through one helper that tries the primary,
logs `llm endpoint failed (<url>): <class>: <msg>`, then retries the backup and logs
`llm fell back to <url> model=<id>`; strip provider-specific kwargs
(`chat_template_kwargs`) on the hop to the backup so a local-only field does not 400 the
larger server. Verify by pointing the primary at a dead port and reading the fallback
line plus a real answer — an endpoint you have not deliberately broken is an unverified
fallback.
