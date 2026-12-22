// A local check that the night page's word can be read within 2 s on a slow phone line, in headless Chrome. Nothing leaves 127.0.0.1.
//   python -m tests.test_slow_line_browser.make_site FOLDER        (needs raqm; add --block to see the check fail)
//   node tests/test_slow_line_browser/check.mjs FOLDER
// The line is 1.6 Mbit/s down with 150 ms of delay, the CPU is 4 times slower, the phone is 390 by 844 at 3 pixels to the point.
// Each load has its own browser context and no cache. The server packs text as the host does: brotli, else gzip.
// A third page is the heaviest night padded to 600 kB as sent, so that the check binds at the limit that the build will have.
// t_word is the first frame in which the word begins to appear: its text has a box, it is visible with an opacity above 0, and its face is loaded. A held
// word that fades in counts from the start of its fade; t_full (opacity at least 0.9) and t_laid (any opacity) are logged beside it. The text's own box
// counts: a drawn page sets the word's line height to 0, so the element has no height while its letters show. A page passes when the median of 5 loads is at most 2000 ms.
// Chrome is found at CHROME or at the usual place on a Mac; without it the check says SKIP and ends with 0. Its profile is deleted at the end.
import fs from 'node:fs';
import http from 'node:http';
import os from 'node:os';
import path from 'node:path';
import zlib from 'node:zlib';
import {spawn} from 'node:child_process';

const folder = process.argv[2], chrome = process.env.CHROME || '/Applications/Google Chrome.app/Contents/MacOS/Google Chrome';
if (!folder) { console.error('usage: node check.mjs FOLDER'); process.exit(2); }
if (!fs.existsSync(chrome)) { console.log('SKIP: no Chrome at ' + chrome); process.exit(0); }
const LOADS = 5, LIMIT = 2000;
const wait = (ms) => new Promise((done) => setTimeout(done, ms));
const site = path.join(folder, 'site'), {night: heavy, padded, as_sent: paddedBytes} = JSON.parse(fs.readFileSync(path.join(folder, 'heavy.json'), 'utf8'));
const policy = fs.readFileSync(path.join(site, '.htaccess'), 'utf8').match(/Content-Security-Policy "([^"]+)"/)[1];
const kinds = {'.html': 'text/html; charset=utf-8', '.css': 'text/css', '.js': 'text/javascript', '.svg': 'image/svg+xml', '.webp': 'image/webp', '.woff2': 'font/woff2'};
const packed = new Map();
// Text is packed once at the start, so that the time of packing is not part of a load.
const pack = (name) => {
  const data = fs.readFileSync(name);
  if (!['.html', '.css', '.js', '.svg'].includes(path.extname(name))) return {data};
  return {data, br: zlib.brotliCompressSync(data), gzip: zlib.gzipSync(data, {level: 9})};
};
// /ground/ is the front page with its word in the colour of the ground and a drawing that never comes: the word must never count there.
const held = [];
const server = http.createServer((request, response) => {
  const address = request.url.split('?')[0];
  if (address.startsWith('/hold/')) return held.push(response);
  if (address === '/a/fade.css') { response.writeHead(200, {'content-type': 'text/css'}); return response.end('.word{animation:fade-check .3s linear .7s both!important}@keyframes fade-check{from{opacity:0}to{opacity:1}}'); }
  if (address === '/fade/') {
    const page = fs.readFileSync(path.join(site, '2030-04-06', 'index.html'), 'utf8').replace('<meta charset="utf-8">', '<meta charset="utf-8"><link rel="stylesheet" href="/a/fade.css">');
    response.writeHead(200, {'content-type': 'text/html; charset=utf-8', 'content-security-policy': policy}); return response.end(page);
  }
  if (address === '/a/ground.css') { response.writeHead(200, {'content-type': 'text/css'}); return response.end('html,html[data-state]{background:rgb(1,2,3)!important}.word{color:rgb(1,2,3)!important;opacity:1!important;animation:none!important;visibility:visible!important}'); }
  if (address === '/ground/') {
    const page = fs.readFileSync(path.join(site, 'index.html'), 'utf8').replace('<meta charset="utf-8">', '<meta charset="utf-8"><link rel="stylesheet" href="/a/ground.css">').replace(/data-file="\/[^"]+"/, 'data-file="/hold/drawing.bin"');
    response.writeHead(200, {'content-type': 'text/html; charset=utf-8', 'content-security-policy': policy}); return response.end(page);
  }
  let name = path.join(site, address);
  if (fs.existsSync(name) && fs.statSync(name).isDirectory()) name = path.join(name, 'index.html');
  if (!fs.existsSync(name)) { response.writeHead(404, {'content-type': 'text/plain'}); return response.end('no'); }
  if (!packed.has(name)) packed.set(name, pack(name));
  const file = packed.get(name), accepts = String(request.headers['accept-encoding'] || '');
  const how = file.br ? (/\bbr\b/.test(accepts) ? 'br' : /\bgzip\b/.test(accepts) ? 'gzip' : '') : '';
  const body = how ? file[how] : file.data;
  response.writeHead(200, {'content-type': kinds[path.extname(name)] || 'application/octet-stream', 'content-length': body.length, 'content-security-policy': policy,
    ...(file.br && {vary: 'Accept-Encoding'}), ...(how && {'content-encoding': how})});
  response.end(body);
});
await new Promise((done) => server.listen(0, '127.0.0.1', done));
const origin = 'http://127.0.0.1:' + server.address().port;

