# Jigasi SIP gateway deploy (FreeSWITCH registrar + Jigasi + bot client)

Three pieces, all on the Tailnet. A SIP bot cannot call a conference directly;
it dials a SIP server (FreeSWITCH B2BUA/registrar), which bridges the call to
Jigasi, which joins the room via XMPP to Jicofo/JVB.

## Topology and IP gating

- FreeSWITCH registrar: `network_mode: host`, bind the internal profile to the
  Tailnet IP only (do not bind 0.0.0.0 or the public IP). Expose 5060/UDP on the
  Tailnet only.
- Every leg advertises the Tailnet IP it is reachable on: FreeSWITCH pins its SIP
  + RTP to its Tailnet IP; Jigasi (host networking) sources its contact from the
  Tailscale route; the bot client binds its local Tailnet IP. Any leg advertising
  a Docker-bridge IP (172.x) or public IP is unreachable over the Tailnet and the
  call silently fails on the media/SIP exchange.

## FreeSWITCH registrar

- Install the FreeSWITCH container, `network_mode: host`, base config from the
  stock mod_sofia `internal` example.
- Create directory users for `jigasi` and `bot` with the passwords the peers will
  use. Jigasi must REGISTER to FreeSWITCH (it is a client, never a server).
- Dialplan bridge rule must forward the room-selection header through the bridge.
  Jigasi reads `X-Room-Name` (its `JITSI_MEET_ROOM_HEADER_NAME`, default
  `X-Room-Name`) and `X-Domain-Base`; confirm the header actually reaches Jigasi
  by reading the inbound-call header in the running image — do not guess the name,
  it differs from sibling headers like `Jitsi-Conference-Room`.
- `fs_cli -x` (NOT `freeswitch -x`) is the CLI driver; `sofia status profile internal
  reg` lists registrations, and the `Reachable` ping-status is the real health sign
  (empty registration count is fine — `(0)` is channels, not registrations).

## Validation loop (do this before touching any prod deploy)

1. `docker ps --filter name=sip-freeswitch` — healthy.
2. From a machine on the Tailnet, run a SIP REGISTER probe per account and expect
   a 200 OK (an initial 401 challenge + qop=auth retry is normal, that is digest
   auth working, not a failure).
3. `fs_cli -x "sofia status profile internal reg"` for both accounts, `Reachable`.
4. `fs_cli -x "show registrations"` / the registrar table confirms both landed.

## Jigasi side

- `.env`/override needs `JIGASI_SIP_URI`, `JIGASI_SIP_PASSWORD`, `JIGASI_SIP_SERVER`,
  `JIGASI_SIP_PORT`, `JIGASI_SIP_TRANSPORT` (pointed at the FreeSWITCH Tailnet IP),
  plus `JIGASI_XMPP_USER`/`JIGASI_XMPP_PASSWORD` and `JIGASI_PORT_MIN/MAX` (20000-20050).
- `JIGASI_SIP_URI` format is `jigasi@<registrar-tailnet-ip>` — the domain is the
  register auth realm.
- Gate Jigasi's RTP range (20000-20050/UDP) to the Tailnet — firewall, not config.
- Verify on the registrar side: jigasi's contact must be `sip:jigasi@<tailnet-ip>:5060`,
  agent `Jigasi*.`, `Reachable`. If the contact shows a 172.x or public IP, the
  network_mode is wrong.

## Recreate / ownership pitfalls

- `up -d <svc>` recreates every service whose config hash changed (any `.env` edit
  that a service's environment pass-throughs). Prosody pass-throughs `JIGASI_XMPP_*`,
  so a jigasi deploy can take prosody down. Check prosody is `Running` afterward,
  not `Restarting (1)`.
- A new bind mount Docker creates itself (host path missing) is born root:root;
  the uid-1000 container then aborts at init with "not writable". chown/chmod first.
- Host-networked jigasi cannot resolve `xmpp.meet.jitsi`; set `XMPP_SERVER` to the
  host-published prosody address and verify the port is published (`ss -ltnp`).
