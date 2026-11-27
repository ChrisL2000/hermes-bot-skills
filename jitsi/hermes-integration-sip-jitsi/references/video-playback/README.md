# Video playback into Jitsi meetings: research (spec only)

Status as of 2026-11-23: research complete, **nothing built**. Resume point name: `hermes-sip-integration-video_playback`.

| File | What |
|---|---|
| `share-video-and-stream-renderer-spec.md` | Part 1: the Jitsi "Share video" contract (stable-11248) and how to use it for non-YouTube VOD. Part 2: a renderer bot that publishes live or tailnet streams through the SFU. Part 3: us-hm-proxmox01 as a transcoding host, and LLM coexistence on zeppo's Arc Pro B70. |
| `checkpoint-hermes-sip-integration-video_playback.md` | State, decisions, ordered next steps, and constraints for resuming. |

How it relates to this gateway: a renderer bot is just another conference participant, so SIP callers bridged through Jigasi
hear the renderer's audio like anyone else's. Server operations (room cap, front door, nginx/admin-plane rules) are in the
`jitsi-operations` skill.
