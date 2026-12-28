// The composed pages on an upright phone, on a computer and on paper, in headless Chrome. Nothing leaves 127.0.0.1.
//   python -m tests.test_composed_browser.make_site FOLDER
//   node tests/test_composed_browser/check.mjs FOLDER
// Where the word stands to the photograph, its color and the side of its light; the phone's own crop; which file a drawing asks for; a word that can be read on
// the photograph alone stays off the part that runs out; on a wide window a word in a corner stays whole and clear of bar and credits, and in a drawing it
// stands where the lines make way for it; the credits' lines stand evenly without a loose dot, and beside the bar their last two are those of title and time; a press on the picture takes
// the word away and the next one brings it back; a page without its piece stands as at the piece's end; and a printed page has all its words. Chrome is found at CHROME or at the usual place on a Mac; without it the check says SKIP and ends with 0, but on CI it fails. Its profile is
// deleted at the end.
import zlib from 'node:zlib';
import fs from 'node:fs';
import http from 'node:http';
import os from 'node:os';
import path from 'node:path';
import {spawn} from 'node:child_process';

const folder = process.argv[2], chrome = process.env.CHROME || '/Applications/Google Chrome.app/Contents/MacOS/Google Chrome';
if (!folder) { console.error('usage: node check.mjs FOLDER'); process.exit(2); }
if (!fs.existsSync(chrome)) { console.log((process.env.CI ? 'FAIL' : 'SKIP') + ': no Chrome at ' + chrome); process.exit(process.env.CI ? 1 : 0); }
const wait = (ms) => new Promise((done) => setTimeout(done, ms));
const site = path.join(folder, 'site'), [names, silent] = ['nights.json', 'silent.json'].map((name) => JSON.parse(fs.readFileSync(path.join(folder, name), 'utf8')));
const kinds = {'.html': 'text/html; charset=utf-8', '.css': 'text/css', '.js': 'text/javascript', '.svg': 'image/svg+xml', '.webp': 'image/webp', '.woff2': 'font/woff2', '.bin': 'application/octet-stream'};
const silence = Buffer.alloc(44 + 8000 * 4, 128);
silence.write('RIFF', 0); silence.writeUInt32LE(silence.length - 8, 4); silence.write('WAVEfmt ', 8); silence.writeUInt32LE(16, 16); silence.writeUInt16LE(1, 20); silence.writeUInt16LE(1, 22);
silence.writeUInt32LE(8000, 24); silence.writeUInt32LE(8000, 28); silence.writeUInt16LE(1, 32); silence.writeUInt16LE(8, 34); silence.write('data', 36); silence.writeUInt32LE(silence.length - 44, 40);
let late = 0;   // how long a recording that is gone takes to say so
const server = http.createServer((request, response) => {
  const address = request.url.split('?')[0], give = (data, kind, code = 200, more = {}) => { response.writeHead(code, {'content-type': kind, 'content-length': data.length, ...more}); response.end(data); };
  if (address === '/sound') return give(silence, 'audio/wav', 200, {'accept-ranges': 'none'});
  if (address === '/gone') return setTimeout(() => give(Buffer.from('no'), 'text/plain', 404), late);
  if (address.startsWith('/photo/')) return give(fs.readFileSync(path.join(folder, address.slice(7))), 'image/jpeg');
  let name = path.join(site, address);
  if (fs.existsSync(name) && fs.statSync(name).isDirectory()) name = path.join(name, 'index.html');
  if (!fs.existsSync(name)) return give(Buffer.from('no'), 'text/plain', 404);
  let data = fs.readFileSync(name);
  if (name.endsWith('.html')) {
    const day = address.split('/')[1];
    data = Buffer.from(data.toString().replace(/(<audio[^>]*src=")[^"]+/g, (_, start) => start + (silent[day] ? '/gone' : '/sound')).replace(/https:\/\/images\.unsplash\.com\/[^"\s]+/g, '/photo/' + day + '.jpg'));
  }
  return give(data, kinds[path.extname(name)] || 'application/octet-stream');
});
await new Promise((done) => server.listen(0, '127.0.0.1', done));
const origin = 'http://127.0.0.1:' + server.address().port;

const profile = fs.mkdtempSync(path.join(process.env.TMPDIR || os.tmpdir(), 'composed-check-'));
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
// What the page asks of the drawing is kept, so that its lines can be weighed, and where it laid the sheet when it drew.
await send('Page.addScriptToEvaluateOnNewDocument', {source: 'let own; Object.defineProperty(window, "engraving", {configurable: true, get: () => own, set: (draw) => { own = Object.assign((canvas, given) => { window.asked = given; window.laid = null; return draw(canvas, {...given, place: (w, h) => (window.laid = given.place(w, h))}).then((made) => window.made = made); }, draw); }});'});

const measure = `(async () => {
  await document.fonts.ready;
  const root = document.documentElement, img = document.querySelector('figure img'), drawn = root.dataset.asked === 'drawing' && matchMedia('screen').matches;
  for (let i = 0; i < 200 && !(drawn ? root.dataset.in === 'done' : img.complete && img.naturalWidth); i++) await new Promise((done) => setTimeout(done, 50));
  await new Promise((done) => setTimeout(done, 300));
  const box = (one) => { if (!one) return null; const r = one.getBoundingClientRect(); return {top: r.top, bottom: r.bottom, left: r.left, right: r.right, width: r.width, height: r.height}; };
  const word = document.querySelector('.word'), canvas = document.querySelector('figure canvas'), picture = drawn ? canvas : img;
  // The browser gives the stops of a fade in pixels or in shares of the box: the first and the last stop at which the picture is there in full.
  const stops = [...(getComputedStyle(picture).maskImage.matchAll(/rgb\\(0, 0, 0\\)((?: [-0-9.]+(?:px|%))*)/g))].flatMap((m) => m[1].trim().split(' ').filter(Boolean)).map((stop) => picture.getBoundingClientRect().top + (stop.endsWith('%') ? parseFloat(stop) / 100 * picture.getBoundingClientRect().height : parseFloat(stop)));
  const kid = word.querySelector('span'), shade = document.createElement('i');
  shade.style.color = getComputedStyle(root).getPropertyValue('--beside'); document.body.append(shade);
  const beside = getComputedStyle(shade).color; shade.remove();
  const level = (colour) => { const c = Object.assign(document.createElement('canvas'), {width: 1, height: 1}).getContext('2d'); c.fillStyle = colour; c.fillRect(0, 0, 1, 1); return [...c.getImageData(0, 0, 1, 1).data].slice(0, 3).map((v) => (v /= 255) <= .04045 ? v / 12.92 : ((v + .055) / 1.055) ** 2.4).reduce((sum, v, i) => sum + v * [.2126, .7152, .0722][i], 0); };
  const unlit = getComputedStyle(kid).backgroundImage.match(/(?:oklab|rgb|color)\\([^)]*\\)/)?.[0], ground = level(getComputedStyle(document.documentElement).backgroundColor);
  const pen = document.createElement('canvas').getContext('2d'), type = getComputedStyle(word);
  // The lines on which the words of a part stand, from the top, each once.
  const lines = (part) => {
    const found = [], walk = document.createTreeWalker(document.querySelector(part) ?? document.createElement('i'), NodeFilter.SHOW_TEXT);
    while (walk.nextNode()) if (walk.currentNode.data.trim()) {
      const style = getComputedStyle(walk.currentNode.parentElement), range = document.createRange();
      pen.font = style.fontStyle + ' ' + style.fontWeight + ' ' + style.fontSize + ' ' + style.fontFamily;
      const {fontBoundingBoxAscent: over, fontBoundingBoxDescent: under} = pen.measureText('x');
      range.selectNodeContents(walk.currentNode);
      for (const r of range.getClientRects()) { const line = r.bottom - r.height * under / (over + under); if (r.width && !found.some((one) => Math.abs(one - line) < 1.5)) found.push(line); }
    }
    return found.sort((one, other) => one - other);
  };
  pen.font = type.fontStyle + ' ' + type.fontWeight + ' ' + type.fontSize + ' ' + type.fontFamily;
  const first = word.getBoundingClientRect().left - pen.measureText(kid.textContent[0]).actualBoundingBoxLeft, sheet = canvas ? window.laid : null;
  // A dot stands between two words of its line, never at the line's end or beginning.
  const loose = [...document.querySelectorAll('footer dd')].flatMap((credit) => [...credit.childNodes].filter((node) => node.nodeType === 3 && node.data.includes('·')).filter((node) => {
    const range = document.createRange(); range.setStart(node, node.data.indexOf('·')); range.setEnd(node, node.data.indexOf('·') + 1);
    const dot = range.getBoundingClientRect(), same = (one) => one && [...one.getClientRects()].some((r) => Math.abs(r.top + r.bottom - dot.top - dot.bottom) < 8);
    return !same(node.previousElementSibling) || !same(node.nextElementSibling?.firstElementChild ?? node.nextElementSibling);
  }).map(() => credit.textContent));
  // A label whose names stand on the next line: how far it is from the credits' right edge, where they are set to it.
  const labels = getComputedStyle(document.querySelector('footer')).textAlign !== 'right' ? [] : [...document.querySelectorAll('footer dt')].filter((label) => label.nextElementSibling.getBoundingClientRect().top > label.getBoundingClientRect().top + 9).map((label) => {
    const range = document.createRange(); range.selectNodeContents(label);
    return document.querySelector('footer').getBoundingClientRect().right - range.getBoundingClientRect().right;
  });
  return {loose, labels, rows: lines('footer'), title: lines('.title').at(-1), time: lines('.time').at(-1), said: (() => { const range = document.createRange(); range.selectNodeContents(document.querySelector('.phrase')); return box(range); })(), credits: box(document.querySelector('footer')), sheet: sheet && {left: canvas.getBoundingClientRect().left + sheet.x, top: canvas.getBoundingClientRect().top + sheet.y, scale: sheet.s}, unlit: unlit ? (level(unlit) + .05) / (ground + .05) : null, lines: window.asked && canvas ? window.asked.weight(10, canvas.offsetHeight - 2) : null, vh: innerHeight, vw: innerWidth, full: stops, word: box(kid), base: word.getBoundingClientRect().top, first, phrase: box(document.querySelector('.phrase')), bar: box(document.querySelector('.sound')), picture: box(picture), figure: box(document.querySelector('figure')),
    colour: getComputedStyle(word).color, beside, light: getComputedStyle(kid).backgroundImage.match(/^linear-gradient\\(([-0-9.a-z ]+deg|to [a-z]+)/)?.[1] ?? 'to bottom', fallback: root.dataset.fallback, main: document.querySelector('main').getBoundingClientRect().bottom,
    ground: ['content', 'display'].every((name) => getComputedStyle(document.querySelector('.phrase'), '::before')[name] !== 'none'), seen: getComputedStyle(kid).visibility + ' ' + getComputedStyle(word).opacity,
    files: performance.getEntriesByType('resource').map(({name}) => name.match(/\\/(wide|upright|flat)\\.[^/]*bin$/)?.[1]).filter(Boolean)};
})()`;

const nights = Object.fromEntries(Object.entries(names).map(([day, [name]]) => [name, day])), cuts = Object.fromEntries(Object.values(names)), laid = Object.fromEntries(Object.values(names).map(([name, , where]) => [name, where])), failures = [];
let checks = 0;
const check = (name, good, data) => { checks++; if (!good) { failures.push(name); console.log('FAIL ' + name + ' ' + JSON.stringify(data)); } };
const go = async (day, width, height, motion) => {
  await send('Emulation.setDeviceMetricsOverride', {width, height, deviceScaleFactor: 1, mobile: width < 600});
  await send('Emulation.setEmulatedMedia', {media: '', features: [{name: 'prefers-reduced-motion', value: motion}]});
  await send('Page.navigate', {url: origin + '/' + day + '/'});
  for (let i = 0; i < 300 && (await ask('document.readyState')) !== 'complete'; i++) await wait(50);
};
const open = async (name, width, height) => {
  await go(nights[name], width, height, 'reduce');
  const m = await ask(measure);
  if (m.error) { console.log('FAIL ' + name + ': the page could not be measured ' + m.error); finish(1); }
  const at = ' at ' + width + 'x' + height, steps = m.rows.slice(1).map((line, i) => line - m.rows[i]);
  check(name + at + ': the lines of the credits stand evenly', steps.length > 2 && Math.max(...steps) - Math.min(...steps) < 1, steps);
  check(name + at + ': a label that stands alone ends at the edge', m.labels.every((off) => Math.abs(off) < 1), m.labels);
  check(name + at + ': no dot is left alone at the end of a line of the credits', !m.loose.length, m.loose);
  // In a window as flat as 500 px a strip's words need more than its height, and the bar goes below the credits.
  if (height >= 600 && m.credits.left > m.bar.right && m.credits.bottom > m.bar.top) check(name + at + ': title and time stand on the last two lines of the credits', Math.abs(m.title - m.rows.at(-2)) < 1 && Math.abs(m.time - m.rows.at(-1)) < 1, [m.title, m.time, m.rows]);
  return m;
};
// How far the lines' own gap is from the word, in pixels: at the first letter's ink and at the baseline.
const inTheLines = (where, m, [left, base]) => {
  const off = m.sheet ? [m.sheet.left + left * m.sheet.scale - m.first, m.sheet.top + base * m.sheet.scale - m.base] : [];
  check(where + ': the word stands where the lines make way for it', off.length && off.every((pixels) => Math.abs(pixels) < 1 + m.sheet.scale), off);
};
for (const [width, height] of [[390, 844], [360, 640], [820, 1180]]) {
  const at = ' at ' + width + 'x' + height, phone = {};
  for (const name of Object.keys(nights)) phone[name] = await open(name, width, height);
  // What in_view.py reckons before a page is built is where the page then lies: by that it says how much of a thing a phone shows.
  for (const [name, m] of Object.entries(phone)) {
    const [[left, top, right, bottom], [, begins, , ends]] = laid[name][width + 'x' + height], near = (one, other) => Math.abs(one - other) < 1.5;
    const lies = m.sheet ? near(m.sheet.left, left) && near(m.sheet.top, top) && near(m.sheet.scale * 1350, right - left) && near(m.picture.top, begins) && near(m.picture.bottom, ends)
      : near(m.picture.left, left) && near(m.picture.top, top) && near(m.picture.right, right) && near(m.picture.bottom, bottom);
    check(name + ' at ' + width + 'x' + height + ': the picture lies where it was reckoned beforehand', lies, [m.sheet ?? m.picture, m.picture, laid[name]]);
  }
  const tablet = width >= 700, moved = tablet ? ['on it', 'drawing'] : [];   // there a word that has a place on the photograph on a phone stands at its foot
  for (const name of ['foot', 'foot, its own crop', 'side', 'small, foot', 'drawing, foot', ...moved]) {
    const m = phone[name];
    check(name + at + ': the word stands under what is seen in full of the picture', m.full.length && m.word.top > Math.max(...m.full) && m.picture.top < m.word.top, m);
    check(name + at + ': the sentence stands under the word and over the bar', m.phrase.top > m.word.top && m.phrase.bottom <= m.bar.top + 1, m);
  }
  for (const name of ['head', 'drawing, head']) {
    const m = phone[name];
    check(name + at + ': word and sentence stand first, and the picture is seen in full under them', m.word.top < m.vh * .12 && m.phrase.bottom <= Math.min(...m.full) && Math.max(...m.full) <= m.bar.top, m);
  }
  for (const name of ['foot', 'head', 'foot, its own crop', 'side', 'small, foot', 'drawing, foot', 'drawing, head', ...moved]) {
    const m = phone[name];
    check(name + at + ': the word has the color that reads on the ground', m.colour === m.beside && m.seen === 'visible 1', m);
    check(name + at + ': the bar ends in the first window', m.bar.bottom <= m.vh, m);
    check(name + at + ': the credits begin at the edge of the text', Math.abs(m.credits.left - m.phrase.left) < 2 || m.credits.right > m.vw * .9, [m.credits, m.phrase]);
  }
  check('small, foot' + at + ': letters that no light has reached can be read on the ground', phone['small, foot'].unlit >= 4.5, phone['small, foot'].unlit);
  for (const [name, whole] of [['drawing', tablet], ['drawing, foot', true], ['drawing, head', true]]) check(name + at + ': its lines grow thin only where the bar stands on them', (phone[name].lines === 1) === whole, phone[name].lines);
  if (!tablet) for (const name of ['drawing', 'drawing, far right', 'drawing, low left']) inTheLines(name + at, phone[name], cuts[name].upright);
  if (!tablet) check('dark word low over a strip' + at + ': it stands above the part that runs out', phone['dark word low over a strip'].base <= Math.max(...phone['dark word low over a strip'].full) + 1, phone['dark word low over a strip']);
  if (!tablet) check('on it' + at + ': the word stands on what is seen in full of the photograph', phone['on it'].word.bottom < Math.max(...phone['on it'].full), phone['on it']);
  check('its own crop' + at + ': the photograph begins at the left edge, and without it in the middle', Math.abs(phone['foot, its own crop'].picture.left) < 1 && phone.foot.picture.left < -40, [phone['foot, its own crop'].picture, phone.foot.picture]);
  for (const [name, way] of [['foot', '90deg'], ...moved.slice(0, 1).map((name) => [name, '90deg']), ['small, foot', '90deg'], ['head', '-90deg'], ['side', '-90deg']]) check(name + at + ': the light in the letters comes from its side', phone[name].light === way, phone[name].light);
  for (const [name, file] of [['drawing', tablet ? 'flat' : 'upright'], ['drawing, foot', 'flat'], ['drawing, head', 'flat']]) check(name + at + ': it is drawn from its own file', !phone[name].fallback && phone[name].files.join() === file, phone[name]);
}
for (const [width, height] of [[1440, 900], [1024, 768], [390, 844]]) {
  const m = await open('dark on bright', width, height);
  check('a word that reads on the photograph alone stays off the part that runs out, at ' + width + 'x' + height, m.base <= Math.max(...m.full) + 1, m);
  check('a photograph over a strip runs out over more than a quarter of its height on a wide window, at ' + width + 'x' + height, width <= height || Math.abs((m.figure.bottom - Math.max(...m.full)) / m.figure.height - .28) < .01, [m.figure, m.full]);
}
for (const [width, height] of [[1440, 900], [1920, 1080], [1194, 754]]) {
  const m = await open('drawing', width, height);
  check('drawing at ' + width + 'x' + height + ': the calm behind the sentence is no wider than its words', m.phrase.width <= m.said.width + 2, [m.phrase, m.said]);
}
for (const [width, height] of [[1440, 900], [1194, 754], [390, 844]]) {
  const m = await open('drawing over a strip', width, height), end = m.picture.bottom;
  check('drawing over a strip at ' + width + 'x' + height + ': it runs out into the ground instead of ending in a line', m.full.length && Math.max(...m.full) < end - m.picture.height * .14 && Math.max(...m.full) > end - m.picture.height * .18 && !m.fallback, [m.full, m.picture]);
}
for (const side of [600, 760]) {
  const [square, upright] = [await open('on it, sentence over the bar', side, side), await open('on it, sentence over the bar', side - 1, side)];
  check('a square window of ' + side + ' has the strip of an upright one', Math.abs(square.figure.bottom - upright.figure.bottom) < 2, [square.figure, upright.figure]);
}
const apart = (one, other) => one.right <= other.left || other.right <= one.left || one.bottom <= other.top || other.bottom <= one.top;
for (const [width, height] of [[1001, 1000], [1000, 1000], [1024, 768], [1440, 900], [1920, 500], [2560, 1080]]) for (const name of ['drawing', 'drawing, far right', 'drawing, low left', 'drawing low over a strip', 'dark word low over a strip', 'side, high', 'far right', 'far right, sentence over the bar']) {
  const m = await open(name, width, height), at = ' at ' + width + 'x' + height;
  if (width === height && !name.startsWith('drawing')) check(name + at + ': a square window has the credits of an upright one', Math.abs(m.credits.left - m.bar.left) < 2 && m.credits.top < m.vh * 1.1, [m.credits, m.bar]);
  check(name + at + ': the word is seen whole', m.word.left >= 0 && m.word.right <= m.vw && m.word.top >= -m.word.height * .3 && m.base <= m.vh - 14, m);
  if (name.startsWith('dark word') && width > height) check(name + at + ': it stands above the part that runs out', m.base <= Math.max(...m.full) + 1, [m.base, m.full]);
  if (/^(drawing|dark word)/.test(name) && width > height) {
    const [left, top, scale] = cuts[name][width + 'x' + height];
    inTheLines(name + at, m, cuts[name].wide);
    check(name + at + ': the sheet lies where composed.py says', Math.abs(m.sheet.left - left) < 2 && Math.abs(m.sheet.top - top) < 2 && Math.abs(m.sheet.scale - scale) < .001, [m.sheet, left, top, scale]);
  }
  for (const [one, other] of [['credits', 'word'], ['credits', 'phrase'], ['credits', 'bar'], ['phrase', 'bar'], ['word', 'bar']]) check(name + at + ': ' + one + ' and ' + other + ' stand clear of each other', apart(m[one], m[other]), [m[one], m[other]]);
}
for (const [from, to] of [[640, 740], [740, 640]]) {   // a narrow window that turns upright, or back, by a little height
  await open('drawing, far right', 690, from);
  await send('Emulation.setDeviceMetricsOverride', {width: 690, height: to, deviceScaleFactor: 1, mobile: false});
  await wait(1500);
  inTheLines('drawing, far right: from 690x' + from + ' to 690x' + to, await ask(measure), cuts['drawing, far right'][to > 690 ? 'upright' : 'wide']);
}
for (const name of ['on it', 'drawing']) {   // a tablet that is turned, and a window that is drawn smaller
  const phones = await open(name, 390, 844), wide = await open(name, 1180, 820);
  await open(name, 820, 1180);
  for (const [as, width, height] of [[wide, 1180, 820], [phones, 390, 844]]) {
    await send('Emulation.setDeviceMetricsOverride', {width, height, deviceScaleFactor: 1, mobile: false});
    await wait(name === 'drawing' ? 1500 : 300);
    const m = await ask(measure);
    check(name + ': turned from an upright tablet to ' + width + 'x' + height + ' it stands as if it had been opened there', ['left', 'top', 'width'].every((side) => Math.abs(m.word[side] - as.word[side]) < 2) && m.light === as.light, [m.word, as.word]);
  }
}
// A finger or a mouse on the photograph takes the word away, and the sentence with it unless that stands on the strip, and the next press brings them back. A hand that rests asks for nothing. measure.mjs holds the same page
// before and after, pixel by pixel, with a press by script; here the press has to find its way through whatever lies there.
for (const [width, height] of [[390, 844], [844, 390], [820, 1180], [1194, 754], [1440, 900]]) for (const name of ['on it', 'foot', 'side', 'small, foot', 'drawing', 'drawing, foot', 'drawing over a strip, head']) {
  await open(name, width, height);
  const strip = name.includes('strip') && width > height;   // there the sentence stands over the bar, far from the word, and stays
  if (strip) check(name + ' at ' + width + 'x' + height + ': nothing lies on the strip behind its words', await ask("['.phrase', '.sound', 'footer'].every((one) => { const calm = getComputedStyle(document.querySelector(one), '::before'); return calm.content === 'none' || calm.display === 'none'; })"));
  const free = await ask(`(() => { const box = document.querySelector('figure').getBoundingClientRect(); for (let y = box.top + 20; y < Math.min(box.bottom, innerHeight) - 20; y += 20) for (let x = Math.max(box.left, 0) + 20; x < Math.min(box.right, innerWidth) - 20; x += 20) if (document.elementFromPoint(x, y)?.closest('.alone')) return [x, y]; return null; })()`);
  const seen = async () => (await wait(700), ask("['.word', '.phrase'].map((one) => Number(getComputedStyle(document.querySelector(one)).opacity)).join()"));
  const press = async (held = 40) => {
    const [x, y] = free;
    if (width < 900) {
      await send('Input.dispatchTouchEvent', {type: 'touchStart', touchPoints: [{x, y}]}); await wait(held); await send('Input.dispatchTouchEvent', {type: 'touchEnd', touchPoints: []});
    } else for (const type of ['mousePressed', 'mouseReleased']) { await send('Input.dispatchMouseEvent', {type, x, y, button: 'left', clickCount: 1}); if (type === 'mousePressed') await wait(held); }
    return seen();
  };
  const given = free ? [await seen(), await press(), await press(), await press(900)] : [];
  check(name + ' at ' + width + 'x' + height + ': a press takes the word away, the next one brings it back, and a hand that rests does nothing', given.join(' ') === (strip ? '1,1 0,1 1,1 1,1' : '1,1 0,0 1,1 1,1'), [free, given]);
}
// The pixels of the window, four numbers each.
const pixels = async () => {
  const png = Buffer.from((await send('Page.captureScreenshot', {format: 'png'})).result.data, 'base64'), width = png.readUInt32BE(16), height = png.readUInt32BE(20), size = png[25] === 6 ? 4 : 3, parts = [];
  for (let at = 8; at < png.length; at += 12 + png.readUInt32BE(at)) if (png.toString('latin1', at + 4, at + 8) === 'IDAT') parts.push(png.subarray(at + 8, at + 8 + png.readUInt32BE(at)));
  const packed = zlib.inflateSync(Buffer.concat(parts)), row = width * size, data = new Uint8Array(row * height);
  for (let y = 0; y < height; y++) for (let x = 0; x < row; x++) {
    const left = x < size ? 0 : data[y * row + x - size], up = y ? data[(y - 1) * row + x] : 0, corner = x < size || !y ? 0 : data[(y - 1) * row + x - size], guess = left + up - corner;
    const near = [left, up, corner].reduce((best, one) => Math.abs(guess - one) < Math.abs(guess - best) ? one : best);
    data[y * row + x] = packed[y * (row + 1) + x + 1] + [0, left, up, (left + up) >> 1, near][packed[y * (row + 1)]];
  }
  return {width, height, size, data};
};
for (const [width, height] of [[1440, 900], [1554, 796], [3440, 1300], [390, 844]]) {
  const name = 'side, opened by a hand', where = name + ' at ' + width + 'x' + height + ': ';
  await open(name, width, height);
  await send('Emulation.setEmulatedMedia', {features: [{name: 'prefers-reduced-motion', value: 'reduce'}]});
  const m = await ask(`(() => { const box = (one) => { const {left, top, right, bottom} = document.querySelector(one).getBoundingClientRect(); return {left, top, right, bottom}; }, size = (one) => parseFloat(getComputedStyle(document.querySelector(one)).fontSize);
    return {bar: box('.sound'), credits: box('footer'), sign: box('.mark svg'), word: size('.word'), phrase: size('.phrase'), small: size('footer')}; })()`);
  const before = await pixels(), x = width * .45, y = height * .3, moved = (one, box, least) => {
    let count = 0, all = 0;
    for (let line = Math.max(0, Math.round(box.top)); line < Math.min(one.height, box.bottom); line++) for (let at = Math.max(0, Math.round(box.left)); at < Math.min(one.width, box.right); at++, all++) {
      const from = (line * one.width + at) * one.size;
      count += [0, 1, 2].some((part) => Math.abs(one.data[from + part] - before.data[from + part]) > least);
    }
    return count / all;
  };
  if (width < 700) await send('Input.dispatchTouchEvent', {type: 'touchStart', touchPoints: [{x, y}]}); else for (const near of [9, 0]) await send('Input.dispatchMouseEvent', {type: 'mouseMoved', x: x - near, y});
  await wait(900);
  const after = await pixels(), window = {left: 0, top: 0, right: width, bottom: height};
  check(where + 'the ground draws back so far that a hand can see it', moved(after, window, 25) > .1, moved(after, window, 25));
  if (width >= 700) check(where + 'bar and credits keep the ground under them', moved(after, m.bar, 40) < .02 && moved(after, m.credits, 40) < .02, [moved(after, m.bar, 40), moved(after, m.credits, 40)]);
  check(where + 'the sign for Play is as high as a line of the credits', m.sign.right - m.sign.left >= m.small * 1.1, m);
  if (width >= 700) check(where + 'the sentence and the credits keep their size to the word', m.phrase >= m.word * .2 && m.small >= m.word * .1, m);
  if (width < 700) await send('Input.dispatchTouchEvent', {type: 'touchEnd', touchPoints: []}); else await send('Input.dispatchMouseEvent', {type: 'mouseMoved', x: width / 2, y: -5});
  await wait(600);
  check(where + 'and it closes when the hand goes', moved(await pixels(), window, 25) < .001);
  // A short press takes the word away, and then the photograph stands open until the word is back, with a mouse that stays, a mouse that has left, or a finger that is long gone.
  const press = async () => {
    if (width < 700) { await send('Input.dispatchTouchEvent', {type: 'touchStart', touchPoints: [{x, y}]}); await wait(40); await send('Input.dispatchTouchEvent', {type: 'touchEnd', touchPoints: []}); return; }
    for (const near of [9, 0]) await send('Input.dispatchMouseEvent', {type: 'mouseMoved', x: x - near, y});
    for (const type of ['mousePressed', 'mouseReleased']) { await send('Input.dispatchMouseEvent', {type, x, y, button: 'left', clickCount: 1}); await wait(40); }
  }, leave = () => width < 700 ? null : send('Input.dispatchMouseEvent', {type: 'mouseMoved', x: width / 2, y: -5});
  const now = () => ask("[Number(getComputedStyle(document.querySelector('.word')).opacity), Number(getComputedStyle(document.documentElement).getPropertyValue('--open'))].join()");
  const seen = [];
  await press(); await wait(700); seen.push(await now()); await leave(); await wait(2200); seen.push(await now());
  await press(); await leave(); await wait(2600); seen.push(await now());
  check(where + 'as long as the word is away the photograph stands open, and one more press brings back both', seen.join(' ') === '0,1 0,1 1,0', seen);
}
// Without its piece nothing would ever bring the colour of a drawing, or the light that reaches the word. So the page stands as after the last sound: the colour comes by itself when the
// lines are cut, and the word is lit. With a piece that nobody has played both wait.
const lit = "Number(getComputedStyle(document.documentElement).getPropertyValue('--near'))", cutOut = `new Promise(async (done) => { for (let i = 0; i < 300 && document.documentElement.dataset.in !== 'done'; i++) await new Promise((next) => setTimeout(next, 50)); done(document.documentElement.dataset.in); })`;
const course = `new Promise((done) => { const seen = [], began = performance.now(); (function look() { seen.push(window.made.p); performance.now() - began < 6000 ? setTimeout(look, 100) : done(seen); })(); })`;
for (const [day, name] of [...Object.entries(silent), [nights.drawing, 'drawing'], [nights['on it'], 'light']]) for (const [width, height] of [[1440, 900], [390, 844]]) {
  const waits = !silent[day], where = name + ' at ' + width + 'x' + height + ': ', drawn = name.startsWith('drawing');
  for (const motion of ['no-preference', 'reduce']) {
    await go(day, width, height, motion);
    if (!drawn) {
      await wait(motion === 'reduce' ? 300 : 3000);
      check(where + (waits ? 'the word waits for the piece' : 'the word is lit') + ', motion ' + motion, await ask(lit) === (waits ? 0 : 1), await ask(lit));
      continue;
    }
    const stands = await ask(cutOut), seen = motion === 'reduce' && !waits ? [await ask('window.made.p')] : await ask(course), end = seen.at(-1);
    check(where + (waits ? 'the colour waits for the piece' : 'the drawing ends in all its colour') + ', motion ' + motion, stands === 'done' && end === (waits ? 0 : 1), [stands, seen]);
    if (!waits && motion !== 'reduce') check(where + 'the colour comes slowly and never goes back', seen.filter((share) => share < 1).length > 20 && seen.every((share, i) => !i || share >= seen[i - 1] && share - seen[i - 1] < .15), seen);
  }
  if (drawn && !waits) {
    await send('Emulation.setDeviceMetricsOverride', {width: height, height: width, deviceScaleFactor: 1, mobile: false});
    await wait(1500);
    check(where + 'a window that is turned keeps the colour', await ask('window.made.p') === 1 && await ask('document.querySelectorAll("figure canvas").length') === 1, await ask('window.made.p'));
  }
}
late = 8000;   // the drawing stands, and the bar has come, before the recording fails
await go(Object.keys(silent).find((day) => silent[day] === 'drawing, its recording gone'), 1440, 900, 'no-preference');
await ask(cutOut); await wait(2500);
const early = await ask('window.made.p');
await wait(9000);
check('a recording that fails late: the colour waits for it, and then comes by itself', early === 0 && await ask('window.made.p') === 1, [early, await ask('window.made.p')]);
for (const name of ['drawing', 'drawing, foot', 'foot', 'head']) {
  await open(name, 700, 1000);
  await send('Emulation.setEmulatedMedia', {media: 'print', features: []});
  const m = await ask(measure);
  check(name + ' on paper: no ground lies over the page, and the picture stands whole over the words', !m.ground && !m.full.length && m.picture.top < 120 && m.word.top >= m.picture.bottom - 1 && m.phrase.top >= m.word.bottom - 1 && m.main <= m.phrase.bottom + 40, m);
}
console.log(failures.length ? 'FAIL ' + failures.length + ' of ' + checks + ' checks' : 'ok ' + checks + ' checks');
finish(failures.length ? 1 : 0);
