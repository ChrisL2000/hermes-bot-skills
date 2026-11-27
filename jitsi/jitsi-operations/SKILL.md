---
name: jitsi-operations
description: "Operate the meet.dobbscloud.com Jitsi server on dobbscloudeast: host login, conference cap, Prosody plugins, front-door welcome page and meeting backgrounds, safe restarts."
version: 1.5.1
author: chrismok, Claude Code
license: MIT
platforms: [linux]
metadata:
  hermes:
    tags: [jitsi, prosody, jicofo, docker-jitsi-meet, operations, meet.dobbscloud.com]
---

# Jitsi operations: meet.dobbscloud.com

## When to Use

Use when you need to change, check or troubleshoot how the live Jitsi server on
dobbscloudeast behaves for users: who may start meetings, how many meetings may
run at once, host accounts, the "server full" message, Prosody custom plugins,
the front-door welcome page, or the admin plane that renders `config.js`. For the
SIP/Jigasi voice path see `hermes-integration-sip-jitsi`; for the CA, mTLS console
and certificate lifecycle see `jitsi-identity-admin-plane`.

## Change control (standing)

**No service change on this estate without explicit approval in the current session.** Read-only
inspection is always fine; container restarts, `.env` edits, `conf.d` edits, `compose up` and
persona/bot restarts need a yes first. Three outages in one day came from a change made to fix
something else — the rule exists because the blast radius is every meeting on the host.

Before touching the stack, state the current known-good state and how you will verify the change.
The frozen snapshot for this host lives on zeppo at `~/notes/jitsi-best-known-*.md` (config table,
file hashes, verification output, restore order).

## Auth and vhost invariants (check these before any restart)

- **`guest.meet.jitsi` must exist or SIP bots break.** The image template only emits that vhost when
  `ENABLE_AUTH=1`; with auth off, jigasi logs `host-unknown: This server does not serve
guest.meet.jitsi` and every inbound call clears with `Q.850 cause=16 NORMAL_CLEARING` roughly 40 s
  after the ACK. Symptom looks like "the bot keeps disconnecting", not like an auth problem.
- **`ENABLE_AUTH=1` with no human account is a lockout.** Nobody can create a room, so every join
  reads "Waiting for a moderator… If you'd like to become a moderator please log-in", and there is
  no credential to log in with. Check the live accounts tree before choosing this mode.
- **Overrides belong in their own `conf.d` file, never in `jitsi-meet.cfg.lua`.** Only extra files are
  copied into `/run/prosody/config/conf.d/`; the main file is re-rendered from the image on every
  container start and discards edits. A direct edit appears to work until the next restart.
- **A new `VirtualHost` needs a Prosody restart.** `prosodyctl reload` does not add hosts; the client
  keeps getting `host-unknown` and it looks like a config syntax problem.
- **`hiddenDomain` only renders when recording/transcription is enabled** (`XMPP_HIDDEN_DOMAIN` is
  inside that conditional). Set it in the served `custom-config.js` instead, and re-apply after any
  web recreate because `/run/web/config` is tmpfs.

Detail, commands and the reasoning for each: `references/auth-and-vhosts.md`.

## Inventory

| Item | Value |
|---|---|
| Host | dobbscloudeast (tailnet 100.83.185.118), Ubuntu 22.04, key ssh as chrismok |
| Public URL | https://meet.dobbscloud.com (Cloudflare proxied) |
| Compose dir | `~/jitsi-migrate-11248` (`docker-compose.yml` + `jigasi-host.yml`), images `stable-11248` |
| Config volume | `/root/.jitsi-meet-cfg` - stack MUST be run with sudo (`CONFIG=~` -> `/root`) |
| Containers | `jitsi-migrate-11248-{web,prosody,jicofo,jvb,jigasi}-1` |
| XMPP domains | `meet.jitsi` (hosts), `guest.meet.jitsi` (anonymous), main MUC `muc.meet.jitsi`, focus `focus.meet.jitsi` |

Compose command (always both files, always sudo, only the service you change):

```bash
cd ~/jitsi-migrate-11248
sudo docker compose -f docker-compose.yml -f jigasi-host.yml up -d --no-deps prosody
```

## Policy currently in force (2026-11-23)

1. **Room creation: currently OPEN (`ENABLE_AUTH=0`).** Open rooms keep the site usable while no
   human moderator account exists; auth-on modes lock everyone out until an account or a token link
