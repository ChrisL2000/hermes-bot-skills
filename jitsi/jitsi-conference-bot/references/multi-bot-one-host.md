# Running more than one voice bot on one host

Every bot used to be the only bot: the lock, the scratch audio, the brain log and the brain's HTTP
port were all hardcoded to one global path or number. The second bot on the same host then fails in
the most misleading way possible — a clean SIP `code=200`, an `INVITE` answered `200 OK`, and a
death two seconds later, which reads as a registrar problem rather than a filesystem one.

## The four things that must become per-instance

| resource | old (global) | per-instance |
|---|---|---|
| join lock | `/tmp/jitsi_sip_bot.lock` | `Path.home() / ".jitsi_sip_bot.lock"` (or `BOT_LOCK_FILE`) |
| audio scratch | `/tmp/jitsi_bot_work` | `Path.home() / ".jitsi_bot_work"` (or `BOT_WORKDIR`) |
| brain log | `/tmp/jitsi_brain_listener.log` | `Path.home() / ".jitsi_brain_listener.log"` (or `BOT_BRAIN_LOG`) |
| brain turn API | `127.0.0.1:8099` | `BRAIN_HTTP_PORT` per bot (8098, 8097, …) |

Read the failure signatures, because each one looks like something else:

- **`FATAL: another bot (sip_bot.py) is already running/joining`** with only one bot of your own
  visible is the global lock doing its job for the wrong user.
- **`shutil.rmtree(workdir)` → `PermissionError`** is the second user meeting the first user's
  scratch directory. The bot dies at teardown right after `state=5 (CONFIRMED)`, so the room briefly
  sees a participant appear and vanish.
- **`OSError: [Errno 98] Address already in use`** in the brain log is the turn API port. The SIP
  leg stays healthy and the bot is simply mute, with the only evidence buried in the brain child's
  log.

## SIP identity per bot

Bots sharing one registrar need one directory account each; sharing `bot` and varying only the
display name is fine for a single operator, not for a second user who must not reuse the password.

```
# on the FreeSWITCH host
/etc/freeswitch/directory/default/<user>.xml   # params/password + effective_caller_id_name
fs_cli -x reloadxml
fs_cli -x "sofia profile internal rescan"
```

The password does **not** belong in config.yaml. `sip_bot.py` reads it from `JITSI_SIP_SECRET` and
only falls back to a config key; a config-only password yields
`TypeError: in method 'new_AuthCredInfo', argument 5 of type 'pj::string const'` — the swig binding
rejecting `None`, which reads like a pjsua2 build problem. Export it from a `0600` file in the
service's environment:

```
export JITSI_SIP_SECRET="$(cat $HOME/.hermes/.sipsecret)"
```

## Staying in the room

`presence_enabled: false` for a bot whose job is to occupy the room: with presence polling on, the
supervisor logs `room is empty — stopping` and exits, so a bot started before the humans arrive is
gone by the time anyone speaks to it.

**`presence_enabled: false` is not enough — the supervisor has its own empty-room exit.**
`sip_supervisor.sh` re-queries the room after every call end and stops when it counts zero humans,
so a resident bot is dialled in, thrown out ~80 s later, and dialled in again. Gate that check on an
explicit flag (`BOT_STAY=1` in the launcher: log `room empty, staying resident`, sleep, retry)
rather than on the presence config, and verify by elapsed time — a resident bot's process should
still be the same PID minutes later.

**The symptom of the dial-in/leave loop is a bot that looks mute, not one that looks dead.** Every
captured segment is real signal but not speech: peak ~0.04, RMS ~0.06–0.08, zero-crossing rate
~0.18, dominant frequency in the low hundreds of Hz — codec comfort noise from a leg that has left
the conference. Whisper then returns nothing at all, with `vad_filter` off as well as on, which is
the tell that separates this from a deaf media path (dead inbound = digital zero, D6.0.2 peak
< 0.01). Confirm on the server side before touching STT: jigasi logs
`ChatRoomJabberImpl$MemberListener.left: <room>@muc.<domain>` for that leg while the SIP call still
reports CONFIRMED. Order of checks for "it says nothing": is the leg still a MUC member → are the
segments speech or noise → is a reply produced at all → is the reply spoken.

