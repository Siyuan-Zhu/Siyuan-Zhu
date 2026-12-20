// The listening page's player in headless Chrome, against a local server whose recording can break in the ways a visitor's line breaks. Nothing leaves 127.0.0.1.
//   python -m tests.test_player_browser.make_site FOLDER
//   node tests/test_player_browser/check.mjs FOLDER
// The page keeps its own clock (12 s before it tries again), so the slow tests take about 30 s each. Chrome is found at CHROME or at the usual place
// on a Mac. Without CHROME and without that Chrome the check says SKIP and ends with 0; a CHROME that is not there is a failure.
import fs from 'node:fs';
import http from 'node:http';
import os from 'node:os';
import path from 'node:path';
import {spawn} from 'node:child_process';

const folder = process.argv[2], chrome = process.env.CHROME || '/Applications/Google Chrome.app/Contents/MacOS/Google Chrome';
if (!folder) { console.error('usage: node check.mjs FOLDER'); process.exit(2); }
if (!fs.existsSync(chrome)) { console.log((process.env.CHROME ? 'FAIL' : 'SKIP') + ': no Chrome at ' + chrome); process.exit(process.env.CHROME ? 1 : 0); }
const wait = (ms) => new Promise((done) => setTimeout(done, ms));
const site = path.join(folder, 'site'), day = '2030-02-03';
const policy = fs.readFileSync(path.join(site, '.htaccess'), 'utf8').match(/Content-Security-Policy "([^"]+)"/)[1].replace('media-src ', "media-src 'self' ");
const kinds = {'.html': 'text/html; charset=utf-8', '.css': 'text/css', '.js': 'text/javascript', '.svg': 'image/svg+xml', '.webp': 'image/webp', '.woff2': 'font/woff2'};

