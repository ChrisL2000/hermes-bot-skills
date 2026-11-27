# Audio endpoints for a headless Jitsi bot

How the bot's audio becomes something a person (or a mixer) can hear and feed, and why the web
client mangles desktop-application audio.

## The hard constraint

On Windows a process **cannot create** an audio endpoint; that needs a signed kernel driver
(VB-Cable, Virtual Audio Cable, Voicemeeter, Scream). It can only *feed* one. On Linux you can
create virtual nodes from userspace (PipeWire null-sink, `snd-aloop`, JACK). Design for that
asymmetry instead of assuming a bot can conjure a device.

## Three shapes for "publish an endpoint"

| shape | what the bot does | where |
|---|---|---|
| A. feed a virtual device | renders PCM to an existing virtual sink (CABLE Input, a Voicemeeter strip) | Windows |
| B. create a virtual node | publishes a PipeWire / ALSA-loopback / JACK node other apps see as a device | Linux |
| C. publish to a bridge | writes PCM to a socket or ring buffer; a small daemon on the audio host presents it as A or B | either |

**Prefer C** for a bot. It keeps the bot headless on a server with no audio hardware while the
mixing graph lives on the machine with the speakers. The bot's PCM source is one buffer fanned to
three consumers: the WebRTC track, a local device, and the socket.

## Plumbing rules that cost time when missed

- **48 kHz everywhere.** A 44.1 kHz virtual cable in front of a 48 kHz WebRTC stack resamples and
drifts: the classic "sounds slightly fast / clicks at the seams".
- **WASAPI auto-convert on Windows.** `sounddevice` needs
  `extra_settings=sd.WasapiSettings(auto_convert=True)` or the capture comes back pitch-shifted
  (a 1 kHz tone reads as 2 kHz).
- **Voicemeeter consumes endpoints as hardware inputs**, so the bot's output must land on a cable
  that appears in its input list. Its remote API lets the same process duck or gate that strip,
  which is a cleaner mute than reaching into Jitsi.
- **Cross-host transport**: raw PCM over a Unix socket for same-host; for network audio use a
  codec transport (ROC with Opus/L16 over RTP, or `module-rtp-sink` under PipeWire) rather than
  hand-rolled UDP framing.

## Voicemeeter wiring (Banana / Potato)

Signal flow that works, with one bus per purpose:

```
  bot PCM ──► presenter renders to "Voicemeeter Input (VAIO)"     strip 1
                   strip 1 → A1   (you hear the bot)
                   strip 1 → NOT B1   (otherwise the bot hears itself back through Jitsi)

  your mic ──► hardware input strip (interface)  →  B1
  browser input device = "Voicemeeter Out B1"     ← what Jitsi captures
  browser output device = your headphones (A1)

  app/desktop audio ──► "Voicemeeter Aux Input (AUX)"    strip 2
                   strip 2 → A1 always, and → B1 only when the room should hear it
```

The rule behind it: **A1 is what you hear, B1 is what the room hears.** Anything on B1 goes back
out to the conference, so a bot routed to B1 feeds itself its own voice and produces a feedback
loop that sounds like the bot interrupting itself.

Ask for the Voicemeeter edition and its exact device names before writing the presenter — Standard
has one virtual input and no B1/B2 capture devices, so the same wiring does not apply.

## Why the web client mangles desktop-application audio

The web client runs speech processing on every local track, on purpose. For music or an app's
output that means automatic gain control pumps the level, noise suppression eats sustained tones,
and echo cancellation subtracts what it thinks is echo. Four more contributing causes, all
independent:

1. **Mono by default.** Jitsi sends mono Opus at a speech bitrate unless `audioQuality.stereo` is
   enabled at both ends.
2. **Screen-share audio is narrower than it looks.** Chrome/Edge on Windows can share *entire
   screen* or *tab* audio, never per-application-window audio; Linux/macOS is tab-only; Firefox
   offers none. "Share this app's sound" is not a Jitsi capability - route it through a virtual
   cable instead.
3. **Sample-rate mismatch** between cable, app and browser (see above).
4. **Two device-selection layers**: the browser picks the capture device, then Jitsi's own
   Settings -> Devices picks among what the browser exposes. Check Jitsi's input meter; no level
   while the app plays means the browser is not on the cable.

## Server-side knobs, and why they are per-room rather than global

```js
// config.js  (server-wide)
config.disableAP = true;          // AEC + AGC + noise suppression off for local tracks
config.disableAEC = true;         // ...or individually
config.disableNS  = true;
config.disableAGC = true;
config.disableHPF = true;
config.audioQuality = { stereo: true, opusMaxAverageBitrate: 128000 };
```

Enabling `audioQuality` disables AEC/NS/AGC by design (Jitsi's own docs), so it is the same trade
in a different shape. Do NOT make processing-off the server default on a deployment people hold
normal calls on: without echo cancellation, anyone on speakers echoes. Use a per-room hash
override for the sessions that carry music or app audio:

```
https://HOST/Room#config.disableAP=true&config.disableAEC=true&config.disableNS=true&config.disableAGC=true&config.disableHPF=true&config.p2p.enabled=false
```

Add `&config.audioQuality.stereo=true&config.audioQuality.opusMaxAverageBitrate=128000` only when
both ends can take stereo. Before answering "why is the audio bad" check what the deployment
actually runs (`config.disableAP`, `config.audioQuality`) rather than assuming defaults.
