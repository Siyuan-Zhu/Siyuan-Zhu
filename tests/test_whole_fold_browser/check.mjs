// The first screen of the whole-photograph page in headless Chrome. Nothing leaves 127.0.0.1.
//   python -m tests.test_whole_fold_browser.make_site FOLDER
//   node tests/test_whole_fold_browser/check.mjs FOLDER
// For every template with a tall, a wide and a square photograph, light and dark, from a tablet to a wide screen: the photograph, the word, the sentence and
// the bar stand whole inside the first screen, and the photograph is not cropped. Letters set on the photograph stay inside it. On an upright tablet the
// credits stand at the foot of the window and the air is shared, less over the page than under it.
// At 390x844 it only reports the numbers. Chrome is found at CHROME or at the usual place on a Mac; without it the check says SKIP and ends
// with 0, but on CI it fails. Its profile is deleted at the end.
import fs from 'node:fs';
import http from 'node:http';
import os from 'node:os';
import path from 'node:path';
import {spawn} from 'node:child_process';

const folder = process.argv[2], chrome = process.env.CHROME || '/Applications/Google Chrome.app/Contents/MacOS/Google Chrome';
if (!folder) { console.error('usage: node check.mjs FOLDER'); process.exit(2); }
if (!fs.existsSync(chrome)) { console.log((process.env.CI ? 'FAIL' : 'SKIP') + ': no Chrome at ' + chrome); process.exit(process.env.CI ? 1 : 0); }
const wait = (ms) => new Promise((done) => setTimeout(done, ms));
const site = path.join(folder, 'site'), nights = JSON.parse(fs.readFileSync(path.join(folder, 'nights.json'), 'utf8'));
const kinds = {'.html': 'text/html; charset=utf-8', '.css': 'text/css', '.js': 'text/javascript', '.svg': 'image/svg+xml', '.webp': 'image/webp', '.woff2': 'font/woff2'};
const silence = Buffer.alloc(44 + 8000 * 4, 128);
silence.write('RIFF', 0); silence.writeUInt32LE(silence.length - 8, 4); silence.write('WAVEfmt ', 8); silence.writeUInt32LE(16, 16); silence.writeUInt16LE(1, 20); silence.writeUInt16LE(1, 22);
silence.writeUInt32LE(8000, 24); silence.writeUInt32LE(8000, 28); silence.writeUInt16LE(1, 32); silence.writeUInt16LE(8, 34); silence.write('data', 36); silence.writeUInt32LE(silence.length - 44, 40);
const server = http.createServer((request, response) => {
  const address = request.url.split('?')[0], give = (data, kind, code = 200, more = {}) => { response.writeHead(code, {'content-type': kind, 'content-length': data.length, ...more}); response.end(data); };
  if (address === '/sound') return give(silence, 'audio/wav', 200, {'accept-ranges': 'none'});
  if (address.startsWith('/photo/')) return give(fs.readFileSync(path.join(folder, address.slice(7))), 'image/jpeg');
  let name = path.join(site, address);
  if (fs.existsSync(name) && fs.statSync(name).isDirectory()) name = path.join(name, 'index.html');
  if (!fs.existsSync(name)) return give(Buffer.from('no'), 'text/plain', 404);
  let data = fs.readFileSync(name);
  if (name.endsWith('.html')) {
    const day = address.split('/')[1];
    data = Buffer.from(data.toString().replace(/(<audio[^>]*src=")[^"]+/g, (_, start) => start + '/sound').replace(/https:\/\/images\.unsplash\.com\/[^"\s]+/g, '/photo/' + day + '.jpg'));
  }
  return give(data, kinds[path.extname(name)] || 'application/octet-stream');
});
await new Promise((done) => server.listen(0, '127.0.0.1', done));
const origin = 'http://127.0.0.1:' + server.address().port;

const profile = fs.mkdtempSync(path.join(process.env.TMPDIR || os.tmpdir(), 'fold-check-'));
const child = spawn(chrome, ['--headless=new', '--mute-audio', '--remote-debugging-port=0', '--user-data-dir=' + profile, '--no-first-run', '--disable-background-networking',
  '--hide-scrollbars', ...(process.platform === 'linux' ? ['--no-sandbox'] : []), '--host-resolver-rules=MAP * ~NOTFOUND, EXCLUDE 127.0.0.1', 'about:blank'], {stdio: 'ignore'});
const finish = (code) => { try { child.kill('SIGKILL'); } catch {} server.close(); try { fs.rmSync(profile, {recursive: true, force: true, maxRetries: 8, retryDelay: 150}); } catch {} process.exit(code); };
setTimeout(() => { console.log('FAIL took more than 900 s'); finish(1); }, 900000);
let port;
for (let i = 0; i < 600 && !port; i++) { await wait(100); try { port = fs.readFileSync(path.join(profile, 'DevToolsActivePort'), 'utf8').split('\n')[0]; } catch {} }
const ws = new WebSocket((await (await fetch('http://127.0.0.1:' + port + '/json/version')).json()).webSocketDebuggerUrl);
await new Promise((done) => { ws.onopen = done; });
let id = 0;
const waiting = new Map();
ws.onmessage = ({data}) => { const message = JSON.parse(data); if (message.id && waiting.has(message.id)) { waiting.get(message.id)(message); waiting.delete(message.id); } };
const raw = (method, params = {}, sessionId) => new Promise((done) => { const n = ++id; waiting.set(n, done); ws.send(JSON.stringify({id: n, method, params, ...(sessionId && {sessionId})})); });
const {result: {targetId}} = await raw('Target.createTarget', {url: 'about:blank'});
const {result: {sessionId}} = await raw('Target.attachToTarget', {targetId, flatten: true});
const send = (method, params) => raw(method, params, sessionId);
const ask = async (expression) => { const r = await send('Runtime.evaluate', {expression, returnByValue: true, awaitPromise: true}); return r.result.exceptionDetails ? {error: JSON.stringify(r.result.exceptionDetails).slice(0, 300)} : r.result.result.value; };
await send('Page.enable');
await send('Runtime.enable');

// The boxes on the first screen, once the fonts and the photograph have come and the bar has had its time.
const measure = `(async () => {
  await document.fonts.ready;
  const img = document.querySelector('figure img');
  for (let i = 0; i < 100 && !(img.complete && img.naturalWidth); i++) await new Promise((done) => setTimeout(done, 50));
  await new Promise((done) => setTimeout(done, 400));
  const box = (one) => { const r = one.getBoundingClientRect(); return {top: r.top, bottom: r.bottom, left: r.left, right: r.right, width: r.width, height: r.height}; };
  const figure = box(document.querySelector('figure')), shown = box(img);
  return {vh: innerHeight, vw: innerWidth, place: document.documentElement.dataset.place, word: box(document.querySelector('.word')), phrase: box(document.querySelector('.phrase')),
    bar: box(document.querySelector('.sound')), page: box(document.querySelector('.plate-in')), credits: box(document.querySelector('footer')), figure, shown, natural: img.naturalWidth / img.naturalHeight, wide: document.documentElement.scrollWidth - innerWidth,
    size: {word: parseFloat(getComputedStyle(document.querySelector('.word')).fontSize), phrase: parseFloat(getComputedStyle(document.querySelector('.phrase')).fontSize)}};
})()`;

const sizes = [[1280, 720], [1440, 900], [1920, 1080], [1180, 820], [1194, 754], [820, 1180], [390, 844]], failures = [], rows = [];
const check = (name, good, data) => { if (!good) { failures.push(name); console.log('FAIL ' + name + ' ' + JSON.stringify(data)); } };
const near = (a, b) => Math.abs(a - b) <= 1;
for (const [day, [template, shape]] of Object.entries(nights)) for (const [width, height] of sizes) for (const scheme of ['light', 'dark']) {
  await send('Emulation.setDeviceMetricsOverride', {width, height, deviceScaleFactor: 1, mobile: width < 600});
  await send('Emulation.setEmulatedMedia', {features: [{name: 'prefers-color-scheme', value: scheme}, {name: 'prefers-reduced-motion', value: 'reduce'}]});
  await send('Page.navigate', {url: origin + '/' + day + '/'});
  for (let i = 0; i < 300 && (await ask('document.readyState')) !== 'complete'; i++) await wait(50);
  const m = await ask(measure), name = [template, shape, width + 'x' + height, scheme].join(' ');
  if (m.error) { check(name + ': the page could be measured', false, m); continue; }
  const bottom = Math.max(m.word.bottom, m.phrase.bottom);
  rows.push({template, shape, width, height, scheme, place: m.place, sentence: Math.round(m.phrase.bottom), word: Math.round(m.word.bottom), photo: Math.round(m.figure.bottom), word_px: m.size.word, phrase_px: m.size.phrase});
  if (width < 600) continue;
  check(name + ': the word and the sentence stand whole on the first screen', bottom <= m.vh && Math.min(m.word.top, m.phrase.top) >= 0, {bottom, vh: m.vh});
  check(name + ': the bar stands whole on the first screen', m.bar.height > 20 && m.bar.bottom <= m.vh, {bar: m.bar, vh: m.vh});
  if (width < height) check(name + ': the credits stand at the foot of the window and the air is shared', m.credits.bottom >= m.vh - 1 && (m.credits.bottom > m.vh + 1 || m.page.top < m.credits.top - m.bar.bottom), {page: m.page, bar: m.bar, credits: m.credits});
  check(name + ': the photograph stands whole on the first screen', m.figure.top >= 0 && m.figure.bottom <= m.vh + .5, {figure: m.figure, vh: m.vh});
  check(name + ': the photograph is not cropped', Math.abs(m.shown.width / m.shown.height - m.natural) < .02 && near(m.shown.width, m.figure.width), {shown: m.shown, natural: m.natural});
  check(name + ': nothing is wider than the window', m.wide <= 0, m.wide);
  if (m.place === 'on') check(name + ': the letters on the photograph stay inside it', [m.word, m.phrase].every((one) => one.left >= m.figure.left - 1 && one.right <= m.figure.right + 1 && one.top >= m.figure.top - 1 && one.bottom <= m.figure.bottom + 1), {word: m.word, phrase: m.phrase, figure: m.figure});
}
fs.writeFileSync(path.join(folder, 'fold.json'), JSON.stringify(rows, null, 1));
console.log(failures.length ? 'FAIL ' + failures.length + ' of the checks' : 'ok ' + rows.length + ' pages');
finish(failures.length ? 1 : 0);
