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
const site = path.join(folder, 'site'), {nights, lines, songs, parts} = JSON.parse(fs.readFileSync(path.join(folder, 'nights.json'), 'utf8'));
const policy = fs.readFileSync(path.join(site, '.htaccess'), 'utf8').match(/Content-Security-Policy "([^"]+)"/)[1].replace('media-src ', "media-src 'self' ");
const kinds = {'.html': 'text/html; charset=utf-8', '.css': 'text/css', '.js': 'text/javascript', '.svg': 'image/svg+xml', '.webp': 'image/webp', '.woff2': 'font/woff2'};
const RATE = 8000, SECONDS = 223, sound = Buffer.alloc(44 + RATE * SECONDS, 128);
sound.write('RIFF', 0); sound.writeUInt32LE(sound.length - 8, 4); sound.write('WAVEfmt ', 8); sound.writeUInt32LE(16, 16); sound.writeUInt16LE(1, 20); sound.writeUInt16LE(1, 22);
sound.writeUInt32LE(RATE, 24); sound.writeUInt32LE(RATE, 28); sound.writeUInt16LE(1, 32); sound.writeUInt16LE(8, 34); sound.write('data', 36); sound.writeUInt32LE(sound.length - 44, 40);
let late = 0;   // milliseconds that the photograph takes
let recording = 'there';   // 'missing' answers with an error, 'late' after four seconds
const server = http.createServer((request, response) => {
  const address = request.url.split('?')[0], give = (data, kind, code = 200, more = {}) => { response.writeHead(code, {'content-type': kind, 'content-length': data.length, 'content-security-policy': policy, ...more}); response.end(data); };
  if (address === '/sound') {
    if (recording === 'missing') return give(Buffer.from('no'), 'text/plain', 404);
    if (recording === 'late' && !request.waited) { request.waited = true; return setTimeout(() => server.emit('request', request, response), 4000); }
    const range = /bytes=(\d+)-(\d*)/.exec(request.headers.range || ''), from = range ? Number(range[1]) : 0, to = range && range[2] ? Math.min(Number(range[2]), sound.length - 1) : sound.length - 1;
    return give(sound.subarray(from, to + 1), 'audio/wav', range ? 206 : 200, {'accept-ranges': 'bytes', ...(range && {'content-range': `bytes ${from}-${to}/${sound.length}`})});
  }
  if (address.startsWith('/photo/')) return setTimeout(() => give(fs.readFileSync(path.join(folder, address.slice(7) + '.jpg')), 'image/jpeg', 200, {'cache-control': 'no-store'}), late);
  let name = path.join(site, address);
  if (fs.existsSync(name) && fs.statSync(name).isDirectory()) name = path.join(name, 'index.html');
  if (!fs.existsSync(name)) return give(Buffer.from('no'), 'text/plain', 404);
  let data = fs.readFileSync(name);
  if (name.endsWith('.html')) data = Buffer.from(data.toString().replace(/(<audio[^>]*src=")[^"]+/g, '$1/sound').replace(/https:\/\/images\.unsplash\.com\/[^"\s]+/g, '/photo/' + address.split('/')[1]));
  return give(data, kinds[path.extname(name)] || 'application/octet-stream');
});
await new Promise((done) => server.listen(0, '127.0.0.1', done));
const origin = 'http://127.0.0.1:' + server.address().port;

const profile = fs.mkdtempSync(path.join(process.env.TMPDIR || os.tmpdir(), 'moves-check-'));
const child = spawn(chrome, ['--headless=new', '--mute-audio', '--autoplay-policy=no-user-gesture-required', '--remote-debugging-port=0', '--user-data-dir=' + profile, '--no-first-run', '--disable-background-networking', '--hide-scrollbars',
  ...(process.platform === 'linux' ? ['--no-sandbox'] : []), '--host-resolver-rules=MAP * ~NOTFOUND, EXCLUDE 127.0.0.1', 'about:blank'], {stdio: 'ignore'});
const finish = (code) => { try { child.kill('SIGKILL'); } catch {} server.close(); try { fs.rmSync(profile, {recursive: true, force: true, maxRetries: 8, retryDelay: 150}); } catch {} process.exit(code); };
setTimeout(() => { console.log('FAIL took more than 900 s'); finish(1); }, 900000);
let port;
for (let i = 0; i < 600 && !port; i++) { await wait(100); try { port = fs.readFileSync(path.join(profile, 'DevToolsActivePort'), 'utf8').split('\n')[0]; } catch {} }
const ws = new WebSocket((await (await fetch('http://127.0.0.1:' + port + '/json/version')).json()).webSocketDebuggerUrl);
await new Promise((done) => { ws.onopen = done; });
let id = 0, failed = 0;
const waiting = new Map();
const raw = (method, params = {}, sessionId) => new Promise((done) => { waiting.set(++id, done); ws.send(JSON.stringify({id, method, params, sessionId})); });
ws.onmessage = ({data}) => { const message = JSON.parse(data); if (message.id) { waiting.get(message.id)(message.result || message.error); waiting.delete(message.id); } };
const check = (name, ok, got) => { console.log((ok ? 'ok   ' : 'FAIL ') + name + '  ' + JSON.stringify(got)); if (!ok) failed++; };

class Gone extends Error {}   // the page left while it was asked; until() asks the next one
const tab = async (width, height, media = [], density = 1) => {
  const {targetId} = await raw('Target.createTarget', {url: 'about:blank'}), {sessionId} = await raw('Target.attachToTarget', {targetId, flatten: true});
  const send = (method, params) => raw(method, params, sessionId);
  await send('Page.enable');
  await send('Emulation.setDeviceMetricsOverride', {width, height, deviceScaleFactor: density, mobile: width < 600});
  await send('Emulation.setEmulatedMedia', {features: media});
  const page = {close: () => raw('Target.closeTarget', {targetId}), send};
  page.ask = async (expression) => { const answer = await send('Runtime.evaluate', {expression, returnByValue: true, awaitPromise: true, userGesture: true}); if (!answer.result) throw new Gone(); if (answer.exceptionDetails) throw new Error(JSON.stringify(answer.exceptionDetails).slice(0, 400)); return answer.result.value; };
  page.until = async (expression) => { for (let i = 0; i < 300; i++) { if (await page.ask(`!!(document.documentElement && (${expression}))`).catch((fault) => { if (!(fault instanceof Gone)) throw fault; })) return; await wait(100); } throw new Error('never: ' + expression); };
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
  // In the scenes the word lies on the photograph, so only the sentence stands on the page's own ground. In the room both stand where the photograph's light
  // runs out: the light may reach them, a little.
  if (space === 'room') check(name + 'the light reaches the words a little and takes none from them', [loud['.word'], loud['.phrase']].every((more) => more >= 0 && more <= 1), [loud['.word'], loud['.phrase']]);
  // On a wide window the sentence beside the upright word lies on the photograph too.
  else if (space === 'spine' && width > height) check(name + 'the light that reaches the sentence leaves it readable', loud['.phrase'] >= 0 && loud['.phrase'] <= 1, loud['.phrase']);
  else check(name + 'the page round the photograph stays as it was', loud['.phrase'] === 0 && (space === 'corner' || space === 'spine' || loud['.word'] === 0), [loud['.word'], loud['.phrase']]);
  check(name + 'no part of the photograph goes darker', Math.min(...Object.values(loud)) >= -.2, loud);
  if (space === 'corner' || space === 'spine') {
    // On a phone the photograph of the spine is wider than the window, and a part that lies outside can't be looked at.
    const far = await page.ask(`(() => { const box = document.querySelector('figure').getBoundingClientRect(); return box.left + ${parts.far[0]} * box.width >= 0; })()`);
    if (far || space !== 'spine') check(name + 'the far window is clearly brighter past the middle', loud.far >= 6, loud.far);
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
// A recording that answers with an error takes the bar and the credit of its music with it. One that is only slow takes nothing.
const silent = async (date, space) => {
  const shown = "(() => { const seen = (name) => { const one = document.querySelector(name); return !!one?.getClientRects().length && getComputedStyle(one).visibility === 'visible'; }; return {bar: seen('.sound'), credit: seen('.music-credit'), word: seen('.word')}; })()";
  for (const [answer, stays] of [['missing', false], ['late', true]]) {
    recording = answer;
    const page = await tab(390, 844);
    await page.go(`/${date}/`); await page.until("document.querySelector('figure img')?.complete"); await wait(2500);
    const first = await page.ask(shown); await wait(4000);
    const then = await page.ask(shown);
    check(`${space}: with a recording that is ${answer} the bar and the credit ${stays ? 'stay' : 'go, and nothing else'}`, [first, then].every((now) => now.word && now.bar === stays && now.credit === stays), {first, then});
    await page.close();
  }
  recording = 'there';
};
const back = async (date, space) => {
  const page = await tab(390, 844);
  await page.go(`/${date}/`); await page.until(ready); await page.until(still); await page.go('/privacy/'); await page.until("document.documentElement.dataset.layout === 'note'");
  // Later, so that the answer comes before the page goes.
  await page.ask('setTimeout(() => history.back(), 0)'); await page.until(ready); await page.until(still); await wait(300);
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
// What follows the piece in a photograph where somebody named it, or where nothing is named: the change 2 seconds after Play and at a loud place, in steps
// of 255, over the box (a light) or the whole photograph, and how much of it is newly burned out or darker, in percent.
const compared = async (page, before, box) => {
  const {data} = await page.send('Page.captureScreenshot', {format: 'png'});
  if (!before) return data;
  return reader.ask(`(async () => { const get = async (data) => { const picture = await createImageBitmap(await (await fetch('data:image/png;base64,' + data)).blob()), canvas = new OffscreenCanvas(picture.width, picture.height), pen = canvas.getContext('2d'); pen.drawImage(picture, 0, 0); return pen.getImageData(${box.map(Math.round)}).data; };
    const a = await get('${before}'), z = await get('${data}'), light = (d, i) => .2126 * d[i] + .7152 * d[i + 1] + .0722 * d[i + 2]; let change = 0, burnt = 0, darker = 0, most = 0;
    for (let i = 0; i < a.length; i += 4) { change += light(z, i) - light(a, i); most = Math.max(most, Math.abs(z[i] - a[i]), Math.abs(z[i + 1] - a[i + 1]), Math.abs(z[i + 2] - a[i + 2])); if (Math.min(z[i], z[i + 1], z[i + 2]) >= 250 && Math.min(a[i], a[i + 1], a[i + 2]) < 250) burnt++; if (light(z, i) < light(a, i) - 2) darker++; }
    return {change: Math.round(change / a.length * 40) / 10, burnt: Math.round(burnt / a.length * 4000) / 10, darker: Math.round(darker / a.length * 4000) / 10, most}; })()`);
};
const song = async (date, {kind, box}, width, height) => {
  const page = await tab(width, height), name = `${kind} in ${await (async () => { await page.go(`/${date}/`); await page.until(ready); return page.ask(state + '.space'); })()} ${width}x${height}: `;
  await page.until(still);
  // The photograph alone keeps what lies under the bar, so that whoever hides the word can still see how to stop the piece.
  const bar = await page.ask("(() => { document.querySelector('.sound').scrollIntoView({block: 'nearest'}); const b = document.querySelector('.sound').getBoundingClientRect(); return [b.left, b.top, b.width, b.height]; })()"), worded = await compared(page);
  await page.ask("document.querySelector('.alone')?.click()"); await wait(900);
  const under = await compared(page, worded, bar);
  check(name + 'the bar stays as clear when the word is hidden', Math.abs(under.change) <= 6, under);
  await page.ask('scrollTo(0, 0)'); await wait(100);
  // Letters on the photograph get half the glow, so that they stay readable; on a phone they stand under it. The whole window shows a part of the
  // photograph only, and that part may rise less than the photograph does on average.
  const lying = await page.ask(`${state}.space === 'window' ? 'window' : ${state}.place`), half = width > 700 && ['on', 'window'].includes(lying) ? 2 : 1;
  const least = kind === 'light' ? 10 : (lying === 'window' ? 8 : 10) / half;
  // The part of the figure in the window, and the named box in the frame of the glow, which is the whole photograph also where a layout shows a part of it.
  const [shown, named] = await page.ask(`(() => { const cut = (b) => { const l = Math.max(0, b.left), t = Math.max(0, b.top); return [l, t, Math.min(innerWidth, b.right) - l, Math.min(innerHeight, b.bottom) - t]; }, f = document.querySelector('figure').getBoundingClientRect(), g = document.querySelector('.glow').getBoundingClientRect(), [l, t, r, b] = ${JSON.stringify(box)};
    return [cut(f), cut({left: Math.max(f.left, g.left + l * g.width), top: Math.max(f.top, g.top + t * g.height), right: Math.min(f.right, g.left + r * g.width), bottom: Math.min(f.bottom, g.top + b * g.height)})]; })()`);
  if (lying === 'window' && width > 700) shown[3] *= .7;   // below it the bar has its ground
  // Before Play the glow must leave no trace: the page without it has the same picture and the same size.
  const size = "[document.documentElement.scrollWidth, document.documentElement.scrollHeight]", marked = [await compared(page), await page.ask(size)];
  await page.ask("(() => { const glow = document.querySelector('.glow'); window.back = () => { document.querySelector('figure').append(glow); document.documentElement.dataset.moves = glow.dataset.kind; }; glow.dataset.kind = document.documentElement.dataset.moves; glow.remove(); delete document.documentElement.dataset.moves; })()"); await wait(300); await page.until(still);
  const same = await compared(page, marked[0], [0, 0, width, height]), plain = await page.ask(size);
  check(name + 'before Play the page is the one without the glow, and no wider than the window', same.most <= 2 && marked[1].join() === plain.join() && marked[1][0] <= width, {...same, marked: marked[1], plain});
  await page.ask('window.back()'); await wait(300); await page.until(still);
  const rest = await compared(page), at = kind === 'light' ? named : shown, seen = {};
  await play(page); await wait(2200); seen.soon = await compared(page, rest, at);
  for (const share of [.15, .6]) { await seek(page, share); seen[share] = await compared(page, rest, at); }
  seen.all = await compared(page, rest, shown);
  check(name + 'it is seen 2 seconds after Play and more at a loud place', seen.soon.change >= least && seen[.6].change > seen.soon.change, seen);
  check(name + 'nothing burns out and nothing goes darker', Object.values(seen).every((one) => one.burnt <= 2 && one.darker <= .5), Object.values(seen).map((one) => [one.burnt, one.darker]));
  await page.close();
};
// An R in italics stands on a foot that lies outside its own box, and a g hangs below it: the box ends at the baseline. Safari paints a word again only inside
// its box and its shadows, so such a foot was cut off, or stayed on the page when a press had taken the word away. The clear shadow has to reach as far as any letter.
const reach = async (date, space) => {
  const page = await tab(1440, 900); await page.go(`/${date}/`); await page.until(ready);
  const found = await page.ask(`(async () => {
    const pen = document.createElement('canvas').getContext('2d'), faces = new Set([...document.fonts].map((face) => face.style + ' 100px ' + face.family)), far = {over: 0};
    for (const face of faces) { await document.fonts.load(face, 'R'); pen.font = face; const cap = pen.measureText('H').actualBoundingBoxAscent; for (const letter of 'ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyzÅÉÖç') { const box = pen.measureText(letter), over = Math.max(box.actualBoundingBoxLeft, box.actualBoundingBoxRight - box.width, box.actualBoundingBoxDescent, box.actualBoundingBoxAscent - cap) / 100; if (over > far.over) Object.assign(far, {over, letter, face}); } }
    const clear = ['.word', '.phrase'].map((part) => { const style = getComputedStyle(document.querySelector(part)), sides = [...style.textShadow.matchAll(/rgba\\(0, 0, 0, 0\\) (-?[\\d.]+)px/g)].map((side) => side[1] / parseFloat(style.fontSize)); return Math.min(-Math.min(0, ...sides), Math.max(0, ...sides)); });
    return {...far, clear}; })()`);
  check(space + ': no letter reaches further out of its box than Safari paints it again', found.over > .02 && found.clear.every((side) => side > found.over), found);
  await page.close();
};
// On a phone held sideways no strip of the photograph shows between the words and the credits.
const box = (page, name) => page.ask(`(() => { const b = document.querySelector('${name}').getBoundingClientRect(); return {left: b.left, top: b.top, right: b.right, bottom: b.bottom}; })()`);
const joined = async (date, look) => {
  const page = await tab(844, 390);
  await page.go(`/${date}/`); await page.until(ready); await page.until(still);
  const [words, credits] = [await box(page, '.plate'), await box(page, 'footer')];
  check(look + ', a phone held sideways: the ground of the credits joins the words and is as wide as the window', credits.left <= .5 && credits.right >= 843.5 && credits.top - words.bottom <= .5, {words, credits});
  await page.close();
};
// Whatever lies uppermost in the middle of the word is pressed, as a finger would.
const answers = async (page, name) => {
  const pressed = async () => { await page.ask(`(() => { const box = document.querySelector('.word').getBoundingClientRect(); document.elementFromPoint((box.left + box.right) / 2, (box.top + box.bottom) / 2).dispatchEvent(new MouseEvent('click', {bubbles: true})); })()`); return page.ask("document.documentElement.hasAttribute('data-alone')"); };
  const alone = [await pressed(), await pressed()];
  check(name + 'a press on the word takes it away and the next brings it back', alone.join() === 'true,false', alone);
};
// A phone held sideways shows the page with the upright word as a laptop does: the whole photograph, off the left edge with all that stands on it, and the word answers there too.
const sideways = async (date, width, height) => {
  const page = await tab(width, height, [{name: 'prefers-reduced-motion', value: 'reduce'}]), name = `spine ${width}x${height}: `;
  await page.go(`/${date}/`); await page.until(ready); await page.until(still);
  const figure = await box(page, 'figure'), word = await box(page, '.word');
  check(name + 'the whole photograph shows, with ground at both sides', Math.abs(figure.top) <= .5 && Math.abs(figure.bottom - height) <= .5 && figure.left > 0 && figure.right < width, figure);
  check(name + 'the word stands whole in its left side', word.right > figure.left && word.right < figure.left + (figure.right - figure.left) * .2 && word.top >= 0 && word.bottom <= height, word);
  await answers(page, name);
  await page.close();
};
// Beside the upright word: the photograph is as high as the window, sentence, bar and credits begin on one line, and all of them are painted over the
// photograph, also when nothing moves: a sentence without a place of its own lies behind it there. A window wider than the photograph shows some ground at both
// sides, more of it at the right, and cuts nothing off the photograph.
const beside = async (date, width, height) => {
  const page = await tab(width, height, [{name: 'prefers-reduced-motion', value: 'reduce'}]), name = `spine ${width}x${height}: `;
  await page.go(`/${date}/`); await page.until(ready);
  await page.until(still);
  const figure = await box(page, 'figure'), texts = [], painted = [];
  for (const part of ['.phrase', '.sound', 'footer']) {
    const at = await box(page, part), shown = await compared(page);
    await page.ask(`(() => { document.querySelector('${part}').style.visibility = 'hidden'; })()`); await wait(100);
    painted.push((await compared(page, shown, [at.left, at.top, at.right - at.left, Math.min(height, at.bottom) - at.top])).most);
    await page.ask(`(() => { document.querySelector('${part}').style.visibility = ''; })()`); await wait(100);
    texts.push(at);
  }
  check(name + 'the photograph is as high as the window', figure.top <= .5 && figure.bottom >= height - .5, figure);
  const word = await box(page, '.word');
  const wide = width > 1.6 * height + 1;
  if (wide) check(name + 'the ground shows at both sides, more of it at the right', figure.left > 0 && width - figure.right > figure.left && figure.top >= -.5 && figure.bottom <= height + .5, figure);
  else check(name + 'the photograph begins at the left edge of the window', Math.abs(figure.left) <= .5, figure);
  check(name + 'the word stands whole at the left edge of the photograph', word.left - figure.left >= -(word.right - word.left) * .25 && word.left - figure.left < height * .08 && word.right < texts[0].left && word.top >= 0 && word.bottom <= height, word);
  check(name + 'sentence, bar and credits begin on one line, inside the window', texts.every((one) => Math.abs(one.left - texts[0].left) <= .5 && one.right <= width), texts);
  await answers(page, name);
  check(name + 'sentence, bar and credits are painted over the photograph', painted.every((most) => most > 60), painted);
  await page.close();
};
if (!process.env.PART || process.env.PART === 'silent') await silent(...Object.entries(nights)[0]);
if (!process.env.PART || process.env.PART === 'song') for (const [date, one] of Object.entries(songs)) await Promise.all([song(date, one, 390, 844), song(date, one, 1440, 900)]);
if (!process.env.PART || process.env.PART === 'line') for (const [date, look] of Object.entries({...nights, ...lines})) for (const [width, height] of [[390, 844], [1440, 900]]) await Promise.all([1, 2, 3].map((density) => centred(date, look, density, width, height)));
if (!process.env.PART || process.env.PART === 'light') for (const [date, space] of Object.entries(nights)) {
  await Promise.all([one(date, space, 390, 844), one(date, space, 1440, 900)]);
  await slow(date, space); await reach(date, space);
  await Promise.all([back(date, space), calm(date, space)]);
  if (space === 'spine') await Promise.all([[1440, 900], [1920, 950], [1024, 768]].map(([width, height]) => beside(date, width, height)));
  if (space === 'spine') await Promise.all([[1554, 796], [2560, 1080], [3440, 1300]].map(([width, height]) => beside(date, width, height)));
  if (space === 'spine') await Promise.all([[844, 390], [932, 430]].map(([width, height]) => sideways(date, width, height)));
}
if (!process.env.PART || process.env.PART === 'fill') {
  const windows = Object.keys(songs).filter((date) => songs[date].space === 'window' && songs[date].light === 'dark');
  if (windows.length !== 2) check('two nights with a dark photograph in a window', false, windows);
  await Promise.all(windows.map((date) => joined(date, 'window ' + date)));
}
console.log(failed ? failed + ' failed' : 'all ok');
finish(failed ? 1 : 0);