const profile = fs.mkdtempSync(path.join(process.env.TMPDIR || os.tmpdir(), 'slow-line-'));
const child = spawn(chrome, ['--headless=new', '--mute-audio', '--remote-debugging-port=0', '--user-data-dir=' + profile, '--no-first-run', '--disable-background-networking',
  '--hide-scrollbars', '--host-resolver-rules=MAP * ~NOTFOUND, EXCLUDE 127.0.0.1', 'about:blank'], {stdio: 'ignore'});
const finish = (code) => { try { child.kill('SIGKILL'); } catch {} server.close(); try { fs.rmSync(profile, {recursive: true, force: true, maxRetries: 8, retryDelay: 150}); } catch {} process.exit(code); };
setTimeout(() => { console.log('FAIL took more than 900 s'); finish(1); }, 900000);
let port;
for (let i = 0; i < 600 && !port; i++) { await wait(100); try { port = fs.readFileSync(path.join(profile, 'DevToolsActivePort'), 'utf8').split('\n')[0]; } catch {} }
const ws = new WebSocket((await (await fetch('http://127.0.0.1:' + port + '/json/version')).json()).webSocketDebuggerUrl);
await new Promise((done) => { ws.onopen = done; });
let id = 0;
const open = new Map(), pages = new Map();
const raw = (method, params = {}, sessionId) => new Promise((done) => { open.set(++id, done); ws.send(JSON.stringify({id, method, params, sessionId})); });
ws.onmessage = ({data}) => {
  const message = JSON.parse(data), page = pages.get(message.sessionId);
  if (message.id) { open.get(message.id)(message.result || message.error); open.delete(message.id); return; }
  if (!page) return;
  const {params} = message;
  if (message.method === 'Network.requestWillBeSent' && !page.document) page.document = {id: params.requestId, stamp: params.timestamp, wall: params.wallTime};
  if (message.method === 'Network.loadingFinished') page.finished.push({stamp: params.timestamp, bytes: params.encodedDataLength});
};

// Runs before the page: in each frame it looks for the box of the text of .word, shown, and a loaded face of its family and style, and keeps the times of the
// first frames in which the word is laid out, begins to appear and is fully there.
const watch = `(() => { const look = () => {
  const word = document.querySelector('.word');
  if (word) {
    const style = getComputedStyle(word), text = document.createRange(), family = style.fontFamily.split(',')[0].trim().replaceAll('"', '').replaceAll("'", '');
    const loaded = [...document.fonts].some((face) => face.status === 'loaded' && face.family.replaceAll('"', '').replaceAll("'", '') === family && face.style === style.fontStyle);
    text.selectNodeContents(word);
    const box = text.getBoundingClientRect();
    // The ground is painted on html. A word set in the colour of the ground shows only through the strokes round it: then it counts once the drawing has begun to paint.
    const ground = getComputedStyle(document.documentElement).backgroundColor, shown = style.color !== ground || ['cut', 'late', 'done'].includes(document.documentElement.dataset.in);
    const opacity = Number(style.opacity), there = box.width > 0 && box.height > 0 && style.visibility === 'visible' && shown && loaded;
    if (there && window.tLaid === undefined) window.tLaid = performance.now();
    if (there && opacity > 0 && window.tWord === undefined) window.tWord = performance.now();
    if (there && opacity >= .9) { window.tFull = performance.now(); return; }
  }
  requestAnimationFrame(look); };
  requestAnimationFrame(look); })();`;
