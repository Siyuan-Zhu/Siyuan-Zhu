// Opens one night's finished page in headless Chrome, in eight windows from a phone to a large screen, and writes down what a visitor gets: the boxes of every text, the photograph
// and the bar, and pictures of each page: at rest, with its letters made clear, black and white, after a press on the photograph, and while the piece plays.
// Then the tab's icon, what the music controls are told, and every file that the page names. measure.py reads it all and decides.
//   node src/site_publish/measure.mjs SITE DATE PHOTOGRAPH.jpg OUT [rest | piece]
// It looks twice: first at the page at rest and at what a press on the photograph does, then at how the page arrives, plays, is touched and comes on a slow line,
// which takes longer. Without a last word it does both. "piece" goes on from what "rest" left in OUT, so a page with a fault at rest needs no second look.
// measured.json names the looks that were taken, and measure.py passes no page that had only one.
// The site comes from a server on 127.0.0.1 with the site's own policy; nothing else is reached. Chrome is found at CHROME.
import fs from 'node:fs';
import http from 'node:http';
import os from 'node:os';
import path from 'node:path';
import {spawn} from 'node:child_process';

const [site, date, photograph, out, only] = process.argv.slice(2), chrome = process.env.CHROME, LOOKS = {rest: lookAtRest, piece: lookWithPiece};
if (!out || only && !Object.hasOwn(LOOKS, only)) { console.error('usage: node measure.mjs SITE DATE PHOTOGRAPH.jpg OUT [rest | piece]'); process.exit(2); }
if (!chrome || !fs.existsSync(chrome)) { console.error('no Chrome at CHROME'); process.exit(1); }
fs.mkdirSync(out, {recursive: true});
// A phone and a tablet both ways (the flat one with its browser's own bars), a laptop and a large screen, and two of them for a visitor whose device is set to dark. measure.py has the same names.
const SIZES = [['phone', 390, 844], ['phone-flat', 844, 390], ['tablet', 820, 1180], ['tablet-flat', 1194, 754], ['wide', 1440, 900], ['large', 1920, 1080],
  ['phone-dark', 390, 844, 'dark'], ['wide-dark', 1440, 900, 'dark']], LONGEST = 420000, AT_ONCE = 4;
