// Exports index.html to PDF, one page per slide, through headless Chrome over CDP. No npm deps (Node 22+).
// Usage: node export-pdf.mjs [out.pdf]
// Also prints an overflow report: any slide whose content is taller than the page is marked OVERFLOW.
import { spawn } from 'node:child_process';
import { mkdtempSync, writeFileSync } from 'node:fs';
import { tmpdir } from 'node:os';
import { dirname, join } from 'node:path';
import { fileURLToPath, pathToFileURL } from 'node:url';

const here = dirname(fileURLToPath(import.meta.url));
const CHROME = process.env.CHROME || '/Applications/Google Chrome.app/Contents/MacOS/Google Chrome';
const out = process.argv[2] || join(here, 'How-Netflix-Made-AI-Coding-Agents-More-Efficient-with-JetBrains-stage.pdf');
const W = 1280, H = 720, MARGIN = 0.05;                       // must match Reveal.initialize in index.html
const pageW = Math.floor(W * (1 + MARGIN)), pageH = Math.floor(H * (1 + MARGIN));
const port = 9400 + Math.floor(Math.random() * 500);

const chrome = spawn(CHROME, ['--headless=new', `--remote-debugging-port=${port}`, `--user-data-dir=${mkdtempSync(join(tmpdir(), 'nflx-'))}`,
  `--window-size=${pageW},${pageH}`, '--hide-scrollbars', '--force-device-scale-factor=1', '--allow-file-access-from-files', 'about:blank'], { stdio: 'ignore' });
let target;
for (let i = 0; i < 100 && !target; i++) {
  await new Promise(r => setTimeout(r, 200));
  try { target = (await (await fetch(`http://127.0.0.1:${port}/json`)).json()).find(t => t.type === 'page'); } catch {}
}
const ws = new WebSocket(target.webSocketDebuggerUrl);
await new Promise(r => ws.onopen = r);
let id = 0; const pending = new Map();
ws.onmessage = e => { const m = JSON.parse(e.data); if (m.id && pending.has(m.id)) { pending.get(m.id)(m.result); pending.delete(m.id); } };
const send = (method, params = {}) => new Promise(r => { pending.set(++id, r); ws.send(JSON.stringify({ id, method, params })); });
const evaluate = async expression => (await send('Runtime.evaluate', { expression, awaitPromise: true, returnByValue: true })).result.value;

await send('Emulation.setDeviceMetricsOverride', { width: pageW, height: pageH, deviceScaleFactor: 1, mobile: false });
await send('Page.navigate', { url: pathToFileURL(join(here, 'index.html')).href + '?print-pdf' });
for (let i = 0; i < 150; i++) {                                // wait for Reveal's print layout
  if (await evaluate('document.querySelectorAll(".pdf-page").length > 0 && !document.body.classList.contains("loading-scroll-mode")')) break;
  await new Promise(r => setTimeout(r, 200));
}
await evaluate('document.fonts.ready.then(() => 1)');
await new Promise(r => setTimeout(r, 600));

const report = await evaluate(`(() => {
  const pageH = ${pageH};
  return [...document.querySelectorAll('.pdf-page')].map((p, i) => {
    const s = p.querySelector('section'), w = s.querySelector('.wrap');
    const r = w.getBoundingClientRect(), pr = p.getBoundingClientRect();
    return { page: i + 1, sheets: Math.round(p.offsetHeight / pageH), height: Math.round(r.height),
             bottom: Math.round(pr.top + pageH - r.bottom), title: (s.querySelector('h1,h2')?.textContent || '').replace(/\\s+/g, ' ').trim().slice(0, 64) };
  }); })()`);
let overflow = 0;
for (const r of report) {
  const bad = r.sheets > 1 || r.bottom < 0; if (bad) overflow++;
  console.log(`${String(r.page).padStart(2)} ${bad ? 'OVERFLOW' : '   ok   '} content ${String(r.height).padStart(4)}px  spare ${String(r.bottom).padStart(4)}px  ${r.title}`);
}
const pdf = await send('Page.printToPDF', { printBackground: true, preferCSSPageSize: true, paperWidth: pageW / 96, paperHeight: pageH / 96,
  marginTop: 0, marginBottom: 0, marginLeft: 0, marginRight: 0, scale: 1 });
writeFileSync(out, Buffer.from(pdf.data, 'base64'));
console.log(`${report.length} pages${overflow ? `, ${overflow} overflowing` : ''} -> ${out}`);
ws.close(); chrome.kill();
