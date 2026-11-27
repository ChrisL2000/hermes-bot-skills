# Native Jingle media — diagnosis, tests, live probe

Depth for the aiortc/Colibri path: the log signatures that identify each failure, the offline
tests that catch them without a room, the live probe that proves audio in both directions, and how
to measure session lifetime without the measurement lying to you.

## Symptom → bridge log → cause

Run the bridge's log alongside the bot; the bridge states plainly what it received.

| what you observe | bridge log tell | cause |
|---|---|---|
| ICE never leaves `checking`, `pc FAILED` | `conference-modify` with `<transport>` holding ufrag/pwd/`<fingerprint>` and **no** `<candidate>`, then `Start ICE connectivity establishment` followed by FAILED | candidates were left to `transport-info`; put them in the accept |
| ICE completes, bot hears the room, room hears nothing | `conference-modify` for the endpoint with **`<sources/>`** empty | no `<source ssrc=…>` in the accept description; the endpoint is receive-only |
| healthy session, `ice4j` `MessageIntegrityAttribute.encode` retransmission warnings | candidate pairs listed as `typ prflx` | the bridge paired on a peer-reflexive address from STUN, not the advertised host candidate — cosmetic |
| endpoint disappears seconds in | `conference-modify … <endpoint id=… expire="true"/>` | something expired it — check whether another participant's endpoint terminated first (see session durability below) |

The quickest read on any of these:

```bash
ssh <jvb-host> "sudo docker logs --since 5m <jvb-container> 2>&1" \
  | grep -aE 'conference-modify|candidate|ICE state|media-source' | tail
```

Grep for `media-source` to confirm sources were accepted; grep for `<candidate` inside the
conference-modify body to confirm candidates were forwarded.

## Offline test 1 — the accept carries candidates

`scripts/accept-candidate-check.py` (shipped with this skill): synthetic SDP in, accept out,
asserts one `<candidate/>` per SDP candidate and that `transport-info` still builds. No network.

## Offline test 2 — the SDP we synthesise is parseable by aiortc

Stronger than test 1 because it exercises the *other* direction too: build a Jicofo-shaped
`session-initiate` Jingle stanza, convert with the client's `_jingle_to_sdp`, feed the result to a
real `RTCPeerConnection.setRemoteDescription`, take the answer, and convert back with
`_accept_xml`. Assert on the way through:

- `sid` and `focus` parsed from the stanza
- `a=group:BUNDLE`, both `m=` lines, `a=rtpmap` for each payload type, `a=fmtp` for rtx apt
- the offer's candidate survives into the SDP
- aiortc accepts the SDP (this is the real interop question)
- the accept carries candidates, `<source ssrc=…>`, the bundle group, and `<rtcp-mux/>`

Deviations worth remembering while writing it: aiortc exposes `pc.getSenders()`, not `pc.senders`,
and the sender's `_ssrc` is the value to declare.

## Live probe

`scripts/rtc-live-probe.py` joins a room as a guest, streams a 440 Hz tone outbound, and prints
one line per second:

```
[t+07s] ice=completed  conn=connected  in_rms=12.4593 in_frames=2  out_chunks=15
```

- `in_frames` > 0 with non-trivial `in_rms` = the room's audio is arriving (int16 scale, so
  speech sits in the tens, not 0..1).
- `out_chunks` climbing = the track is being fed; it does **not** prove audibility — a human has to
  confirm they hear the tone, because a missing `<source>` looks identical client-side.
- Run it with `JITSI_CANDIDATE_IP=<reachable-ip>` so the accept advertises a candidate the bridge
  can use, and with the venv that has aiortc **and** numpy.

Prerequisite: a room must already exist (a guest cannot create one under
`restrict_room_creation`), so have a moderator open it and stay in it.

## Session durability — measuring it without contaminating it

A soak run answers "how long does a native endpoint last", and it is easy to measure the wrong
thing. Read the log in this order before blaming the client:

1. **Identify each endpoint by `stats_id`.** The bot's id is whatever the client passes; a human's
   is a generated browser name. Do not assume every `expire="true"` is about the bot.
2. **Check whether another endpoint terminated first.** `Agent.setState … ICE state changed from
   Completed to Terminated` for the human's endpoint means their tab reloaded, rejoined, or left.
   When the last real participant goes, Jicofo expires the conference
   (`ColibriV2SessionManager.expire … Expiring.`) and the bot dies as collateral. That is not a bot
   timeout — and telling the human "do not touch the tab" is part of the experiment, not politeness.
