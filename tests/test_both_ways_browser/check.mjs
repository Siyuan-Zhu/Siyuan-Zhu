// Every output of the listening page that reacts to the music follows it both ways, in headless Chrome, on any site that a make_site.py of these tests
// builds. Nothing leaves 127.0.0.1.
//   python -m tests.test_both_ways_browser.make_site FOLDER     (or tests.test_drawn_browser / tests.test_player_browser)
//   node tests/test_both_ways_browser/check.mjs FOLDER
// For every page with music, with and without reduced motion: what the page shows at 10 % and at 50 % of the piece is the same whether the reader moved
// there forward or back from 90 %, while it plays (the slider, as a mouse moves it) and while it is paused (the browser moves the time, as a media key
// does). After the end the page is as it was before the first press, a new press plays from the start as the first press did, and a reload brings the
// first state back. A page without music shows nothing that reacts: no playing state, no level, no place, no moving marks.
// Chrome is found at CHROME or at the usual place on a Mac. Without CHROME and without that Chrome the check says SKIP and ends with 0; a CHROME that
// is not there is a failure.
import fs from 'node:fs';
import http from 'node:http';
import os from 'node:os';
import path from 'node:path';
import {spawn} from 'node:child_process';

const folder = process.argv[2], chrome = process.env.CHROME || '/Applications/Google Chrome.app/Contents/MacOS/Google Chrome';
if (!folder) { console.error('usage: node check.mjs FOLDER'); process.exit(2); }
const site = path.join(folder, 'site');
// The nights of the site; a night with the longest words is the same layout once more and is left out.
const days = (fs.existsSync(site) ? fs.readdirSync(site) : []).filter((name) => /^\d{4}-\d\d-\d\d$/.test(name) && fs.existsSync(path.join(site, name, 'index.html')) && !name.startsWith('2030-04-')).sort();
// A site with no page to check is a failure, never an empty run that passes; also without Chrome.
if (!days.length) { console.log('FAIL: no page to check in ' + site); process.exit(1); }
if (!fs.existsSync(chrome)) { console.log((process.env.CHROME ? 'FAIL' : 'SKIP') + ': no Chrome at ' + chrome); process.exit(process.env.CHROME ? 1 : 0); }
const wait = (ms) => new Promise((done) => setTimeout(done, ms));
const policy = fs.readFileSync(path.join(site, '.htaccess'), 'utf8').match(/Content-Security-Policy "([^"]+)"/)[1].replace('media-src ', "media-src 'self' ");
const kinds = {'.html': 'text/html; charset=utf-8', '.css': 'text/css', '.js': 'text/javascript', '.svg': 'image/svg+xml', '.webp': 'image/webp', '.woff2': 'font/woff2'};

