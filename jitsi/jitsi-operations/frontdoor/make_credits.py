"""Write site/credits.html from meta/candidates.json for the pieces collage.py uses."""
import html, json, re
used = sorted({int(n) for n in re.findall(r'treat\((\d+)', open('collage.py').read())} | {16}
              | {int(n) for n in re.findall(r'(?:piece|tone|ghost)\((\d+)', open('backgrounds.py').read())})
c = json.load(open('meta/candidates.json'))
e = html.escape
rows = []
for n in used:
    i = c[n]
    lic = e(i['license'] or '?')
    if i.get('license_url'):
        lic = f'<a href="{e(i["license_url"])}">{lic}</a>'
    rows.append(f'<li><a href="{e(i["page"])}">{e(i["title"])}</a> &mdash; {e(i["author"] or "unknown")} &middot; {lic}</li>')
open('site/credits.html', 'w').write(f'''<!doctype html>
<html lang="en"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">
<title>Front-door credits</title>
<style>
body{{margin:0;background:#efe6d0;color:#141210;font:15px/1.6 "Courier New",Courier,monospace}}
main{{max-width:860px;margin:0 auto;padding:32px 16px 48px}}
h1{{font:700 40px/1.1 Impact,"Arial Narrow",sans-serif;background:#141210;color:#efe6d0;display:inline-block;padding:6px 14px;transform:rotate(-1.5deg)}}
a{{color:#a8170f}} li{{margin:0 0 8px}}
</style></head><body><main>
<h1>FRONT-DOOR CREDITS</h1>
<p>The meet.dobbscloud.com front-door collage (v0.1) and the meeting backgrounds (v0.2-v0.3, 2026-11-23) are
adaptations of the works below and are released under <a href="https://creativecommons.org/licenses/by-nc-sa/2.0/">CC BY-NC-SA 2.0</a>.
Pieces were cropped, recoloured (ink and red duotone, halftone) and layered.</p>
<ul>
{chr(10).join(rows)}
</ul>
<p>Headline face: Liberation Sans Narrow Bold (GPL v2 with font exception).</p>
<p>&ldquo;Bob&rdquo; is a trademark of the SubGenius Foundation, Inc. The pipe-smoking head used here is the
public-domain 1950s newspaper clip art that preceded it. This site is not affiliated with the SubGenius Foundation.</p>
<p><a href="/">&larr; back to the front door</a></p>
</main></body></html>
''')
print(len(rows), 'credits written')
