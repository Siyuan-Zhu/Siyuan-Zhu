// The listening page on phones and on a desktop, in headless Chrome, against a local server. Nothing leaves 127.0.0.1.
//   python -m tests.test_phone_browser.make_site FOLDER
//   node tests/test_phone_browser/check.mjs FOLDER [HASHES.json]
// Every night is opened at each size and measured at its first load. With HASHES.json: when the file is there, the whole page of each night at 1440x900 is compared with the
// picture hash in it (a change fails); when it is not, the file is written. Chrome is found at CHROME or at the usual place on a Mac. Without CHROME and
// without that Chrome the check says SKIP and ends with 0; a CHROME that is not there is a failure.
import crypto from 'node:crypto';
import fs from 'node:fs';
import http from 'node:http';
import os from 'node:os';
import path from 'node:path';
import {spawn} from 'node:child_process';

const folder = process.argv[2], hashFile = process.argv[3], chrome = process.env.CHROME || '/Applications/Google Chrome.app/Contents/MacOS/Google Chrome';
if (!folder) { console.error('usage: node check.mjs FOLDER [HASHES.json]'); process.exit(2); }
if (!fs.existsSync(chrome)) { console.log((process.env.CHROME ? 'FAIL' : 'SKIP') + ': no Chrome at ' + chrome); process.exit(process.env.CHROME ? 1 : 0); }
const wait = (ms) => new Promise((done) => setTimeout(done, ms));
const site = path.join(folder, 'site'), only = process.env.ONLY ? new Set(process.env.ONLY.split(',')) : null;
const nights = JSON.parse(fs.readFileSync(path.join(folder, 'nights.json'), 'utf8')).filter((night) => !only || only.has(night.date));
// The nights whose recording does not come: the server answers 404 for it.
const gone = new Set(nights.filter((night) => night.gone).map((night) => night.date));
const policy = fs.readFileSync(path.join(site, '.htaccess'), 'utf8').match(/Content-Security-Policy "([^"]+)"/)[1].replace('media-src ', "media-src 'self' ");
const kinds = {'.html': 'text/html; charset=utf-8', '.css': 'text/css', '.js': 'text/javascript', '.svg': 'image/svg+xml', '.webp': 'image/webp', '.woff2': 'font/woff2'};

// Every size is a phone except the desktop. A phone gets mobile emulation and two device pixels to a CSS pixel.
const sizes = [['390x844', 390, 844, true], ['320x568', 320, 568, true], ['744x1133', 744, 1133, true], ['844x390', 844, 390, true], ['667x375', 667, 375, true], ['1440x900', 1440, 900, false]];
const upright = new Set(['390x844', '320x568', '744x1133']), sideways = new Set(['844x390', '667x375']);

