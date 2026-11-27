# Checkpoint: hermes-sip-integration-video_playback

Saved 2026-11-23. To resume, say "resume hermes-sip-integration-video_playback".
Status: **research/spec phase complete; nothing built or deployed for video playback.**

## Where things stand

### Done and live on meet.dobbscloud.com (dobbscloudeast, docker-jitsi-meet stable-11248)
- Room cap: 3 concurrent meetings (`muc_max_rooms`), plus `mod_muc_room_cap`, which shows "The server is full. Please finger bob later...". Login is required to create a room.
- Front door v0.1: the SubGenius/Dada welcome page.
- Meeting backgrounds v0.3: 15 images in `/config/frontdoor/bg-v0.3/`.
  - The stage picks one at random (`plugin.head.html`, `#largeVideoContainer`).
  - Images 1–7 also replace the stock virtual-background picker images (nginx regex in `frontdoor.conf`).
- All of the above is documented in the private repo `ChrisL2000/jitsi-operations` (SKILL.md v1.4.0, last front-door commit `d909079`).
- Build kit: zeppo `~/jitsi/frontdoor` (`backgrounds.py`, `collage.py`, `make_credits.py`, `preview.mjs`).

### Research done (spec only)
Spec: `~/jitsi/research/share-video-and-stream-renderer-spec.md`
1. **Share video contract.**
   - It's client-pull: MUC presence command `shared-video` with value = URL, carrying `from` / `state` / `time` / `muted` / `volume`.
   - Each browser plays the URL itself: YouTube in the IFrame player, anything else in a plain HTML5 `<video>`.
   - Non-YouTube hosts must be in `sharedVideoAllowedURLDomains` (exact hostname match); otherwise receivers get a confirmation dialog.
   - Use MP4 H.264/AAC with faststart, files only (VOD). Not usable for live.
2. **Live/tailnet renderer.**
   - Recommended: a headless-Chromium bot using lib-jitsi-meet (`createLocalTracksFromMediaStreams`), publishing a desktop-type VP8 720p30 track.
   - It joins as a guest into a room a host has already opened.
   - Feed: ffmpeg normaliser → MediaMTX (WHEP) → bot.
   - Alternative: a GStreamer bot (single transcode, hardware encode, but signalling-compatibility risk).
3. **Hosts.**
   - us-hm-proxmox01: 2× E5-2670 v2, no GPU, software only. Proposed VM `renderer01` (`cpu: host`, 8–12 vCPU, one NUMA node), about 3–4 streams (estimate).
   - zeppo's Arc Pro B70 (vLLM): the media GT (gt1) is separate from compute, so the LLM keeps working.
     - VRAM headroom is about 1 GiB (vLLM 30.6 GiB at utilization 0.965), so at most 1–2 hardware streams.
     - Host iHD 25.2.3 fails to init on devid 0xe223, so hardware encode needs a newer driver in a container.
     - No hardware VP8.

## Decisions made
- Keep login-to-create and the 3-room cap.
- Production renderer is to go on proxmox01 (isolated from the LLM); zeppo software is the fallback; B70 hardware only after a coexistence test.
- Decision prompts are OFF (the user exited them 2026-11-23).

## Open / next steps (none started)
1. Admin plane: add `sharedVideoAllowedURLDomains` (and optionally `audioQuality.stereo`) to the allow-list, then set the media hostname.
2. Choose a media host: a grey-cloud `media.dobbscloud.com` (recommended, avoids Cloudflare video-proxy terms) or `/media/` on meet.dobbscloud.com. nginx then proxies over the tailnet to the media box.
3. Create `renderer01` on proxmox01. **Ask first**: a VM create is a host change, and there's no Proxmox API token; the user creates tokens themselves. Then run the acceptance benchmark in spec §3.1.
4. Spike: a small lib-jitsi-meet page that joins as a guest and publishes a desktop track from `captureStream()`.
5. Optional: a newer intel-media-driver container on zeppo, then re-probe renderD129 and run the B70 coexistence test (spec §3.2).
6. **"SIP integration" part of this thread:** not yet scoped in this session.
   - Known existing pieces: jigasi (host network) → FreeSWITCH `sip-freeswitch` on robertdobbs 100.120.245.25:5060 over the tailnet.
   - Video playback for SIP callers would come through the same renderer path, since the renderer is just a conference participant.
   - Define the goal with the user on resume.
7. Deferred from earlier: a custom "server full" dialog title through dynamic-branding labels (admin plane), and saving the SubGenius/Dada research report.

## Constraints to remember
- Never restart the web container (it reissues the Let's Encrypt certificate). Reload nginx with `nginx -c /run/web/config/nginx/nginx.conf -s reload`, and write nginx-custom files to both the host copy and `/run`.
- config.js is owned by the admin plane; never hand-edit it.
- Prosody's live config is under `/run/prosody/config`.
- Never put passwords in commits or logs.
- `~/.hermes` belongs to the Hermes agent; don't use its keys.
- The repo has an uncommitted `prosody/mod_meeting_ctl.lua` change from another session. Leave it alone.
