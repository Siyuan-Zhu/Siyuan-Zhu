// When the listening page asks for its recording, in headless Chrome on a slow line: the page ships its audio with preload="none", and bar.js asks for
// the metadata at the word's first painted frame (opacity above 0, its own face loaded, as the slow-line check counts t_word), or 1.5 s after load at the
// latest (a word that never paints). A press before then asks at once and plays once; a recording that answers 404 after the paint still takes the bar away; a drawing that trickles
// does not hold the request back. Nothing leaves 127.0.0.1.
//   python -m tests.test_drawn_browser.make_site DRAWN      (a drawn night)
//   python -m tests.test_player_browser.make_site PLAYER    (a photograph night)
//   node tests/test_audio_request_browser/check.mjs DRAWN PLAYER
// Every time is read from one clock, Chrome's own (the timestamps of Network.requestWillBeSent and Page.loadEventFired): in the word's first frame the
// page asks for /mark?word, so that frame is a request on the same clock as the recording's.
// Chrome is found at CHROME or at the usual place on a Mac. Without CHROME and without that Chrome the check says SKIP and ends with 0.
import fs from 'node:fs';
import http from 'node:http';
import os from 'node:os';
import path from 'node:path';
import {spawn} from 'node:child_process';

const [drawnFolder, playerFolder] = process.argv.slice(2), chrome = process.env.CHROME || '/Applications/Google Chrome.app/Contents/MacOS/Google Chrome';
if (!drawnFolder || !playerFolder) { console.error('usage: node check.mjs DRAWN PLAYER'); process.exit(2); }
if (!fs.existsSync(chrome)) { console.log((process.env.CHROME ? 'FAIL' : 'SKIP') + ': no Chrome at ' + chrome); process.exit(process.env.CHROME ? 1 : 0); }
const wait = (ms) => new Promise((done) => setTimeout(done, ms));
const DAY = '2030-02-03', CAP = 1.5, MARGIN = .25, FRAME = .02;
const kinds = {'.html': 'text/html; charset=utf-8', '.css': 'text/css', '.js': 'text/javascript', '.svg': 'image/svg+xml', '.webp': 'image/webp', '.woff2': 'font/woff2'};

// Silence as 16-bit stereo WAV, 120 s long.
const RATE = 44100, BYTES = RATE * 4, sound = Buffer.alloc(44 + BYTES * 120);
sound.write('RIFF', 0); sound.writeUInt32LE(sound.length - 8, 4); sound.write('WAVEfmt ', 8); sound.writeUInt32LE(16, 16); sound.writeUInt16LE(1, 20); sound.writeUInt16LE(2, 22);
sound.writeUInt32LE(RATE, 24); sound.writeUInt32LE(BYTES, 28); sound.writeUInt16LE(4, 32); sound.writeUInt16LE(16, 34); sound.write('data', 36); sound.writeUInt32LE(sound.length - 44, 40);

