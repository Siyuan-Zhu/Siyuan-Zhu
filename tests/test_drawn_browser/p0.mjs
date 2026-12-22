// The two P0 behaviours of the drawn page, in headless Chrome, on the site that make_site.py builds. Nothing leaves 127.0.0.1.
//   python -m tests.test_drawn_browser.make_site FOLDER
//   node tests/test_drawn_browser/p0.mjs FOLDER
// race: the drawing file is late (2 to 3 s, and 6 s), or everything is there at once from a warm cache. Each load must end drawn (no photograph, no
// fallback, data-in "done", a canvas in the figure), and on a drawn page the bar opens only once the drawing is laid out or given back (bar.js).
// hard lines: a cold load on slow 4G, a missing drawing file, a drawing file with a broken seal, a missing ink picture, a press before the drawing is
// done, 10 loads at 4x CPU and 10 at 6x CPU on slow 3G. Each ends drawn, or shows the photograph without ever having painted the drawing, never both;
// and the bar always comes.
// colour: the piece plays (muted) and the reader moves the slider to 0, 25, 50, 75 and 100 % and then back to 10 %. At each place the colour of the
// drawing must be that of the prototype pace for the place of the music: more at each step forward, less after the step back. Desktop and phone, with and
// without reduced motion. The share of the sheet in colour is measured in pixels (pixels, below) and must be within 10 % of the curve's value; the
// share of saturated pixels (amount) depends on how coloured each part of the photograph is, so it is checked for direction only. Any error that the
// page throws, or that a check meets, fails the load.
// Chrome is found at CHROME or at the usual place on a Mac; without it the check says SKIP and ends with 0, except in CI, where it fails.
import fs from 'node:fs';
import http from 'node:http';
import os from 'node:os';
import path from 'node:path';
import {spawn} from 'node:child_process';

const folder = process.argv[2], chrome = process.env.CHROME || '/Applications/Google Chrome.app/Contents/MacOS/Google Chrome';
if (!folder) { console.error('usage: node p0.mjs FOLDER'); process.exit(2); }
if (!fs.existsSync(chrome)) { console.log((process.env.CI ? 'FAIL' : 'SKIP') + ': no Chrome at ' + chrome); process.exit(process.env.CI ? 1 : 0); }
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
// line.fail: 'drawing' (the drawing file is missing), 'seal' (one byte of it is changed), 'ink' (the ink picture is missing).
const line = {slow: 0, cache: false, fail: null};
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
  if ((line.fail === 'drawing' && name.endsWith('.bin')) || (line.fail === 'ink' && name.endsWith('.webp'))) return give(Buffer.from('no'), 'text/plain', 404);
  if (name.endsWith('.bin') && line.fail === 'seal') { data = Buffer.from(data); data[data.length - 6] ^= 0xff; }
  if (name.endsWith('.bin') && line.slow) await wait(line.slow);
  return give(data, kinds[path.extname(name)] || 'application/octet-stream', 200, keep);
});
await new Promise((done) => server.listen(0, '127.0.0.1', done));
const origin = 'http://127.0.0.1:' + server.address().port;

const profile = fs.mkdtempSync(path.join(process.env.TMPDIR || os.tmpdir(), 'drawn-p0-'));
const child = spawn(chrome, ['--headless=new', '--mute-audio', '--autoplay-policy=no-user-gesture-required', '--remote-debugging-port=0', '--user-data-dir=' + profile, '--no-first-run', '--disable-background-networking',
  '--hide-scrollbars', '--host-resolver-rules=MAP * ~NOTFOUND, EXCLUDE 127.0.0.1', 'about:blank'], {stdio: 'ignore'});
