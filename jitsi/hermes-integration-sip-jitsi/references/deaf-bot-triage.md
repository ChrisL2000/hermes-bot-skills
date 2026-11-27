# "The bot isn't responding": triage before touching the brain

Four different failures present as the same complaint. Order these checks; each one is cheap and
rules out a whole layer.

## 1. Is anybody in the room?

    ssh <meet-host> 'sudo docker exec <jicofo> curl -s \
      localhost:8888/debug/conference/<room>@muc.meet.jitsi' | \
      python3 -c "import json,sys; d=json.load(sys.stdin); 
print([v.get('stats_id') for v in ((d.get('chat_room') or {}).get('members') or {}).values()])"

`members: []` means the conference does not exist. Nothing the bot does matters then: the supervisor
checks humans after every call and **exits when the room is empty**, so a bot that appears to be
sitting in a dead room is actually not running at all. Restarting JVB or Jigasi drops every
participant — including the human — so this is the expected state right after a media-layer restart,
not a fault.

## 2. Is the bot in a call?

    grep -aE 'state=|register\]' <botlog> | tail -3

- `state=5 (CONFIRMED)` + silent segments → actually deaf, go to step 3.
- `state=6 (DISCONNECTED) lastStatus=486` → the SIP leg was refused, the bot is out of the call and
  its brain is watching a directory nothing is writing to. **486 Busy Here means jigasi was still
  restarting (or still held the previous leg) when the INVITE arrived.** Dial again only after jigasi
  reports `Joined call control room`; a redial into a busy gateway re-arms the same 486.
- `lastStatus=200` on disconnect → the far end hung up normally (room ended, human left).

## 3. If the call is CONFIRMED but every segment is digital zero

A quiet room and a dead inbound media path are indistinguishable from the brain log, so measure the
segments (`peak`, not just "silence (energy gate)"). Then read the jigasi side:

    ssh <meet-host> 'sudo docker logs --since 10m <jigasi> 2>&1 | \
      grep -aiE "SEVERE|Unable to handle format|Failed to send a packet|No active socket|prefetch"'

Two signatures seen together:

    Unable to handle format: LINEAR, 48000.0 Hz, 16-bit, Mono, LittleEndian, Signed
    Failed to prefetch: net.sf.fmj.media.ProcessEngine@...
    RTPConnectorOutputStream.send: Failed to send a packet to target /172.18.0.3:10000 ... No active socket

That is jigasi unable to process its audio and unable to reach the JVB container address: the media
path is dead on the server side, not in the bot. Restart order matters — JVB first, then Jigasi, then
re-dial the bot (Jigasi needs the bridge up when it registers):

    sudo docker restart <jvb>; sleep 5; sudo docker restart <jigasi>; sleep 15
    # confirm both Up, then re-dial the bot

Expect the human to be dropped by that restart and the room to be empty afterwards (step 1), so a
dial immediately after will 486 or exit — that is sequencing, not a new fault. If the FORMAT error
persists after both restarts, the failure is inside jigasi's transcoder and the next things to compare
are the negotiated codec (`opus/48000` on the SIP leg) and the JVB's own log, not the bot code.

## 4. Only then the brain

If the call is CONFIRMED, segments carry real peaks, and the brain still says nothing, read
`/tmp/jitsi_brain_listener.log`: every `seg_NNNN.wav` line names the gate that ate the turn (`too
short`, `not addressed`, `within cooldown`, `echo of own reply`, `hald-off`). The model never appears in
this list until the audio and the gates are cleared.

## Anti-pattern

Swapping the LLM, re-publishing the persona, or restarting the brain to fix a silence that started at
the media layer. All three were tried before the empty-room and 486 checks in this session; none of
them could have worked, and each restart adds another 486 window.