3. **`EndpointConnectionStatusMonitor` is an activity monitor — and repeated inactivity does get
   you expired.** A single `considered disconnected. No activity for PT8s` followed by
   `has reconnected` is normal jitter in received-RTP accounting. But two disconnect reports inside
   a minute, followed within a second or two by
   `conference-modify <endpoint id=… expire="true"/>`, is Jicofo acting on those reports: the
   bridge is not seeing the bot's RTP, so it looks idle. Treat that pattern as "the bot is not
   emitting", not as a session timer, and go to the stats below.
4. **Watch what the client does after `session-terminate`.** Returning from the receive loop without
   closing the peer connection leaves the feeder pushing into a dead track.

Counters lie the same way. A queue-push counter (`out_chunks`) keeps climbing after the sender is
stopped, so it reads as healthy output while nothing is on the wire.

### Supervisor: what "durable" means in code

`join()` assumes the room exists and dies with it; a bot needs the opposite. Shape that works:

- Expose `closed: asyncio.Event` on the client, set from three places: the peer-connection state
  callback on `closed`/`failed`, a `session-terminate` stanza, and loss of the XMPP socket.
- Supervise: `join → await closed.wait() → clean up (cancel tasks, close pc, close ws) → retry`, with
  a backoff ladder (2/5/10/20/30 s, last value repeating).
- Treat `no Jingle session-initiate` as **"room not open yet"**, not as an error: on a deployment
  with `restrict_room_creation` the room exists only while a moderator is in it, so the bot waits
  rather than exiting.
- Policy is a decision, not an accident. **Sticky** (default): while connected the bot keeps the
  conference alive, so the room no longer empties and the bot never leaves because the humans did —
  right for a standby/receptionist bot. **Polite** (leave when the last human leaves, return when one
  does) requires presence counting from the MUC roster, not connection state; do not half-build it.
- Prove reconnection without waiting for a real outage: inject a drop (close the peer connection
  after N seconds) and assert `join #1 → drop → join #2 → drop → join #3`. A supervisor that has only
  ever seen one clean join is untested.

## Is the bot actually emitting RTP? Ask the sender, with a control

`getStats()` answers it in seconds and is the only local measurement that distinguishes "we never
send" from "we send and the bridge drops it". Poll `outbound-rtp.packetsSent` /
`bytesSent` and `inbound-rtp.packetsReceived` once a second after connect:

```python
stats = await pc.getStats()
out = [s for s in stats.values() if s.type == "outbound-rtp"]
print(sum(getattr(s, "packetsSent", 0) or 0 for s in out))
```

**Always run the control in the same session** — two `RTCPeerConnection`s in one process,
connected to each other locally, with the *same* track class carrying the tone. Opus at 20 ms ptime
should give ~44–50 packets/s. Observed in one debugging round:

| setup | packets/s out |
|---|---|
| two local aiortc peers, same track | ~44 |
| the same track against the real bridge | ~3.5 |

That gap localises the fault to the room path (bridge feedback, declared SSRC, or which m-line the
sender landed on) and clears the track/pacing code by measurement rather than by reading it.

When the two numbers disagree like that, the fault is in the room path — but do not start with
bridge feedback. Time the sender's own iteration first:

```python
orig = sender._next_encoded_frame          # pull + encode + packetize, one cycle
async def timed(codec):
    t0 = time.perf_counter()
    try:
        return await orig(codec)
    finally:
        print(f"cycle {(time.perf_counter()-t0)*1000:.1f} ms")
```

| measurement | healthy | what was observed |
|---|---|---|
| one `_next_encoded_frame` cycle | ~19–20 ms | **~1006 ms** |
| the Opus encoder alone on one 20 ms frame | 0.4–1.3 ms | 0.4–1.3 ms (innocent) |
| track `recv()` call duration inside the cycle | ~0.1 ms | 0.1 ms (innocent) |

A cycle a thousand times longer than both of its parts means neither part is the cost: the event
loop is being blocked between them.

**The cause: a blocking read in the signalling coroutine.** The XMPP receive loop called
`websocket-client`'s `recv()` — synchronous, with a 0.5 s timeout — directly inside an `async def`.
Every iteration froze the loop for up to the timeout, so aiortc got ~3 frames/s, the bridge logged
`No activity for PT8s` twice, and Jicofo expired the endpoint ~60 s in. Fix:

```python
d = await loop.run_in_executor(None, self._recv)
```

Result: 48–49 packets/s outbound, inbound at the same rate, task queue drained to 0, cycle back to
~19 ms. Rule: any synchronous I/O added to a client that shares its loop with the media stack must
go through `run_in_executor` or an async library. Only after that should RTCP feedback, SSRC
mismatch or BUNDLE placement be considered.

## Independent ears: record the room through a SIP monitor leg

For "what does the room actually hear", the most trustworthy observer is not the bot. If a
jigasi/SIP path exists, dial a second, silent participant into the room through it and record what
it receives — the recording is the room's mix, independent of the bot's own audio code.