const finish = (code) => { try { child.kill('SIGKILL'); } catch {} server.close(); try { fs.rmSync(profile, {recursive: true, force: true, maxRetries: 8, retryDelay: 150}); } catch {} process.exit(code); };
setTimeout(() => { console.log('FAIL took more than 1500 s'); finish(1); }, 1500000);
let port;
for (let i = 0; i < 600 && !port; i++) { await wait(100); try { port = fs.readFileSync(path.join(profile, 'DevToolsActivePort'), 'utf8').split('\n')[0]; } catch {} }
const ws = new WebSocket((await (await fetch('http://127.0.0.1:' + port + '/json/version')).json()).webSocketDebuggerUrl);
await new Promise((done) => { ws.onopen = done; });
let id = 0;
const open = new Map();
const raw = (method, params = {}, sessionId) => new Promise((done) => { open.set(++id, done); ws.send(JSON.stringify({id, method, params, sessionId})); });
// Errors that a page throws, by session: each one fails the load in which it came.
const thrown = new Map();
ws.onmessage = ({data}) => { const message = JSON.parse(data); if (message.id) { open.get(message.id)(message.result || message.error); open.delete(message.id); } else if (message.method === 'Runtime.exceptionThrown' && thrown.has(message.sessionId)) thrown.get(message.sessionId).push(message.params.exceptionDetails.exception?.description || message.params.exceptionDetails.text); };
let failed = 0;
const check = (name, ok, got) => { console.log((ok ? 'ok   ' : 'FAIL ') + name + (ok ? '' : '  got ' + JSON.stringify(got))); if (!ok) failed++; };

// Runs before the page, when there is no root element yet: so it watches the document. When the bar opened, when the drawing began to paint (data-in
// "cut" or "late": the shown-drawn mark), when it was done, when the page gave the photograph back (ms of the page's clock), the last place that bar.js
// sent, and the drawing that engraving.js made (its p is the share of the sheet that has its colour). watching says that all of it is in place.
const watch = `(() => { const seen = window.seen = {watching: false};
  const note = () => { const root = document.documentElement; if (!root) return; const d = root.dataset, now = performance.now();
    if (d.sound === 'here' && !('sound' in seen)) seen.sound = now;
    if ((d.in === 'cut' || d.in === 'late') && !('painted' in seen)) seen.painted = now;
    if (d.in === 'done' && !('done' in seen)) { seen.done = now; if (!('painted' in seen)) seen.painted = now; }
    if (d.fallback !== undefined && !('fallback' in seen)) seen.fallback = now; };
  new MutationObserver(note).observe(document, {attributes: true, subtree: true, attributeFilter: ['data-sound', 'data-in', 'data-fallback']});
  document.addEventListener('reach', ({detail}) => { seen.reach = detail.reach; });
  let made;
  if (!Object.getOwnPropertyDescriptor(window, 'engraving')) Object.defineProperty(window, 'engraving', {configurable: true, get: () => made, set: (make) => { made = async (...all) => { const drawing = await make(...all); seen.made = drawing; return drawing; }; }});
  seen.watching = true; })();`;