exists (see `references/auth-and-vhosts.md` for the mode table and the lockout mechanism). The
   JWT-token detail below is the *auth-on* design and remains valid when auth is re-enabled — the
   rollback is `AUTH_TYPE=internal` in `.env` plus a prosody+jicofo recreate. Guests still join
   anonymously on `guest.meet.jitsi`; only a token/moderator-class client can create a
   room. There are no Jitsi moderator roles beyond this (deliberate).

   PROGRAMMATIC ROOM CREATION IS NOT AVAILABLE the obvious ways. Verified constraints:
   a guest XMPP client that sends MUC presence to a non-existent room gets
   `not-allowed: Room creation is restricted`, and the `ops@meet.jitsi` moderator seat
   (which holds owner affiliation on live rooms and can kick/rename) simply times out
   joining a room that does not exist yet. So a room is born only when an authenticated
   moderator-class client actually joins it — either a browser signed in as a
   `meet.jitsi` account, or a client presenting a moderator JWT (which requires enabling
   `AUTH_TYPE=jwt` first). Any "germinate a room from the backend" design must either
   impersonate such a client or route through a human/moderator join; it cannot be done
   with the guest path plus the control module.

   TOKEN AUTH (`AUTH_TYPE=jwt`) — what actually changes, measured on this stack:
   - `.env` gains `AUTH_TYPE=jwt`, `JWT_APP_ID`, `JWT_APP_SECRET`,
     `JWT_ACCEPTED_ISSUERS`/`JWT_ACCEPTED_AUDIENCES`, `JWT_ENABLE_DOMAIN_VERIFICATION=0`;
     then `up -d prosody jicofo web`. Guests keep working (`ENABLE_GUESTS=1` +
     anonymous SASL on `guest.meet.jitsi` still succeeds), so browsers are unaffected.
   - It KILLS the password-based c2s seat: `ops@meet.jitsi` no longer authenticates on
     5222. Port moderation to a token client on XMPP-WebSocket before flipping, and
     expect a moderation gap until the control plane is repointed.
   - Prosody assigns JWT sessions a RANDOM UUID JID (`<uuid>@meet.jitsi/…`), so adding a
     named identity such as `provisioner@meet.jitsi` to the `admins` list has NO effect —
     that JID never exists as a session. The token's `sub` claim does not become the
     username.
   - `restrict_room_creation = true` therefore still refuses the token client, and
     Jicofo has no create-conference endpoint (`POST /debug/conference/<room>` returns
     `[]`; `/debug/conferences` stays empty). The documented remaining path is Prosody's
     `token_affiliation` module driving owner affiliation from the JWT
     `context.user.affiliation` claim; relaxing `restrict_room_creation` on the MUC
     component is the blunt alternative. Neither is verified here yet — do not claim room
     germination works until a JWT client creates a room and it appears in
     `/debug/conferences`.
   - Mint tokens in `universal-services-sandbox` (`POST /tokens/jitsi {room,name,
     moderator,ttl,sub}`), not from the bot: the HMAC secret stays in the service's
     `.env` and the bot only ever holds a short-lived token.
   - A token client that DOES work today (verified: authenticates and binds, joins an
     existing room, cannot create one): connect
     `wss://meet.dobbscloud.com/xmpp-websocket?token=<jwt>` with subprotocol `xmpp` and
     `Host: meet.dobbscloud.com`, send framing `<open to="meet.jitsi"/>`, then
     `<auth mechanism="ANONYMOUS">` with any base64 payload (the token in the URL is the
     credential), `<open/>` again, bind, then ordinary MUC presence/iq-admin stanzas on
     `muc.meet.jitsi`. Working reference implementation: zeppo
     `~/src/webrtc-spike/ws_seat.py` (`roster`/`kick`/`subject` verbs). This is the
     path to repoint moderation to before/after the flip — a password c2s seat cannot
     survive `AUTH_TYPE=jwt`.
   - `zz-uss-admin.cfg.lua` in `conf.d` (appends a named identity to `admins`) is
     installed on this host and is INERT for exactly the random-UUID reason above;
     delete it rather than trusting it.
2. **Host login lasts 24 h per browser.** Jicofo `authentication-lifetime = 24 hours`,
   `enable-auto-login = true` (env `JICOFO_AUTH_LIFETIME`, left at default by choice).
3. **At most 3 concurrent meetings.**
   - Hard cap: `.env` `XMPP_MUC_CONFIGURATION=muc_max_rooms = 3` -> Prosody's native
     `muc_max_rooms` on `muc.meet.jitsi`. On its own this drops the 4th room silently
     (Jicofo join `InterruptedException`, room expires after ~15 s, client hangs).
   - Readable refusal: custom plugin `mod_muc_room_cap` (this skill, `prosody/`),
     loaded by `.env` `XMPP_MODULES=muc_room_cap`. Breakout and lobby rooms live on
     other MUCs and do not count.

## Prosody gotchas (stable-11248)

- BAD LUA IN `conf.d` TAKES THE WHOLE SITE DOWN. A syntax or runtime error in any
  `conf.d/*.cfg.lua` aborts config load, prosody restarts in a loop and every page is a
  Cloudflare 502. The specific trap: `admins` is a plain ARRAY, so
  `admins = admins + {"x@meet.jitsi"}` raises "attempt to perform arithmetic on a table
  value". Append with `table.insert(admins, "x@meet.jitsi")` (and guard with
  `if type(admins) == "table"`), then confirm the container is `Up` not
  `Restarting` and that the site answers 200 before closing.
- Write such a file LOCALLY and `scp` it. Piping a heredoc through `ssh '...'` mangles
  lines containing `+`, `--` or backticks (the remote shell executes them), so a Lua
  comment can silently become a shell error and the file is never written.
- Custom `conf.d` files load after `jitsi-meet.cfg.lua` when named `zz-*`, which is the
  only reliable way to append to what the entrypoint rendered.

- The live config is rendered at container start into **`/run/prosody/config/`**
  inside the container. The copy under `/root/.jitsi-meet-cfg/prosody/config/conf.d`
  is stale (Nov 1) - never verify settings there. It can contradict the live file
  outright: a stale copy reading `authentication = "internal_hashed"` while the running
  vhost is `"token"` is expected, so quoting the `/config` copy gives the wrong answer
  about which auth mode is in force (and about whether a password reset is usable).
- `prosodyctl` needs `--config /run/prosody/config/prosody.cfg.lua`.
- Custom plugins go in `/root/.jitsi-meet-cfg/prosody/prosody-plugins-custom/`
  (first entry in `plugin_paths`). `mod_jitsi_admin_api.lua` there is legacy
  (unauthenticated, slated for retirement) - don't extend it.
- `mod_http error Not listening on any ports` at start is a harmless ordering
  message; the next line activates :5280.
