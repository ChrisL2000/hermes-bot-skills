# Room profiling: what Jitsi will and will not tell you

Everything here was verified against the live `stable-11248` stack. Use this when
you need roster/title/IP facts about a meeting the bot is in or about to join.

## Source 1 — Jicofo debug (always available, container-local)

    ssh <host> "sudo docker exec jitsi-migrate-11248-jicofo-1 curl -s \
      'localhost:8888/debug/conference/<room-lowercased>%40muc.meet.jitsi'"

Top-level: `name`, `meeting_id`, `config`, `chat_room`, `participants`,
`participant_count`, `jigasi_count`, `jibri_count`, `visitor_count`,
`started`, `start_audio_muted`, `start_video_muted`.

`chat_room.members` is keyed by occupant id. Per member:
`occupant_jid`, `jid`, `stats_id`, `role` (OWNER/PARTICIPANT), `region`,
`video_codecs`, `is_audio_muted`, `is_video_muted`, `diarize`,
`translation_language`, `features[]`, `features_discovered`, `capsNodeVer`,
`is_jibri`, `is_jigasi`, `is_transcriber`.

NOT here: the room subject (meeting title) and display names.

PITFALL: `is_jigasi` / `is_jibri` are `false` on this build even for those
participants. The reliable tell is the `stats_id` prefix (`jigasi-547703842`,
`jibri-…`), so filter `^(jigasi|jibri|recorder|transcriber)[-_]` when you want
humans only.

The room name must be LOWERCASED and the `@` percent-encoded; Jicofo 400s with
"Invalid conference ID" on the bare name or a display-cased one.

## Source 2 — mod_roominfo (subject + nicknames)

    GET http://prosody:5280/roominfo/<room>      (Host: meet.jitsi)
    -> {"room","subject","name","occupants":[{nick,jid,real_jid,role,affiliation,is_bot}],
        "occupant_count"}
    -> {"error":"no such room"} with HTTP 404 when the room is not live

`subject` is the meeting title a moderator sets by renaming the meeting. It is
`null` when nobody renamed it — that is not an error, and the room's JID-derived
name is still available.

The module is served on Prosody's container-local HTTP, so reach it from a
container on the `meet.jitsi` network with the host header (the web container
works):

    sudo docker exec jitsi-migrate-11248-web-1 \
      curl -s -H "Host: meet.jitsi" http://prosody:5280/roominfo/basilshouse

## Source 3 — client IP addresses

meet.dobbscloud.com is Cloudflare-proxied. Three candidate sources, ranked:

1. **nginx access log with the CF header** (best). Add
   `cf=$http_cf_connecting_ip` to `log_format` and every request line ends with
   the real client address:
   `... "Mozilla/5.0…" cf=68.162.40.50`. Correlate a participant by matching
   `/xmpp-websocket?room=<room>` requests in time; it is evidence, not a
   cryptographic binding.
2. **JVB media sockets** — `ss -un state established '( sport = :10000 )'` gives
   real peer IPs, but a media flow cannot be tied to a participant without
   DTLS/endpoint correlation. Record them tagged as unattributable.
3. **JVB debug logs** — needs the JVB log level raised; treat as a last resort on
a live system.

Without the CF header the web log shows only Cloudflare edge ranges (104.x,
172.68-71.x, 162.158.x, 173.245.x). Tag those explicitly — mislabelling an edge
address as a participant's IP is worse than having no IP.

## Registry and event log

`room_profile.append_event()` writes JSONL to `~/jitsi-rooms/<room>-<YYYYMMDD>.jsonl`:

    {"ts":"…","room":"BasilsHouse","event":"pre_join_snapshot","snapshot":{…}}
    {"ts":"…","room":"BasilsHouse","event":"join","participant":{…}}
    {"ts":"…","room":"BasilsHouse","event":"leave","participant":{…}}

Order matters: snapshot first (before the bot's own jigasi participant exists),
then join/leave events from the presence watcher. The pre-join snapshot is also
copied to `/tmp/jitsi_bot_work/room_profile.json` for the brain to read.
