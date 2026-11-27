# Meeting hold: a moderator bot keeps the room open

A bot that is a moderator can hold a Jitsi room open after the last human leaves; the admin panel
can end it. Anything less than moderator, and the hold stays "armed" and does nothing.

## State contract

`bot/meeting_hold.py` — one JSON file, read by both sides:

    ~/.jitsi_meeting_<bot>.json   {room, moderator, keepalive, hold_since, updated}

    keepalive   the panel's intent (on/off)
    moderator   observed, never asserted by the panel: set from Jicofo's role for this bot's leg
    holding     keepalive AND moderator — the only combination that keeps a room alive

Holding is deliberately the conjunction: an operator toggle alone must not keep an empty room burning.

## Who decides what

| actor | does |
|---|---|
| human moderator | grants the bot moderator in the Jitsi participants pane |
| sip_bot (every 10 s) | reads Jicofo roles for the room; writes `moderator`; honours `keepalive` |
| bot-status panel | flips `keepalive` via `POST /api/hold` (form: `bot`, `on`) |

The bot never grants itself anything. If the human revokes moderator, the next poll clears the flag and
the room closes on the normal grace timer.

## Behaviour

    holding           humans leave -> the leg stays, jicofo keeps the conference (indefinite)
    not holding       room empty for BOT_HOLD_GRACE (default 90 s) -> hang up, conference ends
    empty room, keepalive on, not moderator -> nothing happens; the panel reads "armed, needs moderator"

## Panel

    http://127.0.0.1:8096/           table of bots + hold state + one button
    POST /api/hold  bot=turkey&on=1  keep meeting open (needs moderator)
    POST /api/hold  bot=turkey&on=0  release; an empty room closes after the grace period

## Gotchas

- Jicofo reports the role per participant; look for a **non-human** member with role owner/moderator.
  Checking only human records finds the operator, not the bot, and the hold silently never arms.
- With `ENABLE_AUTH=0` the first arrival is OWNER, so a bot that joins after a human is a plain
  participant until someone grants it moderator explicitly.
- The grace timer exists so a bot that loses moderator does not sit alone in a room forever. A failed
  Jicofo poll must not read as "room empty": treat unknown as -1, not 0.
- **Moderator does not survive a bot restart.** The leg leaves and rejoins, and the human who is still
  in the room reclaims OWNER on the next conference join, so a restart silently disarms the hold while
  the state file still says `moderator: true` until the next poll. After any restart, either have the
  operator re-grant moderator, or restart into an empty room so the bot is the first arrival and takes
  OWNER itself. Never treat a stale `moderator: true` as evidence.
- **Presence polling kills itself on a sort of records.** Building the human list as
  `{id: record}` and then printing `sorted(cur.values())` raises
  `TypeError: '<' not supported between instances of 'dict' and 'dict'` — and it only triggers once a
  second person joins, because the thread dies on the transition. Sort a field
  (`sorted(r.get("label") or r.get("id") for r in cur.values())`), never the mapping's values.
