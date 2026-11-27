# Auditing the Jitsi estate and rendering it in 3D

For "analyse the whole estate / project and produce a report with visuals". The value is in
reading the live systems, not in transcribing the repo README.

## 1. Recon in one pass per host

```
ssh <host> 'sudo docker ps --format "{{.Names}}|{{.Image}}|{{.Status}}|{{.Ports}}"'
```

Collect, in this order:

- **Conferencing host**: web/prosody/jicofo/jvb/jigasi image tags, published ports
  (`jvb` udp/10000, `jicofo` 8888 loopback), plus step-ca / identity-proxy / metrics sidecars.
- **XMPP domains** from prosody: `grep -rhE 'VirtualHost|Component "' /config/conf.d/*.cfg.lua`
  — records `meet.jitsi`, `guest.`, `auth.` and the internal MUC component.
- **Live membership**: Jicofo's debug view is the ground truth for who is in a room and how many
  legs a bot has: `docker exec <jicofo> curl -s localhost:8888/debug/conference/<room>@muc.<domain>`.
- **SIP registrar**: FreeSWITCH directory (`/etc/freeswitch/directory/default/*.xml`) lists the
  accounts the bots authenticate as.
- **Data plane**: `ls` + `grep -hE 'index|hosts' /usr/share/logstash/pipeline/*.conf` gives the
  index naming (`<channel>-<stream>-YYYY.MM.dd`).
- **Harness size**: `find . -name '*.py' -not -path './*/venv/*' | xargs wc -l` — quote real LOC
  per module, it makes the report concrete instead of descriptive.
- **Model plane**: probe each endpoint (`/v1/models`) and record model id, context length and
  whether it is resident.

## 2. Report shape that survives review

Summary table (plane → host → what runs) first, then per-host inventory tables, then harness and
persona pipeline, then model plane, observability, and finally **Findings** split into "working
well" and a priority-ordered risk list. Risks are worth more than inventory: single JVB with no
failover, a dependency that dies on VM idle, unencrypted SIP, unbounded log growth, two sources of
persona truth.

## 3. 3D renders (three.js, orthographic)

Serve the page over loopback rather than opening it as a file — a managed browser can refuse
`file://` outright, and the failure looks like a broken scene (blank canvas, `window.__ready`
undefined). `python3 -m http.server 8799 --bind 127.0.0.1` from the report directory, then load
`http://127.0.0.1:8799/scene.html?view=estate`.

Scene rules that took several passes to get legible:

- **Orthographic camera, not perspective.** Perspective stacks labels from different depths on top of
  each other; ortho keeps the layout readable and is what an architecture diagram wants.
- **Per-view frustum.** One global frame either crops a wide pipeline row or shrinks a compact
  persona chain. Map view → frustum (`estate 200, harness 140, persona 120`) and rebuild the camera.
- **Labels below their boxes, not above** — above collides with the row behind.
- **One label per object, hosts labelled separately** with a larger badge, and *few* container
  labels (3-5 per host). More labels is not more information; it is less.
- **CSS2DRenderer** gives crisp text without texture atlases; labels stay DOM, so they never blur.
- Verify by reading the rendered PNG back with vision and asking "rate legibility, list collisions"
  — improve the frame, not the font size. Two or three passes is normal; stop when the host level is
  unambiguous and say so rather than promising pixel-perfect.

Screenshot capture: render each view, copy the shot to `<view>.png` immediately (repeated captures
overwrite one path), and check the byte size differs per view — identical sizes mean the scene never
loaded.

## 4. Do not present the diagram as the audit

The renders are orientation aids. Every claim in the report must come from a command output
(container list, config grep, Jicofo membership, model probe). Say which view is schematic if the
container row is still dense at 1600x900.
