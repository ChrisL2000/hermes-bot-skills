// Preview the front door on the LIVE welcome page without touching the server:
// loads https://meet.dobbscloud.com/ in headless Chrome, injects site/plugin.head.html
// (assets inlined as data: URLs), screenshots desktop + phone.
// usage: node preview.mjs OUTPREFIX [URL]
import { spawn } from 'node:child_process';
import { readFileSync, writeFileSync } from 'node:fs';
import { homedir } from 'node:os';

const [, , OUT = 'shots/preview', URL = 'https://meet.dobbscloud.com/'] = process.argv;
const CH = `${homedir()}/.cache/ms-playwright/chromium_headless_shell-1243/chrome-headless-shell-linux64/chrome-headless-shell`;
const PORT = 9333;
const sleep = ms => new Promise(r => setTimeout(r, ms));

let head = readFileSync('site/plugin.head.html', 'utf8');
const b64 = f => readFileSync(f).toString('base64');
head = head.replace('/frontdoor/collage-v0.1.jpg', `data:image/jpeg;base64,${b64('site/collage-v0.1.jpg')}`)
           .replace('/frontdoor/LiberationSansNarrow-Bold.ttf', `data:font/ttf;base64,${b64('site/LiberationSansNarrow-Bold.ttf')}`);

const chrome = spawn(CH, ['--no-sandbox', '--hide-scrollbars', `--remote-debugging-port=${PORT}`, 'about:blank'], { stdio: 'ignore' });
try {
  let tgt;
  for (let i = 0; i < 40 && !tgt; i++) {
    await sleep(250);
    try { tgt = (await (await fetch(`http://127.0.0.1:${PORT}/json/list`)).json()).find(t => t.type === 'page'); } catch {}
  }
  const ws = new WebSocket(tgt.webSocketDebuggerUrl);
  await new Promise(r => ws.addEventListener('open', r, { once: true }));
  let id = 0; const pending = new Map();
  ws.addEventListener('message', e => { const m = JSON.parse(e.data); if (m.id && pending.has(m.id)) { pending.get(m.id)(m); pending.delete(m.id); } });
  const cmd = (method, params = {}) => new Promise(r => { const i = ++id; pending.set(i, r); ws.send(JSON.stringify({ id: i, method, params })); });

  const inject = `(() => { const t = document.createElement('template'); t.innerHTML = ${JSON.stringify(head)};
    for (const n of [...t.content.childNodes]) {
      if (n.nodeName === 'SCRIPT') { const s = document.createElement('script'); s.textContent = n.textContent; document.head.appendChild(s); }
      else document.head.appendChild(n);
    } return 'ok'; })()`;

  for (const [name, w, h, mobile] of [['desktop', 1440, 900, false], ['phone', 390, 844, true]]) {
    await cmd('Emulation.setDeviceMetricsOverride', { width: w, height: h, deviceScaleFactor: 1, mobile });
    await cmd('Page.enable');
    await cmd('Page.navigate', { url: URL });
    await sleep(6000);
    const r = await cmd('Runtime.evaluate', { expression: inject, returnByValue: true });
    await sleep(2500);
    if (process.env.PROBE) { const p = await cmd('Runtime.evaluate', { expression: process.env.PROBE, returnByValue: true }); console.log('probe', JSON.stringify(p.result?.result?.value ?? p.result)); }
    const shot = await cmd('Page.captureScreenshot', { format: 'png', captureBeyondViewport: true });
    writeFileSync(`${OUT}-${name}.png`, Buffer.from(shot.result.data, 'base64'));
    console.log(name, r.result?.result?.value, `${OUT}-${name}.png`);
  }
  ws.close();
} finally { chrome.kill(); }