// Silence as 16-bit stereo WAV, as long as the page says the piece is, so that the bar comes in as it does for a visitor.
const RATE = 44100, BYTES = RATE * 4, seconds = 223;
const sound = Buffer.alloc(44 + BYTES * seconds);
sound.write('RIFF', 0); sound.writeUInt32LE(sound.length - 8, 4); sound.write('WAVEfmt ', 8); sound.writeUInt32LE(16, 16); sound.writeUInt16LE(1, 20); sound.writeUInt16LE(2, 22);
sound.writeUInt32LE(RATE, 24); sound.writeUInt32LE(BYTES, 28); sound.writeUInt16LE(4, 32); sound.writeUInt16LE(16, 34); sound.write('data', 36); sound.writeUInt32LE(sound.length - 44, 40);
const photo = fs.readFileSync(path.join(folder, 'photo.jpg'));
const server = http.createServer((request, response) => {
  const address = request.url.split('?')[0], give = (data, kind, code = 200) => { response.writeHead(code, {'content-type': kind, 'content-length': data.length, 'content-security-policy': policy}); response.end(data); };
  if (address === '/sound') {
    const range = /bytes=(\d+)-(\d*)/.exec(request.headers.range || ''), from = range ? Number(range[1]) : 0, to = range && range[2] ? Math.min(Number(range[2]), sound.length - 1) : sound.length - 1;
    response.writeHead(range ? 206 : 200, {'content-type': 'audio/wav', 'content-length': to + 1 - from, 'accept-ranges': 'bytes', ...(range && {'content-range': 'bytes ' + from + '-' + to + '/' + sound.length})});
    return response.end(sound.subarray(from, to + 1));
  }
  if (address.startsWith('/photo/')) return give(photo, 'image/jpeg');
  let name = path.join(site, address);
  if (fs.existsSync(name) && fs.statSync(name).isDirectory()) name = path.join(name, 'index.html');
  if (!fs.existsSync(name)) return give(Buffer.from('no'), 'text/plain', 404);
  let data = fs.readFileSync(name);
  if (name.endsWith('.html')) data = Buffer.from(data.toString().replace(/(<audio[^>]*src=")[^"]+/g, (_, start) => start + (gone.has(address.split('/')[1]) ? '/gone' : '/sound')).replace(/https:\/\/images\.unsplash\.com\/[^"\s]+/g, '/photo/x.jpg'));
  return give(data, kinds[path.extname(name)] || 'application/octet-stream');
});
await new Promise((done) => server.listen(0, '127.0.0.1', done));
const origin = 'http://127.0.0.1:' + server.address().port;

const profile = fs.mkdtempSync(path.join(process.env.TMPDIR || os.tmpdir(), 'phone-check-'));
const child = spawn(chrome, ['--headless=new', '--mute-audio', '--remote-debugging-port=0', '--user-data-dir=' + profile, '--no-first-run', '--disable-background-networking',
  ...(process.platform === 'linux' ? ['--no-sandbox'] : []), '--host-resolver-rules=MAP * ~NOTFOUND, EXCLUDE 127.0.0.1', 'about:blank'], {stdio: 'ignore'});
const finish = (code) => { try { child.kill('SIGKILL'); } catch {} server.close(); try { fs.rmSync(profile, {recursive: true, force: true, maxRetries: 8, retryDelay: 150}); } catch {} process.exit(code); };
setTimeout(() => { console.log('FAIL took more than 600 s'); finish(1); }, 600000);
let port;
for (let i = 0; i < 600 && !port; i++) { await wait(100); try { port = fs.readFileSync(path.join(profile, 'DevToolsActivePort'), 'utf8').split('\n')[0]; } catch {} }
const ws = new WebSocket((await (await fetch('http://127.0.0.1:' + port + '/json/version')).json()).webSocketDebuggerUrl);
await new Promise((done) => { ws.onopen = done; });
let id = 0;
const waiting = new Map();
const raw = (method, params = {}, sessionId) => new Promise((done) => { waiting.set(++id, done); ws.send(JSON.stringify({id, method, params, sessionId})); });
ws.onmessage = ({data}) => { const message = JSON.parse(data); if (message.id) { waiting.get(message.id)(message.result || message.error); waiting.delete(message.id); } };

// One count for each of the seven checks: how many pages passed and how many failed. A failure prints a line of its own.
const names = ['', 'no sideways overflow', 'the word, the phrase and the play button are above the fold on a phone on its side', 'the plate (the picture, or the word over it) starts within 48 px of the top',
  'the bar is no further above the credits than 2.618 phrases', 'every link and button of the footer and the bar is at least 24 px high', 'every text of the footer and the bar has contrast 4.5',
  'the desktop picture is the same as in the hashes', 'an upright phone sets the credits the way the night names (label: one column in the phrase face, entry: two columns)',
  'when the recording does not come, the bar and the music credit leave and the other credit stands at the start or on the centre line',
  'bar 1 is drawn the way the night names (frame: the track 3 px under the group, track: one row)',
  'bar 1 holds in every look: playing, paused, waiting from the start or from a pause, and waiting with less motion',
  'in the light the photograph, the word, the sentence and the bar stand on one centre line, the first window holds them, and the light is there'];
const tally = names.map(() => ({ok: 0, fail: 0}));
const check = (number, page, ok, got) => { tally[number][ok ? 'ok' : 'fail']++; if (!ok) console.log('FAIL ' + number + ' ' + page + ': ' + names[number] + '  got ' + JSON.stringify(got)); };

// Runs in the page. Returns what the checks need, measured once the layout is final.
const measure = () => {
  const $ = (selector) => document.querySelector(selector), all = (selector) => [...document.querySelectorAll(selector)];
  const rect = (element) => { const box = element.getBoundingClientRect(); return {top: box.top + scrollY, bottom: box.bottom + scrollY, height: box.height, width: box.width}; };
  const bar = $('.bar'), mark = $('button.mark'), footer = $('footer'), phrase = $('.phrase');
  const parts = {space: document.documentElement.dataset.space, overflow: [document.documentElement.scrollWidth, innerWidth], hasBar: !!bar, picture: Math.min(rect($('figure')).top, rect($('.word')).top), word: rect($('.word')).bottom, phrase: rect(phrase).bottom,
    mark: mark ? rect(mark).bottom : null, phone: document.documentElement.dataset.phone || null, line: document.documentElement.dataset.line || null,
    columns: getComputedStyle(footer).display === 'grid' ? getComputedStyle(footer).gridTemplateColumns.split(' ').length : 0, face: getComputedStyle(footer).fontFamily.split(',')[0].trim(), rows: bar ? getComputedStyle(bar).gridTemplateRows.split(' ').length : null, rowGap: bar ? getComputedStyle(bar).rowGap : null, size: parseFloat(getComputedStyle(phrase).fontSize), gap: bar ? rect(footer).top - rect(bar).bottom : null, height: innerHeight};
  // The height of what a finger can press. Where the box itself is under 24 px, the press area is the run of points above and below its middle that still
  // land on the element (elementFromPoint), as with a ::before or padding that stretches it.
  parts.targets = all('footer a, footer button, .bar button, .bar a').filter((element) => element.getClientRects().length).map((element) => {
    let height = rect(element).height;
    if (height < 24) {
      element.scrollIntoView({block: 'center'});
      const box = element.getBoundingClientRect(), x = box.left + box.width / 2, middle = box.top + box.height / 2, hit = (y) => { const found = document.elementFromPoint(x, y); return found && (found === element || element.contains(found)); };
      let up = 0, down = 0;
      while (up < 60 && hit(middle - up - 1)) up++;
      while (down < 60 && hit(middle + down + 1)) down++;
      height = Math.max(height, up + down + 1);
      scrollTo(0, 0);
    }
    return [element.tagName.toLowerCase() + (element.className ? '.' + element.className : '') + (element.id ? '#' + element.id : ''), Math.round(height * 10) / 10];
  });
  // Each visible text of the footer and the bar: its colour (with its own opacity and that of its parents) and the first background behind it.
  const colour = (text) => { const found = text.match(/[\d.]+/g).map(Number); return [found[0], found[1], found[2], found.length > 3 ? found[3] : 1]; };
  const texts = [];
  for (const root of [footer, bar].filter(Boolean)) for (const element of [root, ...root.querySelectorAll('*')]) {
    if (![...element.childNodes].some((node) => node.nodeType === 3 && node.textContent.trim())) continue;
    const style = getComputedStyle(element), box = element.getBoundingClientRect();
    if (style.visibility !== 'visible' || style.display === 'none' || box.width <= 1 || box.height <= 1 || style.clipPath !== 'none') continue;
    let alpha = 1, background = null;
    for (let up = element; up; up = up.parentElement) {
      const s = getComputedStyle(up);
      alpha *= Number(s.opacity);
      const fill = colour(s.backgroundColor);
      if (!background && fill[3] > 0) background = fill;
    }
    texts.push({name: element.tagName.toLowerCase() + (element.className ? '.' + element.className : ''), text: element.textContent.trim().slice(0, 24), colour: colour(style.color), alpha, background: background || [255, 255, 255, 1]});
  }
  parts.texts = texts;
  // In the light: how far each part stands off the middle, and whether the picture of the light has come. Of the bar the drawn mark counts.
  if (document.documentElement.dataset.space === 'light') {
    const range = document.createRange(), at = (one) => { range.selectNodeContents(one); return range.getBoundingClientRect(); }, trail = parseFloat(getComputedStyle($('.word')).letterSpacing) || 0;
    const off = {photograph: $('figure').getBoundingClientRect(), word: {left: at($('.word')).left, right: at($('.word')).right - trail}, sentence: at(phrase), bar: {left: $('.mark svg').getBoundingClientRect().left, right: at(bar).right}};
    parts.light = {off: Object.values(off).map((box) => Math.round(box.left + box.right - document.documentElement.clientWidth) / 2), side: at($('.word')).right - trail - innerWidth, foot: rect(bar).bottom, cast: getComputedStyle($('figure'), '::before').backgroundImage.slice(5, -2)};
  }
  // The music credit and the credit that stays, for a night whose recording does not come.
  const sound = $('.sound'), rest = $('footer dl > div:not(.music-credit)'), music = $('.music-credit');
  parts.musicShown = music ? music.getClientRects().length : 0;
  parts.soundHidden = !sound || !sound.getClientRects().length || getComputedStyle(sound).visibility === 'hidden';
  if (rest) {
    const box = rest.getBoundingClientRect(), outer = footer.getBoundingClientRect(), style = getComputedStyle(footer), left = outer.left + parseFloat(style.paddingLeft), right = outer.right - parseFloat(style.paddingRight);
    parts.rest = {start: Math.round((box.left - left) * 10) / 10, centre: Math.round(((box.left + box.right) / 2 - (left + right) / 2) * 10) / 10, centred: document.documentElement.dataset.credits === 'centre'};
  }
  return parts;
};

// Runs in the page, once for each look of bar 1. It sets the look the way bar.js does (the state on the bar and on the page together, and data-wait on the bar while
// a press waits for the sound, which is the state "ready"), waits two animation frames, and measures: the press height of the mark, the box of the glyph that is shown,
// the dot against the line, and the sideways overflow.
const measureLook = async (look) => {
  const root = document.documentElement, bar = document.querySelector('.bar'), mark = bar.querySelector('button.mark');
  const state = {plays: 'plays', paused: 'paused', wait: 'ready', 'paused-wait': 'paused', 'wait-reduced': 'ready'}[look];
  bar.dataset.state = root.dataset.state = state;
  bar.toggleAttribute('data-wait', look.includes('wait'));
  await new Promise((done) => requestAnimationFrame(() => requestAnimationFrame(done)));
  const round = (value) => Math.round(value * 10) / 10, centre = (element) => { const box = element.getBoundingClientRect(); return box.top + box.height / 2; };
  // The height of what a finger can press: the box, or where it is under 24 px the run of points above and below its middle that still land on the button.
  let press = mark.getBoundingClientRect().height;
  if (press < 24) {
    mark.scrollIntoView({block: 'center'});
    const box = mark.getBoundingClientRect(), x = box.left + box.width / 2, middle = box.top + box.height / 2, hit = (y) => { const found = document.elementFromPoint(x, y); return found && (found === mark || mark.contains(found)); };
    let up = 0, down = 0;
    while (up < 60 && hit(middle - up - 1)) up++;
    while (down < 60 && hit(middle + down + 1)) down++;
    press = Math.max(press, up + down + 1);
    scrollTo(0, 0);
  }
  // Shown means drawn: not display none, not visibility hidden, and no opacity 0 on the glyph or any box above it.
  const shown = (element) => { if (getComputedStyle(element).visibility !== 'visible') return false; for (let at = element; at && at.nodeType === 1; at = at.parentElement) { const style = getComputedStyle(at); if (style.display === 'none' || +style.opacity === 0) return false; } return true; };
  const glyph = [...mark.querySelectorAll('.play, .pause')].find(shown);
  const box = glyph ? glyph.getBoundingClientRect() : null, line = bar.querySelector('.track .line'), dot = bar.querySelector('.track .dot');
  return {look, state: bar.dataset.state, wait: bar.hasAttribute('data-wait'), reduced: matchMedia('(prefers-reduced-motion:reduce)').matches, press: round(press),
    glyph: glyph ? [glyph.getAttribute('class'), round(box.width), round(box.height)] : null, dot: line && dot ? round(centre(dot) - centre(line)) : null,
    overflow: [document.documentElement.scrollWidth, innerWidth]};
};

// WCAG 2.x contrast of a colour (with its alpha) over a background.
const light = (rgb) => { const [r, g, b] = rgb.map((value) => { const v = value / 255; return v <= .03928 ? v / 12.92 : ((v + .055) / 1.055) ** 2.4; }); return .2126 * r + .7152 * g + .0722 * b; };
const contrast = ({colour, alpha, background}) => {
  const a = colour[3] * alpha, mixed = [0, 1, 2].map((i) => colour[i] * a + background[i] * (1 - a)), [x, y] = [light(mixed), light(background)];
  return (Math.max(x, y) + .05) / (Math.min(x, y) + .05);
};

const hashes = hashFile && fs.existsSync(hashFile) ? JSON.parse(fs.readFileSync(hashFile, 'utf8')) : null, found = {};

for (const night of nights) for (const [size, width, height, phone] of sizes) {
  const page = night.date + ' ' + night.template + (night.music ? '' : ' (no music)') + ' ' + size;
  const browserContextId = (await raw('Target.createBrowserContext')).browserContextId, targetId = (await raw('Target.createTarget', {url: 'about:blank', browserContextId})).targetId;
  const session = (await raw('Target.attachToTarget', {targetId, flatten: true})).sessionId, send = (method, params) => raw(method, params, session);
  for (const domain of ['Runtime', 'Page']) await send(domain + '.enable');
  await send('Emulation.setDeviceMetricsOverride', {width, height, deviceScaleFactor: phone ? 2 : 1, mobile: phone});
  await send('Network.setCacheDisabled', {cacheDisabled: true});
  await send('Page.navigate', {url: origin + '/' + night.date + '/'});
  const ask = async (expression) => { const r = await send('Runtime.evaluate', {expression, returnByValue: true, awaitPromise: true}); return r.exceptionDetails ? 'EXCEPTION ' + JSON.stringify(r.exceptionDetails).slice(0, 300) : r.result.value; };
  // The layout is final when the fonts are in, the photograph is drawn, on a night with music the page has shown the bar (data-sound="here"; up to 3 s),
  // and the page's entrance animations and transitions have ended (they move the words, the bar and the picture).
  // The layout is final when the fonts are in, the photograph is drawn, the page has shown the bar on a night with music (data-sound="here"), or has given the music up
  // on a night whose recording does not come (data-music="gone"; up to 3 s each), and the page's entrance animations and transitions have ended.
  const want = night.gone ? 'document.documentElement.dataset.music === "gone"' : night.music ? 'document.documentElement.dataset.sound === "here"' : 'true';
  const ready = '(async () => { await document.fonts.ready; const photo = document.querySelector("figure img"); const end = Date.now() + 3000;' +
    ' while (Date.now() < end && !(document.readyState === "complete" && (!photo || (photo.complete && photo.naturalWidth)) && ' + want + ')) await new Promise((done) => setTimeout(done, 50));' +
    ' await Promise.all(document.getAnimations().map((animation) => animation.finished.catch(() => {}))); await new Promise((done) => setTimeout(done, 150)); return ' + want + '; })()';
  const arrived = await ask(ready);
  if (arrived !== true) check(0, page, false, 'the bar did not come within 3 s: ' + arrived);
  const m = await ask('(' + measure + ')()');
  if (typeof m === 'string') { console.log('FAIL ' + page + ': ' + m); tally[0].fail++; await raw('Target.disposeBrowserContext', {browserContextId}); continue; }
  check(1, page, m.overflow[0] <= m.overflow[1], m.overflow);
  if (sideways.has(size) && m.mark !== null) check(2, page, Math.max(m.word, m.phrase, night.gone ? 0 : m.mark) <= m.height, {word: m.word, phrase: m.phrase, mark: m.mark, height: m.height});
  if (night.gone && (upright.has(size) || sideways.has(size))) check(9, page, m.musicShown === 0 && m.soundHidden && m.rest
    && (upright.has(size) && m.rest.centred ? Math.abs(m.rest.centre) <= 3 : Math.abs(m.rest.start) <= 3 || Math.abs(m.rest.centre) <= 3), {musicShown: m.musicShown, soundHidden: m.soundHidden, rest: m.rest});
  if (night.light) check(12, page, m.light && m.light.off.every((each) => Math.abs(each) <= 3) && m.light.side <= 0 && m.light.foot <= m.height
    && await ask('fetch(' + JSON.stringify(m.light.cast) + ').then((got) => got.ok)') === true, m.light);
  if (size === '390x844') check(3, page, m.picture <= 48, m.picture);
  // On an upright tablet the whole photograph's page has its credits at the foot of the window instead (tests/test_whole_fold_browser).
  if (upright.has(size) && m.gap !== null && !(size === '744x1133' && m.space === 'whole')) check(4, page, m.gap <= 2.618 * m.size, {gap: Math.round(m.gap), most: Math.round(2.618 * m.size * 10) / 10});
  if (night.line) check(10, page, m.line === night.line && (night.line === 'frame' ? m.rows === 2 && m.rowGap === '3px' : m.rows === 1), {line: m.line, rows: m.rows, rowGap: m.rowGap, want: night.line});
  if (upright.has(size)) check(8, page, m.phone === night.phone && m.columns === (night.phone === 'label' ? 1 : 2) && m.face === 'Corm', {phone: m.phone, columns: m.columns, face: m.face, want: night.phone});
  const small = m.targets.filter(([, h]) => h < 24);
  check(5, page, m.targets.length > 0 && !small.length, small.length ? small : 'no links or buttons');
  const weak = m.texts.map((text) => ({...text, ratio: Math.round(contrast(text) * 100) / 100})).filter((text) => text.ratio < 4.5);
  check(6, page, m.texts.length > 0 && !weak.length, weak.length ? weak.map((text) => [text.name, text.text, text.ratio]) : 'no text');
  if (size === '1440x900') {
    const key = night.date + ' ' + night.template + (night.music ? '' : ' (no music)'), whole = (await send('Page.getLayoutMetrics')).cssContentSize, picture = (await send('Page.captureScreenshot', {format: 'png', captureBeyondViewport: true, clip: {x: 0, y: 0, width: whole.width, height: whole.height, scale: 1}})).data;
    found[key] = crypto.createHash('sha256').update(picture, 'base64').digest('hex');
    if (hashes) check(7, key, hashes[key] === found[key], [hashes[key], found[key]]);
  }
  // Check 11 comes after the picture of the desktop page, since it changes what the bar shows.
  // A night whose recording did not come hides the bar (check 9), so it has no looks to hold.
  if (night.line && !night.gone && ['320x568', '390x844', '844x390', '1440x900'].includes(size)) for (const look of ['plays', 'paused', 'wait', 'paused-wait', 'wait-reduced']) {
    if (look === 'wait-reduced') await send('Emulation.setEmulatedMedia', {features: [{name: 'prefers-reduced-motion', value: 'reduce'}]});
    const got = await ask('(' + measureLook + ')(' + JSON.stringify(look) + ')');
    if (look === 'wait-reduced') await send('Emulation.setEmulatedMedia', {features: []});
    if (typeof got === 'string') { console.log('FAIL ' + page + ' ' + look + ': ' + got); tally[11].fail++; continue; }
    check(11, page + ' ' + look, got.press >= 24 && got.glyph !== null && got.glyph[1] > 0 && got.glyph[2] > 0 && got.dot !== null && Math.abs(got.dot) <= .1
      && got.overflow[0] <= got.overflow[1] && got.reduced === (look === 'wait-reduced'), got);
  }
  await raw('Target.disposeBrowserContext', {browserContextId});
}
if (hashFile && !hashes) fs.writeFileSync(hashFile, JSON.stringify(found, null, 1) + '\n');
let failed = 0;
for (let n = 1; n < names.length; n++) { if (n === 7 && !hashes) continue; console.log((tally[n].fail ? 'FAIL ' : 'ok   ') + n + ' ' + names[n] + ' (' + tally[n].ok + ' ok, ' + tally[n].fail + ' failed)'); failed += tally[n].fail; }
failed += tally[0].fail;
console.log(failed ? 'FAILED ' + failed : 'ALL OK');
finish(failed ? 1 : 0);