// Silence as 8-bit mono WAV at 8000 Hz, as long as the page says the piece is (/sound/SECONDS).
const silences = new Map();
const silence = (seconds) => {
  if (silences.has(seconds)) return silences.get(seconds);
  const data = Buffer.alloc(44 + 8000 * seconds, 128);
  data.write('RIFF', 0); data.writeUInt32LE(data.length - 8, 4); data.write('WAVEfmt ', 8); data.writeUInt32LE(16, 16); data.writeUInt16LE(1, 20); data.writeUInt16LE(1, 22);
  data.writeUInt32LE(8000, 24); data.writeUInt32LE(8000, 28); data.writeUInt16LE(1, 32); data.writeUInt16LE(8, 34); data.write('data', 36); data.writeUInt32LE(data.length - 44, 40);
  silences.set(seconds, data);
  return data;
};
const server = http.createServer((request, response) => {
  const address = request.url.split('?')[0];
  const give = (data, kind, code = 200, more = {}) => { response.writeHead(code, {'content-type': kind, 'content-length': data.length, 'content-security-policy': policy, 'cache-control': 'no-store', ...more}); response.end(data); };
  if (address.startsWith('/sound/')) {
    const sound = silence(Number(address.slice(7)));
    const range = /bytes=(\d+)-(\d*)/.exec(request.headers.range || ''), from = range ? Number(range[1]) : 0, to = range && range[2] ? Math.min(Number(range[2]), sound.length - 1) : sound.length - 1;
    return give(sound.subarray(from, to + 1), 'audio/wav', range ? 206 : 200, {'accept-ranges': 'bytes', ...(range && {'content-range': 'bytes ' + from + '-' + to + '/' + sound.length})});
  }
  if (address.startsWith('/photo/')) {
    const name = path.join(folder, path.basename(address));
    return fs.existsSync(name) ? give(fs.readFileSync(name), 'image/jpeg') : give(Buffer.from('no'), 'text/plain', 404);
  }
  let name = path.join(site, address);
  if (fs.existsSync(name) && fs.statSync(name).isDirectory()) name = path.join(name, 'index.html');
  if (!fs.existsSync(name)) return give(Buffer.from('no'), 'text/plain', 404);
  let data = fs.readFileSync(name);
  if (name.endsWith('.html')) {
    const day = address.split('/')[1], text = data.toString(), seconds = (text.match(/data-seconds="(\d+)/) || [])[1];
    data = Buffer.from(text.replace(/(<audio[^>]*src=")[^"]+/g, (all, start) => start + '/sound/' + seconds).replace(/https:\/\/images\.unsplash\.com\/[^"\s]+/g, '/photo/' + day + '.jpg'));
  }
  return give(data, kinds[path.extname(name)] || 'application/octet-stream');
});
await new Promise((done) => server.listen(0, '127.0.0.1', done));
const origin = 'http://127.0.0.1:' + server.address().port;

const profile = fs.mkdtempSync(path.join(process.env.TMPDIR || os.tmpdir(), 'both-ways-'));
const child = spawn(chrome, ['--headless=new', '--mute-audio', '--autoplay-policy=document-user-activation-required', '--remote-debugging-port=0', '--user-data-dir=' + profile, '--no-first-run',
  '--disable-background-networking', '--hide-scrollbars', ...(process.platform === 'linux' ? ['--no-sandbox'] : []), '--host-resolver-rules=MAP * ~NOTFOUND, EXCLUDE 127.0.0.1', 'about:blank'], {stdio: 'ignore'});
const finish = (code) => { try { child.kill('SIGKILL'); } catch {} server.close(); try { fs.rmSync(profile, {recursive: true, force: true, maxRetries: 8, retryDelay: 150}); } catch {} process.exit(code); };
setTimeout(() => { console.log('FAIL took more than 1500 s'); finish(1); }, 1500000);
let port;
for (let i = 0; i < 600 && !port; i++) { await wait(100); try { port = fs.readFileSync(path.join(profile, 'DevToolsActivePort'), 'utf8').split('\n')[0]; } catch {} }
const ws = new WebSocket((await (await fetch('http://127.0.0.1:' + port + '/json/version')).json()).webSocketDebuggerUrl);
await new Promise((done) => { ws.onopen = done; });
let id = 0;
const open = new Map();
const raw = (method, params = {}, sessionId) => new Promise((done) => { open.set(++id, done); ws.send(JSON.stringify({id, method, params, sessionId})); });
ws.onmessage = ({data}) => { const message = JSON.parse(data); if (message.id) { open.get(message.id)(message.result || message.error); open.delete(message.id); } };
let failed = 0, checked = 0;
const check = (name, ok, got) => { checked++; console.log((ok ? 'ok   ' : 'FAIL ') + name + (ok ? '' : '  got ' + JSON.stringify(got))); if (!ok) failed++; };

// Runs before the page: every place that bar.js sends (the event reach).
const watch = "(() => { const seen = window.seen = {reach: []}; document.addEventListener('reach', ({detail}) => seen.reach.push(detail.reach)); })();";

// What the page shows, read at one moment. colour: on a drawn page, the share of the canvas in the photograph's colour (as p0.mjs measures it).
const read = String.raw`(() => {
  const root = document.documentElement, style = getComputedStyle(root), one = (name) => document.querySelector(name), audio = one('audio'), track = one('.track'), canvas = one('figure canvas');
  let colour = null;
  if (canvas && canvas.width) { const d = canvas.getContext('2d').getImageData(0, 0, canvas.width, canvas.height).data; let seen = 0, coloured = 0;
    for (let y = 0; y < canvas.height; y += 4) for (let x = 0; x < canvas.width; x += 4) { const i = 4 * (y * canvas.width + x); seen++; if (Math.max(d[i], d[i + 1], d[i + 2]) - Math.min(d[i], d[i + 1], d[i + 2]) > 45) coloured++; }
    colour = coloured / seen; }
  const clock = (text) => { const m = /(\d+)′(\d+)″/.exec(text || ''); return m ? 60 * m[1] + Number(m[2]) : null; };
  return {at: audio ? audio.currentTime : null, paused: audio ? audio.paused : null, state: root.dataset.state ?? null, bar: one('.bar')?.dataset.state ?? null, sound: root.dataset.sound ?? null,
    layout: root.dataset.layout ?? null, lv: root.style.getPropertyValue('--lv') === '' ? null : Number(root.style.getPropertyValue('--lv')), reach: Number(style.getPropertyValue('--reach') || 0),
    p: track ? Number(track.style.getPropertyValue('--p') || 0) : null, now: track ? Number(track.getAttribute('aria-valuenow')) : null, time: clock(one('.time')?.textContent),
    ground: style.backgroundColor, dot: one('.dot') ? Number(getComputedStyle(one('.dot')).opacity) : null, title: one('.title') ? getComputedStyle(one('.title')).color : null,
    moving: [...document.querySelectorAll('.lv')].some((mark) => mark.getAnimations().some((each) => each.playState === 'running')),
    theme: [...document.querySelectorAll('meta[name=theme-color]')].map((meta) => meta.content).join(' '), events: window.seen.reach.length, last: window.seen.reach.at(-1) ?? null, colour};
})()`;

/* One page in its own context. */
const visit = async (day, {width = 1440, height = 900, calm = false} = {}, use) => {
  const browserContextId = (await raw('Target.createBrowserContext')).browserContextId, targetId = (await raw('Target.createTarget', {url: 'about:blank', browserContextId})).targetId;
  const session = (await raw('Target.attachToTarget', {targetId, flatten: true})).sessionId, send = (method, params) => raw(method, params, session), page = {send};
  for (const domain of ['Runtime', 'Network', 'Page']) await send(domain + '.enable');
  await send('Network.setCacheDisabled', {cacheDisabled: true});
  await send('Emulation.setDeviceMetricsOverride', {width, height, deviceScaleFactor: 1, mobile: width < 600});
  if (calm) await send('Emulation.setEmulatedMedia', {features: [{name: 'prefers-reduced-motion', value: 'reduce'}]});
  await send('Page.addScriptToEvaluateOnNewDocument', {source: watch});
  page.ask = async (expression) => { const r = await send('Runtime.evaluate', {expression, returnByValue: true, awaitPromise: true, userGesture: true}); return r.exceptionDetails ? 'EXCEPTION ' + JSON.stringify(r.exceptionDetails).slice(0, 300) : r.result.value; };
  page.until = async (expression, ms = 30000) => { for (let spent = 0; spent < ms; spent += 100) { if (await page.ask('!!(' + expression + ')') === true) return true; await wait(100); } return false; };
  page.read = () => page.ask(read);
  // The mouse goes away and nothing keeps the focus, so that neither hover nor focus colours what is read.
  page.rest = async () => { await send('Input.dispatchMouseEvent', {type: 'mouseMoved', x: 2, y: 2}); await page.ask('document.activeElement && document.activeElement.blur()'); };
  page.slide = async (part) => {
    const box = await page.ask('(() => { const track = document.querySelector(".track"); track.scrollIntoView({block: "center"}); const box = track.getBoundingClientRect(); return [box.left, box.top, box.width, box.height]; })()');
    const x = Math.min(box[0] + box[2] - .5, Math.max(box[0] + .5, box[0] + part * box[2])), y = box[1] + box[3] / 2;
    for (const type of ['mouseMoved', 'mousePressed', 'mouseReleased']) await send('Input.dispatchMouseEvent', {type, x, y, button: 'left', buttons: type === 'mousePressed' ? 1 : 0, clickCount: 1});
    await page.rest();
  };
  // The browser moves the time by itself (a media key, the lock screen): the page hears seeked and timeupdate.
  page.jump = (part) => page.ask('(() => { const audio = document.querySelector("audio"); audio.currentTime = ' + part + ' * Number(document.querySelector(".bar").dataset.seconds); return new Promise((done) => audio.addEventListener("seeked", () => done(true), {once: true})); })()');
  page.press = async () => { await page.ask('document.querySelector(".mark").click()'); await page.rest(); };
  page.go = () => send('Page.navigate', {url: origin + '/' + day + '/'});
  await page.go();
  await use(page);
  await raw('Target.disposeBrowserContext', {browserContextId});
};

// Two readings of one place agree: the numbers within a little (the piece plays on between them), the words exactly.
const near = (a, b, most) => a === b || (typeof a === 'number' && typeof b === 'number' && Math.abs(a - b) <= most);
const colourNear = (a, b) => { if (a === b) return true; if (typeof a !== 'string' || typeof b !== 'string') return false; const x = (a || '').match(/-?[\d.]+/g) || [], y = (b || '').match(/-?[\d.]+/g) || [], most = a.startsWith('rgb') ? 3 : .012;
  return x.length === y.length && x.every((value, i) => Math.abs(value - y[i]) <= most); };
const RULES = {at: (a, b) => near(a, b, 1), p: (a, b) => near(a, b, .015), lv: (a, b) => near(a, b, .03), reach: (a, b) => near(a, b, .02), now: (a, b) => near(a, b, 1), time: (a, b) => near(a, b, 1),
  state: (a, b) => a === b, bar: (a, b) => a === b, theme: (a, b) => a === b, dot: (a, b) => near(a, b, .05), title: colourNear, ground: colourNear, moving: (a, b) => a === b,
  colour: (a, b) => near(a, b, .02)};
// The place of the picture and the drawn colour are PR 237's (bar.js reach, drawn.js); they are named so in a failure.
const OWNED = {reach: 'reach, PR 237', colour: 'drawn colour, PR 237'};
const same = (name, a, b, skip = []) => {
  // A reading that did not happen (the read threw, or the page has no bar) is a failure, never two empty readings that agree.
  if ([a, b].some((each) => !each || typeof each !== 'object' || each.at === null || each.p === null || each.state === null)) return check(name + ' (no reading)', false, {a, b});
  const off = Object.keys(RULES).filter((key) => !skip.includes(key) && !RULES[key](a[key], b[key])).map((key) => OWNED[key] || key);
  check(name + (off.length ? ' (' + off.join('; ') + ' differ)' : ''), !off.length, {a, b});
};

const SETTLE = 2000;
for (const day of days) {
  const html = fs.readFileSync(path.join(site, day, 'index.html'), 'utf8'), music = /<audio/.test(html), layout = (html.match(/data-picture="(\w+)"/) || [])[1];
  if (!music) {
    // A page without music: nothing reacts, now or later.
    await visit(day, {}, async (page) => {
      await page.until('document.querySelector("#end")', 10000);
      await wait(300);
      const first = await page.read();
      await page.send('Input.dispatchKeyEvent', {type: 'keyDown', key: 'ArrowRight', code: 'ArrowRight', windowsVirtualKeyCode: 39});
      await wait(6500);
      const later = await page.read(), name = 'quiet ' + day + ' (' + layout + ')';
      check(name + ': no bar, no playing state, no level, no place, no moving marks', later.state !== 'plays' && later.sound !== 'here' && later.bar === null && later.lv === null && later.reach === 0 && later.events === 0 && !later.moving && later.at === null, later);
      check(name + ': the ground stays as it came', colourNear(first.ground, later.ground) && first.state === later.state, {first, later});
    });
    continue;
  }
  for (const calm of [false, true]) await visit(day, {calm}, async (page) => {
    const kind = day + ' (' + layout + (calm ? ', less motion' : '') + ')';
    const ready = await page.until('document.documentElement.dataset.sound === "here" && (document.documentElement.dataset.layout !== "drawn" || document.documentElement.dataset.in === "done")', 30000);
    await wait(500);
    const start = await page.read();
    await page.press();
    const played = await page.until('document.querySelector("audio").currentTime > .3', 15000);
    // Read past the drawing's opening (its first 4 s move fast), as after the new press below.
    await page.until('document.querySelector("audio").currentTime > 5', 15000);
    const firstPress = await page.read();
    check(kind + ': the page is ready and plays', ready && played, start);
    for (const part of [.1, .5]) {
      const where = part * 100 + ' %';
      // Playing: forward from where it is, then to 90 % and back.
      await page.slide(part); await wait(SETTLE);
      const forward = await page.read();
      await page.slide(.9); await wait(1000); await page.slide(part); await wait(SETTLE);
      same(kind + ', playing at ' + where + ': moved back from 90 % = moved forward', await page.read(), forward);
    }
    await page.press();
    for (const part of [.1, .5]) {
      const where = part * 100 + ' %';
      await page.jump(0); await wait(500); await page.jump(part); await wait(SETTLE);
      const forward = await page.read();
      await page.jump(.9); await wait(1000); await page.jump(part); await wait(SETTLE);
      const back = await page.read();
      check(kind + ', paused at ' + where + ': still paused', back.paused && back.state === 'paused', back);
      same(kind + ', paused at ' + where + ': moved back from 90 % = moved forward', back, forward);
    }
    // The end: the slider at its end plays the last quarter second; the page goes back to 0 by itself.
    await page.press();
    await page.slide(1);
    const ended = await page.until('document.querySelector("audio").paused && document.querySelector("audio").currentTime === 0 && document.documentElement.dataset.state === "ready"', 15000);
    await wait(SETTLE);
    // The picture may stay whole until the next press (PR 237); its place is checked after that press.
    same(kind + ', after the end: as before the first press', await page.read(), start, ['reach', 'colour']);
    await page.press();
    await page.until('document.querySelector("audio").currentTime > 5', 15000);
    const again = await page.read();
    same(kind + ', after the end and a new press: as after the first press', again, firstPress);
    check(kind + ': the end came', ended, again);
    // A reload: the first state again, and no place sent.
    await page.go();
    await page.until('document.documentElement.dataset.sound === "here" && (document.documentElement.dataset.layout !== "drawn" || document.documentElement.dataset.in === "done")', 30000);
    await wait(500);
    const reloaded = await page.read();
    same(kind + ', after a reload: as at the first load', reloaded, start);
    check(kind + ', after a reload: the place is 0', reloaded.reach === 0 && reloaded.p === 0 && reloaded.state === 'ready', reloaded);
  });
}

// A run that checked nothing has not passed.
if (!checked) { console.log('FAIL: nothing was checked'); failed = 1; }
console.log(failed ? 'FAILED ' + failed : 'ALL OK');
finish(failed ? 1 : 0);
