// What a visitor sees move on the layouts off the middle, in headless Chrome, against a local server. Nothing leaves 127.0.0.1.
//   python -m tests.test_moves_browser.make_site FOLDER
//   node tests/test_moves_browser/check.mjs FOLDER
// It compares pictures of the page, because a light in the stylesheet can lie under the photograph, where nobody sees it.
// Chrome is found at CHROME; without it the check says SKIP and ends with 0. A CHROME that is not there is a failure.
import fs from 'node:fs';
import http from 'node:http';
import os from 'node:os';
import path from 'node:path';
import {spawn} from 'node:child_process';

const folder = process.argv[2], chrome = process.env.CHROME || '/Applications/Google Chrome.app/Contents/MacOS/Google Chrome';
if (!folder) { console.error('usage: node check.mjs FOLDER'); process.exit(2); }
if (!fs.existsSync(chrome)) { console.log((process.env.CHROME ? 'FAIL' : 'SKIP') + ': no Chrome at ' + chrome); process.exit(process.env.CHROME ? 1 : 0); }
const wait = (ms) => new Promise((done) => setTimeout(done, ms));
const site = path.join(folder, 'site'), {nights, lines, parts} = JSON.parse(fs.readFileSync(path.join(folder, 'nights.json'), 'utf8'));
const policy = fs.readFileSync(path.join(site, '.htaccess'), 'utf8').match(/Content-Security-Policy "([^"]+)"/)[1].replace('media-src ', "media-src 'self' ");
const kinds = {'.html': 'text/html; charset=utf-8', '.css': 'text/css', '.js': 'text/javascript', '.svg': 'image/svg+xml', '.webp': 'image/webp', '.woff2': 'font/woff2'};
const RATE = 8000, SECONDS = 223, sound = Buffer.alloc(44 + RATE * SECONDS, 128);
sound.write('RIFF', 0); sound.writeUInt32LE(sound.length - 8, 4); sound.write('WAVEfmt ', 8); sound.writeUInt32LE(16, 16); sound.writeUInt16LE(1, 20); sound.writeUInt16LE(1, 22);
sound.writeUInt32LE(RATE, 24); sound.writeUInt32LE(RATE, 28); sound.writeUInt16LE(1, 32); sound.writeUInt16LE(8, 34); sound.write('data', 36); sound.writeUInt32LE(sound.length - 44, 40);
const photo = fs.readFileSync(path.join(folder, 'photo.jpg'));
let late = 0;   // milliseconds that the photograph takes
const server = http.createServer((request, response) => {
  const address = request.url.split('?')[0], give = (data, kind, code = 200, more = {}) => { response.writeHead(code, {'content-type': kind, 'content-length': data.length, 'content-security-policy': policy, ...more}); response.end(data); };
  if (address === '/sound') {
    const range = /bytes=(\d+)-(\d*)/.exec(request.headers.range || ''), from = range ? Number(range[1]) : 0, to = range && range[2] ? Math.min(Number(range[2]), sound.length - 1) : sound.length - 1;
    return give(sound.subarray(from, to + 1), 'audio/wav', range ? 206 : 200, {'accept-ranges': 'bytes', ...(range && {'content-range': `bytes ${from}-${to}/${sound.length}`})});
  }
  if (address === '/photo') return setTimeout(() => give(photo, 'image/jpeg', 200, {'cache-control': 'no-store'}), late);
  let name = path.join(site, address);
  if (fs.existsSync(name) && fs.statSync(name).isDirectory()) name = path.join(name, 'index.html');
  if (!fs.existsSync(name)) return give(Buffer.from('no'), 'text/plain', 404);
  let data = fs.readFileSync(name);
  if (name.endsWith('.html')) data = Buffer.from(data.toString().replace(/(<audio[^>]*src=")[^"]+/g, '$1/sound').replace(/https:\/\/images\.unsplash\.com\/[^"\s]+/g, '/photo'));
  return give(data, kinds[path.extname(name)] || 'application/octet-stream');
});
await new Promise((done) => server.listen(0, '127.0.0.1', done));
const origin = 'http://127.0.0.1:' + server.address().port;

const profile = fs.mkdtempSync(path.join(process.env.TMPDIR || os.tmpdir(), 'moves-check-'));
const child = spawn(chrome, ['--headless=new', '--mute-audio', '--autoplay-policy=no-user-gesture-required', '--remote-debugging-port=0', '--user-data-dir=' + profile, '--no-first-run', '--disable-background-networking', '--hide-scrollbars',
  ...(process.platform === 'linux' ? ['--no-sandbox'] : []), '--host-resolver-rules=MAP * ~NOTFOUND, EXCLUDE 127.0.0.1', 'about:blank'], {stdio: 'ignore'});
const finish = (code) => { try { child.kill('SIGKILL'); } catch {} server.close(); try { fs.rmSync(profile, {recursive: true, force: true, maxRetries: 8, retryDelay: 150}); } catch {} process.exit(code); };
setTimeout(() => { console.log('FAIL took more than 400 s'); finish(1); }, 400000);
let port;
for (let i = 0; i < 600 && !port; i++) { await wait(100); try { port = fs.readFileSync(path.join(profile, 'DevToolsActivePort'), 'utf8').split('\n')[0]; } catch {} }
const ws = new WebSocket((await (await fetch('http://127.0.0.1:' + port + '/json/version')).json()).webSocketDebuggerUrl);
await new Promise((done) => { ws.onopen = done; });
let id = 0, failed = 0;
const waiting = new Map();
const raw = (method, params = {}, sessionId) => new Promise((done) => { waiting.set(++id, done); ws.send(JSON.stringify({id, method, params, sessionId})); });
ws.onmessage = ({data}) => { const message = JSON.parse(data); if (message.id) { waiting.get(message.id)(message.result || message.error); waiting.delete(message.id); } };
const check = (name, ok, got) => { console.log((ok ? 'ok   ' : 'FAIL ') + name + '  ' + JSON.stringify(got)); if (!ok) failed++; };

const tab = async (width, height, media = [], density = 1) => {
  const {targetId} = await raw('Target.createTarget', {url: 'about:blank'}), {sessionId} = await raw('Target.attachToTarget', {targetId, flatten: true});
  const send = (method, params) => raw(method, params, sessionId);
  await send('Page.enable');
  await send('Emulation.setDeviceMetricsOverride', {width, height, deviceScaleFactor: density, mobile: width < 600});
  await send('Emulation.setEmulatedMedia', {features: media});
  const page = {close: () => raw('Target.closeTarget', {targetId}), send};
  page.ask = async (expression) => { const answer = await send('Runtime.evaluate', {expression, returnByValue: true, awaitPromise: true, userGesture: true}); if (answer.exceptionDetails) throw new Error(JSON.stringify(answer.exceptionDetails).slice(0, 400)); return answer.result.value; };
  page.until = async (expression) => { for (let i = 0; i < 300; i++) { if (await page.ask(`!!(document.documentElement && (${expression}))`)) return; await wait(100); } throw new Error('never: ' + expression); };
  page.go = (address) => send('Page.navigate', {url: origin + address});
  return page;
};
// Reads the pictures: the mean brightness of each part of the photograph, and of the boxes of the word and the sentence, 0 to 100.
const reader = await tab(100, 100);
const seen = async (page) => {
  const [left, top, width, height] = await page.ask("(() => { const box = document.querySelector('figure').getBoundingClientRect(); return [box.left, box.top, box.width, box.height]; })()");
  const lines = await page.ask("['.word', '.phrase'].map((name) => { const box = document.querySelector(name).getBoundingClientRect(); return [name, [box.left, box.top, box.width, box.height].map(Math.round)]; })");
  const {data} = await page.send('Page.captureScreenshot', {format: 'png'});
  return reader.ask(`(async () => { const picture = await createImageBitmap(await (await fetch('data:image/png;base64,${data}')).blob()), canvas = new OffscreenCanvas(picture.width, picture.height), pen = canvas.getContext('2d'); pen.drawImage(picture, 0, 0);
    const boxes = [...Object.entries(${JSON.stringify(parts)}).map(([name, [l, t, r, b]]) => [name, [${left} + l * ${width}, ${top} + t * ${height}, (r - l) * ${width}, (b - t) * ${height}]]), ...${JSON.stringify(lines)}];
    const found = {}; for (const [name, box] of boxes) { const d = pen.getImageData(...box).data; let sum = 0; for (let i = 0; i < d.length; i += 4) sum += .2126 * d[i] + .7152 * d[i + 1] + .0722 * d[i + 2]; found[name] = sum / d.length * 4 / 2.55; } return found; })()`);
};
const state = 'document.documentElement.dataset', ready = `${state}.sound === 'here' && document.querySelector('figure img').complete`;
const still = "document.getAnimations().every((one) => one.playState !== 'running' || one.effect.getTiming().iterations === Infinity)";
const play = async (page) => { await page.ask("document.querySelector('.mark').click()"); await page.until(`${state}.state === 'plays'`); };
const seek = async (page, share) => { await page.ask(`document.querySelector('audio').currentTime = ${SECONDS * share}`); await wait(4000); };

const one = async (date, space, width, height) => {
  const page = await tab(width, height), name = `${space} ${width}x${height}: `;
  await page.go(`/${date}/`); await page.until(ready); await page.until(still); await wait(300);
  const rest = await seen(page), moved = (now) => Object.fromEntries(Object.keys(rest).map((part) => [part, Math.round((now[part] - rest[part]) * 10) / 10]));
  await play(page); await seek(page, .6);
  const loud = moved(await seen(page));
  check(name + 'the lamp and what it lights are clearly brighter at a loud place', loud.lamp >= 6 && loud.wall >= 2, loud);
  check(name + 'the dark part of the photograph stays dark', Math.abs(loud.dark) <= 2, loud.dark);
  // In the scenes the word lies on the photograph, so only the sentence stands on the page's own ground.
  check(name + 'the page round the photograph stays as it was', loud['.phrase'] === 0 && (space === 'corner' || space === 'spine' || loud['.word'] === 0), [loud['.word'], loud['.phrase']]);
  check(name + 'no part of the photograph goes darker', Math.min(...Object.values(loud)) >= -.2, loud);
  if (space === 'corner' || space === 'spine') {
    check(name + 'the far window is clearly brighter past the middle', loud.far >= 6, loud.far);
    const word = () => page.ask("Number(getComputedStyle(document.querySelector('.word')).opacity)"), press = async () => { await page.ask("document.querySelector('.alone').click()"); await wait(800); return word(); };
    const words = [await word(), await press(), await press()], told = await page.ask("document.querySelector('.alone').textContent");
    check(name + 'a press on the photograph takes the word away and the next brings it back, and nothing on the page says so', words.join() === '1,0,1' && told === '', {words, told});
  }
  await page.close();
};
const slow = async (date, space) => {
  late = 3000;
  const page = await tab(390, 844);
  await page.go(`/${date}/`); await page.until("document.querySelector('figure img')?.complete && document.querySelector('figure img').naturalWidth"); await wait(400);
  const left = await page.ask("document.querySelector('figure img').getAnimations().filter((one) => one.playState === 'running').map((one) => Math.round(one.effect.getComputedTiming().endTime - one.currentTime))");
  check(space + ': a photograph that comes after 3 s still arrives', Math.max(0, ...left) > 500, left);
  late = 0;
  await page.close();
};
const back = async (date, space) => {
  const page = await tab(390, 844);
  await page.go(`/${date}/`); await page.until(ready); await page.until(still); await page.go('/privacy/'); await page.until("document.documentElement.dataset.layout === 'note'");
  await page.ask('history.back()'); await page.until(ready); await page.until(still); await wait(300);
  const now = await seen(page), word = await page.ask("Number(getComputedStyle(document.querySelector('.word')).opacity)");
  check(space + ': the page is whole after the Back button', word === 1 && now.lamp > 20, {word, lamp: Math.round(now.lamp)});
  await page.close();
};
const calm = async (date, space) => {
  const page = await tab(390, 844, [{name: 'prefers-reduced-motion', value: 'reduce'}]);
  await page.go(`/${date}/`); await page.until(ready); const rest = await seen(page); await play(page); await seek(page, .6);
  const now = await seen(page), most = Math.max(...Object.keys(rest).map((part) => Math.abs(now[part] - rest[part])));
  check(space + ': with less motion nothing in the photograph changes', most < .5, most);
  await page.close();
};
// The bar: how far the middle of the dot, and of the part that has played, lies from the middle of the line, in the picture and by the boxes. In CSS pixels.
const middles = async (page, density) => {
  const [left, top, width, height] = await page.ask("(() => { const line = document.querySelector('.track .line').getBoundingClientRect(); return [line.left, Math.floor(line.top) - 7, line.width, 16]; })()");
  const {data} = await page.send('Page.captureScreenshot', {format: 'png'});
  const at = await page.ask("(() => { const box = document.querySelector('.track .dot').getBoundingClientRect(); return box.left + box.width / 2; })()");
  return reader.ask(`(async () => { const picture = await createImageBitmap(await (await fetch('data:image/png;base64,${data}')).blob()), canvas = new OffscreenCanvas(picture.width, picture.height), pen = canvas.getContext('2d'); pen.drawImage(picture, 0, 0);
    const middle = (x) => { const d = pen.getImageData(Math.round(x * ${density}), ${top * density}, 1, ${height * density}).data; let all = 0, sum = 0; for (let y = 0; y < d.length / 4; y++) { const away = Math.abs(d[4 * y] - d[0]) + Math.abs(d[4 * y + 1] - d[1]) + Math.abs(d[4 * y + 2] - d[2]); all += away; sum += away * (y + .5); } return all ? sum / all / ${density} : null; };
    return {line: middle(${left + width - 3}), dot: middle(${at}), played: middle(${left + 3})}; })()`);
};
const centred = async (date, look, density, width, height) => {
  const page = await tab(width, height, [], density), name = `${look} ${width}x${height} at ${density}x: `;
  await page.go(`/${date}/`); await page.until(ready); await page.until(still);
  if (await page.ask("!document.querySelector('.track .line')")) return page.close();   // this bar is drawn as strokes
  await page.ask("document.querySelector('.track').scrollIntoView({block: 'center'})");
  const looks = {};
  const see = async (state) => { await wait(400); const {line, dot, played} = await middles(page, density); const drawn = await page.ask("(() => { const line = document.querySelector('.track .line'), one = line.getBoundingClientRect(), dot = document.querySelector('.track .dot').getBoundingClientRect(), done = getComputedStyle(line, '::before'); return [dot.top + dot.height / 2 - one.top - .5, parseFloat(done.top) + parseFloat(done.height) / 2 - .5]; })()"); looks[state] = [dot - line, played - line, ...drawn].map((gap) => Math.round(gap * 100) / 100); };
  await page.ask("document.querySelector('.track').focus()"); await play(page); await page.ask(`document.querySelector('audio').currentTime = ${SECONDS / 2}`); await page.ask("document.activeElement.blur()"); await see('playing');
  await page.ask("document.querySelector('.mark').click()"); await see('paused');
  const [x, y] = await page.ask("(() => { const line = document.querySelector('.track .line').getBoundingClientRect(); return [line.left + line.width / 2, line.top]; })()");
  for (const type of ['mousePressed', 'mouseMoved']) await page.send('Input.dispatchMouseEvent', {type, x: type === 'mouseMoved' ? x + 9 : x, y, button: 'left', buttons: 1, clickCount: 1});
  await see('dragged');
  check(name + 'the dot and the played part lie in the middle of the line', Object.values(looks).flat().every((gap) => Math.abs(gap) <= .1), looks);
  await page.close();
};
if (process.env.PART !== 'light') for (const [date, look] of Object.entries({...nights, ...lines})) for (const [width, height] of [[390, 844], [1440, 900]]) await Promise.all([1, 2, 3].map((density) => centred(date, look, density, width, height)));
if (process.env.PART !== 'line') for (const [date, space] of Object.entries(nights)) {
  await Promise.all([one(date, space, 390, 844), one(date, space, 1440, 900)]);
  await slow(date, space);
  await Promise.all([back(date, space), calm(date, space)]);
}
console.log(failed ? failed + ' failed' : 'all ok');
finish(failed ? 1 : 0);
