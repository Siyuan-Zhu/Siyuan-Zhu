// The two P0 behaviours of the drawn page, in headless Chrome, on the site that make_site.py builds. Nothing leaves 127.0.0.1.
//   python -m tests.test_drawn_browser.make_site FOLDER
//   node tests/test_drawn_browser/p0.mjs FOLDER
// race: the bar opens (data-sound="here") while the drawing file is still on its way, on a slow line and on a fast one with a warm cache. Each load must
// stay drawn: after 12 s no photograph, no fallback, data-in "done" and a canvas in the figure.
// colour: the piece plays (muted) and the reader moves the slider to 0, 25, 50, 75 and 100 % and then back to 10 %. At each place the colour of the
// drawing must be that of the prototype pace for the place of the music: more at each step forward, less after the step back. Desktop and phone, with and
// without reduced motion.
// Chrome is found at CHROME or at the usual place on a Mac; without it the check says SKIP and ends with 0.
import fs from 'node:fs';
import http from 'node:http';
import os from 'node:os';
import path from 'node:path';
import {spawn} from 'node:child_process';

const folder = process.argv[2], chrome = process.env.CHROME || '/Applications/Google Chrome.app/Contents/MacOS/Google Chrome';
if (!folder) { console.error('usage: node p0.mjs FOLDER'); process.exit(2); }
if (!fs.existsSync(chrome)) { console.log('SKIP: no Chrome at ' + chrome); process.exit(0); }
const wait = (ms) => new Promise((done) => setTimeout(done, ms));
const site = path.join(folder, 'site'), nights = JSON.parse(fs.readFileSync(path.join(folder, 'nights.json'), 'utf8'));
const policy = fs.readFileSync(path.join(site, '.htaccess'), 'utf8').match(/Content-Security-Policy "([^"]+)"/)[1].replace('media-src ', "media-src 'self' ");
const kinds = {'.html': 'text/html; charset=utf-8', '.css': 'text/css', '.js': 'text/javascript', '.svg': 'image/svg+xml', '.webp': 'image/webp', '.woff2': 'font/woff2'};

// The prototype pace, from drawn.js itself: the share of the sheet that has its colour at a place of the piece.
const source = fs.readFileSync(new URL('../../src/sound/assets/drawn.js', import.meta.url), 'utf8');
const block = /\/\/ pace: begin[\s\S]*?\/\/ pace: end/.exec(source);
if (!block) { console.log('FAIL drawn.js has no block between "pace: begin" and "pace: end"'); process.exit(1); }
const {share} = new Function(block[0] + '\nreturn {share};')();

