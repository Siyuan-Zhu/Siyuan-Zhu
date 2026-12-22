// The page's painter (engraving.js) paints the cases that artwork_parity.py make wrote, whole at the sheet's size, in headless Chrome; the canvas
// goes to FOLDER/parity/NAME-js.png for artwork_parity.py compare. Nothing leaves 127.0.0.1.
//   node tests/test_drawn_browser/artwork_parity.mjs FOLDER
// Chrome is found at CHROME or at the usual place on a Mac; without it the check says SKIP and ends with 0, except in CI, where it fails.
import fs from 'node:fs';
import http from 'node:http';
import os from 'node:os';
import path from 'node:path';
import {spawn} from 'node:child_process';

const folder = process.argv[2], chrome = process.env.CHROME || '/Applications/Google Chrome.app/Contents/MacOS/Google Chrome';
if (!folder) { console.error('usage: node artwork_parity.mjs FOLDER'); process.exit(2); }
if (!fs.existsSync(chrome)) { console.log((process.env.CI ? 'FAIL' : 'SKIP') + ': no Chrome at ' + chrome); process.exit(process.env.CI ? 1 : 0); }
const wait = (ms) => new Promise((done) => setTimeout(done, ms));
const cases = JSON.parse(fs.readFileSync(path.join(folder, 'parity', 'cases.json'), 'utf8'));
const painter = fs.readFileSync(new URL('../../src/sound/assets/engraving.js', import.meta.url));
const page = Buffer.from('<!doctype html><meta charset="utf-8"><style>html,body{margin:0}canvas{display:block;width:1350px;height:900px}</style><canvas></canvas><script src="/engraving.js"></script>');
const server = http.createServer((request, response) => {
  const address = decodeURIComponent(request.url.split('?')[0]);
  const give = (data, kind, code = 200) => { response.writeHead(code, {'content-type': kind, 'cache-control': 'no-store'}); response.end(data); };
  if (address === '/') return give(page, 'text/html; charset=utf-8');
  if (address === '/engraving.js') return give(painter, 'text/javascript');
  const name = path.join(path.resolve(folder), address);
  if (!name.startsWith(path.resolve(folder) + path.sep) || !fs.existsSync(name)) return give(Buffer.from('no'), 'text/plain', 404);
  return give(fs.readFileSync(name), name.endsWith('.webp') ? 'image/webp' : 'application/octet-stream');
});
await new Promise((done) => server.listen(0, '127.0.0.1', done));
const origin = 'http://127.0.0.1:' + server.address().port;
const profile = fs.mkdtempSync(path.join(process.env.TMPDIR || os.tmpdir(), 'artwork-parity-'));
const child = spawn(chrome, ['--headless=new', '--remote-debugging-port=0', '--user-data-dir=' + profile, '--no-first-run', '--disable-background-networking', '--hide-scrollbars',
  '--force-color-profile=srgb', '--host-resolver-rules=MAP * ~NOTFOUND, EXCLUDE 127.0.0.1', 'about:blank'], {stdio: 'ignore'});
const finish = (code) => { try { child.kill('SIGKILL'); } catch {} server.close(); try { fs.rmSync(profile, {recursive: true, force: true, maxRetries: 8, retryDelay: 150}); } catch {} process.exit(code); };
setTimeout(() => { console.log('FAIL took more than 120 s'); finish(1); }, 120000);
let port;
for (let i = 0; i < 600 && !port; i++) { await wait(100); try { port = fs.readFileSync(path.join(profile, 'DevToolsActivePort'), 'utf8').split('\n')[0]; } catch {} }
const ws = new WebSocket((await (await fetch('http://127.0.0.1:' + port + '/json/version')).json()).webSocketDebuggerUrl);
await new Promise((done) => { ws.onopen = done; });
let id = 0;
const open = new Map();
const raw = (method, params = {}, sessionId) => new Promise((done) => { open.set(++id, done); ws.send(JSON.stringify({id, method, params, sessionId})); });
ws.onmessage = ({data}) => { const message = JSON.parse(data); if (message.id) { open.get(message.id)(message.result || message.error); open.delete(message.id); } };
let failed = 0;
for (const one of cases) {
  const targetId = (await raw('Target.createTarget', {url: 'about:blank'})).targetId, session = (await raw('Target.attachToTarget', {targetId, flatten: true})).sessionId;
  const send = (method, params) => raw(method, params, session);
  await send('Page.enable');
  await send('Emulation.setDeviceMetricsOverride', {width: 1400, height: 1000, deviceScaleFactor: 1, mobile: false});
  await send('Page.navigate', {url: origin + '/'});
  // The weight that drawn.js gives a drawing under the word, at the sheet's own size (1 CSS px is one unit): the edge fade only.
  const expression = '(async () => { for (let i = 0; i < 100 && !window.engraving; i++) await new Promise((done) => setTimeout(done, 50));' +
    'const cv = document.querySelector("canvas"); cv.style.backgroundColor = ' + JSON.stringify(one.ground) + '; cv.style.color = ' + JSON.stringify(one.ink) + ';' +
    'const low = ' + (one.night ? 70 : 190) + ', soft = (v) => { const x = Math.max(0, Math.min(1, v)); return x * x * (3 - 2 * x); };' +
    'const weight = (x, y) => { const side = Math.min(x, 1350 - x) / 210, end = Math.min(y / 150, (900 - y) / low); return soft(1 - Math.hypot(Math.max(0, 1 - side), Math.max(0, 1 - end))); };' +
    'const made = await window.engraving(cv, {file: ' + JSON.stringify(one.file) + ', ink: ' + JSON.stringify(one.colours) + ', night: ' + JSON.stringify(one.day) + ', loose: true, place: (w) => ({s: w / 1350, x: 0, y: 0}), weight});' +
    'await made.layout(); if (cv.width !== 1350 || cv.height !== 900) throw Error("canvas " + cv.width + "x" + cv.height); return cv.toDataURL("image/png"); })()';
  const r = await send('Runtime.evaluate', {expression, returnByValue: true, awaitPromise: true});
  if (r.exceptionDetails || !r.result || typeof r.result.value !== 'string') { console.log('FAIL ' + one.name + ': ' + JSON.stringify(r.exceptionDetails || r).slice(0, 300)); failed++; continue; }
  fs.writeFileSync(path.join(folder, 'parity', one.name + '-js.png'), Buffer.from(r.result.value.split(',')[1], 'base64'));
  console.log('ok   ' + one.name + ': painted by engraving.js');
  await raw('Target.closeTarget', {targetId});
}
finish(failed ? 1 : 0);