```bash
bot/venv/bin/python bot/sip_bot.py monitor <room> 40 /tmp/mon-room.wav
```

That mode uses the null audio device (headless) and attaches an `AudioMediaRecorder` to the answered
call, so it can run alongside the bot. Then measure instead of describing:

```python
import wave, numpy as np
w = wave.open(path); sr = w.getframerate()
a = np.frombuffer(w.readframes(w.getnframes()), dtype="<i2").astype(np.float32)/32768
print(np.max(np.abs(a)), 20*np.log10(np.sqrt(np.mean(a**2))+1e-9), int((np.abs(a) >= 0.997).sum()))
```

Interpretation that matters: a bot reporting `connected` with inbound audio, while the monitor
records **digital silence** (peak ~0.000 FS, RMS ~−112 dBFS), proves the room is not receiving the
bot at all. A run that captures speech shows peak around −8 dBFS with zero full-scale samples —
that is the reference for "not clipping at the bridge", so level complaints can be answered with
numbers instead of guesses.

Flush diagnostic lines (`flush=True`, or `python -u`). Through a pipe the default buffering keeps
`session terminated by focus` invisible until the process exits, which makes a session that ended
cleanly look like a session that hung.

## Cleanup detail

After `pc.close()` the outbound feeder keeps pushing into a closed track if it is not cancelled.
Cancel the feeder task and guard `say()` on a connected state, or a long probe run burns CPU
producing frames nobody receives.

## `invalid value encountered in sqrt` is int16 overflow, not decoder noise

Squaring int16 samples overflows the type, so `np.mean(arr**2)` goes negative and `sqrt` returns NaN
while the audio is perfectly fine. Do not "sanitise NaN" and call it fixed — normalise once at the
source, which is what every consumer wants anyway:

```python
# in audio_in(), immediately after frame.to_ndarray()
if arr.dtype.kind == "i":
    arr = arr.astype(np.float32) / 32768.0          # av hands back int16 for s16 frames
elif arr.dtype.kind == "f" and not np.isfinite(arr).all():
    arr = np.nan_to_num(arr, nan=0.0, posinf=0.0, neginf=0.0)
```

Float32 in [-1, 1] is the contract STT/VAD/meters want, and converting there removes the overflow.
A level meter that prints NaN is a dtype bug until proven otherwise — and once frames are float,
log the inbound RMS in dBFS rather than raw counts so the numbers mean something.

## Test-signal and capture hygiene — the buzz is usually yours

When a synthetic tone is reported as "buzzing" or "clipping", suspect the test harness before the
media path. Two mechanisms account for nearly all of it, and both are measurement bugs that look
exactly like an audio bug:

**1. Frame-local phase restart.** Generating each 20 ms frame independently — `sin(2π·f·n/rate)`
with `n` starting at 0 every call — puts a step discontinuity at every frame boundary. 220 Hz ×
20 ms is 4.4 cycles, so those steps land 50 times a second: the result is a 50 Hz buzz with
harmonics, not a 220 Hz tone. Diagnose with an FFT of the captured audio (dominant frequency
sitting at a sub-harmonic, purity well under 90 %, non-trivial `max_step`), then fix by keeping one
phase accumulator across calls, or by precomputing a buffer whose length is an exact number of
cycles and looping it:

```python
# 48 000 samples at 48 kHz = 1 s; 220 Hz = exactly 220 cycles -> seamless loop
buf = b"".join(struct.pack("<h", int(amp*32767*math.sin(2*math.pi*220.0*n/48000)))
               for n in range(48000))
piece = buf[pos*2 : pos*2 + 1920]      # 960 samples = 20 ms
pos = (pos + 960) % 48000
```

**2. Channel handling on capture.** Decoded frames from a real session are **48 kHz stereo**
(`frame.layout.name == "stereo"`, 960 samples). Flattening them and writing the interleaved samples
as mono doubles the sample count, so playback runs at half speed and a 220 Hz tone reads back as
110 Hz. Downmix before writing:

```python
if arr.ndim == 2:
    arr = arr.mean(axis=1)             # stereo -> mono
```

**Verify the generator at the source when the round-trip harness is flaky.** A loopback test that
sometimes captures 14 s and sometimes 0.01 s proves nothing; feed the generator through 960-sample
calls exactly as the feeder does, concatenate, FFT the bytes — a clean result is
`dominant=220.0Hz purity=100.0% max_step≈0.001`. Do not report a flaky harness as a successful
end-to-end measurement, and do not conclude the media path is dirty from one.

Related discipline that keeps the room usable while debugging: probes default to silence with an
opt-in tone (`TONE=1`), the tone amplitude stays low (~0.03) so a level complaint is about the path
rather than about your blast of noise, and an audible test is announced before it starts.
