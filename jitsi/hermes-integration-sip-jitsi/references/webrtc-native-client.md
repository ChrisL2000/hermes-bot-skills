# WebRTC-native client (removing SIP / FreeSWITCH / jigasi)

Status: research complete, Stage-0 spike partially executed. Design doc:
`~/specs/webrtc-native-bot/SPEC.md`. Spike: `~/src/webrtc-spike/`
(`ws_xmpp_spike.py`, venv with `websocket-client` + `aiortc` + `slixmpp`).

Read this before proposing to "drop the SIP layer". The SIP path is one *transport*
choice, not a requirement of Jitsi — but the native path is protocol work we would own.

## How signalling actually works

    client --XMPP over WebSocket (or BOSH)--> Prosody (MUC + focus component)
       |                                          |
       |                                          +--> Jicofo (focus)
       |<--------- Jingle session-initiate --------------+  (SDP-as-XML + ICE + colibri-ws URL)
       |
       +--DTLS-SRTP (Opus)--> Jitsi Videobridge (JVB, SFU)
                              +-- colibri-ws WebSocket: sources, lastN, receiver constraints

Jicofo initiates; the client answers `session-accept`. Media never passes through
Jicofo. Bridge control is a `colibri-ws` WebSocket, not an SCTP data channel, in modern
deployments (JVB `doc/web-sockets.md`).

## Verified against our deployment (2026-11-23)

- `wss://meet.dobbscloud.com/xmpp-websocket` upgrades from a plain Python
  `websocket-client` with subprotocol `xmpp` (101). A `curl` upgrade probe returning
  501 is a probe artefact and proves nothing — test with a real WS client.
- SASL **ANONYMOUS** succeeds on the guest vhost; bind returns
  `<uuid>@guest.meet.jitsi/<resource>`.
- The MUC component is **`muc.meet.jitsi`**. Rooms are `<room>@muc.meet.jitsi`.
  `conference.meet.jitsi` does NOT exist here and answers
  `not-allowed: Communication with remote domains is not enabled`.
- A guest **cannot create a room**: `muc.meet.jitsi` replies
  `not-allowed: Room creation is restricted`. Same constraint as jigasi — a moderator
  must open the room first, and the web config has
  `hosts.anonymousdomain = 'guest.meet.jitsi'` with no `tokenAuthUrl` (JWT optional).
- Prosody vhosts/components (from `/config/conf.d/jitsi-meet.cfg.lua`): `meet.jitsi`,
  `guest.meet.jitsi` (auth `jitsi-anonymous`), `auth.meet.jitsi`, and components
  `internal-muc`, `muc`, `focus`, `speakerstats`, `lobby`, `breakout`, `metadata`.
- JVB config carries a `websockets { }` block, so colibri-ws is available.

STATUS SPLIT — do not blur it:

- VERIFIED: WS + ANONYMOUS + bind + MUC join + `disco#info` handshake, receipt of
  Jicofo's full `session-initiate`, conversion to SDP, `aiortc` answer, and a
  `session-accept` **accepted by JVB** (its log shows the endpoint created with our
  DTLS fingerprint, `The remote side is acting as DTLS client`, and
  `Start ICE connectivity establishment`).
- NOT verified: ICE pairing and therefore any audio in or out. Every media claim is
  still open; say "signalling works, media does not yet" rather than "the native bot
  works".
- A spike needs a room a moderator already has open — without one there is no
  conference and no offer to answer.

## Why not BOSH, why not slixmpp

- `slixmpp` has no BOSH or WebSocket transport (checked 1.17): it is TCP/XML only.
- A hand-rolled XEP-0124 BOSH client reaches the server but fails at stream open:
  `improper-addressing` when `to=` the public host, `unsupported-stanza-type` when
  `to=` the guest vhost. Not worth debugging when WS works.
- `xmpppy` (the only py3 BOSH option) is Python-2 era and dies on 3.13
  (`socket.sslerror`).
So the spike speaks XMPP-over-WebSocket directly: `<open/>` framing
(`urn:ietf:params:xml:ns:xmpp-framing`), raw stanza strings, no library.

## Wire-level sequence and the traps in it

This is the order that actually works, with the failure mode behind each requirement.

1. `<open/>` framing to `wss://<host>/xmpp-websocket`, subprotocol `xmpp`.
2. SASL ANONYMOUS on `guest.meet.jitsi`, then `<open/>` again, then IQ bind.
3. Presence to `<room>@muc.meet.jitsi/<nick>` with `<x xmlns=muc/>` and `<stats-id>`.
   **The nick must be an 8-hex-character endpoint id** (e.g. `1bb12a1f`), never a
   human name and never a stale value reused from a previous session. A name gets
   `<not-allowed>Invalid resource`, and reusing a nick that a ghost still holds means
   Jicofo never invites you — generate a fresh random 4-byte hex id every run.
