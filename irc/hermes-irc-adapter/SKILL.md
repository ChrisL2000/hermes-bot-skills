---
name: hermes-irc-adapter
description: "Use when operating the customized Hermes IRC bot."
version: 0.1.0
author: ChrisL2000, Hermes Agent
license: MIT
platforms: [linux]
metadata:
  hermes:
    tags: [irc, bot, messaging, gateway]
    related_skills: [hermes-messaging-setup, zeppo-discord-bot, hermes-agent]
---

# Hermes IRC Adapter — customized adapter

A customized IRC platform adapter for Hermes Agent, layered on the stock
`plugins/platforms/irc` adapter (stdlib asyncio only, zero external dependencies).
Adds three mechanisms on top of stock: owner-only gating, a single-use HMAC admin key
for owner bootstrap, and a "hot-window" conversation follow-up so the bot sustains an
ongoing channel discussion without being re-addressed.

## Functional architecture

```
IRC server (RFC1459; TLS 6697 or plain 6667)
   ^ socket (TLS context: check_hostname=False, verify_mode=CERT_NONE)
IRCAdapter   (plugins/platforms/irc/adapter.py, loaded into the Hermes gateway)
   connect(): PASS/[NICK/USER] -> wait RPL_WELCOME(001) -> NickServ IDENTIFY -> JOIN
   _receive_loop -> _handle_line: PING->PONG, 001, 433 (nick collision, _1/_2 retry), PRIVMSG, NICK
   _handle_privmsg -> dispatch gate -> _dispatch_message -> MessageEvent -> gateway -> AIAgent
   outbound: send() -> markdown->plaintext -> _split_message (450-byte line budget) -> PRIVMSG (0.3s gap)
   cron: _standalone_send -> ephemeral `<nick>-cron` connection, one PRIVMSG, quit
```

Three files drive it (vendored in `references/`):
- `adapter.py` — `IRCAdapter` (stock adapter + the two mechanisms below).
- `admin_key.py` — the shared single-use admin-key validator (lazily imported).
- `plugin.yaml` — Hermes plugin manifest registering platform `irc`.

## New features (on top of stock)

### Owner-only mode
- A verified nick becomes "owner"; state in `$HERMES_HOME/irc_owner_state.json`
  (`{"owner_nick", "restrict"}`), survives gateway restarts.
- When `restrict` is true the bot serves ONLY the owner; every other nick is silently
  ignored (flips off allow-all).

### Single-use admin key (owner bootstrap)
- Key = `<nonce_b64>.<expiry_epoch>.<signature_b64>`; signature = HMAC_SHA256 of the
  `"<nonce_b64>.<expiry_epoch>"` string under `IRC_ADMIN_HMAC_SECRET`.
- TTL 300 s; single-use (used-key hash store `$HERMES_HOME/irc_admin_used_keys.json`,
  survives restart so a key cannot be replayed).
- Accepted in-channel as `!admin <key>`, `admin <key>`, or a bare key; on success the
  presenting nick is promoted to owner and the bot NOTICEs "admin verified".
- Issue on the operator side: `python3 admin_key.py issue` (secret read from .env);
  present the key within 5 min.
- The secret (`IRC_ADMIN_HMAC_SECRET`) lives ONLY in the two sides' `.env`.

### Hot-window conversation follow-up
- Any dispatched message arms a hot window (`IRC_HOT_TIMEOUT`, default 300 s = 5 min).
- While hot the bot answers every channel message without being re-addressed by name.
- Auto-replies are throttled by `IRC_HOT_FLOOD_INTERVAL` (default 30 s) — a flood guard.
- Cold (not hot): the bot answers only when addressed by nick prefix (`nick:`, `nick,`,
  or `nick `).

### TLS with CERT_NONE
- `use_tls` connects with hostname check and certificate verification DISABLED (for
  private / self-signed IRC servers). `IRC_USE_TLS=false` for plaintext.

## Configuration

config.yaml `gateway.platforms.irc.extra` keys (env overrides win):
`server`, `port` (6697), `nickname` (hermes-bot), `channel`, `use_tls` (true),
`server_password`, `nickserv_password`, `allowed_users` ([] = allow all),
`max_message_length` (450).

Env (in `~/.hermes/.env`):
- IRC_SERVER, IRC_PORT, IRC_NICKNAME, IRC_CHANNEL, IRC_USE_TLS, IRC_SERVER_PASSWORD, IRC_NICKSERV_PASSWORD
- IRC_ALLOWED_USERS (comma-separated allowlist), IRC_ALLOW_ALL_USERS (true/false)
- IRC_HOME_CHANNEL (cron `deliver=irc` target; defaults to IRC_CHANNEL)
- IRC_ADMIN_HMAC_SECRET (the admin-key secret)
- IRC_HOT_TIMEOUT (300), IRC_HOT_FLOOD_INTERVAL (30)

Enablement gate: `IRC_SERVER` + `IRC_CHANNEL` (+ `IRC_NICKNAME`) must be set; otherwise
the platform stays absent from the gateway.

## Setup

`hermes gateway setup` -> IRC -> server / port / nickname / channel / TLS / optional
server + NickServ passwords / allowlist. Restart the gateway after changes.

## Bootstrapping an owner (happy path)

1. Set `IRC_ADMIN_HMAC_SECRET` in `.env` on the verifier side.
2. Issue a key: `python3 admin_key.py issue`.
3. In-channel: `!admin <key>` within 5 min -> the bot NOTICEs "admin verified" and
   locks to your nick.
4. Owner-only mode is now active; other nicks are ignored until the state is reset.

## Security notes

- IRC offers no real identity — nicks are freely claimable. Owner-mode + the admin key
  bootstrap access; they do NOT substitute for NickServ-only (`+R`) network modes.
- CR/LF and NUL are stripped before send (IRC command-injection guard).
- Never commit the admin secret; it lives only in `.env`.

## Reproducing

Copy `references/adapter.py` and `references/admin_key.py` into a Hermes install's
`plugins/platforms/irc/` (over the stock files), restart, and configure the `.env`
values above. Self-test the validator: `python3 admin_key.py` (runs the built-in
issue/validate/replay/tamper/expiry SELFTEST).