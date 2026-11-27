# Jitsi "Share video" contract and a tailnet stream renderer: spec

meet.dobbscloud.com, docker-jitsi-meet stable-11248. Researched 2026-11-23. This is a spec only; nothing is deployed.
Sources: the live `app.bundle.min.js` (minified, so function names below are descriptive), the live
`config.js` / `jicofo.conf`, and encoder probes run on zeppo.

---

## Part 1: The "Share video" rendering contract

### 1.1 How it works

Share video is **client-pull with signalled sync**. No media goes through the SFU (JVB).

1. The sharer pastes a URL. `extractYoutubeIdOrURL()` returns an 11-character YouTube ID if the input matches the
   YouTube regex (`youtu.be/`, `youtube.com/watch?v=`, `/embed/`, `/v/`). Otherwise it returns the raw string, if
   `new URL()` parses it.
2. The sharer's client sends a MUC presence command, via `conference.sendCommandOnce`:

   ```
   name:  "shared-video"
   value: <YouTube ID or full URL>
   attributes: { from: <sharer endpoint id>, state: "playing" | "pause" | "stop",
                 time: <seconds, float>, muted: <bool>, volume: <0..1> }
   ```

   The sharer re-sends this on play, pause, seek and mute, and periodically while playing. Each re-send
   overwrites the previous presence extension, so a late joiner receives the current state.
3. Every receiver creates a **fake participant** whose id is the URL, named "YouTube" or "Video", and shows
   it on stage. Then each receiver:
   - for a YouTube ID, loads the YouTube IFrame player (`react-youtube`) with `controls` set for the owner only;
   - for anything else, loads the **HTML5 `<video src=URL>`** player ("Video" / VideoManager).

   **Every participant's browser fetches the media itself.**
4. Followers sync to the owner's `time` and `state`, seeking when they drift. Only the owner controls
   playback. A moderator can stop the share.

### 1.2 The URL gate (where non-YouTube URLs fail today)

Receivers run this check before playing:

```
allowed(url, allowedUrlDomains):
    u = new URL(url)                         # YouTube IDs throw here, and are allowed if
    if u.protocol in {http:, https:}:        #   "youtube.com" is in the list
        return "*" in list or u.hostname in list      # EXACT hostname match, no wildcards
```

- `allowedUrlDomains` = `["youtube.com"]` + `dynamicBranding.sharedVideoAllowedURLDomains` +
  `config.sharedVideoAllowedURLDomains`.
- If the URL fails the check, the video plays anyway when any of these hold: the receiver is the owner,
  the receiver has already accepted it (`confirmShowVideo`), or the receiver is a recorder.
  **Otherwise the receiver gets a confirmation dialog** instead of the video.
- With the current config, neither list is set, so a non-YouTube URL means **every other participant
  must click to accept it**. The sharer's own dialog may also refuse it. Confirm this in the UI.

### 1.3 Using it for non-YouTube media: the rules

| Requirement | Why |
|---|---|
| Add the media host to `config.sharedVideoAllowedURLDomains`, e.g. `["youtube.com","meet.dobbscloud.com"]` | Without it, every receiver gets the confirmation dialog. config.js is admin-plane-owned, so make the change **through the admin plane allow-list** (same route as the deferred dynamic-branding work). Never hand-edit it. Avoid `"*"`. |
| The URL must be reachable **from every participant's browser** | Each client pulls the media itself. A `100.x` tailnet URL works only for people on the tailnet. |
| Use https on the same site, or CORS-friendly hosting | Mixed-content blocking; `<video>` cross-origin is fine for playback without CORS. |
| Use a format every browser's `<video>` can play natively: **MP4 (H.264 High@4.1 + AAC-LC, `+faststart`)** for VOD. WebM VP9/Opus is a second choice; it fails on older Safari. | There is no hls.js or dash.js in the player. **HLS `.m3u8` plays only where the browser has native HLS** (Safari/iOS, and Chrome builds with native HLS); Firefox fails. Treat HLS/DASH as unsupported. |
| Support HTTP byte ranges (`Accept-Ranges: bytes`) | Followers seek to the owner's `time`. Without ranges, seeking and late join break. |
| **VOD only** | Sync is by absolute media time and seek. Live or infinite streams have no stable timeline, so followers can't sync and seeking does nothing useful. Use Part 2 for live. |