const silence = (seconds) => {
  const data = Buffer.alloc(44 + 8000 * seconds, 128);
  data.write('RIFF', 0); data.writeUInt32LE(data.length - 8, 4); data.write('WAVEfmt ', 8); data.writeUInt32LE(16, 16); data.writeUInt16LE(1, 20); data.writeUInt16LE(1, 22);
  data.writeUInt32LE(8000, 24); data.writeUInt32LE(8000, 28); data.writeUInt16LE(1, 32); data.writeUInt16LE(8, 34); data.write('data', 36); data.writeUInt32LE(data.length - 44, 40);
  return data;
};
// line.slow: how long the drawing file waits before its answer. line.cache: whether the files other than the pages may be kept by the browser.
const line = {slow: 0, cache: false};
let sound;
const server = http.createServer(async (request, response) => {
  const address = request.url.split('?')[0], keep = line.cache ? {'cache-control': 'public, max-age=600'} : {'cache-control': 'no-store'};
  const give = (data, kind, code = 200, more = {}) => { response.writeHead(code, {'content-type': kind, 'content-length': data.length, 'content-security-policy': policy, ...more}); response.end(data); };
  if (address === '/sound') {
    const range = /bytes=(\d+)-(\d*)/.exec(request.headers.range || ''), from = range ? Number(range[1]) : 0, to = range && range[2] ? Math.min(Number(range[2]), sound.length - 1) : sound.length - 1;
    return give(sound.subarray(from, to + 1), 'audio/wav', range ? 206 : 200, {'accept-ranges': 'bytes', ...(range && {'content-range': 'bytes ' + from + '-' + to + '/' + sound.length})});
  }
  if (address.startsWith('/photo/')) return give(fs.readFileSync(path.join(folder, address.slice(7))), 'image/jpeg', 200, keep);
  let name = path.join(site, address);
  if (fs.existsSync(name) && fs.statSync(name).isDirectory()) name = path.join(name, 'index.html');
  if (!fs.existsSync(name)) return give(Buffer.from('no'), 'text/plain', 404);
  let data = fs.readFileSync(name);
  if (name.endsWith('.html')) {
    const day = address.split('/')[1];
    data = data.toString().replace(/(<audio[^>]*src=")[^"]+/g, (all, start) => start + '/sound').replace(/https:\/\/images\.unsplash\.com\/[^"\s]+/g, '/photo/' + day + '.jpg');
    const seconds = data.match(/data-seconds="(\d+)/);
    if (seconds) sound ||= silence(Number(seconds[1]));
    return give(Buffer.from(data), kinds['.html'], 200, {'cache-control': 'no-store'});
  }
  if (name.endsWith('.bin') && line.slow) await wait(line.slow);
  return give(data, kinds[path.extname(name)] || 'application/octet-stream', 200, keep);
});
await new Promise((done) => server.listen(0, '127.0.0.1', done));
const origin = 'http://127.0.0.1:' + server.address().port;

const profile = fs.mkdtempSync(path.join(process.env.TMPDIR || os.tmpdir(), 'drawn-p0-'));
const child = spawn(chrome, ['--headless=new', '--mute-audio', '--autoplay-policy=no-user-gesture-required', '--remote-debugging-port=0', '--user-data-dir=' + profile, '--no-first-run', '--disable-background-networking',
  '--hide-scrollbars', '--host-resolver-rules=MAP * ~NOTFOUND, EXCLUDE 127.0.0.1', 'about:blank'], {stdio: 'ignore'});
const finish = (code) => { try { child.kill('SIGKILL'); } catch {} server.close(); try { fs.rmSync(profile, {recursive: true, force: true, maxRetries: 8, retryDelay: 150}); } catch {} process.exit(code); };
setTimeout(() => { console.log('FAIL took more than 900 s'); finish(1); }, 900000);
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

// Runs before the page: when the bar opened and when the drawing came (ms of the page's clock), the last place that bar.js sent, and the drawing that
// engraving.js made (its p is the share of the sheet that has its colour).
const watch = `(() => { const seen = window.seen = {};
  new MutationObserver(() => { const d = document.documentElement.dataset; if (d.sound === 'here' && !('sound' in seen)) seen.sound = performance.now(); if (d.in && d.in !== 'wait' && !('drawing' in seen)) seen.drawing = performance.now(); })
    .observe(document.documentElement, {attributes: true, attributeFilter: ['data-sound', 'data-in']});
  document.addEventListener('reach', ({detail}) => { seen.reach = detail.reach; });
  let made;
  Object.defineProperty(window, 'engraving', {configurable: true, get: () => made, set: (make) => { made = async (...all) => { const drawing = await make(...all); seen.made = drawing; return drawing; }; }}); })();`;

/* One page in its own context. reload: the same page once more in the same context, from the cache. */
const visit = async (day, {width = 1440, height = 900, media, reload} = {}, use) => {
  const browserContextId = (await raw('Target.createBrowserContext')).browserContextId, targetId = (await raw('Target.createTarget', {url: 'about:blank', browserContextId})).targetId;
  const session = (await raw('Target.attachToTarget', {targetId, flatten: true})).sessionId, send = (method, params) => raw(method, params, session), page = {send};
  for (const domain of ['Runtime', 'Network', 'Page']) await send(domain + '.enable');
  await send('Emulation.setDeviceMetricsOverride', {width, height, deviceScaleFactor: 1, mobile: width < 600});
  if (media) await send('Emulation.setEmulatedMedia', {features: media});
  await send('Page.addScriptToEvaluateOnNewDocument', {source: watch});
  page.ask = async (expression) => { const r = await send('Runtime.evaluate', {expression, returnByValue: true, awaitPromise: true, userGesture: true}); return r.exceptionDetails ? 'EXCEPTION ' + JSON.stringify(r.exceptionDetails).slice(0, 300) : r.result.value; };
  page.until = async (expression, ms = 30000) => { for (let spent = 0; spent < ms; spent += 100) { if (await page.ask('!!(' + expression + ')') === true) return true; await wait(100); } return false; };
  await send('Page.navigate', {url: origin + '/' + day + '/'});
  if (reload) { await page.until('document.documentElement.dataset.in === "done"'); await send('Page.reload', {}); await wait(200); }
  await use(page);
  await raw('Target.disposeBrowserContext', {browserContextId});
};

const drawnState = '(() => { const d = document.documentElement.dataset; return {picture: d.picture ?? null, fallback: d.fallback ?? null, in: d.in ?? null, sound: d.sound ?? null, canvas: document.querySelectorAll("figure canvas").length, seen: window.seen}; })()';
const days = Object.keys(nights);

// (a) The race. A slow line: the drawing file waits 2 to 3 s while the pictures are there at once, so the bar opens first. A fast line with a warm
// cache: everything is there at once and the bar and the drawing come together.
for (let i = 0; i < 10; i++) {
  const day = days[i % days.length], slow = 2000 + 100 * i;
  Object.assign(line, {slow, cache: false});
  await visit(day, {}, async (page) => {
    await wait(12000);
    const now = await page.ask(drawnState), name = 'race, slow drawing ' + slow + ' ms, load ' + (i + 1) + ' (' + nights[day] + ')';
    console.log('info ' + name + ': bar at ' + Math.round(now.seen.sound) + ' ms, drawing at ' + Math.round(now.seen.drawing) + ' ms');
    check(name + ': after 12 s the page is still drawn', now.picture !== 'photograph' && now.fallback === null && now.in === 'done' && now.canvas >= 1, now);
  });
}
// The bar opens at 5 s at the latest: a drawing 6 s late always comes after it.
for (let i = 0; i < 4; i++) {
  const day = days[i % days.length];
  Object.assign(line, {slow: 6000, cache: false});
  await visit(day, {}, async (page) => {
    await wait(14000);
    const now = await page.ask(drawnState), name = 'race, drawing 6 s late, load ' + (i + 1) + ' (' + nights[day] + ')';
    check(name + ': the bar opened before the drawing came', now.seen.sound !== undefined && now.seen.drawing !== undefined && now.seen.sound < now.seen.drawing, now);
    check(name + ': after 14 s the page is still drawn', now.picture !== 'photograph' && now.fallback === null && now.in === 'done' && now.canvas >= 1, now);
  });
}
for (let i = 0; i < 10; i++) {
  const day = days[i % days.length];
  Object.assign(line, {slow: 0, cache: true});
  await visit(day, {reload: true}, async (page) => {
    await wait(12000);
    const now = await page.ask(drawnState), name = 'race, fast line and warm cache, load ' + (i + 1) + ' (' + nights[day] + ')';
    check(name + ': after 12 s the page is still drawn', now.picture !== 'photograph' && now.fallback === null && now.in === 'done' && now.canvas >= 1 && now.sound === 'here', now);
  });
}
Object.assign(line, {slow: 0, cache: false});

// (b) The colour both ways. The colour amount: of every 4th pixel in each direction of the canvas, the share whose saturation (largest channel less
// smallest) is above 45 of 255. Ink and ground are grey; only the photograph's colour passes.
const amount = `(() => { const canvas = document.querySelector('figure canvas'), d = canvas.getContext('2d').getImageData(0, 0, canvas.width, canvas.height).data; let seen = 0, coloured = 0;
  for (let y = 0; y < canvas.height; y += 4) for (let x = 0; x < canvas.width; x += 4) { const i = 4 * (y * canvas.width + x); seen++; if (Math.max(d[i], d[i + 1], d[i + 2]) - Math.min(d[i], d[i + 1], d[i + 2]) > 45) coloured++; }
  return coloured / seen; })()`;
// A press on the slider at this share of its width, as a reader's mouse makes it.
const slide = async (page, part) => {
  const box = await page.ask('(() => { const track = document.querySelector(".track"); track.scrollIntoView({block: "center"}); const box = track.getBoundingClientRect(); return [box.left, box.top, box.width, box.height]; })()');
  const x = Math.min(box[0] + box[2] - .5, Math.max(box[0] + .5, box[0] + part * box[2])), y = box[1] + box[3] / 2;
  for (const type of ['mouseMoved', 'mousePressed', 'mouseReleased']) await page.send('Input.dispatchMouseEvent', {type, x, y, button: 'left', buttons: type === 'mousePressed' ? 1 : 0, clickCount: 1});
};
const places = [0, .25, .5, .75, 1, .1];
for (const calm of [false, true]) for (const [width, height] of [[1440, 900], [390, 844]]) await visit(days[0], {width, height, media: calm ? [{name: 'prefers-reduced-motion', value: 'reduce'}] : undefined}, async (page) => {
  const name = 'colour both ways, ' + width + (calm ? ', less motion' : '');
  const ready = await page.until('document.documentElement.dataset.in === "done" && document.documentElement.dataset.sound === "here" && document.querySelectorAll("figure canvas").length === 1 && window.seen.made');
  const {seconds, shape} = await page.ask('(() => { const bar = document.querySelector(".bar").dataset; return {seconds: Number(bar.seconds), shape: (bar.shape || "").split(" ").filter(Boolean).map((value) => value / 100)}; })()');
  await page.ask('document.querySelector(".mark").click()');
  const played = await page.until('document.querySelector("audio").currentTime > .3', 15000);
  const got = [];
  for (const part of places) {
    await slide(page, part);
    // The colour eases for well under a second; 2.5 s lets it settle at the new place (the piece plays on meanwhile, so the place is read again after).
    await wait(2500);
    const reach = await page.ask('window.seen.reach ?? null'), p = await page.ask('window.seen.made.p'), colour = await page.ask(amount);
    got.push({part, reach, p, curve: reach === null ? null : share('prototype', reach, seconds, shape), colour});
  }
  const colours = got.map((each) => each.colour);
  check(name + ': the place of the music follows the slider, back as well as forth', ready && played && got.every((each) => each.reach !== null && Math.abs(each.reach - each.part) < .03), got);
  check(name + ': the colour rises with each step forward, the share of the sheet strictly', colours.slice(1, 5).every((each, i) => each >= colours[i]) && colours[4] > colours[0] + .01 && got.slice(1, 5).every((each, i) => each.p > got[i].p), got);
  check(name + ': the colour drops after the step back to 10 %', colours[5] < colours[4] - .01 && colours[5] < colours[2] && got[5].p < got[4].p - .2, got);
  check(name + ': at each place the share of the sheet in colour is within 10 % of the prototype curve', got.every((each) => each.curve !== null && Math.abs(each.p - each.curve) <= .1), got);
});

console.log(failed ? 'FAILED ' + failed : 'ALL OK');
finish(failed ? 1 : 0);