// The end of the piece, and a visitor who asked for less motion, are looked at in these windows only: neither depends on the size.
const TO_THE_END = ['phone', 'wide'], CALM = 'wide';
// How a composed page arrives: pictures in this window, so many milliseconds after its picture is there.
const TOUCHED = 'phone', ARRIVES = 'wide', MOMENTS = [400, 1100, 2000, 4500];
const wait = (ms) => new Promise((done) => setTimeout(done, ms));
const policy = fs.readFileSync(path.join(site, '.htaccess'), 'utf8').match(/Content-Security-Policy "([^"]+)"/)[1].replace(/media-src( 'none')?/, "media-src 'self'");
const kinds = {'.html': 'text/html; charset=utf-8', '.css': 'text/css', '.js': 'text/javascript', '.svg': 'image/svg+xml', '.webp': 'image/webp', '.woff2': 'font/woff2', '.png': 'image/png'};
const page = fs.readFileSync(path.join(site, date, 'index.html'), 'utf8'), seconds = Number(page.match(/data-seconds="(\d+)/)?.[1] || 0);
// Silence as long as the piece, so that the bar comes as it does for a visitor.
const sound = Buffer.alloc(44 + 8000 * seconds, 128);
sound.write('RIFF', 0); sound.writeUInt32LE(sound.length - 8, 4); sound.write('WAVEfmt ', 8); sound.writeUInt32LE(16, 16); sound.writeUInt16LE(1, 20); sound.writeUInt16LE(1, 22);
sound.writeUInt32LE(8000, 24); sound.writeUInt32LE(8000, 28); sound.writeUInt16LE(1, 32); sound.writeUInt16LE(8, 34); sound.write('data', 36); sound.writeUInt32LE(sound.length - 44, 40);

const lost = new Set();
const server = http.createServer((request, response) => {
  const address = request.url.split('?')[0], give = (data, kind, code = 200, more = {}) => { response.writeHead(code, {'content-type': kind, 'content-length': data.length, 'content-security-policy': policy, ...more}); response.end(data); };
  if (address === '/sound') {
    const range = /bytes=(\d+)-(\d*)/.exec(request.headers.range || ''), from = range ? Number(range[1]) : 0, to = range && range[2] ? Math.min(Number(range[2]), sound.length - 1) : sound.length - 1;
    return give(sound.subarray(from, to + 1), 'audio/wav', range ? 206 : 200, {'accept-ranges': 'bytes', ...(range && {'content-range': `bytes ${from}-${to}/${sound.length}`})});
  }
  const plain = /^\/sheet-(64|128)$/.exec(address);
  if (plain) return give(Buffer.from(`<svg xmlns="http://www.w3.org/2000/svg" width="3" height="2"><rect width="3" height="2" fill="rgb(${plain[1]},${plain[1]},${plain[1]})"/></svg>`), kinds['.svg']);
  if (address === '/photograph') return give(fs.readFileSync(photograph), 'image/jpeg');
  let name = path.join(site, path.normalize(address));
  if (fs.existsSync(name) && fs.statSync(name).isDirectory()) name = path.join(name, 'index.html');
  if (!fs.existsSync(name)) { lost.add(address); return give(Buffer.from('no'), 'text/plain', 404); }
  let data = fs.readFileSync(name);
  if (name.endsWith('.html')) data = Buffer.from(data.toString().replace(/(<audio[^>]*src=")[^"]+/g, '$1/sound').replace(/https:\/\/images\.unsplash\.com\/[^"\s]+/g, '/photograph'));
  return give(data, kinds[path.extname(name)] || 'application/octet-stream');
});
await new Promise((done) => server.listen(0, '127.0.0.1', done));
const origin = 'http://127.0.0.1:' + server.address().port;

const profile = fs.mkdtempSync(path.join(process.env.TMPDIR || os.tmpdir(), 'measure-'));
const child = spawn(chrome, ['--headless=new', '--mute-audio', '--remote-debugging-port=0', '--user-data-dir=' + profile, '--no-first-run', '--disable-background-networking', '--hide-scrollbars',
  ...(process.platform === 'linux' ? ['--no-sandbox'] : []), '--host-resolver-rules=MAP * ~NOTFOUND, EXCLUDE 127.0.0.1', 'about:blank'], {stdio: 'ignore'});
const finish = (code, why) => { if (why) console.error(why); try { child.kill('SIGKILL'); } catch {} server.close(); try { fs.rmSync(profile, {recursive: true, force: true, maxRetries: 8, retryDelay: 150}); } catch {} process.exit(code); };
setTimeout(() => finish(1, 'measuring took too long'), LONGEST);
let ws;
let id = 0;
const waiting = new Map(), said = new Map();
const raw = (method, params = {}, sessionId) => new Promise((done) => { waiting.set(++id, done); ws.send(JSON.stringify({id, method, params, sessionId})); });
const heard = ({data}) => {
  const message = JSON.parse(data);
  if (message.id) { waiting.get(message.id)(message.result || message.error); waiting.delete(message.id); }
  else if (message.method === 'Runtime.exceptionThrown') said.get(message.sessionId)?.push(String(message.params.exceptionDetails.exception?.description || 'exception').slice(0, 200));
  else if (message.method === 'Log.entryAdded' && message.params.entry.level === 'error') said.get(message.sessionId)?.push(message.params.entry.text.slice(0, 200));
};

// Runs in the page. Every text with its lines as they are drawn, in CSS pixels from the top left of the whole page, and what may hide a part of it.
const look = () => {
  const root = document.documentElement, at = (box) => [box.left + scrollX, box.top + scrollY, box.right + scrollX, box.bottom + scrollY].map((value) => Math.round(value * 10) / 10);
  const lines = (node, from, to) => { const range = document.createRange(); range.setStart(node, from); range.setEnd(node, to); return [...range.getClientRects()].filter((box) => box.width > .5 && box.height > .5); };
  // Any colour that CSS can name, as the red, green, blue and cover that the browser paints.
  const pen = new OffscreenCanvas(1, 1).getContext('2d', {willReadFrequently: true}), paint = (colour) => { pen.clearRect(0, 0, 1, 1); pen.fillStyle = colour; pen.fillRect(0, 0, 1, 1); const [red, green, blue, cover] = pen.getImageData(0, 0, 1, 1).data; return [red, green, blue, cover / 255]; };
  const texts = [];
  for (const [part, top] of [['word', '.word'], ['sentence', '.phrase'], ['bar', '.sound'], ['credits', 'footer']]) for (const element of [...document.querySelectorAll(top + ',' + top + ' *')]) {
    const nodes = [...element.childNodes].filter((node) => node.nodeType === 3 && node.textContent.trim()), style = getComputedStyle(element);
    if (!nodes.length || style.visibility !== 'visible' || parseFloat(style.fontSize) < 1 || !element.getClientRects().length || element.closest('.said, template') || element.matches('html:not([data-says]) .sense, [data-says] .phrase:has(.sense) span:not(.sense)')) continue;   // of two lines in one place only one is ever read
    let seen = 1, holder = null;
    for (let up = element; up; up = up.parentElement) {
      const now = getComputedStyle(up);
      seen *= Number(now.opacity);
      if (up !== element && up !== root && up !== document.body && /hidden|clip/.test(now.overflowX + now.overflowY)) { const box = at(up.getBoundingClientRect()); holder = holder ? [Math.max(holder[0], box[0]), Math.max(holder[1], box[1]), Math.min(holder[2], box[2]), Math.min(holder[3], box[3])] : box; }
    }
    // A word that stands on two lines was cut in two, unless it has a hyphen of its own.
    let cut = 0;
    for (const node of nodes) for (const match of node.textContent.matchAll(/[^\s\u2010-\u2014-]+/g)) { const tops = new Set(lines(node, match.index, match.index + match[0].length).map((box) => Math.round(box.top / 4))); if (tops.size > 1) cut++; }
    texts.push({part, text: nodes.map((node) => node.textContent.trim()).join(' ').slice(0, 60), lines: nodes.flatMap((node) => lines(node, 0, node.length)).map(({left, top, right, bottom}) => at({left, top, right: right - Math.max(0, parseFloat(style.letterSpacing) || 0), bottom})),   // the browser counts the room after the last letter as well
      colour: paint(style.color), seen, size: parseFloat(style.fontSize), weight: Number(style.fontWeight), upright: /^(vertical|sideways)/.test(style.writingMode) !== (Math.abs(new DOMMatrix(style.transform === 'none' ? '' : style.transform).a) < .01), cut, holder, shortened: style.textOverflow === 'ellipsis' && element.scrollWidth > element.clientWidth + 1});
  }
  const figure = document.querySelector('figure'), picture = figure.querySelector('canvas, img'), style = getComputedStyle(picture), mark = document.querySelector('.mark'), light = document.querySelector('.light');
  const bar = [...document.querySelectorAll('.sound, .sound *')].filter((one) => !one.closest('.said, audio') && one.getClientRects().length).map((one) => at(one.getBoundingClientRect()));   // a track may reach out of its section
  return {marks: {...root.dataset}, page: [root.scrollWidth, root.scrollHeight], texts, figure: at(figure.getBoundingClientRect()), picture: at(picture.getBoundingClientRect()),
    natural: [picture.naturalWidth || picture.width, picture.naturalHeight || picture.height], place: style.objectPosition, fit: style.objectFit, mark: mark && at(mark.getBoundingClientRect()), light: light && at(light.getBoundingClientRect()), sound: bar.length ? [0, 1, 2, 3].map((side) => Math[side < 2 ? 'min' : 'max'](...bar.map((box) => box[side]))) : null, music: !!document.querySelector('audio')};
};
// Runs in the page. The letters take one colour, or their own again without one, and everything behind them stays. A pixel that differs between black and white letters is a letter's.
const letters = (colour) => { for (const element of document.querySelectorAll('.word, .word *, .phrase, .phrase *, .sound, .sound *, footer, footer *')) for (const [name, value] of [['transition', 'none'], ['color', colour], ['-webkit-text-fill-color', colour], ['text-decoration-color', 'transparent'], ['text-shadow', 'none'], ...(!colour || getComputedStyle(element).backgroundClip === 'text' ? [['background', 'none']] : [])]) element.style.setProperty(name, colour && value, 'important'); };

// Runs in the page. How far the middle of the dot lies under the middle of its line, and where it stands along it. Not every bar has a dot.
const dot = () => { const line = document.querySelector('.track .line')?.getBoundingClientRect(), round = document.querySelector('.track .dot')?.getBoundingClientRect(); return line?.width && round?.width ? {off: Math.round((round.top + round.height / 2 - line.top - line.height / 2) * 100) / 100, at: Math.round(round.left + round.width / 2 - line.left)} : null; };
// Runs in the page before its own code: what the page tells the browser's music controls, how many sounds it starts, and whether it works on one.
const listen = () => { window.told = null; window.worked = 0; window.started = new Set();
  const play = HTMLMediaElement.prototype.play; HTMLMediaElement.prototype.play = function () { window.started.add(this); return play.call(this); };
  for (const name of ['AudioContext', 'webkitAudioContext', 'OfflineAudioContext']) if (window[name]) window[name] = class extends window[name] { constructor(...given) { super(...given); window.worked++; } };
  if (navigator.mediaSession) Object.defineProperty(navigator.mediaSession, 'metadata', {get: () => null, set: (given) => { window.told = given && {title: given.title, artist: given.artist, artwork: given.artwork.map((one) => new URL(one.src, location).pathname)}; }}); };
// The second at which the piece is loudest, as the page's own bar reads it, away from both ends.
const loudest = () => {
  const shape = (page.match(/data-shape="([^"]*)"/)?.[1] || '').split(' ').map(Number), near = (i) => shape.slice(i - 2, i + 3).reduce((sum, value) => sum + value, 0);
  const inner = [...shape.keys()].filter((i) => i > shape.length * .1 && i < shape.length * .9);
  return inner.length ? seconds * inner.reduce((best, i) => near(i) > near(best) ? i : best) / (shape.length - 1) : seconds / 2;
};
const shape = () => (page.match(/data-shape="([^"]*)"/)?.[1] || '').split(' ').filter(Boolean).map(Number);
const loudness = (second) => { const all = shape(); return all.length ? all[Math.min(all.length - 1, Math.round(second / seconds * (all.length - 1)))] : null; };
const quietest = () => { const all = shape(), inner = [...all.keys()].filter((i) => i > all.length * .1 && i < all.length * .9); return inner.length ? seconds * inner.reduce((best, i) => all[i] < all[best] ? i : best) / (all.length - 1) : seconds / 4; };
// Every address of the site's own that a page names, also those that a browser may never ask for: the icons, the square for the music controls, the plate.
const named = (html) => [...new Set([...html.matchAll(/(?:href|src|srcset)="([^"]*)"/g)].flatMap(([, value]) => value.split(',').map((part) => part.trim().split(/\s+/)[0])).filter((address) => /^\/[^/]/.test(address)).map((address) => address.split(/[?#]/)[0]))];
const there = (address) => { const name = path.join(site, address); return fs.existsSync(name) && (!fs.statSync(name).isDirectory() || fs.existsSync(path.join(name, 'index.html'))); };

// Runs in the page. It is at rest when everything that moves by itself has ended, a drawing is laid out or given up, and the bar has come (bar.js: 20 s at the latest).
const atRest = () => {
  const {layout, in: drawing, fallback, frozen, sound, music} = document.documentElement.dataset, bar = document.querySelector('.sound');
  return document.readyState === 'complete' && document.fonts.status === 'loaded' && [...document.images].every((one) => one.complete || !one.getClientRects().length)
    && (layout !== 'drawn' && drawing === undefined || drawing === 'done' || fallback !== undefined || frozen !== undefined) && (!bar || music === 'gone' || (sound === 'here' && Number(getComputedStyle(bar).opacity) === 1))
    && !document.getAnimations().some((one) => one.playState === 'running' && one.effect?.getComputedTiming().endTime !== Infinity);
};

// Pictures of the page as it comes. The clock starts when the photograph is there or a drawing begins (composed.js).
async function visit([name, width, height]) {
  const {browserContextId} = await raw('Target.createBrowserContext'), {targetId} = await raw('Target.createTarget', {url: 'about:blank', browserContextId}), {sessionId} = await raw('Target.attachToTarget', {targetId, flatten: true});
  const send = (method, params) => raw(method, params, sessionId), ask = async (expression) => (await send('Runtime.evaluate', {expression, returnByValue: true, awaitPromise: true})).result?.value;
  const until = async (condition, times) => { for (let i = 0; i < times; i++) { if (await ask(condition)) return true; await wait(100); } return false; };
  let clip;   // the whole page, credits included
  const shoot = async (kind) => { const {data} = await send('Page.captureScreenshot', {format: 'png', ...(clip && {captureBeyondViewport: true, clip})}); fs.writeFileSync(path.join(out, `${name}-${kind}.png`), Buffer.from(data, 'base64')); };
  const open = async (whole = false) => {
    await send('Page.navigate', {url: `${origin}/${date}/`});
    await until(`(${atRest})()`, 250);
    await wait(500);
    clip = whole ? {x: 0, y: 0, width, height: await ask('document.documentElement.scrollHeight'), scale: 1} : undefined;
  };
  const middle = (selector) => ask(`(() => { const one = document.querySelector('${selector}'); one.scrollIntoView({block: 'nearest', behavior: 'instant'}); const box = one.getBoundingClientRect(); return [box.left + box.width / 2, box.top + box.height / 2]; })()`);
  const hand = (type, [x, y]) => send('Input.dispatchMouseEvent', {type, x, y, ...(type !== 'mouseMoved' && {button: 'left', clickCount: 1})});
  await send('Page.enable');
  await send('Emulation.setDeviceMetricsOverride', {width, height, deviceScaleFactor: 1, mobile: false});
  return {ask, until, shoot, open, middle, hand, send, leave: () => raw('Target.disposeBrowserContext', {browserContextId})};
}

async function arrive(size) {
  const {ask, until, shoot, send, leave} = await visit(size);
  await send('Page.navigate', {url: `${origin}/${date}/`});
  for (let i = 0; i < 100 && !await ask("(({layout, wait, in: drawing}) => layout === 'composed' && document.readyState !== 'loading' && wait === undefined && drawing !== 'wait')(document.documentElement.dataset)"); i++) await wait(20);
  const from = Date.now(), seconds = [];
  for (const [number, moment] of MOMENTS.entries()) {
    await wait(Math.max(0, moment - (Date.now() - from)));
    await shoot(`arrival-${number + 1}`);
    seconds.push((Date.now() - from) / 1000);
  }
  await leave();
  return seconds;   // when each was really taken
}

// Goes to a place of the piece, from so far before it that the light has followed when the piece is there.
const FOLLOWED = 2.5, goTo = async (ask, second) => { await ask(`document.querySelector('audio').currentTime = ${Math.max(0, second - FOLLOWED)}`); await wait(FOLLOWED * 1000); };

// Six moments of the piece, each with its second and how loud the piece is there, out of 100: at rest, just after Play, a quiet place, the loudest one, the end.
async function play(size) {
  const {ask, until, shoot, open, middle, hand, leave} = await visit(size), moments = [];
  const take = async (what, second) => { await shoot(`piece-${moments.length + 1}`); moments.push({what, second, loudness: second === null ? null : loudness(second)}); };
  const now = () => ask("document.querySelector('audio').currentTime");
  await open();
  await take('at rest', null);
  const mark = await middle('.mark');
  for (const type of ['mousePressed', 'mouseReleased']) await hand(type, mark);
  await until("document.documentElement.dataset.state === 'plays'", 60);
  await hand('mouseMoved', [0, 0]);
  const began = Date.now();
  for (const after of [500, 2000]) { await wait(Math.max(0, after - (Date.now() - began))); await take(`${after / 1000} seconds after Play`, await now()); }
  for (const [what, second] of [['a quiet place', quietest()], ['the loudest place', loudest()]]) { await goTo(ask, second); await take(what, await now()); }
  await ask(`document.querySelector('audio').currentTime = ${seconds - 1}`);
  await until("document.documentElement.dataset.state === 'ready'", 80);
  await wait(2000);
  await take('after the end', null);
  await leave();
  return moments;
}

// What a visitor's hand can do on a phone: before, as the answer comes, or while the finger is down on a link, and after. A link is pressed and let go beside it, so that the page stays.
const RESTS = 4500, AFTER_REST = 3500;   // milliseconds: the slowest answer (linger) takes four seconds to come, and as it goes the page is at rest again
// Where the page answers a hand that rests (touch.js), the picture is touched by a finger that stays, because a short press only takes the word away there too.
async function touch(size) {
  const {ask, shoot, open, middle, hand, send, leave} = await visit(size), given = {};
  let rested = false;
  const finger = (type, [x, y] = []) => send('Input.dispatchTouchEvent', {type, touchPoints: type === 'touchEnd' ? [] : [{x, y}]});
  for (const [kind, selector] of [['play', '.mark'], ['picture', '.alone'], ['credit', 'footer a']]) {
    await open(true);
    if (!await ask(`!!document.querySelector('${selector}')?.getClientRects().length`)) continue;
    const at = await middle(selector);
    await shoot(`touch-${kind}-1`);
    const rests = kind === 'picture' && await ask('!!document.documentElement.dataset.touch');
    if (rests) {
      rested = true;
      await finger('touchStart', at);
      await wait(RESTS);
      await shoot(`touch-${kind}-2`);
      await finger('touchEnd');
      await wait(AFTER_REST);
      await shoot(`touch-${kind}-3`);
      given[kind] = await ask(`document.querySelector('${selector}').getAttribute('aria-label')`);
      continue;
    }
    await hand('mouseMoved', at);
    await hand('mousePressed', at);
    await wait(150);
    if (kind !== 'credit') { await hand('mouseReleased', at); await wait(350); }   // a picture taken in between would make a long press of it, which is none
    await shoot(`touch-${kind}-2`);
    if (kind === 'credit') await hand('mouseMoved', [1, 1]);
    if (kind === 'credit') await hand('mouseReleased', [1, 1]);
    await hand('mouseMoved', [-10, -10]);
    await wait(1800);
    await shoot(`touch-${kind}-3`);
    given[kind] = await ask(`document.querySelector('${selector}').getAttribute('aria-label') || document.querySelector('${selector}').textContent`);
  }
  await leave();
  return [given, rested];
}

// How long a phone on a slow line waits: the seconds until the word can be read in its own letters, and until the picture is there. null after SLOW_AT_MOST.
const SLOW = {offline: false, latency: 150, downloadThroughput: 200000, uploadThroughput: 90000}, SLOW_AT_MOST = 15;   // 1.6 megabits, as Lighthouse takes a slow phone
async function slowly([name, width, height]) {
  const {browserContextId} = await raw('Target.createBrowserContext'), {targetId} = await raw('Target.createTarget', {url: 'about:blank', browserContextId}), {sessionId} = await raw('Target.attachToTarget', {targetId, flatten: true});
  const send = (method, params) => raw(method, params, sessionId), ask = async (expression) => (await send('Runtime.evaluate', {expression, returnByValue: true})).result?.value;
  const watch = () => {
    const seen = window.waited = {word: null, picture: null}, look = () => {
      const word = document.querySelector('.word'), drawn = document.documentElement.dataset.picture === 'drawing', picture = drawn ? document.querySelector('figure canvas:not([hidden])') : document.querySelector('figure img');
      const lined = () => ['cut', 'done'].includes(document.documentElement.dataset.in);   // the word of a drawing is cut out of its lines
      const shown = (one) => { let share = 1; for (let at = one; at; at = at.parentElement) share *= Number(getComputedStyle(at).opacity); return share; };
      if (word) { const {fontStyle, fontWeight, fontFamily} = getComputedStyle(word); if (seen.word === null && (drawn ? lined() : shown(word) > .9 && word.getAnimations({subtree: true}).every((one) => one.playState === 'finished')) && document.fonts.check(`${fontStyle} ${fontWeight} 40px ${fontFamily.split(',')[0]}`)) seen.word = performance.now() / 1000; }
      if (picture && seen.picture === null && (drawn ? lined() : picture.complete && picture.naturalWidth) && shown(picture) > .9) seen.picture = performance.now() / 1000;
      if (seen.word === null || seen.picture === null) requestAnimationFrame(look);
    };
    look();
  };
  for (const domain of ['Page', 'Network']) await send(domain + '.enable');
  await send('Emulation.setDeviceMetricsOverride', {width, height, deviceScaleFactor: 1, mobile: true});
  await send('Network.emulateNetworkConditions', SLOW);
  await send('Page.addScriptToEvaluateOnNewDocument', {source: `(${watch})()`});
  await send('Page.navigate', {url: `${origin}/${date}/`});
  let waited;
  for (let i = 0; i < SLOW_AT_MOST * 5; i++) { await wait(200); waited = await ask('window.waited'); if (waited && waited.word !== null && waited.picture !== null) break; }
  await raw('Target.disposeBrowserContext', {browserContextId});
  return waited;
}

// One of the eight windows, as a visitor opens it. Its pictures take in the page as far as clip says, once that is known.
async function enter([name, width, height, scheme]) {
  const {browserContextId} = await raw('Target.createBrowserContext'), {targetId} = await raw('Target.createTarget', {url: 'about:blank', browserContextId}), {sessionId} = await raw('Target.attachToTarget', {targetId, flatten: true});
  const send = (method, params) => raw(method, params, sessionId), ask = async (expression) => { const answer = await send('Runtime.evaluate', {expression, returnByValue: true, awaitPromise: true}); if (answer.exceptionDetails || !answer.result) throw new Error(JSON.stringify(answer).slice(0, 300)); return answer.result.value; };
  said.set(sessionId, []);
  for (const domain of ['Page', 'Runtime', 'Log']) await send(domain + '.enable');
  await send('Emulation.setDeviceMetricsOverride', {width, height, deviceScaleFactor: 1, mobile: /^(phone|tablet)/.test(name)});
  await send('Emulation.setEmulatedMedia', {features: [{name: 'prefers-color-scheme', value: scheme || 'light'}]});
  await send('Page.addScriptToEvaluateOnNewDocument', {source: `(${listen})()`});
  const until = async (condition, times) => { for (let i = 0; i < times; i++) { if (await ask(condition).catch(() => false)) return true; await wait(100); } return false; };
  const rest = async () => { let still = 0; for (let i = 0; i < 250 && still < 8; i++) { await wait(100); still = await ask(`(${atRest})()`).catch(() => false) ? still + 1 : 0; } return still >= 8; };
  const open = async () => { await send('Page.navigate', {url: `${origin}/${date}/`}); return rest(); };
  // Chrome may hand out the picture from before a change, or, on a busy machine, one of half a change. So a picture of a page at rest counts when two in a row
  // are the same and, where a change was made, it is not the last one again.
  let last;
  const shoot = async (kind, {same = false, moves = false} = {}) => {
    await ask('new Promise((done) => requestAnimationFrame(() => requestAnimationFrame(done)))');
    if (same) await wait(300);
    let data, before;
    for (let tries = 0; tries < 30; tries++) {
      ({data} = await send('Page.captureScreenshot', {format: 'png', captureBeyondViewport: true, clip: view.clip}));
      if (moves || (data === before && (same || data !== last))) break;
      before = data;
      await wait(100);
    }
    last = data;
    fs.writeFileSync(path.join(out, `${name}-${kind}.png`), Buffer.from(data, 'base64'));
  };
  const view = {send, ask, until, rest, open, shoot, clip: null, said: said.get(sessionId), leave: () => raw('Target.disposeBrowserContext', {browserContextId})};
  return view;
}
const extent = ([, width, height], page) => ({x: 0, y: 0, width: Math.max(width, Math.min(page[0], 2 * width)), height: Math.min(page[1], 5 * height), scale: 1});
const inEveryWindow = async (one) => { const left = [...SIZES]; await Promise.all(Array.from({length: AT_ONCE}, async () => { while (left.length) await one(left.shift()); })); };
// Puts a plain sheet in the photograph's place. On a ground as gray as the sheet no fade could be seen, so there the sheet is lighter (untouched.py, sheet).
const lay = (ask, what) => ask(`(async (what) => { const one = document.querySelector('figure img'); one.srcset = ''; one.src = what; await one.decode(); })('${what}')`);
const sheetFor = async (ask) => `/sheet-${await ask("getComputedStyle(document.documentElement).backgroundColor.match(/\\d+/g).slice(0, 3).every((value) => Math.abs(value - 64) < 40) ? 128 : 64")}`;

async function lookAtRest(measured) {
  const front = path.join(site, 'index.html');
  Object.assign(measured, {sizes: {}, not_there: [page, ...(fs.existsSync(front) ? [fs.readFileSync(front, 'utf8')] : [])].flatMap(named).filter((address) => !there(address))});
  // The icons as the site hands them out, for measure.py to open.
  measured.icons = [...page.matchAll(/<link rel="(icon|apple-touch-icon)"[^>]*>/g)].map(([tag, use]) => ({use, size: Number(tag.match(/sizes="(\d+)x/)?.[1] || 180), address: tag.match(/href="([^"]+)"/)[1]})).filter(({address}) => /\.png$/.test(address));
  await inEveryWindow(async (size) => {
    const [name, width, height] = size, view = await enter(size), {ask, rest, shoot} = view;
    const still = await view.open(), found = await ask(`(${look})()`);
    view.clip = extent(size, found.page);
    await shoot('shown');
    const more = {dot: await ask(`(${dot})()`), alone: null, plays: null};
    // A press on the photograph takes the word away: the page then has to be the one that never had a word, and after the next press the first one again.
    if (await ask("!!document.querySelector('.alone')?.getClientRects().length")) {
      const hide = (each, how) => ask(`document.querySelectorAll('${each.join() || 'none'}').forEach((one) => { one.style.visibility = '${how}'; })`);
      const press = async () => { await ask("document.querySelector('.alone').click()"); await rest(); };
      await press();
      const gone = [];
      for (const each of ['.word', '.phrase']) if (await ask(`Number(getComputedStyle(document.querySelector('${each}')).opacity)`) === 0) gone.push(each);
      await shoot('alone');
      await hide(gone, 'hidden');
      await shoot('without', {same: true});
      await press();
      await shoot('wordless', {same: true});
      await hide(gone, '');
      await shoot('again', {same: true});
      more.alone = gone;
    }
    // What the word says when a hand rests on the picture (touch.js) stands where the sentence stood, and has to be as whole and as readable.
    if (await ask("!!document.querySelector('.sense')")) {
      await ask("document.documentElement.toggleAttribute('data-says', true)");
      await rest();
      found.says = (await ask(`(${look})()`)).texts.filter(({part}) => part === 'sentence');
      await shoot('says-shown');
      for (const [kind, colour] of [['bare', 'transparent'], ['black', '#000'], ['white', '#fff']]) { await ask(`(${letters})('${colour}')`); await wait(150); await shoot(`says-${kind}`); }
      await ask("document.documentElement.toggleAttribute('data-says', false)");
    }
    for (const [kind, colour] of [['bare', 'transparent'], ['black', '#000'], ['white', '#fff']]) { await ask(`(${letters})('${colour}')`); await wait(150); await shoot(kind); }
    // Black letters but for the word's: what differs from the all-white picture is the ink of the rest.
    await ask(`(${letters})('#000'), document.querySelectorAll('.word, .word *').forEach((each) => { for (const name of ['color', '-webkit-text-fill-color']) each.style.setProperty(name, '#fff', 'important'); })`);
    await wait(150);
    await shoot('word');
    // A composed page with a plain sheet in the photograph's place, at rest and at the loudest place: whatever is seen on it is ours (untouched.py).
    if (found.marks.layout === 'composed' && found.marks.picture === 'photograph') { more.sheet = await sheetFor(ask); await ask(`(${letters})('transparent')`); await lay(ask, more.sheet); await wait(150); await shoot('sheet'); }
    measured.sizes[name] = {...found, ...more, width, height, still, said: view.said};
    await view.leave();
  });
}

// Goes on from a look at rest: what is measured here stands beside what was measured there.
async function lookWithPiece(measured) {
  await inEveryWindow(async (size) => {
    const [name,,, scheme] = size, seen = measured.sizes[name];
    if (!seen.music) return;
    const view = await enter(size), {send, ask, until, rest, open, shoot} = view;
    view.clip = extent(size, seen.page);
    const start = async (kind) => {
      await open();
      if (kind) await shoot(kind, {same: true});
      await ask("document.querySelector('.mark').scrollIntoView({block: 'center', behavior: 'instant'})");
      const {x, y, free} = await ask("(() => { const box = document.querySelector('.mark').getBoundingClientRect(), x = box.left + box.width / 2, y = box.top + box.height / 2; return {x, y, free: !!document.elementFromPoint(x, y)?.closest('.mark')}; })()");
      for (const type of ['mousePressed', 'mouseReleased']) await send('Input.dispatchMouseEvent', {type, x, y, button: 'left', clickCount: 1});
      const played = await until("document.documentElement.dataset.state === 'plays'", 60);
      await send('Input.dispatchMouseEvent', {type: 'mouseMoved', x: -10, y: -10});   // outside the window: a pointer that rests on the picture is a hand (touch.js)
      await ask("document.activeElement?.blur(), scrollTo({top: 0, behavior: 'instant'})");
      return {free, played};
    };
    const loud = () => goTo(ask, loudest());
    seen.plays = {...await start(), said: await ask("document.querySelector('.mark').getAttribute('aria-label')")};
    await loud();
    await shoot('loud', {moves: true});
    await ask(`(${letters})('transparent')`);
    await shoot('loud-bare', {moves: true});
    if (seen.sheet) { await lay(ask, seen.sheet); await shoot('loud-sheet', {moves: true}); await lay(ask, '/photograph'); }
    await ask(`(${letters})('')`);
    seen.plays.dot = await ask(`(${dot})()`);
    seen.plays.told = await ask('window.told');
    seen.plays.heard = await ask("(({volume, muted, playbackRate}) => ({volume: muted ? 0 : volume, speed: playbackRate, worked: window.worked, sounds: window.started.size}))(document.querySelector('audio'))");
    seen.plays.lost = (seen.plays.told?.artwork || []).filter((address) => !there(address));
    if (TO_THE_END.includes(name)) {
      await ask(`document.querySelector('audio').currentTime = ${seconds - 1}`);
      seen.plays.ended = await until("document.documentElement.dataset.state === 'ready'", 80);
      await rest();
      await wait(1200);
      await shoot('after');
    }
    if (name === CALM) {
      await send('Emulation.setEmulatedMedia', {features: [{name: 'prefers-color-scheme', value: scheme || 'light'}, {name: 'prefers-reduced-motion', value: 'reduce'}]});
      await start('quiet');
      await loud();
      await shoot('calm', {moves: true});
    }
    seen.said.push(...view.said);
    await view.leave();
  });
  if (/<html[^>]* data-layout="composed"/.test(page)) {
    measured.arrival = await arrive(SIZES.find(([name]) => name === ARRIVES));   // by itself, so that nothing slows it
    [measured.piece, [measured.touch, measured.rests]] = await Promise.all([seconds ? play(SIZES.find(([name]) => name === ARRIVES)) : null, touch(SIZES.find(([name]) => name === TOUCHED))]);
    measured.slow = await slowly(SIZES[0]);
  }
}

async function measure() {
  let port;
  for (let i = 0; i < 300 && !port; i++) { await wait(100); try { port = fs.readFileSync(path.join(profile, 'DevToolsActivePort'), 'utf8').split('\n')[0]; } catch {} }
  ws = new WebSocket((await (await fetch(`http://127.0.0.1:${port}/json/version`)).json()).webSocketDebuggerUrl);
  await new Promise((done, failed) => { ws.onopen = done; ws.onerror = () => failed('Chrome did not answer'); });
  ws.onmessage = heard;
  const file = path.join(out, 'measured.json'), measured = only === 'piece' ? JSON.parse(fs.readFileSync(file, 'utf8')) : {looks: []};
  for (const name of only ? [only] : Object.keys(LOOKS)) { await LOOKS[name](measured); measured.looks.push(name); }
  measured.not_there = [...new Set([...measured.not_there, ...lost])];
  fs.writeFileSync(file, JSON.stringify(measured));
}
measure().then(() => finish(0), (fault) => finish(1, String(fault).slice(0, 300)));