- `[register-setup] ... Error: User exists` at start is normal.
- **A Prosody restart can LOCK EVERYONE OUT, not just drop calls.** `muc.meet.jitsi` uses
  `storage = "memory"`, so every room dies with the process. If `restrict_room_creation = true` and no
  human moderator exists, nothing can recreate a room: browsers and jigasi both get
  `XMPPError: not-allowed - [Room creation is restricted]`, and the bot's SIP leg dies with
  `lastStatus=486`. Check both facts BEFORE restarting prosody on a deployment people use — and read the
  LIVE accounts tree for the moderator check (`/var/lib/prosody/data/...` or `storage/prosody/data/...`),
  never the stale `/config/data` copy, or you will conclude "no accounts" and relax creation on a site
  that already had a working moderator.

  Escape hatch — relax creation on the main MUC only, in a **separate** `conf.d` file (back up the
  existing one first). Do NOT edit `jitsi-meet.cfg.lua`: it is re-rendered from the image at every
  container start, so a `sed -i` there is silently reverted by the next restart (observed: the value
  read back as `true` after a restart that appeared to succeed):

```bash
# write it locally and scp/tee it — piping a heredoc through ssh mangles Lua
sudo tee /root/.jitsi-meet-cfg/prosody/config/conf.d/98-open-rooms.cfg.lua >/dev/null <<'LUA'
Component "muc.meet.jitsi" "muc"
    restrict_room_creation = false
LUA
# a new file is copied, but Prosody still needs a restart to load the module config:
sudo docker restart jitsi-migrate-11248-prosody-1 && sleep 15
sudo docker restart jitsi-migrate-11248-jvb-1 && sleep 10
sudo docker restart jitsi-migrate-11248-jicofo-1 && sleep 15
sudo docker exec jitsi-migrate-11248-prosody-1 \
  grep -c "restrict_room_creation = false" /run/prosody/config/conf.d/98-open-rooms.cfg.lua
curl -s -o /dev/null -w '%{http_code}\n' https://meet.dobbscloud.com/
```

  Widen the trigger to the whole stack only when the deployment has an account to create rooms with;
  this is a security posture change, so put the choice to the operator rather than doing it silently.
- **`docker exec` into the prosody container is not root.** `sed -i`/`cp` under `/config/conf.d` fails
  with `Permission denied` creating its temp file while `id` inside looks fine, because the exec defaults
  to the image's service user. Use `docker exec -u root` for anything that writes config.
- Recreating Prosody drops every conference. JVB and Jigasi DO reconnect on their own, but
  **Jicofo does not**: it keeps its cached bridge JID and every health check then fails with
  `JvbDoctor$HealthCheckTask: Unexpected error returned by the bridge` every 10 s, while
  `BridgeSelector` still lists the bridge. Symptom for the user is a join that never completes
  and no error dialog; `/debug/conference/<room>@muc.meet.jitsi` reports no members. Restart the
  containers in this order and verify before telling anyone the site is back:

    docker restart jitsi-migrate-11248-prosody-1   # wait for XMPP to listen
    docker restart jitsi-migrate-11248-jvb-1       # re-registers with prosody
    docker restart jitsi-migrate-11248-jicofo-1    # re-discovers the bridge

    # success = 0 in the first command, "Added new videobridge" in the second
    docker logs --since 25s jitsi-migrate-11248-jicofo-1 2>&1 | grep -c "Unexpected error returned by the bridge"
    docker logs --since 60s jitsi-migrate-11248-jicofo-1 2>&1 | grep "Added new videobridge"

  Restarting JVB alone is NOT enough — it reconnects to Prosody correctly and the health checks
  keep failing, because the stale record lives in Jicofo.
- A plugin change does NOT need a restart:

```bash
for h in meet.jitsi guest.meet.jitsi; do
  sudo docker exec jitsi-migrate-11248-prosody-1 prosodyctl \
    --config /run/prosody/config/prosody.cfg.lua shell module reload muc_room_cap $h
done
```

## mod_muc_room_cap

Hooks `pre-iq/host` on each login VirtualHost and inspects the client's
conference request to `focus.meet.jitsi`. If the room does not exist yet and
`muc.meet.jitsi` already has `muc_max_rooms` live rooms (Jicofo health-check
rooms excluded), it answers with a `<reservation-error error-code="503">` plus
text. The jitsi-meet client turns that into a dialog:

> **Reservation system error** - Error code: 503, message: The server is full. Please finger bob later...

- Joining an existing room is never blocked.
- Guests trying to start a new room on a full server get "full" before the
  host-login prompt.
- Inbound Jigasi SIP calls to a new room are refused the same way.
- The limit comes from `muc_max_rooms` - change only that number.
- Message: `room_cap_message` option or the default string in the module.

Install / update:

```bash
scp prosody/mod_muc_room_cap.lua chrismok@100.83.185.118:/tmp/
ssh chrismok@100.83.185.118 'sudo install -m 644 -o root -g root /tmp/mod_muc_room_cap.lua \
  /root/.jitsi-meet-cfg/prosody/prosody-plugins-custom/ && rm /tmp/mod_muc_room_cap.lua'
# first install: add XMPP_MODULES=muc_room_cap to .env (back it up) and recreate prosody;
# later updates: module reload (above)
```