4. Jicofo sends `iq type=get` `disco#info` **from** `<room>@muc.meet.jitsi/focus`.
   **Answer it** with a `type=result` listing the Jingle features
   (`urn:xmpp:jingle:1`, `apps:rtp:1`, `rtp:audio`, `rtp:video`,
   `transports:ice-udp:1`, `apps:dtls:0`, `apps:grouping:0`). Without that reply the
   conference often never sends `session-initiate` and the run looks like a silent
   network problem; invites are flaky in exactly this way.
5. `session-initiate` arrives as an IQ from the focus occupant, carrying `sid`, one
   `<content>` per media, `<transport>` with `ufrag`/`pwd`, a DTLS fingerprint with
   `setup=actpass`, inline candidates, and a `<group semantics=BUNDLE>`.
6. Convert Jingle to SDP before handing it to aiortc:
   - **`senders='both'` maps to `a=sendrecv`.** Hardcoding `a=recvonly` makes aiortc
     answer `a=inactive`, and an inactive answer leaves the ICE agent in `new` forever
     (no candidate pairs are ever formed). This single line cost the longest detour.
   - **Copy the remote candidates into the SDP** as `a=candidate:` lines. Jingle gives
     them as XML; aiortc will not start checks without them, which also reads as
     "stuck at new".
   - Include the `a=ice-ufrag`, `a=ice-pwd`, `a=fingerprint` and `a=setup:actpass` from
     the transport verbatim, and keep a `mid` per m-line plus the BUNDLE group.
7. `pc.setRemoteDescription(offer)` -> `createAnswer()` -> `setLocalDescription()`. If
   aiortc has no local track it answers `recvonly`, which is fine for receiving, but
   add a silent track anyway so the answer is `sendrecv` and ICE has a reason to run.
8. Build `session-accept` from the answer's **actual m-lines**, not from the Jingle
   content list. aiortc may drop a content it does not want (video), and a BUNDLE group
   referencing a content that is not in the answer makes Jicofo terminate the session.
9. Send the accept, then send a **separate `transport-info`** with our candidates.
   Jicofo strips inline candidates when it converts the accept into colibri2 — JVB
   received our transport with an empty `<sources/>` and no candidates, so nothing to
   pair with. After that, JVB logs `Start ICE connectivity establishment`.
10. Keep pumping the socket: inbound `transport-info` adds late candidates
    (`pc.addIceCandidate`), and `session-terminate` means the offer/answer pairing was
    rejected — read its `<reason>` instead of guessing.

VERIFY THE NETWORK BEFORE YOU BLAME IT: the media path was measured working in both
directions, so reachability is NOT the reason ICE fails here. Two commands settle it in
under a minute:

    # 1. our packets actually reach JVB (run on the Jitsi host)
    sudo timeout 12 tcpdump -ni any "udp port 10000" -c 10
    #    then send from the Hermes host to <jvb-ip>:10000 — you should see
    #    tailscale0 In 100.93.126.10.x > 100.83.185.118.10000, then the same packet
    #    forwarded as br-<net> Out 172.18.0.1.x > 172.18.0.3.10000

    # 2. JVB's namespace can reach us (udp listener on the Hermes host, then)
    sudo docker run --rm --network=container:<jvb-container> busybox \
      sh -c "echo probe | nc -u -w1 <hermes-tailnet-ip> <port>"

Both succeeded here, which moved the investigation off firewalls and onto candidate
delivery. Keep the tailnet-only media rule anyway (it is required, not harmful):

    sudo ufw allow from 100.64.0.0/10 to any port 10000 proto udp   # tailnet only

The actual failure signature, from JVB's log for our endpoint: Jicofo forwards the accept
as a colibri2 `conference-modify` carrying `ufrag`/`pwd`/`fingerprint` and an EMPTY
`<sources/>` **with no candidates**, JVB logs `Start ICE connectivity establishment`"
immediately, and five seconds later `ICE state is FAILED`. Dumping all 16 of aiortc's
candidates (docker bridges, lab net, tailnet) fails the same way; advertising only the
reachable interface (`SPIKE_CAND_IP`) moves our side to `checking` and leaves JVB
`Running` then `Terminated`. So the open question is candidate-delivery ORDERING (and
endpoint lifetime), not routing: get the candidate set into the first colibri2 payload, or
keep the endpoint alive long enough for a transport-info round to be applied.

## Path options and what each costs