/* One page in its own context. reload: the same page once more in the same context, from the cache. */
// cpu: how many times slower the processor is. network: the conditions of DevTools' throttling, with the cache off.
const NETWORKS = {'slow 4G': {latency: 562.5, downloadThroughput: 180000, uploadThroughput: 84375}, 'slow 3G': {latency: 2000, downloadThroughput: 50000, uploadThroughput: 50000}};
const visit = async (day, {width = 1440, height = 900, media, reload, cpu, network, early} = {}, use) => {
  const browserContextId = (await raw('Target.createBrowserContext')).browserContextId, targetId = (await raw('Target.createTarget', {url: 'about:blank', browserContextId})).targetId;
  const session = (await raw('Target.attachToTarget', {targetId, flatten: true})).sessionId, send = (method, params) => raw(method, params, session), page = {send, errors: []};
  thrown.set(session, page.errors);
  for (const domain of ['Runtime', 'Network', 'Page']) await send(domain + '.enable');
  // A phone has two pixels or more for each point of the page. With one, fine strokes blur and the colour reads a tenth lower than any phone shows it.
  await send('Emulation.setDeviceMetricsOverride', {width, height, deviceScaleFactor: width < 600 ? 2 : 1, mobile: width < 600});
  if (media) await send('Emulation.setEmulatedMedia', {features: media});
  await send('Page.addScriptToEvaluateOnNewDocument', {source: watch});
  if (cpu) await send('Emulation.setCPUThrottlingRate', {rate: cpu});
  if (network) { await send('Network.setCacheDisabled', {cacheDisabled: true}); await send('Network.emulateNetworkConditions', {offline: false, ...NETWORKS[network]}); }
  // An expression that throws gives null, and the error fails the load (see the end of visit): no check compares the text of an error.
  page.ask = async (expression) => { const r = await send('Runtime.evaluate', {expression, returnByValue: true, awaitPromise: true, userGesture: true}); if (r.exceptionDetails) { page.errors.push('in a check: ' + (r.exceptionDetails.exception?.description || r.exceptionDetails.text).slice(0, 200)); return null; } return r.result ? r.result.value : null; };
  // While a page loads it may have no root element yet: a wait reads an error there as "not yet", and the checks that follow read the page again.
  page.until = async (expression, ms = 30000) => { for (let spent = 0; spent < ms; spent += 100) { const r = await send('Runtime.evaluate', {expression: '!!(' + expression + ')', returnByValue: true}); if (r.result && r.result.value === true) return true; await wait(100); } return false; };
  await send('Page.navigate', {url: origin + '/' + day + '/'});
  if (reload) { await page.until('document.documentElement.dataset.in === "done"'); await send('Page.reload', {}); await wait(200); }
  // A press on the play mark as soon as there is one: before the drawing is done.
  if (early) { await page.until('document.querySelector(".mark") && window.seen && window.seen.watching', 10000); page.pressedIn = await page.ask('(() => { const d = document.documentElement.dataset.in ?? null; document.querySelector(".mark").click(); return d; })()'); }
  page.watching = await page.until('window.seen && window.seen.watching === true', 10000);
  check('the watcher runs on ' + day + (cpu ? ', cpu ' + cpu + 'x' : '') + (network ? ', ' + network : ''), page.watching, await page.ask('window.seen ?? null'));
  await use(page);
  check('no error on the page of ' + day + (cpu ? ', cpu ' + cpu + 'x' : '') + (network ? ', ' + network : '') + ' or in its checks', page.errors.length === 0, page.errors.slice(0, 3));
  thrown.delete(session);
  await raw('Target.disposeBrowserContext', {browserContextId});
};

const drawnState = '(() => { const d = document.documentElement.dataset; return {picture: d.picture ?? null, fallback: d.fallback ?? null, frozen: d.frozen ?? null, in: d.in ?? null, sound: d.sound ?? null, canvas: document.querySelectorAll("figure canvas").length, played: document.querySelector("audio").currentTime, seen: window.seen ?? null}; })()';
const days = Object.keys(nights);
// The page has decided: drawn and done, or the photograph; and the bar is in. A drawing never ends in the photograph once painted (drawn.js), so no
// longer wait is needed to see a later swap; the bar comes by 20 s at the latest (bar.js).
const decided = 'document.documentElement.dataset.sound === "here" && (document.documentElement.dataset.in === "done" || document.documentElement.dataset.fallback !== undefined)';
const settle = async (page, ms = 60000) => { await page.until(decided, ms); await wait(1000); return page.ask(drawnState); };
const drawnNow = (now) => now.picture !== 'photograph' && now.fallback === null && now.in === 'done' && now.canvas >= 1;
const shown = (now) => now.seen && now.seen.painted !== undefined;
// On a drawn page the bar opens once the drawing is done or given back, or at the 20 s bound.
const ordered = (now) => now.seen && now.seen.sound !== undefined && (now.seen.sound >= Math.min(now.seen.done ?? Infinity, now.seen.fallback ?? Infinity) || now.seen.sound >= 19500);
const told = (now) => 'bar at ' + Math.round(now.seen?.sound) + ' ms, painted at ' + Math.round(now.seen?.painted) + ' ms, done at ' + Math.round(now.seen?.done) + ' ms, photograph at ' + Math.round(now.seen?.fallback) + ' ms';

