"""Re-download the collage source images into src/NN.jpg from meta/candidates.json.
usage: python3 -I fetch_sources.py   (only the pieces collage.py uses)"""
import json, os, re, time, urllib.request
used = sorted({int(n) for n in re.findall(r'treat\((\d+)', open('collage.py').read())} | {16})
c = json.load(open('meta/candidates.json'))
os.makedirs('src', exist_ok=True)
for n in used:
    out = f'src/{n:02d}.jpg'
    if os.path.exists(out):
        continue
    req = urllib.request.Request(c[n]['url'], headers={'User-Agent': 'frontdoor-collage/0.1 (personal non-commercial)'})
    with urllib.request.urlopen(req, timeout=60) as r, open(out, 'wb') as f:
        f.write(r.read())
    print('fetched', out, c[n]['title'][:60])
    time.sleep(0.5)
