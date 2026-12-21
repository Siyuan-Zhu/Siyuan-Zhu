// The drawn page gives up before its first paint only when the drawing file fails or stops arriving (8 s without a new byte), never while bytes come.
// Headless Chrome on the site that tests/test_drawn_browser/make_site.py builds. Nothing leaves 127.0.0.1.
//   python -m tests.test_drawn_browser.make_site FOLDER
//   node tests/test_drawn_give_up_browser/check.mjs FOLDER
// The server sends the drawing file (figure[data-file]) in one of three ways, one for each load: steady and slow (the whole file in about 25 s, well past the old
// wall of 20 s), a stall (half the file within 3 s, then nothing for 30 s) and a 404. Times are the page's own: the stall is measured from the last byte that the server wrote.
// Chrome is found at CHROME or at the usual place on a Mac; without it the check says SKIP and ends with 0.
import fs from 'node:fs';
import http from 'node:http';
import os from 'node:os';
import path from 'node:path';
import {spawn} from 'node:child_process';

const folder = process.argv[2], chrome = process.env.CHROME || '/Applications/Google Chrome.app/Contents/MacOS/Google Chrome';
if (!folder) { console.error('usage: node check.mjs FOLDER'); process.exit(2); }
if (!fs.existsSync(chrome)) { console.log('SKIP: no Chrome at ' + chrome); process.exit(0); }
const wait = (ms) => new Promise((done) => setTimeout(done, ms));
const site = path.join(folder, 'site'), night = Object.keys(JSON.parse(fs.readFileSync(path.join(folder, 'nights.json'), 'utf8')))[0];
const policy = fs.readFileSync(path.join(site, '.htaccess'), 'utf8').match(/Content-Security-Policy "([^"]+)"/)[1].replace('media-src ', "media-src 'self' ");
const kinds = {'.html': 'text/html; charset=utf-8', '.css': 'text/css', '.js': 'text/javascript', '.svg': 'image/svg+xml', '.webp': 'image/webp', '.woff2': 'font/woff2'};
const SLOW = 25000, PARTS = 50;
let how = 'steady', lastByte = 0;
const server = http.createServer((request, response) => {
  const address = request.url.split('?')[0], head = {'content-security-policy': policy};
  let name = path.join(site, address);
  if (fs.existsSync(name) && fs.statSync(name).isDirectory()) name = path.join(name, 'index.html');
  if (!fs.existsSync(name)) { response.writeHead(404, {...head, 'content-type': 'text/plain'}); return response.end('no'); }
  const data = fs.readFileSync(name);
  if (!/\/drawing\.[0-9a-f]+\.bin$/.test(address)) { response.writeHead(200, {...head, 'content-type': kinds[path.extname(name)] || 'application/octet-stream'}); return response.end(data); }
  if (how === 'missing') { response.writeHead(404, {...head, 'content-type': 'text/plain'}); return response.end('no'); }
  response.writeHead(200, {...head, 'content-type': 'application/octet-stream', 'content-length': data.length});
  const size = Math.ceil(data.length / PARTS), until = how === 'stall' ? Math.floor(PARTS / 2) : PARTS;
  let part = 0, timer;
  const send = () => {
    if (part < until) { response.write(data.subarray(part * size, (part + 1) * size)); lastByte = Date.now(); part++; timer = setTimeout(send, how === 'stall' ? 100 : SLOW / PARTS); }
    else if (how === 'stall') timer = setTimeout(() => response.destroy(), 30000);
    else response.end();
  };
  response.on('close', () => clearTimeout(timer));
  send();
});
await new Promise((done) => server.listen(0, '127.0.0.1', done));
const origin = 'http://127.0.0.1:' + server.address().port;

const profile = fs.mkdtempSync(path.join(process.env.TMPDIR || os.tmpdir(), 'give-up-check-'));
const child = spawn(chrome, ['--headless=new', '--mute-audio', '--remote-debugging-port=0', '--user-data-dir=' + profile, '--no-first-run', '--disable-background-networking',
  '--hide-scrollbars', '--host-resolver-rules=MAP * ~NOTFOUND, EXCLUDE 127.0.0.1', 'about:blank'], {stdio: 'ignore'});