// (a) The race. A slow line: the drawing file waits 2 to 3 s while the pictures are there at once. A fast line with a warm cache: everything is there
// at once.
for (let i = 0; i < 10; i++) {
  const day = days[i % days.length], slow = 2000 + 100 * i;
  Object.assign(line, {slow, cache: false});
  await visit(day, {}, async (page) => {
    const now = await settle(page), name = 'race, slow drawing ' + slow + ' ms, load ' + (i + 1) + ' (' + nights[day] + ')';
    console.log('info ' + name + ': ' + told(now));
    check(name + ': the page ends drawn', drawnNow(now), now);
    check(name + ': the bar opened once the drawing was done', ordered(now), now);
  });
}
// A drawing 6 s late: the bar, which used to open at 5 s, now waits for it.
for (let i = 0; i < 4; i++) {
  const day = days[i % days.length];
  Object.assign(line, {slow: 6000, cache: false});
  await visit(day, {}, async (page) => {
    const now = await settle(page), name = 'race, drawing 6 s late, load ' + (i + 1) + ' (' + nights[day] + ')';
    check(name + ': the bar opened after the drawing was done', now.seen && now.seen.done !== undefined && now.seen.sound >= now.seen.done, now);
    check(name + ': the page ends drawn', drawnNow(now), now);
  });
}
for (let i = 0; i < 10; i++) {
  const day = days[i % days.length];
  Object.assign(line, {slow: 0, cache: true});
  await visit(day, {reload: true}, async (page) => {
    const now = await settle(page), name = 'race, fast line and warm cache, load ' + (i + 1) + ' (' + nights[day] + ')';
    check(name + ': the page ends drawn and the bar is in', drawnNow(now) && now.sound === 'here', now);
  });
}
Object.assign(line, {slow: 0, cache: false, fail: null});

// (b) Hard lines. Each load ends drawn, or in the photograph without the drawing ever having painted; never both, and the bar always comes.
const either = (name, now) => {
  console.log('info ' + name + ': ' + (drawnNow(now) ? 'drawn' : 'photograph (' + now.fallback + ')') + ', ' + told(now));
  check(name + ': drawn, or the photograph without the drawing ever painted', drawnNow(now) ? !!now.seen && !now.seen.fallback : now.picture === 'photograph' && now.fallback !== null && !shown(now), now);
  check(name + ': the bar came, after the page had decided', now.sound === 'here' && ordered(now), now);
};
for (let i = 0; i < 3; i++) await visit(days[i % days.length], {network: 'slow 4G'}, async (page) => either('slow 4G, cold, load ' + (i + 1), await settle(page, 90000)));
for (const [fail, reason] of [['drawing', 'missing'], ['seal', null], ['ink', 'missing']]) {
  line.fail = fail;
  await visit(days[0], {}, async (page) => {
    const now = await settle(page), name = 'a ' + {drawing: 'missing drawing file', seal: 'drawing file with a broken seal', ink: 'missing ink picture'}[fail];
    check(name + ': the photograph, given before anything of the drawing painted', now.picture === 'photograph' && now.fallback !== null && (!reason || now.fallback === reason) && !shown(now) && now.canvas === 0, now);
    check(name + ': the bar came', now.sound === 'here', now);
  });
}
line.fail = null;
line.slow = 3000;
await visit(days[0], {early: true}, async (page) => {
  const now = await settle(page), name = 'a press before the drawing is done';
  await wait(1500);
  const later = await page.ask(drawnState);
  check(name + ': it came before the drawing was done', page.pressedIn !== 'done', page.pressedIn);
  check(name + ': the page ends drawn, the bar opened after the drawing, and the piece plays', drawnNow(now) && ordered(now) && later.played > 0, later);
});
line.slow = 0;
for (let i = 0; i < 10; i++) await visit(days[i % days.length], {cpu: 4}, async (page) => either('cpu 4x, load ' + (i + 1), await settle(page)));
for (let i = 0; i < 10; i++) await visit(days[i % days.length], {cpu: 6, network: 'slow 3G'}, async (page) => either('cpu 6x and slow 3G, load ' + (i + 1), await settle(page, 120000)));