## Seeing what every bot is doing right now

Once two or more bots exist, the question stops being "is mine up" and becomes "which rooms have
bots, and are those legs real". Scrape nothing by hand: run one read-only status service and query it.

```
scripts/bot-status-server.py        # GET /status = JSON, GET / = self-refreshing HTML
~/.config/systemd/user/bot-status.service   # Type=simple, Restart=always
BOT_STATUS_PORT (8096), BOT_STATUS_LISTEN (127.0.0.1)
```

It merges three sources, and each one is needed:

| question | source | why not the others |
|---|---|---|
| which bots run, in which room, for how long | `ps -eo pid,etime,args`, matching `sip_bot.py converse <room> <persona>` | the process table is the only place the room is stated outright |
| is the SIP leg registered / what call state | `journalctl --user -u <persona>-bot.service` | `[register]` and `[call] state=` are printed by **sip_bot under systemd**, so they live in the journal, not in the brain log where every other line is |
| who is actually in the room | jicofo debug endpoint `…/conference/<room>@muc.<domain>` over ssh | the bot's own view of membership can be stale after a rejoin |

Rules that make it work:

- **`--output=cat -n 2500`, not the default tail.** The call-state line sits above thousands of
  pjsua2 `conference.c` lines; a 400-line window returns nothing and the field reads `None` while
  the leg is healthy.
- **A bot running as another OS user is invisible to `journalctl --user`.** That is not a bug to
  chase — fall back to process presence + jicofo membership, and mark the unknown field as unknown
  rather than guessing a state.
- **Count jigasi legs per room and flag the excess.** `legs - bots_in_that_room > 0` is a ghost leg
  (a dial-in that outlived its process) and is exactly the "bots are proliferating" symptom. One
  leg per bot is nominal.
- **Derive health, do not ask for it:** registered AND `state=5 (CONFIRMED)` → ok; otherwise fall
  back to "is a leg present in the room" and mark degraded when neither holds.
- Keep the service strictly read-only. A status view that can stop or restart a bot turns a typo
  into an outage; supervision already belongs to systemd and the dial supervisor.

## Process supervision as a normal user

A scoped user with no sudo still gets a durable service:

```
~/.config/systemd/user/<bot>.service      # Type=simple, Restart=always, Environment=HOME=/home/<user>
sudo loginctl enable-linger <user>        # survive logout / boot without a session
systemctl --user enable --now <bot>.service   # needs XDG_RUNTIME_DIR=/run/user/<uid> under su
```

Start it as `su -s /bin/bash <user> -c "export XDG_RUNTIME_DIR=/run/user/$(id -u <user>); systemctl --user restart <bot>"`.
`sudo -u <user>` prompts for a password even where `sudo` to root is NOPASSWD — the sudoers rule is
scoped to a target user, not to `-u` generally.

## Mirroring a Hermes install to another OS user

A copied install carries absolute paths in the launcher, the managed Python runtime and the venv
entry points, so copying is only half the job:

1. `cp -a` `hermes-agent`, `skills`, `plugins` and **`tools/`** (the managed Python lives there —
   miss it and every command fails with a path into the old home).
2. Rewrite every text file under the new home: `grep -rIl <old-home> | xargs sed -i s#<old>#<new>#g`.
3. Run `hermes pm repair` as the new user — a relocated install reports
   `no dependency environment is committed for this install` until it rebuilds one.
4. Strip the owner's accounts from the copied `config.yaml` (any key containing
   key/token/secret/password, plus discord/telegram/dashboard blocks) and give it its own
   `providers:` entries and model default.
5. A copied venv works after the same rewrite: prove it with an import of the heaviest dependency
   (`faster_whisper`, `pjsua2`), not with `--version`.

Scope the result deliberately: `BOT_FILE_ROOTS=$HOME` for the bot's file tools, no sudoers entry, no
`docker` group membership (docker is root-equivalent), and the bot's own `HOME` so every default
path above resolves inside the user's directory.