### 1.4 Recommended way to publish VOD to Share video

```
[zeppo or another tailnet media box]                   [dobbscloudeast]
  ffmpeg -> /srv/media/<name>.mp4  --tailnet-->  nginx-custom: location ^~ /media/ {
  (H.264 High, AAC, +faststart)                     proxy_pass http://100.93.126.10:<port>/;   # over tailscale
                                                    proxy_buffering off; (Range passthrough) }
Share video URL: https://meet.dobbscloud.com/media/<name>.mp4  (allow-list: meet.dobbscloud.com)
```

- Transcode with: `ffmpeg -i in -c:v libx264 -preset slow -crf 21 -profile:v high -level 4.1
  -pix_fmt yuv420p -vf scale=-2:1080 -c:a aac -b:a 160k -movflags +faststart out.mp4`
- Add `location` hardening: GET/HEAD only, an extension allow-list, and an optional signed
  `secure_link` so the endpoint isn't an open mirror.
- **Cloudflare caveat:** the site is proxied. Large video through Cloudflare's self-serve CDN is
  restricted by its terms, and every participant pulls the full file. To avoid that, use a
  DNS-only (grey-cloud) subdomain such as `media.dobbscloud.com` → dobbscloudeast, and allow-list that
  hostname instead.
- Bandwidth = N participants × bitrate, all of it from dobbscloudeast's uplink.

---

## Part 2: A renderer for live or tailnet streams through the SFU

Goal: play a video or stream published on a tailnet server to all participants **as a media track
forwarded by JVB**. This works for live content and non-tailnet users, and keeps one uplink per stream
no matter how many viewers.

### 2.1 Constraints found

| Fact | Consequence |
|---|---|
| JVB is a pure SFU: it never transcodes | The renderer must publish codecs that every receiver decodes: **VP8** (universal), or H.264 (constrained-baseline), or VP9. The codec blocks in `config.js` `videoQuality` and `jicofo.conf` are empty, so stock defaults apply and AV1 is off (`testing.enableAv1Support: false`). |
| Secure domain: a host login creates rooms; guests may join existing rooms | The renderer should **join as a guest into a room a host has opened**. It never creates rooms, so the 3-room cap is unaffected. Optionally give it its own Prosody account (`renderer@meet.jitsi`), but then it can open rooms and use cap slots. Prefer guest. |
| dobbscloudeast: 4 vCPU, no GPU (virtual VGA), already runs JVB | **Don't run the renderer there.** |
| zeppo: 12 cores, 62 GB, on the tailnet, Intel UHD 630 (i915) plus Intel Arc Battlemage G21 (xe) | This is the renderer host. |
| UHD 630 VAAPI: `h264_vaapi` works but **only CQP rate control**; VP8, VP9 and AV1 encode are unavailable | Fixed quantiser means no bitrate target, which WebRTC congestion control can't manage. **Unsuitable for WebRTC as-is**. Low-power (VDEnc) mode may add CBR; untested. |
| Arc B-series: `iHD_drv_video.so init failed` under the xe driver | Hardware H.264/HEVC/AV1 (and VP9) encode is **unavailable until intel-media-driver / libva are new enough for Battlemage on xe**. It is the long-term hardware option. |
| Software encode, zeppo, 4 threads, 20 s of 720p30 test video | libvpx VP8 realtime `cpu-used 8`: **4.2 s (about 4.8× realtime)**. libx264 veryfast/zerolatency: 1.9 s (about 10×). VP8 1080p30 with 6 threads: 10 s (about 2×). |