const load = async (address, longest = 30000) => {
  const browserContextId = (await raw('Target.createBrowserContext')).browserContextId, targetId = (await raw('Target.createTarget', {url: 'about:blank', browserContextId})).targetId;
  const session = (await raw('Target.attachToTarget', {targetId, flatten: true})).sessionId, page = {finished: []}, send = (method, params) => raw(method, params, session);
  pages.set(session, page);
  for (const domain of ['Network', 'Page']) await send(domain + '.enable');
  await send('Network.setCacheDisabled', {cacheDisabled: true});
  await send('Network.emulateNetworkConditions', {offline: false, latency: 150, downloadThroughput: 200000, uploadThroughput: 93750});
  await send('Emulation.setCPUThrottlingRate', {rate: 4});
  await send('Emulation.setDeviceMetricsOverride', {width: 390, height: 844, deviceScaleFactor: 3, mobile: true});
  await send('Page.addScriptToEvaluateOnNewDocument', {source: watch});
  await send('Page.navigate', {url: origin + address});
  const ask = async (expression) => (await send('Runtime.evaluate', {expression, returnByValue: true})).result?.value;
  let t, full, laid;
  for (let spent = 0; spent < longest && full === undefined; spent += 50) { await wait(50); full = await ask('window.tFull'); }
  t = await ask('window.tWord'); laid = await ask('window.tLaid');
  const origin0 = t === undefined ? undefined : await ask('performance.timeOrigin');
  pages.delete(session);
  await raw('Target.disposeBrowserContext', {browserContextId});
  if (t === undefined) return {t_word: null, t_full: null, t_laid: laid === undefined ? null : Math.round(laid), bytes_word: null};
  // A finish counts when its time, on the clock of the document request, is before the frame in which the word was readable.
  const {stamp, wall} = page.document, sent = wall * 1000, readable = origin0 + t;
  const bytes_word = page.finished.filter((one) => sent + (one.stamp - stamp) * 1000 <= readable).reduce((sum, one) => sum + one.bytes, 0);
  return {t_word: Math.round(t), t_full: full === undefined ? null : Math.round(full), t_laid: Math.round(laid), bytes_word};
};
// The rule for a word in the colour of the ground must hold it back while the drawing has not begun.
const ground = await load('/ground/', 6000);
console.log(JSON.stringify({page: 'ground', expect: 'never', ...ground}));
for (const response of held) response.destroy();
if (ground.t_word !== null) { console.log('FAIL a word in the colour of the ground counted before the drawing began'); finish(1); }
// A word laid out, held 0.7 s, then faded in over 0.3 s must count from the start of its fade: 0.7 s after it is laid out, not at layout and not at the end.
const fade = await load('/fade/');
console.log(JSON.stringify({page: 'fade', expect: 'from the start of the fade', ...fade}));
const waited = fade.t_word === null ? null : fade.t_word - fade.t_laid;
if (waited === null || Math.abs(waited - 700) > 150 || !(fade.t_full - fade.t_word > 150)) { console.log('FAIL the word did not count from the start of its fade'); finish(1); }
const median = (list) => [...list].sort((a, b) => a - b)[list.length >> 1];
let failed = 0;
for (const [name, address] of [['night', '/' + heavy + '/'], ['front', '/'], ['padded', '/' + padded + '/']]) {
  const results = [];
  for (let n = 1; n <= LOADS; n++) { const one = await load(address); results.push(one); console.log(JSON.stringify({page: name, address, load: n, ...one})); }
  const times = results.map((one) => one.t_word ?? Infinity), pass = median(times) <= LIMIT;
  if (!pass) failed++;
  console.log(JSON.stringify({summary: name, address, median_t_word: median(times), median_bytes_word: median(results.map((one) => one.bytes_word ?? 0)), ...(name === 'padded' && {as_sent: paddedBytes}), limit: LIMIT, pass}));
}
console.log(failed ? 'FAILED ' + failed : 'ALL OK');
finish(failed ? 1 : 0);
