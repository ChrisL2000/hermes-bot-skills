# Customising the meeting web client (not the bot)

A different job from joining as a bot: participants attend through the Jitsi web app, and the work is
adding control links, an overlay, and attachments **around** that app without patching the Jitsi
image. The reliable lever is a hosting page that embeds the app through the iframe API.

## Host the client yourself

```html
<script src="https://<meet-host>/external_api.js"></script>
<div id="meet"></div>
<script>
new JitsiMeetExternalAPI("<meet-host>", {
  roomName: room,
  parentNode: document.getElementById('meet'),
  jwt: jwt,                                   // moderator token -> owner affiliation
  configOverwrite: { prejoinConfig: { enabled: false }, customToolbarButtons: [...] }
});
</script>
```

`configOverwrite` takes real arrays/objects because it is JavaScript, which is the whole reason to
host the client: the same options as URL parameters are limited to primitives.

## Control links as real toolbar buttons

`customToolbarButtons` is supported by the deployed bundle (grep `app.bundle.min.js` for it before
relying on it). Each entry is `{id, text, icon, url}`; `icon` is a URL or inline
`data:image/svg+xml;utf8,...`, and `url` opens in a new tab.

```js
customToolbarButtons: [
  { id: 'opts',  text: 'client options', icon: ICON, url: sessionUrl },
  { id: 'admin', text: 'moderator',      icon: ICON, url: adminUrl }   // only when authorised
]
```

Build the list per session and per identity: a participant who is not the session owner and does not
hold the admin capability must not receive the moderator URL at all, rather than receiving a button
that 403s.

## Chat overlay

Overlay a positioned `div` over the iframe (`position:relative` wrapper, `position:absolute` HUD) and
back it with the service's own per-session store, polled every few seconds. Do not depend on Jitsi's
chat for state: `chatUpdated` may exist but is a view of the room's transient messages, so the overlay
keeps its own record and mirrors Jitsi events into it when the event fires.

Attachment shape that works over the same overlay:

- upload as a **raw body** with `X-Filename-B64` (base64 survives non-ASCII) and a type header — no
  multipart parser, since the page already holds the `File` object
- render each message's link from `attach_id`, not from client-supplied text or URL
- serve downloads as `application/octet-stream` + `Content-Disposition: attachment` +
  `X-Content-Type-Options: nosniff`, so an uploaded `.html`/`.svg` can never execute on the
  authenticated origin
- sanitise the stored name (strip directories, control characters, leading dots) and enforce quotas
  per file and per session in the handler
- **prove the bytes, not the status.** Upload random binary, download it, compare sha256. A 200 with
  a JSON body proves the handler ran, not that storage kept the file intact.
- The container-level traps that bite any authenticated backend (a global request-body cap swallowing
  uploads, `CREATE TABLE IF NOT EXISTS` never adding a column so the write raises and the client sees
  HTTP 000, root-owned named volumes, silently dropped port publishing, path-prefix links) are
  documented once in `internal-ca-operations` → `references/mtls-front-door.md`; fix them there, not
  twice here.

## Which controls are actually possible

| control | how |
|---|---|
| mute everyone | `executeCommand('muteEveryone')` — a **JS API command**, not an XMPP IQ. A server-side MUC client cannot do it without inventing protocol, so a panel must host the app. |
| lobby on/off | `executeCommand('toggleLobby')` |
| tile view | `executeCommand('toggleTileView')` |
| recording | `executeCommand('startRecording')` |
| end for all | `executeCommand('endConference')` |
| mute/kick an individual, lock the room | MUC admin/room-config over XMPP as an owner (JWT with moderator/owner claims), not a JS command |

The moderator JWT is what makes the iframe an owner; mint it server-side (the room authority holds
the signing secret) and hand it to the page. Never mint moderator claims for an identity that the
signed policy does not grant the admin capability.

## Verifying without a browser

You cannot prove rendering headlessly here, but you can prove the page carries what you think: fetch
the page as the authenticated client and grep for `customToolbarButtons`, the button texts/ids, the
overlay container id, and the room/preset values. Then hand it to the user to confirm in a browser —
their report is the acceptance test, and the presence of the right config in the served HTML is the
regression test.