const finish = (code) => { try { child.kill('SIGKILL'); } catch {} server.closeAllConnections(); server.close(); try { fs.rmSync(profile, {recursive: true, force: true, maxRetries: 8, retryDelay: 150}); } catch {} process.exit(code); };
setTimeout(() => { console.log('FAIL took more than 300 s'); finish(1); }, 300000);
let port;
for (let i = 0; i < 600 && !port; i++) { await wait(100); try { port = fs.readFileSync(path.join(profile, 'DevToolsActivePort'), 'utf8').split('\n')[0]; } catch {} }
const ws = new WebSocket((await (await fetch('http://127.0.0.1:' + port + '/json/version')).json()).webSocketDebuggerUrl);
await new Promise((done) => { ws.onopen = done; });
let id = 0;
const open = new Map();
const raw = (method, params = {}, sessionId) => new Promise((done) => { open.set(++id, done); ws.send(JSON.stringify({id, method, params, sessionId})); });
ws.onmessage = ({data}) => { const message = JSON.parse(data); if (message.id) { open.get(message.id)(message.result || message.error); open.delete(message.id); } };
let failed = 0;
const check = (name, ok, got) => { console.log((ok ? 'ok   ' : 'FAIL ') + name + (ok ? '' : '  got ' + JSON.stringify(got))); if (!ok) failed++; };

// One load in its own context, watched every 100 ms until the page has ended (drawn, or given back) or the time is up. Gives what it saw, with times in seconds
// from the start of the load and from the last byte that the server wrote.
const load = async (mode, limit) => {
  // busy: the stall, while the page keeps finishing other requests every 1.5 s. Those must not keep a stopped drawing waiting.
  how = mode === 'busy' ? 'stall' : mode;
  lastByte = 0;
  const {browserContextId} = await raw('Target.createBrowserContext'), {targetId} = await raw('Target.createTarget', {url: 'about:blank', browserContextId});
  const {sessionId} = await raw('Target.attachToTarget', {targetId, flatten: true});
  await raw('Page.enable', {}, sessionId);
  await raw('Emulation.setDeviceMetricsOverride', {width: 1440, height: 900, deviceScaleFactor: 1, mobile: false}, sessionId);
  const start = Date.now(), seen = {};
  await raw('Page.navigate', {url: origin + '/' + night + '/'}, sessionId);
  const read = async () => (await raw('Runtime.evaluate', {expression: '({picture: document.documentElement.dataset.picture, in: document.documentElement.dataset.in, fallback: document.documentElement.dataset.fallback})', returnByValue: true}, sessionId)).result?.value;
  let other = 0;
  for (let now = Date.now(); now - start < limit; now = Date.now()) {
    if (mode === 'busy' && now - other > 1500) { other = now; await raw('Runtime.evaluate', {expression: "fetch('./?other=' + Date.now()).catch(() => {})"}, sessionId); }
    const state = await read();
    if (state?.fallback) { seen.fallback = state.fallback; seen.at = now; Object.assign(seen, state); break; }
    if (['done', 'late', 'cut'].includes(state?.in)) { Object.assign(seen, state); seen.at = now; break; }
    await wait(100);
  }
  if (seen.at && !seen.fallback) { await wait(1500); Object.assign(seen, await read()); }
  await raw('Target.disposeBrowserContext', {browserContextId});
  const out = {...seen, after: seen.at && (seen.at - start) / 1000, sinceLast: seen.at && lastByte && (seen.at - lastByte) / 1000};
  console.log('     ' + mode + ': ' + JSON.stringify(out));
  return out;
};

const steady = await load('steady', 60000);
check('a slow, steady drawing file (about 25 s) is drawn, never given back', steady.fallback === undefined && steady.picture === 'template' && ['done', 'late', 'cut'].includes(steady.in), steady);
const stall = await load('stall', 40000);
check('a drawing file that stops half way is given back as "late", 8 to 12 s after its last byte', stall.fallback === 'late' && stall.sinceLast >= 8 && stall.sinceLast <= 12, stall);
const busy = await load('busy', 40000);
check('a drawing file that stops half way while other requests keep finishing is still given back as "late", 8 to 12 s after its last byte', busy.fallback === 'late' && busy.sinceLast >= 8 && busy.sinceLast <= 12, busy);
const missing = await load('missing', 20000);
check('a drawing file that is not there (404) is given back within 2 s, and not as "late"', !!missing.fallback && missing.fallback !== 'late' && missing.after <= 2.5, missing);
console.log(failed ? 'FAILED ' + failed : 'ALL OK');
finish(failed ? 1 : 0);