**Verdict: software first.** VP8 720p30 in software has a large margin on zeppo. Hardware is optional later,
and only through the Arc, once its driver works and only for H.264 or VP9.

### 2.2 Recommended architecture (A): headless-Chromium "renderer bot" using lib-jitsi-meet

```
 tailnet media server                       zeppo (renderer host)                         dobbscloudeast
 ┌──────────────────────┐   tailnet   ┌───────────────────────────────────┐   public   ┌───────────┐
 │ source (file, RTSP,  │──────────▶ │ MediaMTX (local)                   │            │ Prosody   │
 │ SRT, RTMP, camera)   │  SRT/RTSP   │   ▲ ffmpeg normaliser (2.4)       │            │ Jicofo    │
 │ ffmpeg publish       │             │   │ WHEP (WebRTC out, H.264/Opus) │  XMPP/WSS  │ JVB (SFU) │
 └──────────────────────┘             │ chrome-headless-shell              │──────────▶│           │
                                      │   page: WHEP <video> → captureStream()           │──▶ all clients
                                      │   → JitsiMeetJS.createLocalTracksFromMediaStreams│
                                      │   → conference.addTrack (VP8 720p30 + Opus)      │
                                      └───────────────────────────────────┘   UDP 10000└───────────┘
```

- **Why this one:** it uses the same library as real clients, so signalling stays compatible with every
  Jitsi upgrade (source names, multi-stream, SSRC rewriting). Chromium handles congestion control,
  simulcast or SVC, NACK and FEC. zeppo already has chrome-headless-shell (Playwright cache) and Node 26.
- **Codec:** Chromium's built-in **software VP8** (libvpx), single layer or simulcast, 720p30, about 2–2.5 Mbps.
  Opus 48 kHz; mono by default, stereo needs `audioQuality.stereo` via the admin plane.
- **Hardware variant (later):** launch Chromium with VAAPI encode flags against the Arc once its driver
  works. Chromium's Linux VAAPI encode support is version-dependent, so treat it as best effort.
- **Presentation:** publish as a **desktop/screen-share-type track** (videoType `desktop`). Jitsi then puts it
  on stage, keeps it at high resolution, and doesn't crop it like a camera. Display name like
  "📺 Devival TV".
- **Control:** a small local HTTP API on the bot: `join(room)`, `play(url)`, `stop`, `leave`. Reach it only on
  the tailnet, for example as a button in the admin console later.

### 2.3 Alternative (B): native GStreamer bot (gst-meet-class)

`source → decodebin → (vaapih264enc | vp8enc) → RTP → XMPP/Jingle into the conference`

- Pros: no browser, a single transcode, direct use of the hardware encoder, low overhead.
- Cons: re-implements Jitsi signalling. Third-party projects (e.g. gst-meet) **lag Jitsi protocol
  changes**, so check compatibility with stable-11248 (source-name signalling) before relying on one. Guest
  auth and rate control are also on you. Use it only if (A)'s CPU cost becomes a problem.

### 2.4 Transcode contract on the tailnet side (feeds the renderer)

Normalise every source to one **mezzanine** stream so the bot always sees the same input:

| Property | Value |
|---|---|
| Container / transport | RTSP or SRT publish into MediaMTX on zeppo; the bot reads WHEP from `127.0.0.1` |
| Video | H.264 constrained-baseline or main, **1280x720, 30 fps CFR**, keyframe every 1 s, 3–4 Mbps, no B-frames |
| Audio | Opus 48 kHz, or AAC 48 kHz (MediaMTX re-muxes; WebRTC needs Opus, so prefer Opus) |
| Scaling | Letterbox to 16:9 at the normaliser; the bot never scales |
| Example | `ffmpeg -re -i SRC -vf "scale=1280:720:force_original_aspect_ratio=decrease,pad=1280:720:-1:-1,fps=30" -c:v libx264 -preset veryfast -tune zerolatency -profile:v baseline -g 30 -b:v 3.5M -maxrate 3.5M -bufsize 3.5M -c:a libopus -b:a 128k -ar 48000 -f rtsp rtsp://127.0.0.1:8554/live` |