// (b) The colour both ways. The colour amount: of every 4th pixel in each direction of the canvas, the share whose saturation (largest channel less
// smallest) is above 45 of 255. Ink and ground are grey; only the photograph's colour passes.
const amount = `(() => { const canvas = document.querySelector('figure canvas'), d = canvas.getContext('2d').getImageData(0, 0, canvas.width, canvas.height).data; let seen = 0, coloured = 0;
  for (let y = 0; y < canvas.height; y += 4) for (let x = 0; x < canvas.width; x += 4) { const i = 4 * (y * canvas.width + x); seen++; if (Math.max(d[i], d[i + 1], d[i + 2]) - Math.min(d[i], d[i + 1], d[i + 2]) > 45) coloured++; }
  return coloured / seen; })()`;
// The colour that the sheet shows, in pixels: the canvas now, with the drawing at 0 (ink) and at 1 (all its colour) read in the same moment and then put
// back. Of every pixel that the colour changes (by 24 or more over the three channels), how far it has changed, from 0 to 1; the mean of that over
// those pixels is the share of the sheet in colour. reach and p are read in the same moment.
const pixels = `(() => { const made = window.seen.made, canvas = document.querySelector('figure canvas'), c = canvas.getContext('2d'), p = made.p, reach = window.seen.reach ?? null;
  const read = () => c.getImageData(0, 0, canvas.width, canvas.height).data, now = read(); made.colour(0); const ink = read(); made.colour(1); const full = read(); made.colour(p);
  let room = 0, moved = 0;
  for (let i = 0; i < now.length; i += 4) { const whole = Math.abs(full[i] - ink[i]) + Math.abs(full[i + 1] - ink[i + 1]) + Math.abs(full[i + 2] - ink[i + 2]); if (whole < 24) continue;
    room++; moved += Math.min(1, (Math.abs(now[i] - ink[i]) + Math.abs(now[i + 1] - ink[i + 1]) + Math.abs(now[i + 2] - ink[i + 2])) / whole); }
  return {p, reach, shown: room ? moved / room : null}; })()`;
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
    const colour = await page.ask(amount), seen = await page.ask(pixels) || {}, reach = seen.reach ?? null;
    got.push({part, reach, p: seen.p ?? null, shown: seen.shown ?? null, curve: reach === null ? null : share('prototype', reach, seconds, shape), colour});
  }
  const colours = got.map((each) => each.colour);
  check(name + ': the place of the music follows the slider, back as well as forth', ready && played && got.every((each) => each.reach !== null && Math.abs(each.reach - each.part) < .03), got);
  const numbers = got.every((each) => typeof each.colour === 'number' && typeof each.p === 'number' && typeof each.shown === 'number');
  console.log('info ' + name + ': ' + got.map((each) => each.part + ' -> curve ' + each.curve?.toFixed(3) + ', shown ' + each.shown?.toFixed(3) + ', p ' + each.p?.toFixed(3)).join('; '));
  check(name + ': the colour rises with each step forward, the share of the sheet strictly', numbers && colours.slice(1, 5).every((each, i) => each >= colours[i]) && colours[4] > colours[0] + .01 && got.slice(1, 5).every((each, i) => each.p > got[i].p), got);
  check(name + ': the colour drops after the step back to 10 %', numbers && colours[5] < colours[4] - .01 && colours[5] < colours[2] && got[5].p < got[4].p - .2, got);
  // The drawing is asked for the prototype share at the place of the music (what that share looks like: tests/test_drawn_colour.mjs).
  check(name + ': at each place the drawing is asked for the share of the prototype pace, within .03', numbers && got.every((each) => each.curve !== null && Math.abs(each.p - each.curve) <= .03), got);
  // The pixels: at 25, 50 and 75 % of the piece, and after the step back to 10 %, the share of the sheet in colour is within a tenth of the curve's value.
  check(name + ': in pixels, the share of the sheet in colour is within 10 % of the prototype curve at 25, 50, 75 % and back at 10 %', numbers && [1, 2, 3, 5].every((i) => got[i].curve !== null && Math.abs(got[i].shown - got[i].curve) <= .1 * got[i].curve), got);
});

console.log(failed ? 'FAILED ' + failed : 'ALL OK');
finish(failed ? 1 : 0);
