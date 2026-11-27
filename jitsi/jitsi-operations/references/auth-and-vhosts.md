# Auth mode, vhosts and conf.d overrides

What each switch really does on this stack, and the failure each one caused when it was wrong.
Verify with the commands here before restarting anything people are using.

## The vhosts that matter

| vhost | auth | who uses it |
|---|---|---|
| `meet.jitsi` | `internal_hashed` (or token when `AUTH_TYPE=jwt`) | browsers/hosts, jigasi's authenticated seat, jicofo/jvb service accounts |
| `guest.meet.jitsi` | `jitsi-anonymous` | anonymous guests **and jigasi's MUC join** |
| `auth.meet.jitsi` | `internal_hashed` | service accounts only (focus, jibri, jigasi, jvb) |
| `hidden.meet.jitsi` | `jitsi-anonymous` (custom) | the text bridge, so the roster can hide it |

## `guest.meet.jitsi` disappears with auth off

The rendered config is built from the image template, and the guest vhost is conditional on
`ENABLE_AUTH`. Turn auth off and the vhost is simply absent:

    jigasi SEVERE  StreamErrorException: host-unknown
                   "This server does not serve guest.meet.jitsi"
    then           JvbConference.registrationStateChanged: XMPP CONNECTION FAILED
    caller sees    SIP call answered, ACK, then Q.850 cause=16 NORMAL_CLEARING ~40 s later, every time

Restore it as its own file so it survives image re-renders:

```bash
sudo tee /root/.jitsi-meet-cfg/prosody/config/conf.d/97-guest.cfg.lua >/dev/null <<'LUA'
VirtualHost "guest.meet.jitsi"
    authentication = "jitsi-anonymous"
    modules_enabled = { "smacks" }
    c2s_require_encryption = true
LUA
sudo docker restart jitsi-migrate-11248-prosody-1   # reload does NOT add vhosts
# verification is the jigasi log, not the config file:
sudo docker logs --since 60s jitsi-migrate-11248-jigasi-1 2>&1 | grep -c host-unknown   # want 0
```

## `ENABLE_AUTH=1` with no accounts is a lockout

With auth on, room creation requires an authenticated moderator. If the accounts tree holds only
`focus`, `jibri`, `jigasi`, `jvb`, then nobody — operator or bot — can create a room, and the UI
shows "Waiting for a moderator… If you'd like to become a moderator please log-in" with no
credential to use. Check first:

```bash
sudo docker exec -u prosody jitsi-migrate-11248-prosody-1 \
  ls /config/data/auth%2emeet%2ejitsi/accounts/
```

Modes, and what they cost:

| `.env` | who can create a room | humans | SIP bot |
|---|---|---|---|
| `ENABLE_AUTH=0` | anyone | join with no login | works (needs 97-guest) |
| `ENABLE_AUTH=1`, `AUTH_TYPE=internal` | only a password login | must know an account | works |
| `ENABLE_AUTH=1`, `AUTH_TYPE=jwt` | only a token client | need a link with `?jwt=` | needs the guest vhost |

A JWT join verifies end to end in two steps: mint with `POST /tokens/jitsi` from
`uss-auth-services` (`aud` must equal `JWT_APP_ID`), then read the role jicofo reports for the room —
`OWNER` means the token was honoured. A **tokenless** join to a new room must answer "Waiting for a
moderator"; if it does not, the gate is not in force.

## conf.d overrides

- `jitsi-meet.cfg.lua` is rendered from the image on every start. Editing it inside the container
  works until the next restart, then silently reverts — keep every override in its own file.
- Extra files are copied into `/run/prosody/config/conf.d/` at start and load after the rendered
  file, which is what makes them authoritative. Grep the `/run` copy for the value, never `/config`.
- A **new VirtualHost, or a changed `Component` block, needs a Prosody restart**. `prosodyctl reload`
  prints "Module reloaded on 1 host" and clients still get `host-unknown`.
- After the restart, restart jvb then jicofo (ordered restart rule in SKILL.md) and confirm the
  container is `Up`, not `Restarting`.

Override set on dobbscloudeast (2026-11-26):

    97-guest.cfg.lua        guest.meet.jitsi back for jigasi/guests
    98-open-rooms.cfg.lua   muc.meet.jitsi restrict_room_creation = false
    99-hidden.cfg.lua       hidden.meet.jitsi for the text bridge
    zz-uss-admin.cfg.lua    identity plane (inert on token vhosts)

## hiddenDomain and the invisible text bot

`config.hiddenDomain` hides participants whose JID domain matches — the supported way to keep a text
bot in a room without a second visible occupant. Three traps:

- `XMPP_HIDDEN_DOMAIN` in `.env` renders ONLY when `ENABLE_RECORDING` or `ENABLE_TRANSCRIPTIONS` is
  on; with both off the key never reaches `config.js`.
- Set it in the served `custom-config.js` instead (`config.hiddenDomain = "hidden.meet.jitsi";`),
  which loads after `config.js`. `/run/web/config` is tmpfs, so re-apply after any web recreate.
- The client must actually connect on that vhost (`<open to="hidden.meet.jitsi"/>` + SASL ANONYMOUS) —
  a JID from another domain is not hidden. SASL PLAIN over the websocket is refused (Prosody treats
  it as unencrypted), so a hidden identity cannot authenticate with a password.

## Operating hygiene that cost time

- `pgrep -f "<pattern>"` matches the shell command typing it, and `pkill -f` will kill your own
  session. Resolve PIDs from `ps -eo pid,args | grep "[p]attern"`, and never signal a PID you have not
  printed.
- `systemctl --user show -p MainPID` on a bot unit returns the **supervisor shell**, not the bot. A
  signal aimed there (SIGUSR1/SIGTERM) takes the whole tree down; send it to the child resolved from
  `ps`.
