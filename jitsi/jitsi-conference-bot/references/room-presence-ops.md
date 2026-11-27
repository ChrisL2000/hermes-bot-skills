# Room presence, ghosts and persona swaps

Presence is owned by Prosody's MUC and jigasi's SIP legs, not by the bot process. Nearly every
"why are there three bots" report is a stale MUC occupant with the *same* `stats_id` repeated — one
process, many presence entries.

## Diagnosis order

1. `jicofo /debug/conference/<room>@muc.meet.jitsi` — count members and compare `stats_id`. Repeats
   mean ghosts; distinct ids mean distinct legs.
2. `pgrep -af "sip_bot.py converse"` — how many processes actually exist. Usually one.
3. Only then look at the bot.

## Clearing ghosts

Restarting jigasi does **not** clear them: the SIP sessions are already gone and the entries live in
Prosody. The room state can only be reset by restarting Prosody — which drops the humans too.

Restarting Prosody breaks the JVB's XMPP registration and jicofo keeps the dead bridge cached:

    JvbDoctor$HealthCheckTask: Unexpected error returned by the bridge   (every 10 s)

so after every Prosody restart you must restart **jvb**, and if the health check still fails, restart
**jicofo**. Symptom for the user is "I can't join" while every container reports healthy. Verify with
`docker logs --since 25s jicofo | grep -c "Unexpected error returned by the bridge"` → 0.

## Preventing them

- `KillSignal=SIGINT` + `TimeoutStopSec=25` in the bot unit, so systemd asks pjsua to send BYE instead
  of killing it mid-call.
- `scripts/ghost-janitor.py` (+ 2 min timer): clears Prosody only when the room has ghosts **and no
  humans**, then re-dials.
- `scripts/bot-gc.py` (+ 10 min timer): orphan bots, orphan supervisors, duplicate instances of one
  persona (keeps the youngest), stale locks, tiles older than 48 h, failed units. It **must** protect
  PIDs owned by an active unit and their children — a supervisor whose bot is still dialing looks
  exactly like an orphan for a few seconds, and getting this wrong kills the live bot.

## Persona swap without dropping the call

`brain.listen()` keeps `_reload_persona()`, which re-reads `persona.json` + corpus in place (system
prompt, voice, hotwords, model, llm_url). Triggers: SIGUSR1 and a 2 s mtime watcher on the bundle.

    bash scripts/persona-swap.sh <version> --bot turkey

Gotchas:

- Signal the **sip_bot.py child**, never `MainPID` — the main process is the bash supervisor and
  bash's default SIGUSR1 action is to terminate, taking the whole tree down.
- An idle bot has no process (it exits when the room is empty and the supervisor stays resident), so
  there is nothing to reload; the next dial picks the bundle up fresh.
- Publish into the bot's `BOT_WORKDIR` (from `/home/chrismok/bin/run-<bot>.sh`), not the repo bundle.

## Publishing a version

`personality_tree.find('chip.turkey')` matches the **chip** parent, not the version — it will publish
Chip with the portal model. Always pass the explicit path
`~/personality-builder/chip/versions/chip.turkey`, then verify `persona.json` reads
`name: Turkey`, `model: dolphin-ashhlimarp:q4-32k`, `hotwords: [turkey]`.
