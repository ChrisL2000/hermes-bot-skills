# Bot lifecycle: teardown, ghosts, and garbage collection

A voice bot has three independent lifecycles that fail separately: the systemd unit, the SIP leg, and
the MUC occupant. Treating them as one is what produces "there are three Turkeys in the room" when
only one process is running.

## Teardown must send BYE

Default systemd stop is SIGTERM to the main process, which kills pjsua before it can hang up.
FreeSWITCH then holds an orphaned bridge and Jigasi keeps the MUC presence: a ghost occupant that no
restart of Jigasi can remove (the entry lives in Prosody, not in the SIP stack).

    [Service]
    KillSignal=SIGINT
    TimeoutStopSec=25

Roughly one in three direct SIGTERM stops leaves a ghost; with SIGINT plus a 25 s window, none do.

## Diagnose ghosts vs real duplicates

    pgrep -af "sip_bot.py converse"                      # what actually runs
    docker exec <jicofo> curl -s localhost:8888/debug/conference/<room>@muc.meet.jitsi

The jicofo payload gives `stats_id` per member. Three entries with the same `stats_id` and one
process is presence debris. Three entries with different `stats_id` is a real duplicate or a second
bot. Clear debris only with a Prosody restart, and only when the room has no humans.

## Ghost janitor

A timer that compares legs to bots per room and restarts Prosody when `legs > bots` **and** the room
contains no non-jigasi occupant, then re-dials the bot. Two rules keep it from being worse than the
problem:

1. Never act while a human is present — presence noise inside a live call looks like a ghost too.
2. Re-dial after clearing, otherwise the room is empty and the bot waits for presence that may never
   return.

## Dead process collector

Sweep for: bots whose supervisor is gone, supervisors whose unit is dead, duplicate instances of one
persona (keep the youngest), lock files held by no PID, audio tiles older than N hours, failed units.

PITFALL, and it cost a live bot: **do not derive liveness from process parentage.** A supervisor that
has just spawned a dialing bot has no child for a few seconds and looks exactly like an orphan;
reaping it kills a healthy bot. Protect every PID reported by
`systemctl --user show -p MainPID --value <unit>` for active units, plus their children, and require
the unit to be inactive/dead before calling a supervisor an orphan.

Second rule from the same incident: remove locks only when no bot and no supervisor is alive. A lock
file that looks unheld can belong to a unit that is between restarts.

Run dry-run by default, `--apply` from the timer, and log what was killed with the PID and unit.

## Publishing a persona bundle: verify identity, not the call

`personality_tree.find("chip.turkey")` matches the `chip` parent, not the `chip.turkey` version
directory, and publishes that instead — the bot comes up with the wrong name and the wrong model,
looking like a config bug. When the target is a version, pass the explicit path
(`<pb_root>/<persona>/versions/<persona>.<version>`).

Always read back what landed before restarting the unit:

    python3 -c "import json;d=json.load(open('personas/<bot>/persona.json'));print(d['name'],d['model'],d.get('hotwords'))"

And after the restart, confirm all four from the log, not from the unit state:
corpus size, model name, llm endpoint, SIP registration code 200.