// Silence as 16-bit stereo WAV at 44100 Hz (176400 bytes a second), as long as the page says the piece is. Chrome wants about 256 KB before it has
// the metadata, so the first 2 s of it are enough for the bar.
const RATE = 44100, BYTES = RATE * 4;
const seconds = Number(fs.readFileSync(path.join(site, day, 'index.html'), 'utf8').match(/data-seconds="(\d+)/)[1]);
const sound = Buffer.alloc(44 + BYTES * seconds);
sound.write('RIFF', 0); sound.writeUInt32LE(sound.length - 8, 4); sound.write('WAVEfmt ', 8); sound.writeUInt32LE(16, 16); sound.writeUInt16LE(1, 20); sound.writeUInt16LE(2, 22);
sound.writeUInt32LE(RATE, 24); sound.writeUInt32LE(BYTES, 28); sound.writeUInt16LE(4, 32); sound.writeUInt16LE(16, 34); sound.write('data', 36); sound.writeUInt32LE(sound.length - 44, 40);
const HEAD = 44 + BYTES * 2;

// How the recording answers in this test. normal: whole; stall: the first 2 s, then nothing more on any request; trickle: the first 2 s, then one byte
// every 250 ms; cut: the first 2 s, then (after line.cut()) every answer is 404; missing: 404 from the start. A test may hold every answer back (delay, in ms).
const line = {mode: 'normal', delay: 0, photoDelay: 0, asked: [], open: new Set(), cut() { this.mode = 'missing'; for (const response of this.open) response.destroy(); }};
const answerSound = (request, response, waited) => {
  if (!waited) line.came.push(Date.now());
  if (line.delay && !waited) return void setTimeout(() => answerSound(request, response, true), line.delay);
  const range = /bytes=(\d+)-(\d*)/.exec(request.headers.range || ''), from = range ? Number(range[1]) : 0, to = range && range[2] ? Math.min(Number(range[2]), sound.length - 1) : sound.length - 1;
  line.asked.push({range: request.headers.range || '', mode: line.mode});
  if (line.mode === 'missing') { response.writeHead(404, {'content-type': 'text/plain', 'content-length': 2}); return response.end('no'); }
  response.writeHead(range ? 206 : 200, {'content-type': 'audio/wav', 'content-length': to + 1 - from, 'accept-ranges': 'bytes', ...(range && {'content-range': 'bytes ' + from + '-' + to + '/' + sound.length})});
  if (line.mode === 'normal') return response.end(sound.subarray(from, to + 1));
  // The first answer gives the first 2 s; every later answer starts without a byte.
  let at = from;
  if (!line.given) { line.given = true; response.write(sound.subarray(from, Math.max(from, HEAD))); at = Math.max(from, HEAD); }
  line.open.add(response);
  response.on('close', () => line.open.delete(response));
  if (line.mode === 'trickle') {
    const drip = setInterval(() => { if (at > to) return clearInterval(drip); response.write(sound.subarray(at, at + 1)); at++; }, 250);
    response.on('close', () => clearInterval(drip));
  }
};
const server = http.createServer((request, response) => {
  const address = request.url.split('?')[0], give = (data, kind, code = 200) => { response.writeHead(code, {'content-type': kind, 'content-length': data.length, 'content-security-policy': policy}); response.end(data); };
  if (address === '/sound') return answerSound(request, response);
  if (address.startsWith('/photo/')) return void setTimeout(() => give(fs.readFileSync(path.join(folder, day + '.jpg')), 'image/jpeg'), line.photoDelay);
  let name = path.join(site, address);
  if (fs.existsSync(name) && fs.statSync(name).isDirectory()) name = path.join(name, 'index.html');
  if (!fs.existsSync(name)) return give(Buffer.from('no'), 'text/plain', 404);
  let data = fs.readFileSync(name);
  if (name.endsWith('.html')) data = Buffer.from(data.toString().replace(/(<audio[^>]*src=")[^"]+/g, (_, start) => start + '/sound').replace(/https:\/\/images\.unsplash\.com\/[^"\s]+/g, '/photo/' + day + '.jpg'));
  return give(data, kinds[path.extname(name)] || 'application/octet-stream');
});
await new Promise((done) => server.listen(0, '127.0.0.1', done));
const origin = 'http://127.0.0.1:' + server.address().port;

// A play from a script without a press is refused (NotAllowedError); a press through Runtime.evaluate with userGesture counts as one.
const profile = fs.mkdtempSync(path.join(process.env.TMPDIR || os.tmpdir(), 'player-check-'));
const child = spawn(chrome, ['--headless=new', '--mute-audio', '--autoplay-policy=document-user-activation-required', '--remote-debugging-port=0', '--user-data-dir=' + profile, '--no-first-run',
  '--disable-background-networking', ...(process.platform === 'linux' ? ['--no-sandbox'] : []), '--host-resolver-rules=MAP * ~NOTFOUND, EXCLUDE 127.0.0.1', 'about:blank'], {stdio: 'ignore'});
const finish = (code) => { try { child.kill('SIGKILL'); } catch {} for (const response of line.open) response.destroy(); server.close(); try { fs.rmSync(profile, {recursive: true, force: true, maxRetries: 8, retryDelay: 150}); } catch {} process.exit(code); };
setTimeout(() => { console.log('FAIL took more than 300 s'); finish(1); }, 300000);
let port;
for (let i = 0; i < 600 && !port; i++) { await wait(100); try { port = fs.readFileSync(path.join(profile, 'DevToolsActivePort'), 'utf8').split('\n')[0]; } catch {} }
const ws = new WebSocket((await (await fetch('http://127.0.0.1:' + port + '/json/version')).json()).webSocketDebuggerUrl);
await new Promise((done) => { ws.onopen = done; });
let id = 0;
const waiting = new Map();
const raw = (method, params = {}, sessionId) => new Promise((done) => { waiting.set(++id, done); ws.send(JSON.stringify({id, method, params, sessionId})); });
ws.onmessage = ({data}) => { const message = JSON.parse(data); if (message.id) { waiting.get(message.id)(message.result || message.error); waiting.delete(message.id); } };

// Runs before the page: counts the intervals still running, the page's calls to audio.load() with the place before each, and the progress events.
const watch = `(() => { const seen = window.seen = {intervals: new Set(), loads: [], progress: 0};
  const set = window.setInterval, clear = window.clearInterval;
  window.setInterval = (...all) => { const id = set(...all); seen.intervals.add(id); return id; };
  window.clearInterval = (id) => { seen.intervals.delete(id); return clear(id); };
  const load = HTMLMediaElement.prototype.load;
  HTMLMediaElement.prototype.load = function () { seen.loads.push(this.currentTime); return load.call(this); };
  document.addEventListener('progress', () => seen.progress++, true);
  // The bar's computed visibility and layout box at every frame from the start of the navigation (a frame is what a visitor can see; a read before the
  // first frame finds the page without its style sheets, which hold the first paint back), with the state of the recording at that frame.
  seen.bar = [];
  // The rise of the bar moves its drawn box up and down, so the bar is held to its width, height and left edge; the word, the line and the credits to their whole box.
  const place = (part) => { const box = part.getBoundingClientRect(); return [box.x, box.y, box.width, box.height].map(Math.round); };
  // Read at every frame and every 25 ms (a page that is not shown may get no frames), once the style sheets are in and the page's last part has been parsed.
  const sample = () => {
    const bar = document.querySelector('.bar'), audio = document.querySelector('audio');
    if (bar && document.querySelector('footer') && [...document.querySelectorAll('link[rel=stylesheet]')].every((link) => link.sheet)) { seen.bar.push({t: Math.round(performance.now()), v: getComputedStyle(bar).visibility, ready: audio ? audio.readyState : -1, box: place(bar), rest: ['.word', '.phrase', 'footer'].map((name) => place(document.querySelector(name)))}); }
  };
  const again = () => { sample(); if (performance.now() < 12000) requestAnimationFrame(again); };
  requestAnimationFrame(again);
  set(() => { if (performance.now() < 12000) sample(); }, 25); })();`;

let failed = 0;
const check = (name, ok, got) => { console.log((ok ? 'ok   ' : 'FAIL ') + name + (ok ? '' : '  got ' + JSON.stringify(got))); if (!ok) failed++; };

/* One test: a fresh context, the recording in the given mode, and a way to ask the page. Each test has 40 s. */
const test = async (name, mode, use, delay = 0, photoDelay = 0) => {
  Object.assign(line, {mode, delay, photoDelay, asked: [], came: [], given: false});
  const browserContextId = (await raw('Target.createBrowserContext')).browserContextId, targetId = (await raw('Target.createTarget', {url: 'about:blank', browserContextId})).targetId;
  const session = (await raw('Target.attachToTarget', {targetId, flatten: true})).sessionId, send = (method, params) => raw(method, params, session);
  for (const domain of ['Runtime', 'Page', 'Network']) await send(domain + '.enable');
  await send('Network.setCacheDisabled', {cacheDisabled: true});
  await send('Page.addScriptToEvaluateOnNewDocument', {source: watch});
  const page = {
    ask: async (expression, userGesture = false) => { const r = await send('Runtime.evaluate', {expression, returnByValue: true, awaitPromise: true, userGesture}); return r.exceptionDetails ? 'EXCEPTION ' + JSON.stringify(r.exceptionDetails).slice(0, 300) : r.result.value; },
    until: async (expression, ms) => { for (const end = Date.now() + ms; Date.now() < end; await wait(100)) if (await page.ask('!!(' + expression + ')') === true) return true; return false; },
    press: (gesture = true) => page.ask('document.querySelector(".mark").click()', gesture),
  };
  await send('Page.navigate', {url: origin + '/' + day + '/'});
  const began = Date.now();
  let timer;
  const late = new Promise((done) => { timer = setTimeout(() => done('late'), 40000); });
  const result = await Promise.race([use(page).then(() => 'done', (error) => 'error ' + error.message), late]);
  clearTimeout(timer);
  if (result !== 'done') check(name + ': finished within 40 s', false, result);
  console.log('     (' + name + ': ' + ((Date.now() - began) / 1000).toFixed(1) + ' s)');
  for (const response of line.open) response.destroy();
  await raw('Target.disposeBrowserContext', {browserContextId});
};

const here = 'document.documentElement.dataset.sound === "here"';
const moved = 'document.querySelector("audio").currentTime > .5';
const play = 'document.querySelector(".mark").getAttribute("aria-label").startsWith("Play ")';
// The page has given up: the sound is stopped and no timer of the player runs.
const stopped = 'document.querySelector("audio").paused && window.seen.intervals.size === 0';
const shown = '(() => { const style = getComputedStyle(document.querySelector(".sound")); return style.visibility === "visible" && +style.opacity >= .5; })()';
// The text of the page without the clock, and the parts that would speak to a screen reader by themselves.
const words = '[document.body.innerText.replace(document.querySelector(".time").textContent, ""), document.querySelectorAll("[aria-live],[role=alert],[role=status],[role=log]").length]';
const state = `({time: document.querySelector("audio").currentTime, paused: document.querySelector("audio").paused, label: document.querySelector(".mark").getAttribute("aria-label"),
  loads: window.seen.loads, intervals: window.seen.intervals.size, progress: window.seen.progress, sound: document.documentElement.dataset.sound, music: document.documentElement.dataset.music})`;

// The bar comes in from its length alone, when the page has loaded: hidden from the first frame, shown once, before the recording is there, and in a
// place that does not change. The bar rises into its place (space.css), which moves its own drawn box up and down and nothing else; so the bar is held
// to its width, height and left edge.
await test('a recording that comes late', 'normal', async (page) => {
  await page.until(here, 10000);
  await wait(500);
  const frames = await page.ask('window.seen.bar'), first = frames.findIndex((frame) => frame.v !== 'hidden');
  const kinds = frames.map((frame) => frame.v).filter((kind, i, all) => kind !== all[i - 1]).join(' ');
  const loaded = await page.ask('performance.timeOrigin + performance.getEntriesByType("navigation")[0].loadEventStart');
  check('a recording that comes late: the bar is hidden in the first frame that has it', frames.length > 10 && frames[0].v === 'hidden', frames.slice(0, 3));
  check('a recording that comes late: it shows once, before the recording has come, and is never hidden again', first > 0 && kinds === 'hidden visible' && frames[first].ready === 0, [kinds, frames[first]]);
  for (let i = 0; i < 50 && !line.came.length; i++) await wait(100);
  check('a recording that comes late: the recording is asked for only once the page has loaded', line.came.length > 0 && line.came[0] >= loaded, [line.came, loaded]);
  check('a recording that comes late: nothing moves when it shows', first > 0 && JSON.stringify([frames[first].box.filter((_, i) => i !== 1), frames[first].rest]) === JSON.stringify([frames[first - 1].box.filter((_, i) => i !== 1), frames[first - 1].rest]), [frames[first - 1], frames[first]]);
}, 2500);

// A press that comes before the page has asked for the recording (the photograph is slow, so the page has not loaded): the press asks for it, the mark
// shows the wait at once, and the piece plays.
await test('a press before the recording is asked for', 'normal', async (page) => {
  await page.until('document.documentElement.classList.contains("ready")', 10000);
  const before = line.asked.length;
  await page.press();
  const waits = await page.ask('document.querySelector(".bar").hasAttribute("data-wait")');
  const played = await page.until(moved, 8000);
  const after = await page.ask('[document.querySelector(".bar").hasAttribute("data-wait"), document.querySelector(".mark").getAttribute("aria-label")]');
  check('a press before the recording is asked for: nothing was asked before the press', before === 0, line.asked);
  check('a press before the recording is asked for: the mark shows the wait at once, and the piece plays', waits && played && !after[0] && after[1].startsWith('Pause '), [waits, played, after]);
}, 0, 4000);

await test('a stalled line', 'stall', async (page) => {
  await page.until(here, 10000);
  const before = await page.ask(words);
  await page.press();
  const played = await page.until(moved, 8000);
  const gaveUp = await page.until('window.seen.loads.length >= 1 && ' + stopped, 30000);
  await wait(1500);
  const now = await page.ask(state);
  check('a stalled line: the time moved, then the page gave up', played && gaveUp, now);
  check('a stalled line: exactly one reload, from the place where it stood', now.loads.length === 1 && now.loads[0] > 1 && Math.abs(now.time - now.loads[0]) < .3, now);
  check('a stalled line: the mark is Play and the bar stays', await page.ask(play) && await page.ask(here) && await page.ask(shown), now);
  check('a stalled line: no words', JSON.stringify(await page.ask(words)) === JSON.stringify(before), [before, await page.ask(words)]);
});

await test('a recording that goes missing while it plays', 'cut', async (page) => {
  await page.until(here, 10000);
  const before = await page.ask(words);
  await page.press();
  const played = await page.until(moved, 8000);
  line.cut();
  const gaveUp = await page.until(stopped, 15000);
  await wait(3000);
  const now = await page.ask(state), missing = line.asked.filter((each) => each.mode === 'missing');
  check('a recording that goes missing while it plays: the page stops after two requests', played && gaveUp && missing.length === 2 && now.loads.length === 1, [now, line.asked]);
  check('a recording that goes missing while it plays: the mark is Play and the bar stays', await page.ask(play) && await page.ask(here) && await page.ask(shown), now);
  check('a recording that goes missing while it plays: no words', JSON.stringify(await page.ask(words)) === JSON.stringify(before), [before, await page.ask(words)]);
});

await test('a recording that is missing from the start', 'missing', async (page) => {
  const gone = await page.until('document.documentElement.dataset.music === "gone"', 10000);
  await wait(2000);
  const now = await page.ask(state);
  const credit = await page.ask('getComputedStyle(document.querySelector(".music-credit")).display');
  check('a recording that is missing from the start: no bar and no credit row for the music', gone && now.sound !== 'here' && !(await page.ask(shown)) && credit === 'none', [now, credit]);
  check('a recording that is missing from the start: no words', (await page.ask(words))[1] === 0 && !/music/i.test(await page.ask('document.body.innerText')), await page.ask(words));
});

await test('a play that the browser refuses', 'normal', async (page) => {
  await page.until(here, 10000);
  const refused = await page.ask('new Promise((done) => document.querySelector("audio").play().then(() => done("played"), (error) => done(error.name)))');
  await page.press(false);
  await wait(1000);
  const now = await page.ask(state);
  check('a play that the browser refuses: the refusal is NotAllowedError', refused === 'NotAllowedError', refused);
  check('a play that the browser refuses: no timer runs until the next press, and the mark is Play', now.intervals === 0 && now.paused && await page.ask(play), now);
});

await test('a line that trickles', 'trickle', async (page) => {
  await page.until(here, 10000);
  await page.press();
  const played = await page.until(moved, 8000);
  // The time stands once the first 2 s are played.
  await page.until('(() => { const audio = document.querySelector("audio"), at = audio.currentTime; return new Promise((done) => setTimeout(() => done(at > 1 && audio.currentTime === at), 2000)); })()', 10000);
  const frozen = await page.ask(state), stood = Date.now();
  const gaveUp = await page.until('window.seen.loads.length >= 1 && ' + stopped, 28000);
  const took = (Date.now() - stood) / 1000, now = await page.ask(state);
  check('a line that trickles: bytes keep coming while the time stands', played && now.progress > frozen.progress + 5 && now.time > 1 && Math.abs(now.loads[0] - now.time) < .3, [frozen, now]);
  check('a line that trickles: one reload from the same place, then the page gives up within 12 s and one reload', gaveUp && now.loads.length === 1 && took < 27, [took, now]);
  check('a line that trickles: the mark is Play and the bar stays', await page.ask(play) && await page.ask(here) && await page.ask(shown), now);
});

await test('a pause from outside after the line broke', 'cut', async (page) => {
  await page.until(here, 10000);
  await page.press();
  const played = await page.until(moved, 8000);
  await page.press();
  // Chrome asks for the rest even while paused, so the error comes while the sound is not wanted.
  line.cut();
  const broke = await page.until('document.querySelector("audio").error', 8000);
  await page.press();
  await wait(1000);
  // A media key, a headset or the lock screen pauses the audio without the mark.
  await page.ask('document.querySelector("audio").pause()');
  await wait(14000);
  const now = await page.ask(state);
  check('a pause from outside after the line broke: the pause holds, with no reload and no timer', played && broke && now.paused && now.loads.length === 0 && now.intervals === 0 && await page.ask(play), now);
});

await test('a press during the retry, then a media key', 'cut', async (page) => {
  await page.until(here, 10000);
  await page.press();
  const played = await page.until(moved, 8000);
  line.cut();
  const broke = await page.until('document.querySelector("audio").error', 8000);
  // Within the 800 ms before the page tries again the mark says Play, and the reader presses it.
  await page.press();
  // A media key plays and then pauses the audio without the mark.
  await page.ask('document.querySelector("audio").play().catch(() => {}), 0', true);
  await wait(300);
  await page.ask('document.querySelector("audio").pause()');
  const loads = (await page.ask(state)).loads.length;
  await wait(14000);
  const now = await page.ask(state);
  check('a press during the retry, then a media key: the pause holds, with no reload after it and no timer', played && broke && now.paused && now.loads.length === loads && loads <= 1 && now.intervals === 0 && await page.ask(play), [loads, now]);
});

await test('a pause from outside after a jump to a part that never comes', 'cut', async (page) => {
  await page.until(here, 10000);
  await page.press();
  const played = await page.until(moved, 8000);
  await page.press();
  // PageUp on the slider, while paused, to a part the line has not brought.
  await page.ask('(() => { const track = document.querySelector(".track"); for (let i = 0; i < 2; i++) track.dispatchEvent(new KeyboardEvent("keydown", {key: "PageUp", bubbles: true})); })()');
  await wait(500);
  line.cut();
  const broke = await page.until('document.querySelector("audio").error', 8000);
  await page.press();
  await wait(1000);
  await page.ask('document.querySelector("audio").pause()');
  await wait(14000);
  const now = await page.ask(state);
  check('a pause from outside after a jump to a part that never comes: the pause holds, with no reload and no timer', played && broke && now.paused && now.loads.length === 0 && now.intervals === 0 && await page.ask(play), now);
});

await test('a retry that works, then a pause from outside', 'cut', async (page) => {
  await page.until(here, 10000);
  await page.press();
  const played = await page.until(moved, 8000);
  line.cut();
  const broke = await page.until('document.querySelector("audio").error', 8000);
  // The line comes back before the page tries again.
  line.mode = 'normal';
  const resumed = await page.until('window.seen.loads.length === 1 && document.querySelector("audio").currentTime > window.seen.loads[0] + .5', 10000);
  await page.ask('document.querySelector("audio").pause()');
  await wait(14000);
  const now = await page.ask(state);
  check('a retry that works, then a pause from outside: one reload, the piece plays on from there, and the pause holds', played && broke && resumed && now.paused && now.loads.length === 1 && now.intervals === 0 && await page.ask(play), now);
});

console.log(failed ? 'FAILED ' + failed : 'ALL OK');
finish(failed ? 1 : 0);
