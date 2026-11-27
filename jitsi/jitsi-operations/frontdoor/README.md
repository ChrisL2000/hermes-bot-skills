# meet.dobbscloud.com front door

v0.1 (welcome page), v0.2 (7 meeting backgrounds) and v0.3 (15 backgrounds) published 2026-11-23 to dobbscloudeast.

| Path | What |
|---|---|
| `collage.py` | ImageMagick collage builder (`python3 -I collage.py work/out.jpg`) |
| `src/NN.jpg` + `meta/candidates.json` | downloaded source images + licence metadata (Wikimedia Commons, Openverse/Flickr) |
| `backgrounds.py` | builds the 15 meeting backgrounds, 2880x1620 (`python3 -I backgrounds.py work/bg [N ...]`) |
| `make_credits.py` | writes `site/credits.html` for the pieces `collage.py` and `backgrounds.py` use |
| `preview.mjs` | injects `site/` into the LIVE page in headless Chrome and screenshots it (`node preview.mjs shots/name`) - touches nothing on the server |
| `site/` | what is deployed: `plugin.head.html`, `collage-v0.1.jpg`, `bg-v0.3/bg-1..15.jpg`, font, `credits.html`, `frontdoor.conf` |
| `shots/` | previews (p1-p4) and live screenshots (`live-before.png`, `live-v0.1-*`) |
| `work/` | contact sheets and collage drafts v4-v5 (v5 = released; v1-v3 drafts were lost in the move, v3 crop kept as v3-right.jpg) |

## Deployed layout (dobbscloudeast)

- `/root/.jitsi-meet-cfg/web/frontdoor/` (= `/config/frontdoor` in the web container): site files.
- `/root/.jitsi-meet-cfg/web/nginx-custom/frontdoor.conf`, also written live into the tmpfs copy
  `/run/web/config/nginx-custom/` via `docker exec -i ... sh -c 'cat > ...'`, then
  `nginx -c /run/web/config/nginx/nginx.conf -t` and `-s reload` (graceful, no restart).
- `index.html` SSI-includes `plugin.head.html` on every page. Welcome-page CSS is scoped to `#welcome_page`;
  the only meeting-page rule is the stage backdrop on `#largeVideoContainer`.

## Meeting backgrounds (v0.3)

Fifteen images, `site/bg-v0.3/bg-1..15.jpg`. All 15 rotate on the stage; only 1-7 are in the picker:

1. **Stage**: a script in `plugin.head.html` picks one of the 15 at random per page load and sets `--fd-stage`.
   `#largeVideoContainer` gets it under a 58% ink overlay. `!important` is needed because LargeVideo sets
   `background` inline. The pre-join screen covers the stage, so it shows once you are in the meeting.
2. **Virtual backgrounds**: `frontdoor.conf` maps `/images/virtual-background/background-[1-7].jpg`
   (the stock images named in app.bundle) to `bg-v0.3/bg-N.jpg`. The picker has exactly 7 slots, so 8-15 are stage-only. nginx-custom is included before
   meet.conf's `/images/` regex, so this regex wins. Same size as the stock images (2880x1620).

The images are 1 collage remix, 2 "Bob" wallpaper, 3 revival sunburst, 4 Dada typography, 5 Picabia 391,
6 devival night, and 7 quiet (for work calls), 8 X-Day strange light, 9 JHVH-1 sunburst, 10 Official Divine Excuse,
11 the 1920 Dada fair, 12 stencil wall, 13 constructivist stripes, 14 "you can't see the fnords", 15 the 1950s pipe ad. Only art, print and object photos are used; there are no
photos of attendees. The centre of each image is kept calm because a person sits there. Your own
self-view is mirrored, so text reads backwards to you but correctly to everyone else.

The virtual-background URLs cannot be versioned, so after changing the images, expect up to 4 hours of
stale copies (`max-age=14400` from the stock config, cached by Cloudflare and browsers). For the stage,
bump the `bg-vX` directory.
- `config.js` / admin plane untouched. Never restart the web container for this (LE cert reissue).

## New version

Render with a new name (e.g. `collage-v0.2.jpg`) and bump the URL in `plugin.head.html` -
Cloudflare caches the image by URL. Re-run `make_credits.py` if pieces change.

## Rollback

Delete `nginx-custom/frontdoor.conf` (host and /run copy), reload nginx. Leave or remove `frontdoor/`.

## Licensing

Collage: CC BY-NC-SA 2.0 (sources are PD, CC0, CC BY 2.0, CC BY-NC-SA 2.0 only - do NOT add CC BY-SA
pieces, they can't be mixed with NC-SA). "Bob" head = public-domain 1950s precursor clip art;
trademark credit to the SubGenius Foundation is on the page.