The pipeline transcodes twice: the normaliser does H.264, then Chromium decodes and encodes VP8. That is
deliberate: the normaliser makes every source look the same, and Chromium owns WebRTC rate control.
(B) collapses it to a single transcode.

### 2.5 Sizing (zeppo, VP8 720p30, software)

- About 1.5–2.5 cores for Chromium decode + VP8 encode + compositing, plus about 0.5 core for the ffmpeg normaliser
  (libx264 veryfast runs about 10× realtime).
- Expect **2–3 concurrent renderer streams** before contending with zeppo's other workloads. Each one is
  a separate bot and Chromium instance.
- Uplink from zeppo is about 2.5 Mbps per stream. JVB fans out N × 2.5 Mbps from dobbscloudeast.
- 1080p30 VP8 is feasible (about 2× realtime on 6 threads) but uses about 4–6 cores per stream. Keep the default at 720p.

### 2.6 Choosing between Share video (Part 1) and the renderer (Part 2)

| Need | Use |
|---|---|
| VOD file, everyone seeks together, best quality, the owner controls the timeline | **Share video** with an allow-listed https MP4 (Part 1) |
| Live stream, camera, tailnet-only source, or many viewers | **Renderer bot** (Part 2, architecture A) |

### 2.7 Open items before building

1. Admin plane: add `sharedVideoAllowedURLDomains`, and `audioQuality.stereo` if wanted, to the allow-list.
2. Decide the media hostname: grey-cloud `media.dobbscloud.com`, or `/media/` under the existing site.
3. Arc on xe: update intel-media-driver/libva, then re-run the probes (`h264_vaapi`/`vp9_vaapi`/`av1_vaapi` on renderD129).
4. Spike: a 30-line lib-jitsi-meet page using `createLocalTracksFromMediaStreams` as a desktop track. Verify
   that guest join works into a host-opened room on stable-11248.
5. Licensing and terms: only stream content you have rights to. A renderer makes rebroadcast trivial.

---

## Part 3: Transcoding on us-hm-proxmox01, and coexisting with the LLM on the Arc Pro B70

Researched 2026-11-23 (read-only inspection plus encoder probes; nothing changed on either host).

### 3.1 us-hm-proxmox01 as a transcoding engine

| Resource | Found | Meaning for the renderer |
|---|---|---|
| CPU | 2× Xeon E5-2670 v2 (Ivy Bridge-EP, 2013), 2 sockets × 10 cores × 2 threads = 40 threads, 2.5 GHz base / 3.3 GHz turbo. **AVX, no AVX2/FMA/AVX-512** | Software encode only. Slower per thread than zeppo's i7-8700K. |
| GPU | **None usable.** Only the Matrox G200eR2 BMC VGA (`102b:0534`); no `/dev/dri/renderD*` | No hardware encode or decode. A GPU would need adding plus PCIe passthrough (IOMMU is on: "Default domain type: Translated"). |
| RAM | 125 GB total, about 60 GB available | Plenty: the renderer VM needs 4–8 GB |
| Load | load average about 2 of 40 threads; only VM 101 RobertDobbs (5 cores, 64 GB) is running | CPU mostly idle **today**. The stopped VMs 100/102/103/105 claim 32 GB and 4–12 cores each, so starting several would contend. |
| VM CPU type | Most guests use `x86-64-v2-AES`, which **hides AVX** from the guest (RobertDobbs shows "QEMU Virtual CPU", no avx) | **The renderer VM must use `cpu: host`** so libvpx/x264 can use AVX. VMs 103 and 105 already do. |
| Storage | local-zfs 2.2 TB free; data_pool 80% used | Use local-zfs for the VM; media sources stay on the tailnet source host |