| Path | Stack | Time to a talking bot | RSS/bot | Notes |
|---|---|---|---|---|
| A browser | Playwright/Puppeteer + Chromium + lib-jitsi-meet in page | 2-5 days | 400-700 MB | every feature free (lobby, JWT, mute, screenshare); inherits the Chromium audio-consumer trap |
| B Python native | aiortc + our own Jingle client | 2-3 day spike, 2-4 wk solid | 80-150 MB | PCM straight into whisper/piper, no PulseAudio; we own BUNDLE/SSRC/colibri dialect |
| C Go native | pion + XMPP, borrow `zarazaex69/j` | 1-2 wk | 30-60 MB | protocol largely written already; second language + IPC for audio |
| D Node native | werift + @xmpp/client | 2-3 wk | 120-200 MB | still our Jingle work, least proven against JVB |
| E Colibri only | custom JVB client | months | — | reimplements Jicofo; rejected |

Prior art worth reading first: `zarazaex69/j` (Go: anonymous SASL -> MUC -> Jingle ->
colibri-ws -> pion), `SbinFZ/jitsi_rtmp_to_conference` (no-browser Go publisher),
`twarge/sangam` (native Swift client incl. lobby/JWT), `mikhailde/jitsi-music-bot`
(Playwright + WebAudio injection), `korjavin/jitsi-recorder` (headless Chromium join via
URL hash + `window.APP` polling), `negimox/translator-agent` (AudioWorklet capture and
republish), `myFiHub/podium-voices` (the browser receive-silence research).

## Browser-path traps (if Path A is chosen)

- Inbound RTP arrives and `getStats()` shows `bytesReceived` climbing, the correct
  `receiver.track` is bound, `AudioContext.state === 'running'` — and Web Audio still
  outputs silence. Attaching the same stream to a hidden muted `<audio>` element and
  calling `play()` forces Chromium to decode into PCM. This is the single most expensive
  thing to rediscover.
- Join by URL hash (`config.prejoinPageEnabled=false`, `userInfo.displayName=…`,
  `startWithAudioMuted`, `config.p2p.enabled=false`), never by clicking the UI.
- Drive `window.APP` / LJM APIs, not the DOM; keep every `window.APP` touch in one
  place so a Meet change is a one-file fix.
- `puppeteer-stream` only honours `headless: 'new'`; anything else silently launches
  headed.

## Auth model

- Guest anonymous = works today, no moderator powers.
- JWT = `ENABLE_AUTH=1 AUTH_TYPE=jwt`, `?jwt=<token>`, claims under
  `context.user` incl. `moderator: true`; Jicofo `enable-auto-owner` decides whether the
  first joiner is owner regardless. Use guest by default and mint a token only for
  control operations (kick, lobby, recording).

## Stage-0 procedure

1. Confirm a room is open (`meeting_ctl.py room <room>` non-empty and Jicofo
   `debug/conferences` non-empty). A guest join into a closed room returns
   `Room creation is restricted` and no Jingle will ever arrive.
2. Run `~/src/webrtc-spike/ws_xmpp_spike.py <host> guest.meet.jitsi <Room> <nick> <minutes> muc.meet.jitsi`
   for the signalling-only check: WS + ANONYMOUS + bind + presence + `disco#info` +
   `session-initiate` captured to `/tmp/jingle_offer.xml`.
3. Run `~/src/webrtc-spike/rtc_spike.py <host> guest.meet.jitsi <Room> <random-8hex> muc.meet.jitsi <secs>`
   for the media attempt: Jingle -> SDP -> aiortc answer -> accept -> transport-info,
   then read `pc.connectionState`/`iceConnectionState` and the JVB log lines for the
   endpoint id. A `Failed` state there is a routing problem; `Terminated` within ~50 ms
   means the endpoint was torn down, not that media failed.
4. Cross-check on the JVB side rather than trusting our own state:
   `docker logs --since 5m <jvb> 2>&1 | grep epId=<nick> | grep -iE "ICE state|DTLS|Endpoint"`.
   It shows whether JVB accepted the accept (fingerprint + `Start ICE connectivity
   establishment`) or rejected it.
5. The transport module now exists even though media is unproven:
   `~/src/jitsi-hermes-bot/brain/jitsi_rtc.py` (`class JitsiRTC`) wraps the whole sequence
   and exposes `join/leave`, `audio_in()` (48 kHz float32 frames), `say(pcm)`, `mute()`,
   `chat()`, plus `PcmTrack` for outbound TTS. It self-tests offline against a captured
   offer: `python3 jitsi_rtc.py` prints SDP line count, candidate count, both m-lines, the
   accept size and whether transport-info was generated. Run that after any edit to the
   converters — it catches BUNDLE/m-line regressions without a live room. Do NOT present
   the module as a working bot: ICE and audio are still unverified.
6. Debugging budget note: run the spike **on the Jitsi host** when narrowing media
   issues (its network namespace is closer to JVB) and on the Hermes host when
   narrowing client-side protocol issues. The two runs answer different questions.