Dialog title: still Jitsi's built-in "Reservation system error". English strings
are compiled into `app.bundle.min.js`, so the only clean override is dynamic
branding (`config.dynamicBrandingUrl` -> JSON with `"labels": {"en": "<url>"}`,
label file `{"dialog": {"reservationError": "...", "reservationErrorMsg": "{{msg}}"}}`).
`config.js` is owned by the admin plane (`jitsi-admin-apply` allow-list), so this
must be added there as a new revision - not by hand, and **never by restarting
the web container** (its startup script reissues the Let's Encrypt certificate).

## mod_roominfo (meeting title + display names)

Read-only Prosody module exposing what Jicofo cannot: the MUC **subject** (meeting
title) and occupant **nicknames**.

    GET http://prosody:5280/roominfo/<room>        (Host: meet.jitsi)
    -> {"room","subject","name","occupants":[{nick,jid,real_jid,role,affiliation,is_bot}],"occupant_count"}
    -> {"error":"no such room"} (404) when the room is not live

Source is `prosody/mod_roominfo.lua` in this skill. Install:

```bash
scp prosody/mod_roominfo.lua chrismok@100.83.185.118:/tmp/
ssh chrismok@100.83.185.118 'sudo install -m 644 -o root -g root /tmp/mod_roominfo.lua \
  /root/.jitsi-meet-cfg/prosody/prosody-plugins-custom/ && rm /tmp/mod_roominfo.lua'
# .env (backup first): GLOBAL_MODULES=jitsi_admin_api,roominfo   <- GLOBAL, not XMPP_MODULES
cd ~/jitsi-migrate-11248 && sudo docker compose -f docker-compose.yml -f jigasi-host.yml \
  up -d --force-recreate --no-deps prosody
```

PITFALLS, each cost a round trip:
- Route syntax: Prosody's http provider owns the prefix. Use
  `default_path = "roominfo"` + `route = {["GET /*"] = handler}`. A route key like
  `["roominfo/*"]` registers under `/roominfo/roominfo/*` and the request 404s
  while the log still says "Serving 'roominfo' at …/roominfo".
- Replacing the .lua file alone does NOT take effect: `compose up -d` prints
  `Container … Running` and keeps the old module in memory. You must
  `--force-recreate` (or reload the module) for a code change.
- This is a GLOBAL module (`GLOBAL_MODULES` in `.env`), not an XMPP_MODULES one;
  adding it changes the env hash, so prosody is recreated. **A prosody recreate
  ends every live conference and drops all clients** — schedule it, then have
  humans re-open the room.
- Verify from a container on the meet.jitsi network with the host header, since
  5280 is container-local and the module is served per http-host:

```bash
sudo docker exec jitsi-migrate-11248-web-1 \
  curl -s -H "Host: meet.jitsi" http://prosody:5280/roominfo/<room>
```

`subject: null` is normal when nobody renamed the meeting — it is not an error.

## Web access log: real client IPs behind Cloudflare

meet.dobbscloud.com is Cloudflare-proxied, so `$remote_addr` in the web container's
access log is the EDGE address (104.x, 172.68-71.x, 162.158.x, 173.245.x), never the
participant. Add the CF header to the log format:

```bash
sudo docker exec -i jitsi-migrate-11248-web-1 sh -s <<'EOS'
F=/run/web/config/nginx/nginx.conf
cp "$F" "$F.bak-cf-$(date +%Y%m%d-%H%M%S)"
grep -q http_cf_connecting_ip "$F" || sed -i "s|\"\$http_user_agent\"';|\"\$http_user_agent\" cf=\$http_cf_connecting_ip';|" "$F"
nginx -c /run/web/config/nginx/nginx.conf -t
nginx -c /run/web/config/nginx/nginx.conf -s reload
EOS
```

Lines then end with `… "Mozilla/5.0…" cf=68.162.40.50` — correlate a participant by
matching `/xmpp-websocket?room=<room>` requests in time (evidence, not a binding).

PERSISTENCE CAVEAT: `/run/web/config/nginx/nginx.conf` is REGENERATED from
`s6-web-config-override.sh` at container start, so this edit survives reloads but is
lost on the next web recreate. Re-apply it after any web recreate; making it permanent
means editing the generator, which also reissues the Let's Encrypt certificate when
run — do not run that script casually.

## Front door (welcome page) - v0.1 live 2026-11-23

SubGenius/Dada collage welcome page. Build kit in `frontdoor/` (README there);
working copy with source images on zeppo `~/jitsi/frontdoor`.

- Hook: `index.html` SSI-includes `plugin.head.html` on every page. nginx
  `nginx-custom/frontdoor.conf` maps `= /plugin.head.html` and `^~ /frontdoor/` to
  `/config/frontdoor/` (host `/root/.jitsi-meet-cfg/web/frontdoor/`). All CSS/JS is
  scoped to `#welcome_page`, except for the stage backdrop rule (see below).
- stable-11248 paints the header image on `#welcome_page .header` itself;
  `.header-image` is an empty 0-height div.
- Deploy without restart: install files on the host, write the conf to BOTH
  `/root/.jitsi-meet-cfg/web/nginx-custom/` and the live tmpfs copy
  `/run/web/config/nginx-custom/` (`docker exec -i ... sh -c 'cat > ...'`), then
  `nginx -c /run/web/config/nginx/nginx.conf -t` and `-s reload`.
- Preview safely: `node frontdoor/preview.mjs shots/x` injects `site/` into the live page
  in headless Chrome (playwright's cached chrome-headless-shell) - no server change.
- New image version = new file name (Cloudflare caches by URL); rerun `make_credits.py`.
- Licensing: collage CC BY-NC-SA 2.0 from PD / CC0 / CC BY / CC BY-NC-SA 2.0 only. Never
  add CC BY-SA pieces (incompatible with NC-SA). The pipe head is the public-domain 1950s
  precursor clip art; keep the "Bob" trademark + not-affiliated line in the footer.
- Rollback: remove `frontdoor.conf` (host + /run copy) and reload nginx.

### Meeting backgrounds - v0.3 live 2026-11-23 (15 images)

There are fifteen images, `frontdoor/site/bg-v0.3/bg-1..15.jpg` (2880x1620), built by `backgrounds.py`.
They are served from `/config/frontdoor/bg-v0.3/`; `bg-v0.2/` stays on the server for rollback.

- **Stage**: `plugin.head.html` picks one of the 15 at random per page load and sets `--fd-stage`.
  `#largeVideoContainer` paints it under a 58% ink overlay. The rule needs `!important` because
  LargeVideo sets `background` inline from `interfaceConfig.DEFAULT_BACKGROUND`. This is
  the only meeting-page rule, and config.js and dynamic branding are not involved. The pre-join screen covers
  the stage, so the backdrop shows once you are in the meeting.
- **Virtual backgrounds**: a regex location in `frontdoor.conf` maps
  `/images/virtual-background/background-[1-7].jpg` (the names hard-coded in
  app.bundle) to `bg-v0.3/bg-N.jpg`. The picker has only 7 stock slots, so 8-15 appear on the stage only. nginx-custom is included at meet.conf line 32,
  before the `/images/` regex, so it wins. Check that the origin serves the new files with
  `curl --resolve meet.dobbscloud.com:443:100.83.185.118`.
- Cloudflare and browsers cache those fixed URLs for up to 4 hours (`max-age=14400`), so a change
  takes up to 4 hours to show. Don't fetch them through Cloudflare just before a change, because
  that refills the cache with the stock images. The stage URLs are versioned, so bump `bg-vX`.
- Backups of each replaced version are in `/config/frontdoor/backup-v0.*`. To roll back the backgrounds, put
  that `frontdoor.conf` and `plugin.head.html` back, write the conf to the /run copy too, and reload.

## Video playback research (spec only, 2026-11-23)

There are two ways to play video into meetings: Share video for files, and a renderer bot for live streams. Hosting options
for transcoding are also covered. All of it lives in the `hermes-integration-sip-jitsi` skill under
`references/video-playback/` (resume point `hermes-sip-integration-video_playback`). Key server-side facts:
- Non-YouTube Share-video URLs need their exact hostname in `sharedVideoAllowedURLDomains`. That setting is owned by the
  admin plane; never hand-edit config.js. Without it, receivers get a confirmation dialog.
- Each participant's browser fetches shared video directly, not through JVB, so serve MP4 (H.264/AAC, faststart) from an https host
  everyone can reach. Prefer a grey-cloud hostname over the Cloudflare-proxied site.

## Live state snapshot (audited 2026-11-23)

- Five core containers, all `ghcr.io/jitsi/*:stable-11248`: web (up since 2026-11-08,
  restart count 0), prosody (restarted 2026-11-23 13:17 for the room-cap work),
  jicofo, jvb, jigasi (host network).
- Jicofo `/debug/conferences` is the live-room source of truth; 2 rooms were running
  at audit time.
- `muc_max_rooms = 3` renders at `/run/prosody/config/conf.d/jitsi-meet.cfg.lua:174`;
  `muc_room_cap` is loaded on `meet.jitsi` and `guest.meet.jitsi` (same file, lines
  77 and 109). Refusal proof in the log:
  `muc_room_cap info Refusing new conference <room>@muc.meet.jitsi: 3/3 rooms live`.
- Jicofo `authentication-lifetime = 24 hours` in `/config/jicofo.conf`.
- Disk 72% (53G/79G), 11G of it `/var/lib/docker`. A host reboot is pending with 13
  upgradable packages, including docker-ce 29.9.2 -> 29.10.0.
- Accounts live in `storage/prosody/data/meet%2ejitsi/accounts/`. The older
  `prosody/config/data/.../accounts/` tree is a stale Nov-1 copy that DIFFERS
  (it lacks `atem`); editing it has no effect. Keep `storage/`, archive the other.

## Identity, CA and admin plane (live since 2026-11-22)

These are no longer "the console we'll build later" — they are running and they change
how the site is administered. Full operational detail is in the
`jitsi-identity-admin-plane` skill; the operator-visible facts:

- Admin console is mTLS-only: `tailscale serve` TCP 8444 -> `identity-proxy` on
  `127.0.0.1:8443`. No client cert gives 400; wrong issuer/CN or a banned name gives 403.
  Reach it as https://dobbscloudeast.tail687326.ts.net:8444.
- The console container has no host port, runs uid 10010 with `cap_drop: ALL`, and lives
  only on the `--internal` `jitsi-identity` network. Do not re-attach it to `meet.jitsi`.
- Certificates come from `meet-step-ca` (smallstep 0.30.2), chained to the
  "fsck Test Root CA" on zeppo. `/api/v1/certs` is retired (410); enrol through the
  `admin-console` provisioner.
- Site settings go through the admin plane, never through the old Prosody knob API:
  console -> `/srv/jitsi-admin/staging/web/request.json` -> root applier
  `/usr/local/sbin/jitsi-admin-apply` -> `custom-config.js` + `config.js` regenerated
  inside the running web container. `jitsi-admin-apply.path` and
  `jitsi-admin-report.timer` are enabled and active.
  `cat /srv/jitsi-admin/status/live.json` shows drift fingerprints;
  `/srv/jitsi-admin/apply.log` is the revision log.
- Because Cloudflare still edge-caches `config.js` (max-age 14400), an applied revision
  can take up to 4 h to reach browsers until a CF Cache Rule bypasses
  `/config.js` and `/interface_config.js`.

## Known open items on this host (2026-11-23 audit)

1. `~/jitsi-migrate-11248/.env` holds `LETSENCRYPT_CF_TOKEN` plus every container password.
   FIXED 2026-11-23: mode is now `0600` (was `0644`). The Cloudflare token was left
   un-rotated by user decision. Keep it 0600 after any edit that recreates the file.
2. `GLOBAL_MODULES=jitsi_admin_api` still loads the legacy unauthenticated knob module
   (`prosody-plugins-custom/mod_jitsi_admin_api.lua`). It is currently unreachable (no
   nginx route, 5280 not published, `mod_http` not listening) but its knob file at
   `prosody/config/data/jitsi_admin_knobs.json` holds values that are NOT in effect.
   Remove it in a maintenance window.
3. Stale UFW allows were removed 2026-11-23 (`8000/tcp`, `1022/tcp`, `8443/tcp`, v4+v6).
   Current policy: 22/80/443, 9100 from robertdobbs on `tailscale0`, 5060/udp and
   20000:20050/udp on `tailscale0`, plus **10000/udp from `100.64.0.0/10`** (JVB media,
   added for the WebRTC-native client work; scoped to the tailnet rather than the
   internet — remove with
   `ufw delete allow from 100.64.0.0/10 to any port 10000 proto udp`). Re-check
   `ufw status numbered` before adding anything.
4. A host reboot is pending and Docker/containerd updates are queued. A reboot drops all
   conferences; verify prosody -> jicofo/jvb/jigasi afterwards.
5. Retired identity leftovers: `jitsi-dashboard:local` image + `~/jitsi-identity/dashboard.yml`
   (points at the dead 127.0.0.1:9000 CA gateway), plus the old `jitsi-identity_ca-data`
   volume. Keep `jitsi-identity-ca` container stopped as the CA rollback path.

The full report with evidence and recommended order of work:
`zeppo ~/specs/jitsi-audit/AUDIT-2026-11-23.md`.

## Where the artifacts live

zeppo (100.93.126.10):

- `~/jitsi/frontdoor` — front-door build kit working copy (site/, meta/, README).
  This skill repo's `frontdoor/` is the canonical source.
- `~/jitsi-dobbscloudeast.drawio` + `.png` — current architecture diagram.
- `~/src/jitsi-hermes-bot` — SIP bot + brain project (see `hermes-integration-sip-jitsi`;
  not a git repo, back it up before touching).
- `~/fsck-crl` — CRL publisher (nginx + CoreDNS for `test.fsck.lan`) and the
  `pull-meet-crl.sh` mirror that feeds the mTLS proxy.
- `~/.pki/test-root`, `~/.pki/test-infra` — root/intermediate ceremony tooling and
  SoftHSM tokens; `~/.pki/admin-console/chrismok-admin.p12` is the operator cert.
- `~/specs/jitsi-audit/AUDIT-2026-11-23.md` — full audit report (findings, evidence,
  order of work).

dobbscloudeast (100.83.185.118):

- `~/jitsi-migrate-11248` — live compose (`.env`, `jigasi-host.yml`, backups).
- `~/jitsi-identity` — identity/compose/proxy sources (`identity.yml`, `meet-step-ca.yml`).
- `/root/.jitsi-meet-cfg/{web,prosody,storage}` — live config tree (root-only).
- `/srv/meet-step-ca`, `/srv/identity-proxy/{pki,tls,crl}`, `/srv/jitsi-admin`.
- `~/observability-dobbscloudeast` — node-exporter/alloy/docker-state/jitsi-metrics;
  Prometheus on robertdobbs scrapes it as job `dce-node`, dashboard uid `jitsi`.

Still missing: a from-scratch rebuild skill (proof = stand it up on a fresh Ubuntu VM
and diff against this host). The audit report is the raw material.

## Custom Prosody modules (read-only by default)

Two modules now live in `prosody-plugins-custom/`, both enabled from `.env`
`GLOBAL_MODULES` and both container-local on Prosody's HTTP port:

| module | route | purpose |
|---|---|---|
| `mod_roominfo` | `GET /roominfo/<room>` | MUC subject (meeting title) + occupant nicks — the two things Jicofo does NOT expose |
| `mod_meeting_ctl` | `GET /ctl/rooms`, `GET|POST /ctl/room/<room>[/action]` | out-of-band meeting control: roster, subject rename, kick. Bearer token + `X-Admin-Email`, audited |

`.env` currently reads `GLOBAL_MODULES=jitsi_admin_api,roominfo,meeting_ctl`.
Operational detail, auth model and the delegated-moderation policy live in the
`hermes-jitsi-meeting-ops` skill. Both modules load with a Prosody recreate,
which DROPS live conferences — schedule it.

AFTER the first deploy, update either module WITHOUT dropping the room:

```bash
sudo docker exec jitsi-migrate-11248-prosody-1 prosodyctl \
  --config /run/prosody/config/prosody.cfg.lua shell module reload <module> meet.jitsi
```

`Reloaded on meet.jitsi` means the new code is live. Only return to
`--force-recreate` when `.env` (GLOBAL_MODULES) changes. Iterating with recreates
while a user is testing presents as "the room keeps crashing on join" — that is
the recreate, not Jitsi.

Prosody header quirk that breaks auth if forgotten: the HTTP layer lowercases
header names and converts `-` to `_`, so `X-Admin-Email` arrives as
`x_admin_email`; compare case-insensitively after normalising dashes.

## Host accounts

Accounts live in `storage/prosody/data/meet%2ejitsi/accounts/`. Set a password
(no restart):

```bash
sudo docker exec jitsi-migrate-11248-prosody-1 prosodyctl \
  --config /run/prosody/config/prosody.cfg.lua shell user password <user>@meet.jitsi '<password>'
```

Never write passwords into this skill, logs or commits.

FALLBACK when the admin-shell socket is unavailable — `prosodyctl passwd <user>@meet.jitsi` reads the
password twice on stdin and writes the same SCRAM record. (Note: on a TOKEN vhost this
fallback ALSO fails with `No such user` — see the section above; only the manual record
write works there.)

```bash
# inside the container: two identical lines as stdin (no argv exposure)
printf '%s\n%s\n' "$PW" "$PW" | sudo docker exec -i <prosody> prosodyctl \
  --config /run/prosody/config/prosody.cfg.lua passwd chrismok@meet.jitsi
# -> OK: User password changed
```

PITFALL: omit `--config` and prosodyctl prints its usage text ending in `Good luck!` with asterisks
and exits `1`. That reads like a crash and like success at once; it means it never found the config and
nothing changed. Confirm the change by md5 of
`/var/lib/prosody/data/meet%2ejitsi/accounts/<user>.dat` before and after, then verify the login path
with `scripts/bosh_plain_check.py` rather than trusting the message.

On a `AUTH_TYPE=jwt` deployment that password is STORAGE ONLY — it cannot be used to log
in. `meet.jitsi` is a token vhost, so BOSH `/http-bind` with `to='meet.jitsi'` offers only
`ANONYMOUS` (a SASL PLAIN test always fails there, and that is not evidence the password is
wrong). `auth.meet.jitsi` is the vhost that still offers `PLAIN`, `SCRAM-SHA-1`,
`OAUTHBEARER`. Before saying a reset is "usable", say which vhost the credential belongs to;
for human moderator access the real path is a JWT from `universal-services-sandbox`
(`POST /tokens/jitsi {room,name,moderator,sub}`).

**The auth GATE and the auth MECHANISM are different switches — check both before claiming either.**
`ENABLE_AUTH` decides whether the web app demands a login at all; `AUTH_TYPE` (`internal` vs `jwt`)
decides how it authenticates *once that gate exists*. With `ENABLE_AUTH=0` there is no login prompt,
rooms are open, and `AUTH_TYPE` is inert — reading `AUTH_TYPE=internal` and concluding "password login
works" is wrong on a site where the gate is off, and it is how a JWT cutover looks successful while
every user is simply joining as an anonymous guest. Standing state on this host: `ENABLE_AUTH=0`
(open rooms, no account needed); auth-on is the design for when a moderator account or a portal exists.

**Verify `.env` before diagnosing any component.** A rewrite of `.env` down to the stock sample
silently drops `ENABLE_AUTH`/`AUTH_TYPE`/`JWT_*`, and the stack comes back in default mode — which reads
like a Prosody config bug and sends you container-diving. Check
`grep -cE '^ENABLE_AUTH|^AUTH_TYPE' .env` and take a timestamped copy (`cp .env .env.bak-<reason>-$(date +%s)`)
before every edit. The tell is the file's shape: a ~248-line stock sample next to a 6 KB backup.

Timeline: the JWT cutover was re-applied 2026-11-26 ~17:13Z (`.env` rewritten to
`AUTH_TYPE=jwt`; rollback then in `.env.bak-prejwt-1795713224`), and per user request
flipped BACK to internal at ~17:42Z: `.env` line 109 `AUTH_TYPE=internal` (the jwt
state is preserved in `.env.bak-jwt-20261126-184223` for the next forward step),
prosody + jicofo force-recreated, verified same-change: rendered main vhost =
`internal_hashed`, BOSH SASL PLAIN positive (chrismok@meet.jitsi authenticated) +
negative control (not-authorized), and a human browser login into a live room.
Note: the 2026-11-26 JWT flip was a single-line `.env` change (no JWT_* vars added),
and the web container's rendered `config.js` carries NO jwt/oauth flag — the auth
mechanism is negotiated from the XMPP server, so an AUTH_TYPE flip only needs
`up -d --force-recreate --no-deps prosody jicofo`; web can stay untouched (skipping
it avoids the Let's Encrypt reissue that a web startup performs). The older
2026-11-24 files (`.env.bak-jwt-20261124-155047` / `.env.bak-20261124-155042`) are
historical.

History: the 2026-11-24 cutover was reverted the same day because it silently broke
human login — a token vhost rejects the password dialog and the user just sees
"login error". Never flip `AUTH_TYPE` on a deployment people sign into without a
password-login test in the same change. `docker compose --force-recreate` re-renders
the configs (prosody regenerates `/run/prosody/config/`, so grep THAT copy —
`/config/conf.d/` can be stale and will lie about the live `authentication` mode).

End-to-end password check (the path the web client actually uses, BOSH + SASL PLAIN):

```bash
# script ships with this skill: scripts/bosh_plain_check.py (needs requests)
PWSEC='<pw>' ./bosh_plain_check.py chrismok meet.jitsi   # -> OK: chrismok@meet.jitsi authenticated
PWSEC='definitely-wrong' ./bosh_plain_check.py chrismok meet.jitsi  # -> REJECTED ... <not-authorized/>
```

Always run the negative control too: an `OK` alone can come from an ANONYMOUS vhost that
ignores the password (that is exactly how the token-vhost mistake hid itself).

### On a TOKEN vhost the admin user API is BLIND (read the source before fighting it)

stable-11248 now ships **Prosody 13.0.6** (Debian trixie; core lives in
`/usr/share/lua/5.x/prosody/core/`, NOT `/usr/lib/prosody/core/`). In this version
ALL admin user commands (`user password`, `passwd`, `user list`, …) route through
`core/usermanager.lua`, whose `user_exists`/`set_password` call
`hosts[<vhost>].users.*` — and `hosts[vhost].users` is set to the vhost's
**auth provider** (usermanager `initialize_host`: `provider.name == auth_provider`
=> `host_session.users = provider`). When `authentication = "token"`, that provider
is `mod_auth_token`, which has no user database — the null-provider fallback answers
every method, so:

- `user password`/`passwd` say **`Error: No such user` for EVERY user** on the
  token vhost, even though the SCRAM record file exists and is well-formed. The
  error is about the vhost's auth mode, not the record. Do not chase it by
  rewriting records.
- `user list <vhost>` crashes with `attempt to call a nil value (for iterator)`
  (the token provider has no iteration method). Different bug, same cause.
- SASL PLAIN/SCRAM to the token vhost is structurally impossible (only ANONYMOUS
  is offered), so BOSH login checks cannot prove a stored password there.
- The storage record is still THE mechanism: `internal_hashed` reads exactly this
  file. A record written under token mode becomes live the moment the vhost is
  flipped back to internal — verify it by re-deriving the SCRAM keys from the
  password (PBKDF2-HMAC-SHA1, 10000 iters) and hex-matching the deployed file.
- Records prosody writes carry a `created` field; hand-written ones may omit it
  without ill effect (a 2026-11-24 hand-written record without `created`
  authenticated fine under internal mode). Keep the full shape anyway.
- 2026-11-26 reset of chrismok@meet.jitsi done exactly this way (manual record,
  hex-verified, prosody restarted with zero live conferences, all components back).

### When `prosodyctl shell` is unavailable (fallback: write the SCRAM record)

`prosodyctl shell`, `passwd`, `register` and `user:list` all fail with
`** Unable to connect to server - is it running? Is mod_admin_shell enabled?` /
`Connection error: permission denied` when the admin-shell socket is missing or not where
prosodyctl looks. Prosody 0.12 also refuses to edit storage directly, so there is no
supported offline mode; the workable fallback is to write the credential record itself:

1. Read the target record to learn the shape — it is SCRAM-SHA-1, not a hash of the password:

```lua
return {
  ["salt"] = "<uuid>"; ["iteration_count"] = 10000;
  ["stored_key"] = "<40 hex>"; ["server_key"] = "<40 hex>"; ["updated"] = <epoch>;
};
```

2. Derive both keys from the new password with a fresh salt:
   `salted = PBKDF2-HMAC-SHA1(pw, salt, 10000)`, `stored_key = SHA1(HMAC(salted,"Client Key"))`,
   `server_key = HMAC(salted,"Server Key")` (both hex).
3. Write it into the running container, not onto the host path, so the inode owner survives:
   `sudo docker exec -i <prosody> sh -c 'cat > /var/lib/prosody/data/meet%2ejitsi/accounts/<user>.dat' < local.dat`
4. `docker restart` prosody (a few seconds; it drops live conferences).
5. VERIFY by re-reading the DEPLOYED file and re-deriving from the password — keys must match
   hex for hex. Do not claim success from the file write alone, and do not claim it from a
   failed PLAIN login on a token vhost.

Keep the password out of argv where you can, and never leave the plaintext in a file: pass it
as an env var to a script that reads `os.environ`, and delete any temp copy.

CREATE a service account non-interactively — `prosodyctl register` HANGS waiting
for a password if the password argument is omitted (it looks like a dead command,
not an error):

```bash
sudo docker exec jitsi-migrate-11248-prosody-1 prosodyctl \
  --config /run/prosody/config/prosody.cfg.lua register <user> meet.jitsi '<password>'
# -> "User account created: <user>@meet.jitsi"
```

Store the generated password beside the control-plane secrets
(`.../prosody/config/jitsi-ctl/<name>.pass`, uid 1000, 600) rather than in the
skill. Accounts created this way land in `storage/prosody/data/.../accounts/`,
which is the live tree (not the stale `prosody/config/data/` copy).

## Ghost occupants (duplicate bots in a room)

A bot that re-dials without sending BYE leaves an occupant behind. Mechanism: the SIP leg dies
(SIGTERM to the bot process before pjsua can hang up), FreeSWITCH holds the orphaned bridge, and
the Jigasi conference keeps its MUC presence. Jicofo and the UI then show N copies of the same
`stats_id`.

- **Restarting Jigasi does not clear them.** The SIP sessions are already gone; the entries live in
  Prosody's MUC. Confirmed: jigasi restart left 2 of 3 legs in place.
- Only a Prosody restart clears the presence tree — and it drops every human in the room too, so do
  it when the room has no people, not mid-conversation.
- Counting legs vs bots distinguishes ghosts from real duplicates: `pgrep -af "sip_bot.py converse"`
  shows what actually runs; `/debug/conference/<room>@muc.meet.jitsi` shows what the room believes.
  One process plus three legs is presence debris, not three bots.
- Prevent, rather than reap: give the bot unit `KillSignal=SIGINT` + `TimeoutStopSec=25` so systemd
  asks it to hang up and the BYE goes out. SIGTERM straight to the process is what creates ghosts.
- Automate the reaping with a janitor that restarts Prosody only when `legs > bots` AND the room holds
  no non-jigasi occupant, then re-dials the bot. Never let it act during a live call: presence noise
  looks exactly like a ghost. Reference implementation lives with the bot harness
  (`~/src/jitsi-hermes-bot/scripts/ghost-janitor.py`, systemd timer, dry-run by default).

## Verification

```bash
# live conferences (Jicofo REST is container-local)
sudo docker exec jitsi-migrate-11248-jicofo-1 curl -s localhost:8888/debug/conferences
# cap active / refusals
sudo docker logs --since 10m jitsi-migrate-11248-prosody-1 2>&1 | grep -iE "room cap|Refusing new conference|Room limit"
# components back after a prosody restart
sudo docker logs --since 2m jitsi-migrate-11248-jicofo-1 2>&1 | grep "Added new videobridge"
sudo docker logs --since 2m jitsi-migrate-11248-jigasi-1 2>&1 | grep "Joined call control room"
# admin plane drift + last applied revision
sudo cat /srv/jitsi-admin/status/live.json; sudo tail -5 /srv/jitsi-admin/apply.log
# front door live
curl -s -o /dev/null -w "%{http_code}\n" https://meet.dobbscloud.com/plugin.head.html
# room metadata module (subject + nicks)
sudo docker exec jitsi-migrate-11248-web-1 \
  curl -s -H "Host: meet.jitsi" http://prosody:5280/roominfo/<room>
```

Login-required check from anywhere (stdlib only; uses BOSH through Cloudflare,
which 403s non-browser user agents):

```bash
python3 -I scripts/guest_create_test.py            # random new room name
```

Expected while fewer than 3 rooms run: `not-authorized` / "not authorized user
domain" from `focus.meet.jitsi`, and no new room in `/debug/conferences`. With 3
rooms running you get the `reservation-error` "server full" reply instead.

Verified 2026-11-23: 4th room refused with the dialog; guest create refused
with `not-authorized`; host login as a `meet.jitsi` account works.

## Rollback

- Cap message/plugin: remove `XMPP_MODULES=muc_room_cap` from `.env`
  (backup `.env.bak-roomcap-20261123`) and recreate prosody.
- Cap itself: remove `XMPP_MUC_CONFIGURATION=muc_max_rooms = 3`
  (backup `.env.bak-maxrooms-20261123`) and recreate prosody.
