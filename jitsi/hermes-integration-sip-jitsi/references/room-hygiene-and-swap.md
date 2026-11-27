# Room hygiene: ghosts, reaping, and hot persona swaps

Operational rules for a bot that lives in a room for hours and gets its personality changed
while it is in there. All three scripts live in `~/src/jitsi-hermes-bot/scripts/`.

## Ghost occupants

Symptom: the human sees three or four tiles of the same bot.

Diagnose in this order — they look identical and only one is a process problem:

    pgrep -af "sip_bot.py converse"            # how many real bots?
    ssh <jitsi-host> 'sudo docker exec <jicofo> curl -s \
      localhost:8888/debug/conference/<room>@muc.meet.jitsi'   # stats_id per member

Interpreting jicofo's `/debug/conference` output:

- one bot process + several members sharing ONE `stats_id` → stale MUC presence. `is_jigasi` is
  unreliable on this build; the `jigasi-<n>` prefix is the tell.
- several bot processes → the lockfile failed; kill the extras, then handle the presence.
- a member named `null` is harmless placeholder presence, not a participant.

Clearing:

    # presence-only ghosts: only a prosody restart clears them, and it drops the humans too
    sudo docker restart <prosody>
    # then re-establish the media path or the next dial fails with 486
    sudo docker restart <jvb> ; sleep 15 ; sudo docker restart <jicofo>

Restarting **jigasi** does not help: the SIP sessions are already gone, the presence entries live in
Prosody. That is why the naive fix appears to work once and then the ghosts return.

## Why ghosts appear at all

Each re-dial adds an occupant. If the previous process died without a BYE, its occupant stays.
So the root fix is teardown, not cleanup:

    # ~/.config/systemd/user/<bot>-bot.service
    Type=simple
    KillSignal=SIGINT        # pjsua runs the wind-down and sends BYE
    TimeoutStopSec=25        # long enough to hang up, short enough to still get SIGKILL

The bot's own SIGTERM handler flips `STOP_REQUESTED` and pumps the unwind; SIGKILL never does.
After changing this, `systemctl --user show -p KillSignal --value <unit>` must say `2` (SIGINT).

## Janitor: clear ghosts only when the room is empty

`scripts/ghost-janitor.py` compares jigasi legs against real bots per room, and restarts Prosody
ONLY when ghosts exist AND no human is present, then re-dials the bot.

    python3 scripts/ghost-janitor.py            # report
    python3 scripts/ghost-janitor.py --apply    # clear + re-dial

The safety rule is the whole design: a moderator mid-sentence must never be dropped, so the
human-count check is not optional. Wire it as a user timer (every 2 min):

    ~/.config/systemd/user/ghost-janitor.{service,timer}   # ExecStart=… --apply

## Dead-bot collector

`scripts/bot-gc.py` reaps what should not be running: orphan bots (supervisor gone), orphan
supervisors (unit dead), duplicate instances of one persona (keeps the youngest), stale lock files,
audio tiles older than `--tile-age` hours, and failed units. Dry-run by default.

    python3 scripts/bot-gc.py                 # report
    python3 scripts/bot-gc.py --apply

FALSE POSITIVE THAT COST A LIVE BOT: judging a supervisor by "has no bot child" reaps it during
the few seconds between spawn and dial. Protect by unit, not by parentage:

    for each unit in `systemctl --user list-units --state=active`:
        MainPID = `systemctl --user show -p MainPID --value <unit>`
        protect MainPID and every process whose PPid is a protected pid

and remove lockfiles only when no bot and no supervisor is alive. Verified healthy output on a
one-bot host: `bot processes: 1 · supervisors: 1 · bridges: 1 · orphans 0 · duplicates 0`.

## Hot persona swap (no re-dial, no ghost)

Personality lives in the bundle, not in the call. `brain.listen` re-reads `persona.json` and
`corpus/` in place — system prompt, voice, hotwords, model, llm_url — triggered by SIGUSR1 or a
2 s mtime watcher on the bundle directory.

    bash scripts/persona-swap.sh chip.turkey --bot turkey

What the script does, and what each step protects against:

1. resolve the version directory, publish `persona.json` + `corpus/` into the LIVE workdir
   (`BOT_WORKDIR` from `/home/chrismok/bin/run-<bot>.sh`), keeping `.prev/` copies;
2. find the **python child** (`pgrep -P <MainPID> -f sip_bot.py`) and `kill -USR1` that — never
   `MainPID`, which is bash and dies on SIGUSR1;
3. wait for `persona reloaded` in `~/.jitsi_brain_<bot>.log`, then compare the child pid before
   and after. Same pid = the call survived.

Read the reload line, not the exit status:

    [brain.live] persona reloaded (SIGUSR1): name=Turkey model=dolphin-… corpus=18000 chars hotwords=turkey voice=am_onyx

Pitfalls:

- **The room may be empty.** With `BOT_STAY=1` the supervisor stays resident but the bot process
  exits after teardown, so there is nothing to signal. That is not a failure: the next dial publishes
  and reads the new bundle. The script reports this case explicitly instead of claiming a swap.
- **Publishing by persona name can match the parent.** `personality_tree.find('chip.turkey')`
  matched the `chip` directory and installed Chip with a cloud model. Publish from the explicit
  version path (`<PB_ROOT>/chip/versions/chip.turkey`) and read back `persona.json` — name, model,
  hotwords — before restarting anything.
- **Verify the swap in the room, not only in the log**: persona name and voice change on the next
  turn; SIP registration and `call state` must be untouched.