// How the line answers in a test. sound: normal or missing (404). fonts: ms to hold every font back. drawing: trickle sends the drawing 1 kB every 200 ms.
// hide: the word stays at opacity 0.
const line = {sound: 'normal', fonts: 0, drawing: 'normal', hide: false, asked: 0, open: new Set()};
const serve = (folder) => {
  const site = path.join(folder, 'site');
  const policy = fs.readFileSync(path.join(site, '.htaccess'), 'utf8').match(/Content-Security-Policy "([^"]+)"/)[1].replace('media-src ', "media-src 'self' ");
  return http.createServer((request, response) => {
    const address = request.url.split('?')[0], give = (data, kind, code = 200) => { response.writeHead(code, {'content-type': kind, 'content-length': data.length, 'content-security-policy': policy}); response.end(data); };
    if (address === '/mark') return give(Buffer.from(''), 'text/plain');
    if (address === '/hide.css') return give(Buffer.from('.word{opacity:0!important;animation:none!important}'), 'text/css');
    if (address === '/sound') {
      line.asked++;
      if (line.sound === 'missing') return give(Buffer.from('no'), 'text/plain', 404);
      const range = /bytes=(\d+)-(\d*)/.exec(request.headers.range || ''), from = range ? Number(range[1]) : 0, to = range && range[2] ? Math.min(Number(range[2]), sound.length - 1) : sound.length - 1;
      response.writeHead(range ? 206 : 200, {'content-type': 'audio/wav', 'content-length': to + 1 - from, 'accept-ranges': 'bytes', ...(range && {'content-range': 'bytes ' + from + '-' + to + '/' + sound.length})});
      return response.end(sound.subarray(from, to + 1));
    }
    if (address.startsWith('/photo/')) return give(fs.readFileSync(path.join(folder, DAY + '.jpg')), 'image/jpeg');
    let name = path.join(site, address);
    if (fs.existsSync(name) && fs.statSync(name).isDirectory()) name = path.join(name, 'index.html');
    if (!fs.existsSync(name)) return give(Buffer.from('no'), 'text/plain', 404);
    let data = fs.readFileSync(name);
    if (name.endsWith('.html')) data = Buffer.from(data.toString().replace(/(<audio[^>]*src=")[^"]+/g, (_, start) => start + '/sound').replace(/https:\/\/images\.unsplash\.com\/[^"\s]+/g, '/photo/' + DAY + '.jpg')
      .replace('<meta charset="utf-8">', '<meta charset="utf-8">' + (line.hide ? '<link rel="stylesheet" href="/hide.css">' : '')));
    if (name.endsWith('.woff2') && line.fonts) return void setTimeout(() => give(data, 'font/woff2'), line.fonts);
    if (/drawing\.[0-9a-f]+\.bin$/.test(name) && line.drawing === 'trickle') {
      response.writeHead(200, {'content-type': 'application/octet-stream', 'content-length': data.length, 'content-security-policy': policy});
      line.open.add(response);
      let at = 0;
      const drip = setInterval(() => { if (at >= data.length) { clearInterval(drip); return response.end(); } response.write(data.subarray(at, at + 1000)); at += 1000; }, 200);
      return void response.on('close', () => { clearInterval(drip); line.open.delete(response); });
    }
    return give(data, kinds[path.extname(name)] || 'application/octet-stream');
  });
};
const origins = {};
const servers = [];
for (const [name, folder] of [['drawn', drawnFolder], ['photograph', playerFolder]]) {
  const server = serve(folder);
  await new Promise((done) => server.listen(0, '127.0.0.1', done));
  servers.push(server);
  origins[name] = 'http://127.0.0.1:' + server.address().port;
}

const profile = fs.mkdtempSync(path.join(process.env.TMPDIR || os.tmpdir(), 'audio-request-'));
const child = spawn(chrome, ['--headless=new', '--mute-audio', '--autoplay-policy=document-user-activation-required', '--remote-debugging-port=0', '--user-data-dir=' + profile, '--no-first-run',
  '--disable-background-networking', ...(process.platform === 'linux' ? ['--no-sandbox'] : []), '--host-resolver-rules=MAP * ~NOTFOUND, EXCLUDE 127.0.0.1', 'about:blank'], {stdio: 'ignore'});
const finish = (code) => { try { child.kill('SIGKILL'); } catch {} for (const response of line.open) response.destroy(); for (const server of servers) server.close(); try { fs.rmSync(profile, {recursive: true, force: true, maxRetries: 8, retryDelay: 150}); } catch {} process.exit(code); };
setTimeout(() => { console.log('FAIL took more than 300 s'); finish(1); }, 300000);
let port;
for (let i = 0; i < 600 && !port; i++) { await wait(100); try { port = fs.readFileSync(path.join(profile, 'DevToolsActivePort'), 'utf8').split('\n')[0]; } catch {} }
const ws = new WebSocket((await (await fetch('http://127.0.0.1:' + port + '/json/version')).json()).webSocketDebuggerUrl);
await new Promise((done) => { ws.onopen = done; });
let id = 0;
const waiting = new Map(), pages = new Map();
const raw = (method, params = {}, sessionId) => new Promise((done) => { waiting.set(++id, done); ws.send(JSON.stringify({id, method, params, sessionId})); });
ws.onmessage = ({data}) => {
  const message = JSON.parse(data), {params} = message;
  if (message.id) { waiting.get(message.id)(message.result || message.error); waiting.delete(message.id); return; }
  const page = pages.get(message.sessionId);
  if (!page) return;
  if (message.method === 'Network.requestWillBeSent') page.sent.push({id: params.requestId, url: params.request.url, type: params.type, t: params.timestamp});
  if (message.method === 'Network.loadingFinished') page.finished.set(params.requestId, params.timestamp);
  if (message.method === 'Page.loadEventFired') page.load = params.timestamp;
};

// Runs before the page. In each frame it looks for the word as the slow-line check does (the box of its text, visible, opacity above 0, its family and style
// loaded) and asks for /mark?word in the first frame that has it. It counts the page's calls to audio.load() and the recording's play and emptied events.
const watch = `(() => { const seen = window.seen = {loads: 0, play: 0, emptied: 0};
  const load = HTMLMediaElement.prototype.load;
  HTMLMediaElement.prototype.load = function () { seen.loads++; return load.call(this); };
  for (const name of ['play', 'emptied']) document.addEventListener(name, () => seen[name]++, true);
  const plain = (name) => name.replaceAll('"', '').replaceAll("'", '').trim();
  const look = () => {
    const word = document.querySelector('.word');
    if (word) {
      const style = getComputedStyle(word), text = document.createRange(), family = plain(style.fontFamily.split(',')[0]);
      const loaded = [...document.fonts].some((face) => face.status === 'loaded' && plain(face.family) === family && face.style === style.fontStyle);
      text.selectNodeContents(word);
      const box = text.getBoundingClientRect();
      if (box.width > 0 && box.height > 0 && style.visibility === 'visible' && Number(style.opacity) > 0 && loaded) { fetch('/mark?word'); return; }
    }
    requestAnimationFrame(look); };
  requestAnimationFrame(look); })();`;

let failed = 0;
const check = (name, ok, got) => { console.log((ok ? 'ok   ' : 'FAIL ') + name + (ok ? '' : '  got ' + JSON.stringify(got))); if (!ok) failed++; };

// One test: a fresh context on the slow line of the slow-line check (1.6 Mbit/s, 150 ms), and a way to ask the page.
const test = async (name, kind, set, use) => {
  Object.assign(line, {sound: 'normal', fonts: 0, drawing: 'normal', hide: false, asked: 0}, set);
  const browserContextId = (await raw('Target.createBrowserContext')).browserContextId, targetId = (await raw('Target.createTarget', {url: 'about:blank', browserContextId})).targetId;
  const session = (await raw('Target.attachToTarget', {targetId, flatten: true})).sessionId, send = (method, params) => raw(method, params, session);
  const record = {sent: [], finished: new Map(), load: undefined};
  pages.set(session, record);
  for (const domain of ['Runtime', 'Page', 'Network']) await send(domain + '.enable');
  await send('Network.setCacheDisabled', {cacheDisabled: true});
  await send('Network.emulateNetworkConditions', {offline: false, latency: 150, downloadThroughput: 200000, uploadThroughput: 93750});
  await send('Page.addScriptToEvaluateOnNewDocument', {source: watch});
  const page = {
    record,
    ask: async (expression, userGesture = false) => { const r = await send('Runtime.evaluate', {expression, returnByValue: true, awaitPromise: true, userGesture}); return r.exceptionDetails ? 'EXCEPTION ' + JSON.stringify(r.exceptionDetails).slice(0, 300) : r.result.value; },
    until: async (expression, ms) => { for (const end = Date.now() + ms; Date.now() < end; await wait(50)) if (await page.ask('!!(' + expression + ')') === true) return true; return false; },
    // The first request for the recording, the word's first frame, and the press, on Chrome's clock (seconds).
    first: (part) => record.sent.find((one) => new URL(one.url).pathname + new URL(one.url).search === part),
    sounds: () => record.sent.filter((one) => new URL(one.url).pathname === '/sound'),
    sound: () => page.sounds()[0],
  };
  await send('Page.navigate', {url: origins[kind] + '/' + DAY + '/'});
  const began = Date.now();
  const result = await Promise.race([use(page).then(() => 'done', (error) => 'error ' + error.message), wait(40000).then(() => 'late')]);
  if (result !== 'done') check(name + ': finished within 40 s', false, result);
  console.log('     (' + name + ': ' + ((Date.now() - began) / 1000).toFixed(1) + ' s)');
  for (const response of line.open) response.destroy();
  pages.delete(session);
  await raw('Target.disposeBrowserContext', {browserContextId});
};

// The request for the recording starts at the word's first frame or after it, and 1.5 s after load at the latest.
const timed = async (name, kind) => test(name, kind, {}, async (page) => {
  await page.until('window.seen && document.documentElement.dataset.sound === "here"', 20000);
  for (let i = 0; i < 100 && (page.record.load === undefined || !page.sound()); i++) await wait(100);
  await wait(300);
  const word = page.first('/mark?word'), sound = page.sound(), {load} = page.record;
  // Chrome must report the media request, and the server must have had it, before a time read from these events means anything.
  check(name + ': Chrome reports the request for the recording as a media request, and the server had it', sound && sound.type === 'Media' && line.asked >= 1, [sound, line.asked]);
  check(name + ': the word was painted', !!word, page.record.sent.map((one) => one.url));
  if (!sound || !word || load === undefined) return;
  const after = sound.t - word.t, cap = sound.t - (load + CAP);
  console.log('     (' + name + ': word ' + ((word.t - page.record.sent[0].t) * 1000).toFixed(0) + ' ms, load ' + ((load - page.record.sent[0].t) * 1000).toFixed(0) + ' ms, request ' + ((sound.t - page.record.sent[0].t) * 1000).toFixed(0) + ' ms after navigation)');
  check(name + ': the request starts at the word\'s first painted frame or after it', after >= -FRAME, {after_word_ms: Math.round(after * 1000)});
  check(name + ': the request starts no later than load + 1.5 s', cap <= MARGIN, {after_cap_ms: Math.round(cap * 1000)});
  check(name + ': one request for the recording', page.sounds().length === 1 && line.asked === 1, [page.sounds(), line.asked]);
});
await timed('a drawn night', 'drawn');
await timed('a photograph night', 'photograph');

// A word that never paints (held at opacity 0): the one request starts 1.5 s after load.
await test('a word that never paints', 'photograph', {hide: true}, async (page) => {
  for (let i = 0; i < 150 && page.record.load === undefined; i++) await wait(100);
  await wait(3000);
  const word = page.first('/mark?word'), sound = page.sound(), {load} = page.record;
  check('a word that never paints: no painted frame', !word, word);
  check('a word that never paints: one request for the recording, 1.5 s after load', sound && load !== undefined && page.sounds().length === 1 && Math.abs(sound.t - (load + CAP)) <= MARGIN,
    [sound && load !== undefined && Math.round((sound.t - load) * 1000), page.sounds().length]);
});

// A press before the word has painted (its fonts held back 6 s): the request starts at once, the piece plays once, and nothing loads it again later.
await test('an early press', 'drawn', {fonts: 6000}, async (page) => {
  await page.until('document.querySelector(".said")', 15000);
  const early = await page.ask('[performance.now(), !!window.seen && !document.querySelector("audio").readyState]');
  await page.ask('fetch("/mark?press"), document.querySelector(".mark").click(), 0', true);
  const played = await page.until('document.querySelector("audio").currentTime > .5', 15000);
  // Past the word's paint and past load + 1.5 s.
  await page.until('document.readyState === "complete"', 15000);
  await wait(2500);
  const press = page.first('/mark?press'), word = page.first('/mark?word'), sound = page.sound();
  const now = await page.ask('({...window.seen, time: document.querySelector("audio").currentTime, paused: document.querySelector("audio").paused})');
  check('an early press: the press came before the word was painted', press && (!word || press.t < word.t), [press, word, early]);
  check('an early press: the request starts at the press', press && sound && sound.t >= press.t && sound.t - press.t < .5, [press, sound]);
  check('an early press: it plays once, with no load() and no restart', played && now.play === 1 && now.loads === 0 && now.emptied === 0 && !now.paused, now);
});

// A recording that answers 404, asked for after the paint: the bar and the music credit go (data-music="gone").
await test('a recording missing after the paint', 'drawn', {sound: 'missing'}, async (page) => {
  const gone = await page.until('document.documentElement.dataset.music === "gone"', 20000);
  const word = page.first('/mark?word'), sound = page.sound();
  const now = await page.ask('[document.documentElement.dataset.sound, getComputedStyle(document.querySelector(".music-credit")).display]');
  check('a recording missing after the paint: it was asked for after the word was painted', word && sound && sound.t >= word.t - FRAME, [word, sound]);
  check('a recording missing after the paint: no bar and no credit row for the music', gone && now[0] !== 'here' && now[1] === 'none', [gone, now]);
});

// A drawing that trickles in (1 kB every 200 ms) does not hold the request back: it starts with the word, while the drawing still comes.
await test('a drawing that trickles', 'drawn', {drawing: 'trickle'}, async (page) => {
  for (let i = 0; i < 150 && !(page.sound() && page.first('/mark?word')); i++) await wait(100);
  const word = page.first('/mark?word'), sound = page.sound(), drawing = page.record.sent.find((one) => /drawing\.[0-9a-f]+\.bin$/.test(one.url));
  const done = drawing && page.record.finished.get(drawing.id);
  check('a drawing that trickles: the request starts at the word\'s first frame or after it, within 1 s', word && sound && sound.t >= word.t - FRAME && sound.t - word.t < 1, [word, sound]);
  check('a drawing that trickles: the request starts while the drawing still comes', sound && drawing && (done === undefined || sound.t < done), [sound, drawing, done]);
});

console.log(failed ? 'FAILED ' + failed : 'ALL OK');
finish(failed ? 1 : 0);