**Throughput estimate (labelled estimate; benchmark before relying on it):**
- zeppo i7-8700K, measured: VP8 720p30 realtime with 4 threads ran at about **4.9× realtime**; x264 veryfast at about 10–11×.
- Restricting ffmpeg's own instruction sets changed nothing: libvpx and x264 detect CPU features themselves, and the VP8 encoder is mostly SSE2/SSSE3. So the Xeon's penalty is mainly clock speed and per-clock performance, at roughly **0.55–0.65× per thread** against the 8700K.
- Estimated per stream on proxmox01 (Chromium renderer, VP8 720p30): about **1.3–1.6 cores for encode, plus about 1 core for decode/compositing/WebRTC, so about 2.5–3 vCPU**.
- **A 12-vCPU VM should handle about 3–4 concurrent 720p30 streams**; 1080p30 is about 2.5× more expensive and not recommended here.

**Renderer VM spec (proposed: `renderer01`, not created):**

| Setting | Value | Why |
|---|---|---|
| `cpu` | `host` | Exposes AVX |
| `cores` | 8 (2 streams) to 12 (3–4 streams) | |
| `numa` | `1`, pinned to one socket (`affinity` on one node's cores) | Avoids cross-socket memory traffic |
| `memory` | 8 GB, ballooning off | |
| Disk | 32 GB on local-zfs | |
| OS | Debian 13 | |
| Software | chrome-headless-shell + Node (renderer bot), MediaMTX, ffmpeg (normaliser) | |
| Network | Tailscale in the guest | Pulls sources over the tailnet and reaches meet.dobbscloud.com publicly (UDP 10000 to JVB) |
| `onboot` | 0 | Start only when needed |

**Acceptance benchmark (first step after creating the VM):**
```
ffmpeg -f lavfi -i testsrc2=size=1280x720:rate=30 -t 60 -c:v libvpx -deadline realtime -cpu-used 8 -b:v 2M -threads 4 -f null -
```
- Pass: at least 2× realtime.
- Then run 2 and 3 parallel copies and confirm each stays at or above 1.2× realtime.

**Hardware upgrade option for this host (not required):** a low-profile Intel Arc A310/A380 or Arc Pro A40/A50 passed through to `renderer01`. It would give hardware H.264/HEVC/AV1/VP9 encode on Ivy Bridge, which has none. Constraints: the server platform is PCIe 3.0, and the 75 W slot power is fine for these cards. Check the chassis slot and riser and the BIOS above-4G/ReBAR support first; Arc performs poorly without ReBAR for compute, though media is less sensitive.

### 3.2 Will the LLM on the Arc Pro B70 (zeppo) keep working while the renderer transcodes?

**Short answer: yes, with one hard limit (VRAM headroom) and one prerequisite (the media driver).** It depends where
the transcoding runs:

| Renderer placement | Effect on the LLM | Verdict |
|---|---|---|
| **C. On us-hm-proxmox01 (`renderer01`)** | None: different machine | **Recommended.** Full isolation. |
| **B. On zeppo, software (CPU)** | No GPU use. Takes about 2.5 of 12 threads per stream; vLLM's host side (scheduler, detokenise, multimodal preprocessing) needs about 1–2. | Fine for 1–2 streams. Small latency risk only if the CPU saturates. |
| **A. On zeppo, B70 hardware encode** | See the analysis below | Works once the driver is fixed. Keep it to 1–2 streams and measure first. |

**Why A doesn't stall the LLM (measured on zeppo):**
- **Separate engines.**
  - The B70 (devid `0xe223`, graphics IP 20.02 Xe2, media IP 13.01) runs the media pipeline on its own **media GT (`gt1`) with dedicated `vcs`/`vecs` engines**.
  - vLLM uses only the compute engines on `gt0`: its fdinfo shows all cycles on `ccs` and `drm-cycles-vcs: 0`.
  - Fixed-function encode doesn't take time slices from the LLM's compute kernels.
- **Memory bandwidth is negligible.** A 720p30 H.264 encode moves roughly 0.2–0.5 GB/s of surface traffic. LLM token decode is bandwidth-bound, but against the B70's GDDR6 bandwidth (hundreds of GB/s) that is well under 1%.
- **Firmware is ready.** `bmg_huc.bin` 8.2.10 is RUNNING on gt1. HuC is what provides H.264/HEVC bitrate control (CBR/VBR) for low-power encode, which WebRTC needs.

**The hard limit: VRAM.**
- vLLM runs with `--gpu-memory-utilization 0.965`, and its xe clients hold **30.6 GiB resident** on the 32 GB card. That leaves about **1 GiB** for everything else.
- A 720p hardware transcode (decode surfaces + encode reference frames + lookahead) needs about 150–400 MB per stream. So **1–2 streams fit, and 3 or more do not.**
- vLLM pre-allocates its KV cache, so it won't fail outright when memory runs short. But under VRAM pressure the xe/TTM memory manager can **evict buffers to system RAM**. If it picks vLLM's, the LLM slows sharply, because it then reads them over PCIe.
- Mitigation:
  - cap hardware streams at 1–2;
  - or drop vLLM to `0.95` (frees about 0.5 GiB, small KV-cache cost);
  - or allocate media surfaces in system memory, at the cost of PCIe traffic for the encoder rather than the LLM.

**Other shared limits:**
- **Power.** The card is capped at 275 W. The media engines draw roughly 5–15 W, so with the LLM at full load the core clock might dip slightly (a few percent at most).
- **Driver crash domain.** A GPU hang in the media driver can reset the device and take vLLM down with it. Run the media stack in a container and treat hardware transcoding on the LLM card as best effort.

**Prerequisite: hardware encode on the B70 doesn't work today.**
- zeppo's host `intel-media-va-driver` **25.2.3** loads, then reports **`iHD_drv_video.so init failed`** on renderD129.
- The likely cause is that this release predates support for devid `0xe223`; the UHD 630 on renderD128 initialises fine with the same driver.
- Fix: a newer intel-media-driver (25.3+) and libva, **inside the renderer's container**. Don't upgrade the host: vLLM uses its own Level Zero/compute stack in its own container, and the media driver isn't involved.
- Re-probe with: `ffmpeg -vaapi_device /dev/dri/renderD129 ... -c:v h264_vaapi|av1_vaapi|vp9_vaapi`. **No VP8 encode in hardware**, so this path sends H.264 (or VP9) into Jitsi.
- The UHD 630 (renderD128) is **not** a usable alternative: H.264 only, CQP rate control only.

**Coexistence test to run before using placement A:**
1. Measure the LLM baseline: tokens/s and time to first token for a fixed prompt set against `:8081`.
2. Start 1, then 2 hardware transcodes (720p30 H.264 CBR 2.5 Mbps).
3. While they run, watch:
   - `drm-resident-vram0` for vLLM and for the encoder (`/proc/<pid>/fdinfo`, root);
   - gt1 engine busy (`drm-cycles-vcs`);
   - the card's power and frequency.
4. Pass if LLM tokens/s stays within 5% of baseline, there's no VRAM eviction (vLLM's resident VRAM stays flat at about 30.6 GiB), and the encoder holds 30 fps.

### 3.3 Recommendation

1. **Production renderer:** a `renderer01` VM on us-hm-proxmox01 (`cpu: host`, 8–12 vCPU, one NUMA node), software VP8.
   The LLM is untouched, and there's capacity for about 3–4 720p streams (estimate; confirm with the acceptance benchmark).
2. **Quick start or fallback:** software renderer on zeppo, for 1–2 streams.
3. **Hardware on the B70:** only after the containerised media-driver fix and a passed coexistence test, capped at 2 streams.
   This is the only route to hardware encode on current equipment, unless a small Arc card is added to proxmox01.
