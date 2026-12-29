// A local check of the drawn page in headless Chrome, with the site's own policy. Nothing leaves 127.0.0.1.
//   python -m tests.test_drawn_browser.make_site FOLDER        (needs raqm; without it every night is "under" or a photograph)
//   node tests/test_drawn_browser/check.mjs FOLDER
// Nothing here measures how fast the machine is: each step waits for what it needs, up to 30 s, and only then looks. What stays in milliseconds is the
// page's own clock (the way back comes after 9 s). The shares of ink are those of these generated pictures.
// Chrome is found at CHROME or at the usual place on a Mac; without it the check says SKIP and ends with 0. Its profile is deleted at the end.
import fs from 'node:fs';
import http from 'node:http';
import os from 'node:os';
import path from 'node:path';
import {spawn} from 'node:child_process';

const folder = process.argv[2], chrome = process.env.CHROME || '/Applications/Google Chrome.app/Contents/MacOS/Google Chrome';
if (!folder) { console.error('usage: node check.mjs FOLDER'); process.exit(2); }
if (!fs.existsSync(chrome)) { console.log('SKIP: no Chrome at ' + chrome); process.exit(0); }
const wait = (ms) => new Promise((done) => setTimeout(done, ms));
const site = path.join(folder, 'site'), nights = JSON.parse(fs.readFileSync(path.join(folder, 'nights.json'), 'utf8'));
const [silent, long] = ['silent.json', 'long.json'].map((name) => JSON.parse(fs.readFileSync(path.join(folder, name), 'utf8')));
const policy = fs.readFileSync(path.join(site, '.htaccess'), 'utf8').match(/Content-Security-Policy "([^"]+)"/)[1].replace('media-src ', "media-src 'self' ");
const kinds = {'.html': 'text/html; charset=utf-8', '.css': 'text/css', '.js': 'text/javascript', '.svg': 'image/svg+xml', '.webp': 'image/webp', '.woff2': 'font/woff2'};
const silence = (seconds) => {
  const data = Buffer.alloc(44 + 8000 * seconds, 128);
  data.write('RIFF', 0); data.writeUInt32LE(data.length - 8, 4); data.write('WAVEfmt ', 8); data.writeUInt32LE(16, 16); data.writeUInt16LE(1, 20); data.writeUInt16LE(1, 22);
  data.writeUInt32LE(8000, 24); data.writeUInt32LE(8000, 28); data.writeUInt16LE(1, 32); data.writeUInt16LE(8, 34); data.write('data', 36); data.writeUInt32LE(data.length - 44, 40);
  return data;
};
let sound;
const server = http.createServer((request, response) => {
  const address = request.url.split('?')[0], give = (data, kind, code = 200, more = {}) => { response.writeHead(code, {'content-type': kind, 'content-length': data.length, 'content-security-policy': policy, ...more}); response.end(data); };
  if (address === '/sound') {
    const range = /bytes=(\d+)-(\d*)/.exec(request.headers.range || ''), from = range ? Number(range[1]) : 0, to = range && range[2] ? Math.min(Number(range[2]), sound.length - 1) : sound.length - 1;
    return give(sound.subarray(from, to + 1), 'audio/wav', range ? 206 : 200, {'accept-ranges': 'bytes', ...(range && {'content-range': 'bytes ' + from + '-' + to + '/' + sound.length})});
  }
  if (address.startsWith('/photo/')) return give(fs.readFileSync(path.join(folder, address.slice(7))), 'image/jpeg');
  let name = path.join(site, address);
  if (fs.existsSync(name) && fs.statSync(name).isDirectory()) name = path.join(name, 'index.html');
  if (!fs.existsSync(name)) return give(Buffer.from('no'), 'text/plain', 404);
  let data = fs.readFileSync(name);
  if (name.endsWith('.html')) {
    const day = address.split('/')[1];
    data = data.toString().replace(/(<audio[^>]*src=")[^"]+/g, '$1/sound').replace(/https:\/\/images\.unsplash\.com\/[^"\s]+/g, '/photo/' + day + '.jpg');
    const seconds = data.match(/data-seconds="(\d+)/);
    if (seconds) sound ||= silence(Number(seconds[1]));
    data = Buffer.from(data);
  }
  return give(data, kinds[path.extname(name)] || 'application/octet-stream');
});
await new Promise((done) => server.listen(0, '127.0.0.1', done));
const origin = 'http://127.0.0.1:' + server.address().port;

const profile = fs.mkdtempSync(path.join(process.env.TMPDIR || os.tmpdir(), 'drawn-check-'));
const child = spawn(chrome, ['--headless=new', '--mute-audio', '--autoplay-policy=no-user-gesture-required', '--remote-debugging-port=0', '--user-data-dir=' + profile, '--no-first-run', '--disable-background-networking',
  '--hide-scrollbars', '--host-resolver-rules=MAP * ~NOTFOUND, EXCLUDE 127.0.0.1', 'about:blank'], {stdio: 'ignore'});
const finish = (code) => { try { child.kill('SIGKILL'); } catch {} server.close(); try { fs.rmSync(profile, {recursive: true, force: true, maxRetries: 8, retryDelay: 150}); } catch {} process.exit(code); };
setTimeout(() => { console.log('FAIL took more than 1500 s'); finish(1); }, 1500000);
let port;
for (let i = 0; i < 600 && !port; i++) { await wait(100); try { port = fs.readFileSync(path.join(profile, 'DevToolsActivePort'), 'utf8').split('\n')[0]; } catch {} }
const ws = new WebSocket((await (await fetch('http://127.0.0.1:' + port + '/json/version')).json()).webSocketDebuggerUrl);
await new Promise((done) => { ws.onopen = done; });
let id = 0;
const open = new Map(), pages = new Map();
const raw = (method, params = {}, sessionId) => new Promise((done) => { open.set(++id, done); ws.send(JSON.stringify({id, method, params, sessionId})); });
ws.onmessage = ({data}) => {
  const message = JSON.parse(data), page = pages.get(message.sessionId);
  if (message.id) { open.get(message.id)(message.result || message.error); open.delete(message.id); return; }
  if (!page) return;
  if (message.method === 'Runtime.exceptionThrown') page.said.push(message.params.exceptionDetails.exception?.description || 'exception');
  if (message.method === 'Log.entryAdded' && message.params.entry.level === 'error') page.said.push(message.params.entry.text);
  if (message.method === 'Network.requestWillBeSent') page.asked.push(message.params.request.url);
  if (message.method === 'Fetch.requestPaused') { const {requestId} = message.params, go = () => raw('Fetch.continueRequest', {requestId}, message.sessionId); if (page.held) page.held.push(go); else if (page.released) go(); else raw('Fetch.failRequest', {requestId, errorReason: 'Failed'}, message.sessionId); }
};
let failed = 0;
const check = (name, ok, got) => { console.log((ok ? 'ok   ' : 'FAIL ') + name + (ok ? '' : '  got ' + JSON.stringify(got))); if (!ok) failed++; };

/* One page in its own context: what it said, what it asked for, and a way to ask it. */
const visit = async (day, {width = 1440, height = 900, block, hold, before, media, still} = {}, use) => {
  const browserContextId = (await raw('Target.createBrowserContext')).browserContextId, targetId = (await raw('Target.createTarget', {url: 'about:blank', browserContextId})).targetId;
  const session = (await raw('Target.attachToTarget', {targetId, flatten: true})).sessionId, page = {said: [], asked: []}, send = (method, params) => raw(method, params, session);
  pages.set(session, page);
  for (const domain of ['Runtime', 'Log', 'Network', 'Page']) await send(domain + '.enable');
  await send('Emulation.setDeviceMetricsOverride', {width, height, deviceScaleFactor: 1, mobile: width < 600});
  if (media) await send('Emulation.setEmulatedMedia', {features: media});
  // What is held gets no answer until page.release().
  if (hold) page.held = [];
  page.release = () => { const held = page.held; page.held = null; page.released = true; held.forEach((go) => go()); };
  if (block || hold) await send('Fetch.enable', {patterns: [block || hold].flat().map((urlPattern) => ({urlPattern}))});
  if (still) await send('Emulation.setScriptExecutionDisabled', {value: true});
  await send('Page.addScriptToEvaluateOnNewDocument', {source: watch + (before || '')});
  page.size = (w, h) => send('Emulation.setDeviceMetricsOverride', {width: w, height: h, deviceScaleFactor: 1, mobile: w < 600});
  page.paper = (on) => send('Emulation.setEmulatedMedia', {media: on ? 'print' : ''});
  page.ask = async (expression) => { const r = await send('Runtime.evaluate', {expression, returnByValue: true, awaitPromise: true, userGesture: true}); return r.exceptionDetails ? 'EXCEPTION ' + JSON.stringify(r.exceptionDetails).slice(0, 300) : r.result.value; };
  page.until = async (expression, ms = 30000) => { for (let spent = 0; spent < ms; spent += 100) { if (await page.ask('!!(' + expression + ')') === true) return true; await wait(100); } return false; };
  await send('Page.navigate', {url: origin + '/' + day + '/'});
  await use(page);
  pages.delete(session);
  await raw('Target.disposeBrowserContext', {browserContextId});
};
/* Runs before the page: notes when each part is first half visible, every move of the layout, and how long an old drawing takes to go. */
const watch = `(() => { const seen = window.seen = {moved: 0}; new PerformanceObserver((list) => { for (const entry of list.getEntries()) if (!entry.hadRecentInput) seen.moved += entry.value; }).observe({type: 'layout-shift', buffered: true});
  // Once the bar has come it stays: every frame in which it is gone again is counted.
  const look = (now) => { if ('sound' in seen && (+getComputedStyle(document.querySelector('.sound')).opacity < .5 || getComputedStyle(document.querySelector('.sound')).visibility !== 'visible')) seen.lost = (seen.lost || 0) + 1; for (const name of ['word', 'phrase', 'sound']) { const part = document.querySelector('.' + name); if (part && !(name in seen) && +getComputedStyle(part).opacity >= .5 && getComputedStyle(part).visibility === 'visible' && document.documentElement.dataset.in !== 'wait') seen[name] = now ?? 0; } requestAnimationFrame(look); };
  new MutationObserver((list) => { for (const {addedNodes} of list) for (const one of addedNodes) if (one.nodeName === 'CANVAS' && one.previousSibling?.nodeName === 'CANVAS') seen.going = one.getAnimations()[0]?.effect.getTiming().duration ?? 0; }).observe(document, {childList: true, subtree: true});
  addEventListener('DOMContentLoaded', () => requestAnimationFrame(look)); })();`;
const done = 'document.documentElement.dataset.in === "done"';
const state = `(() => { const root = document.documentElement, canvas = document.querySelector('figure canvas'), figure = document.querySelector('figure'), photograph = document.querySelector('figure img'), word = document.querySelector('.word');
  const box = figure.getBoundingClientRect(), range = document.createRange(); range.selectNodeContents(word); const letters = range.getBoundingClientRect();
  // The boxes of the picture, the word, the sentence, the music and the credits, in pairs: none may lie on another, but for the letters that the edition sets on its photograph.
  const apart = () => { const all = [...(root.dataset.place === 'on' ? [] : [box]), ...['.word', '.phrase', '.sound', 'footer'].map((name) => document.querySelector(name)).filter(Boolean).map((one) => one.getBoundingClientRect())].filter((one) => one.height); return all.every((a, i) => all.slice(i + 1).every((b) => Math.min(a.right, b.right) - Math.max(a.left, b.left) < 2 || Math.min(a.bottom, b.bottom) - Math.max(a.top, b.top) < 2)); };
  // The small lines under a drawing, with the bar: none touches another, and the window or its scroll holds each whole.
  const foot = [...document.querySelectorAll('.sound, dl > div, .fdate, .way a')].map((one) => { const range = document.createRange(); range.selectNodeContents(one); return range.getBoundingClientRect(); }).filter((one) => one.height);
  const clear = foot.every((a, i) => a.left >= 0 && a.right <= innerWidth && a.bottom <= Math.max(innerHeight, root.scrollHeight) && foot.slice(i + 1).every((b) => Math.min(a.right, b.right) - Math.max(a.left, b.left) < -8 || Math.min(a.bottom, b.bottom) - Math.max(a.top, b.top) < 1));
  let ink = 0, colour = 0;
  if (canvas) { const d = canvas.getContext('2d').getImageData(0, 0, canvas.width, canvas.height).data, g = getComputedStyle(canvas).backgroundColor.match(/\\d+/g).map(Number);
    for (let i = 0; i < d.length; i += 4) { if (Math.abs(d[i] - g[0]) + Math.abs(d[i + 1] - g[1]) + Math.abs(d[i + 2] - g[2]) > 90) ink++; if (Math.max(d[i], d[i + 1], d[i + 2]) - Math.min(d[i], d[i + 1], d[i + 2]) > 45) colour++; } ink /= d.length / 4; colour /= d.length / 4; }
  return {layout: root.dataset.layout, kind: root.dataset.drawing, space: root.dataset.space, canvas: !!canvas, ink, colour, role: figure.getAttribute('role'), label: figure.getAttribute('aria-label'), loaded: photograph?.naturalWidth, shown: photograph?.getClientRects().length, photo: root.dataset.photo,
    apart: apart(), clear,
    theme: document.querySelector('meta[name=theme-color]').content, box: [box.x, box.y, box.width].map(Math.round).join(), wide: root.scrollWidth - innerWidth, left: letters.left, right: innerWidth - letters.right, sound: root.dataset.sound, moved: window.seen.moved, seen: window.seen}; })()`;

// Where the lettering of a page stands, the air between the sentence and the first line of text under it, and whether the word, the sentence and the small lines
// are clear of each other, two by two. Of the word only the height of its capitals counts.
const places = `(() => { const at = (one) => { const range = document.createRange(); range.selectNodeContents(one); return range.getBoundingClientRect(); }, word = at(document.querySelector('.word')), phrase = at(document.querySelector('.phrase'));
  const foot = [...document.querySelectorAll('.title, dl > div, .fdate, .way a')].map(at).filter((one) => one.height), under = foot.filter((one) => one.top >= phrase.bottom - 4).map((one) => one.top - phrase.bottom);
  const line = document.querySelector('.word').getBoundingClientRect(), middle = (line.top + line.bottom) / 2, size = parseFloat(getComputedStyle(document.querySelector('.word')).fontSize), capitals = {left: word.left, right: word.right, top: middle - size * .36, bottom: middle + size * .33};
  const bar = document.querySelector('.bar'), sound = bar && at(bar), figure = document.querySelector('figure').getBoundingClientRect();
  return {word: [word.left, word.top, word.right, word.bottom], air: Math.min(...under), apart: [capitals, phrase, ...foot].every((a, i, all) => all.slice(i + 1).every((b) => Math.min(a.right, b.right) - Math.max(a.left, b.left) < 2 || Math.min(a.bottom, b.bottom) - Math.max(a.top, b.top) < 2)), capitals, bar: sound && [sound.left, sound.top, sound.right, sound.bottom], end: Math.max(...foot.map((one) => one.bottom))}; })()`;
const sizes = [[1440, 900], [1280, 600], [1180, 800], [980, 700], [820, 1180], [390, 844]], stood = {};
for (const [day, kind] of Object.entries(nights)) {
  for (const [width, height] of sizes) await visit(day, {width, height}, async (page) => {
    const ready = await page.until(done + ' && "sound" in window.seen && document.querySelectorAll("figure canvas").length === 1'), now = await page.ask(state), name = kind + ' ' + width;
    check(name + ': the drawing stands, with ink and without colour', ready && now.layout === 'drawn' && now.kind === kind && now.ink > .04 && now.colour < .02, now);
    check(name + ': the word is whole in the window and nothing is wider than it', now.left >= 0 && now.right >= 0 && now.wide <= 0, now);
    check(name + ': the makers, the licence and the ways out stand whole and clear of each other', now.clear, now);
    check(name + ': nothing moved, the page said nothing and did not ask for the photograph', now.moved < .001 && !page.said.length && !page.asked.some((url) => url.includes('/photo/')), [now.moved, page.said, page.asked]);
    check(name + ': a screen reader gets the photograph\'s description', now.role === 'img' && now.label.length > 3, [now.role, now.label]);
    if (width >= 960 && kind === 'under') check(name + ': the loose ends at the top of the drawing are in the window', Number(now.box.split(',')[1]) >= 0, now.box);
    if (width === 1440) { const size = (one) => page.ask(`parseFloat(getComputedStyle(document.querySelector('${one}')).fontSize)`), music = [await size('.title'), await size('.phrase')]; check(name + ': the title of the piece is at least six tenths of the sentence', music[0] >= music[1] * .6, music); }
    if (width < 960) check(name + ': the drawing begins at the top edge', now.box.split(',')[1] === '0', now.box);
    if (width < 960) {
      const column = await page.ask(`(() => { const under = document.querySelector('figure').getBoundingClientRect().bottom, edge = parseFloat(getComputedStyle(document.body).paddingLeft), range = document.createRange(), mid = document.documentElement.dataset.axis === 'mid';
        // The credits set as contents entries (data-phone="entry") stand in two columns: a credit there may also be centred in, or begin at, its own column.
        const footer = document.querySelector('footer'), grid = getComputedStyle(footer), box0 = footer.getBoundingClientRect(), widths = grid.display === 'grid' ? grid.gridTemplateColumns.split(' ').map(parseFloat) : [], gap = parseFloat(grid.columnGap) || 0;
        const columns = widths.map((width, n) => { const left = box0.left + parseFloat(grid.paddingLeft) + widths.slice(0, n).reduce((a, b) => a + b + gap, 0); return [left, left + width]; });
        const inColumn = (each, box) => document.documentElement.dataset.phone === 'entry' && each.startsWith('dl') && columns.some(([left, right]) => Math.abs(mid ? (box.left + box.right - left - right) / 2 : box.left - left) <= 3);
        return ['.word', '.phrase', '.title', 'dl > div', 'dl > .music-credit', '.fdate', '.way'].flatMap((each) => { // Bar 1 is one group: its title follows the mark, so the group is measured.
          const group = each === '.title' && document.documentElement.dataset.bar === '1', part = document.querySelector(group ? '.time' : each); range.selectNodeContents(part); const last = range.getBoundingClientRect();
          // From the drawn mark, not from the wider place where it is pressed, to the end of the time.
          const box = group ? {left: document.querySelector('.mark svg').getBoundingClientRect().left, right: last.right, top: last.top} : last;
          return box.top < under || Math.abs(mid ? (box.left + box.right - innerWidth) / 2 : box.left - edge) <= 3 || inColumn(each, box) ? [] : [[each, box.left, box.right]]; }); })()`);
      check(name + ': the lines under the drawing are centred or begin at the left margin', column.length === 0, column);
    }
    // On a page with one centre line the drawing, the word, the sentence and the music stand on it. Of the bar the drawn mark counts, not the wider place where it is pressed.
    if (width >= 960 && await page.ask('document.documentElement.dataset.axis === "mid"')) {
      const off = `(() => { const range = document.createRange(), at = (one) => { range.selectNodeContents(document.querySelector(one)); return range.getBoundingClientRect(); }, bar = at('.bar'), mark = document.querySelector('.mark svg').getBoundingClientRect();
        return Object.fromEntries(Object.entries({drawing: document.querySelector('figure').getBoundingClientRect(), word: at('.word'), sentence: at('.phrase'), bar: {left: mark.left, right: bar.right}}).map(([name, box]) => [name, (box.left + box.right - innerWidth) / 2])); })()`;
      const stands = await page.ask(off);
      check(name + ': drawing, word, sentence and bar stand on one centre line', Object.values(stands).every((each) => Math.abs(each) <= 2), stands);
      if (width === 1440) {
        await page.ask('document.querySelector(".phrase").style.transform = "translateX(20px)"');
        const moved = (await page.ask(off)).sentence;
        await page.ask('document.querySelector(".phrase").style.transform = ""');
        check(name + ': the check of the centre line sees a sentence that is 20 px off', Math.abs(moved) > 2, moved);
      }
    }
    stood[day + width] = {...now, ...await page.ask(places)};
    check(name + ': word, sentence and small lines are clear of each other', stood[day + width].apart, stood[day + width]);
    const bar = await page.ask(`(() => { const track = document.querySelector('.track'), box = document.querySelector('.bar').getBoundingClientRect(), data = document.documentElement.dataset;
      track.scrollIntoView({block: 'center'}); const {left, width, top, bottom} = track.getBoundingClientRect(); let high = 0;
      for (let y = top + .5; y < bottom; y++) if (document.elementFromPoint(left + width / 2, y)?.closest('.track')) high++;
      scrollTo(0, 0); return {high, end: innerWidth - parseFloat(getComputedStyle(document.body).paddingRight) - box.right, side: data.drawing === 'free' && data.axis !== 'mid'}; })()`);
    check(name + ': 24 px of the track can be pressed', bar.high >= 24, bar);
    if (width >= 960 && bar.side) check(name + ': the bar ends at the margin of the page', Math.abs(bar.end) <= 2, bar);
    if (width === 1440) check(name + ': the word comes first, then the sentence, then the music', now.seen.word <= now.seen.phrase && now.seen.phrase < now.seen.sound, now.seen);
  });
}
// The same nights without music: the same page, and nothing in it waits for a bar.
for (const [night, twin] of Object.entries(silent).filter(([, twin]) => nights[twin])) for (const [width, height] of sizes) await visit(night, {width, height}, async (page) => {
  const ready = await page.until(done + ' && document.querySelectorAll("figure canvas").length === 1'), now = {...await page.ask(state), ...await page.ask(places)}, name = nights[twin] + ' ' + width + ', no music', same = stood[twin + width];
  check(name + ': the drawing stands whole, in the same place and not thinner', ready && now.kind === nights[twin] && now.box === same.box && now.ink >= same.ink * .98, [now.box, same.box, now.ink, same.ink]);
  check(name + ': the word stands where it stands with music', now.word.every((each, i) => Math.abs(each - same.word[i]) < 1), [now.word, same.word]);
  check(name + ': the sentence has at least the air under it that it has with music', now.air >= same.air - 1 && (width >= 960 || now.air >= 38), [now.air, same.air]);
  check(name + ': nothing lies on anything or runs out of the window', now.apart && now.clear && now.wide <= 0 && now.left >= 0 && now.right >= 0 && (width < 960 || Math.abs(now.end - same.end) < 1), now);
  const whole = await page.until('(' + state + ').colour > .05', 8000);
  check(name + ': the colour comes by itself, since no piece will bring it', whole, (await page.ask(state)).colour);
  const said = await page.ask('document.documentElement.outerHTML.match(/jamendo|music|<audio|class="(?:sound|bar)"/i)?.[0] ?? ""');
  check(name + ': no word about music, no sound asked for, nothing said', said === '' && !page.said.length && !page.asked.some((url) => /sound|jamendo|bar\./.test(url)), [said, page.said, page.asked]);
});
// The same when the recording doesn't load, also with less motion.
for (const motion of ['no-preference', 'reduce']) await visit(Object.keys(nights)[0], {block: '*/sound', media: [{name: 'prefers-reduced-motion', value: motion}]}, async (page) => {
  await page.until(done);
  const whole = await page.until('document.documentElement.dataset.music === "gone" && (' + state + ').colour > .05', 8000);
  check('a recording that is missing, motion ' + motion + ': the colour comes by itself', whole, [await page.ask('document.documentElement.dataset.music'), (await page.ask(state)).colour]);
});
// Phones, upright and on their side. What must be seen of the photograph (--from to --to, the word with it) stands in the window; the drawing is shown whole or
// fills the screen from side to side; and the sentence is on the first screen.
const framed = `(() => { const at = (one) => { const range = document.createRange(); range.selectNodeContents(document.querySelector(one)); return range.getBoundingClientRect(); };
  const css = getComputedStyle(document.body), number = (name) => parseFloat(css.getPropertyValue(name)), sheet = document.querySelector('figure').getBoundingClientRect(), word = at('.word'), unit = sheet.width / 1350;
  return {sheet: [sheet.left, sheet.top, sheet.right, sheet.bottom].map(Math.round), word: [word.left, word.right].map(Math.round), named: [number('--from'), number('--to')].map((x) => Math.round(sheet.left + x * unit)), size: parseFloat(getComputedStyle(document.querySelector('.word')).fontSize), phrase: Math.round(at('.phrase').bottom)}; })()`;
for (const [day, kind] of Object.entries({...nights, ...long})) for (const [width, height] of [[320, 568], [390, 844], [667, 375], [844, 390]]) await visit(day, {width, height}, async (page) => {
  await page.until(done + ' && document.querySelectorAll("figure canvas").length === 1');
  const at = await page.ask(framed), [left, top, right, bottom] = at.sheet, name = (day in long ? 'long ' : '') + kind + ' ' + width + 'x' + height, now = {...await page.ask(state), ...await page.ask(places)};
  check(name + ': the drawing is whole on the first screen or fills its width', top >= 0 && bottom <= height && ((left >= 0 && right <= width) || (left <= 0 && right >= width)), at);
  check(name + ': what must be seen stands in the window', kind === 'under' || (at.named[0] >= 0 && at.named[1] <= width && at.word[0] >= 0 && at.word[1] <= width), at);
  if (day in nights) check(name + ': the word can be read', at.size >= 24, at);
  check(name + ': the sentence is on the first screen and nothing lies on anything', at.phrase <= height && now.apart && now.wide <= 0, {phrase: at.phrase, wide: now.wide, apart: now.apart});
});
const [day] = Object.keys(nights);
// A press is answered: 4 s into the piece a part of the drawing begins to take its colour, on the phone too, softly, as the approved pace has it (drawn.js).
// Counted are the pixels that have changed so that it can be seen, in 100.
for (const [width, height] of [[1440, 900], [390, 844]]) await visit(day, {width, height}, async (page) => {
  const sheet = 'document.querySelector("figure canvas").getContext("2d").getImageData(0, 0, document.querySelector("figure canvas").width, document.querySelector("figure canvas").height).data';
  await page.until(done + ' && "sound" in window.seen && document.querySelectorAll("figure canvas").length === 1');
  await page.ask('window.rest = ' + sheet + '; document.querySelector(".mark").click()');
  await page.until('document.querySelector("audio").currentTime >= 4');
  const changed = await page.ask('(() => { const a = window.rest, b = ' + sheet + '; let n = 0; for (let i = 0; i < a.length; i += 4) n += Math.abs(a[i] - b[i]) + Math.abs(a[i + 1] - b[i + 1]) + Math.abs(a[i + 2] - b[i + 2]) > 40; return 400 * n / a.length; })()');
  check('the drawing answers the press, at ' + width, changed > .5 && changed < 40, changed);
});
// The bar comes once. A second call to bring it in, 5 s after the first, must not take it away, at rest or while the piece plays.
for (const press of [false, true]) await visit(day, {}, async (page) => {
  const came = await page.until(done + ' && "sound" in window.seen');
  if (press) await page.ask('document.querySelector(".mark").click()');
  await wait(8000);
  check('the bar has come and stays' + (press ? ', while the piece plays' : ', at rest'), came && await page.ask('window.seen.lost || 0') === 0, [came, await page.ask('window.seen')]);
});
await visit(day, {}, async (page) => {
  await page.until(done + ' && document.documentElement.dataset.sound === "here"');
  const rest = await page.ask(state), play = (part) => page.ask('(() => { const audio = document.querySelector("audio"); audio.currentTime = audio.duration * ' + part + '; return 1; })()');
  await page.ask('document.querySelector(".mark").click()');
  const coloured = (more) => page.until('(' + state + ').colour > ' + more);
  await page.until('!document.querySelector("audio").paused'); await play(.6); await coloured(rest.colour + .01); await wait(1500);
  const half = await page.ask(state);
  await page.ask('(() => { const audio = document.querySelector("audio"); audio.currentTime = audio.duration - .5; return 1; })()');
  await page.until('document.querySelector("audio").ended'); await coloured(half.colour);
  const end = await page.ask(state);
  check('the music brings colour, more at the end, and it stays', rest.colour < .02 && half.colour > rest.colour + .01 && end.colour > half.colour, [rest.colour, half.colour, end.colour]);
  check('nothing changes its size while it plays', rest.box === half.box && half.box === end.box, [rest.box, half.box, end.box]);
  await page.size(390, 844); await wait(900);
  const small = await page.ask(state);
  check('a window made narrow draws again and keeps the colour', small.colour > .01 && small.wide <= 0 && small.box !== end.box, small);
  await page.paper(true);
  const paper = await page.ask('[".sound", ".music-credit", "#back", ".word", ".phrase", "canvas"].map((name) => document.querySelector(name).getClientRects().length > 0).join()');
  check('paper: the drawing, the word and the sentence, without the bar and the way back', paper === 'false,false,false,true,true,true', paper);
});
await visit(day, {media: [{name: 'prefers-reduced-motion', value: 'reduce'}]}, async (page) => {
  await page.until(done);
  // The word and the sentence are seen in the same frame, and nothing moves.
  const seen = await page.ask('window.seen'), count = await page.ask('document.getAnimations().length');
  check('less motion: the whole page stands at once', seen.word > 0 && seen.word === seen.phrase && count === 0, [seen, count]);
});
// The share of ink of the drawing in a part of the page, or in a given place; of the word only the height of its letters.
const inkAt = (name, air = 0, place = null) => `(() => { const canvas = document.querySelector('figure canvas'), part = document.querySelector('${name}'), range = document.createRange(); range.selectNodeContents(part);
  const sheet = canvas.getBoundingClientRect(), scale = canvas.width / sheet.width, size = parseFloat(getComputedStyle(part).fontSize), own = part.getBoundingClientRect(), middle = (own.top + own.bottom) / 2, box = ${JSON.stringify(place)} || ('${name}' === '.word' ? {left: own.left, right: own.right, top: middle - size * .36, bottom: middle + size * .36} : (({left, top, right, bottom}) => ({left: left - ${air}, top: top - ${air}, right: right + ${air}, bottom: bottom + ${air}}))(range.getBoundingClientRect()));
  const left = Math.max(0, box.left - sheet.left), top = Math.max(0, box.top - sheet.top), wide = Math.min(sheet.right, box.right) - sheet.left - left, high = Math.min(sheet.bottom, box.bottom) - sheet.top - top;
  if (wide < 2 || high < 2) return null;
  const d = canvas.getContext('2d').getImageData(left * scale, top * scale, wide * scale, high * scale).data, g = getComputedStyle(canvas).backgroundColor.match(/\\d+/g).map(Number); let ink = 0;
  for (let i = 0; i < d.length; i += 4) if (Math.abs(d[i] - g[0]) + Math.abs(d[i + 1] - g[1]) + Math.abs(d[i + 2] - g[2]) > 60) ink++; return ink / (d.length / 4); })()`;
// The longest word that each layout takes, in the widest lettering, and the longest names: on the usual phones, and in low windows.
for (const [night, kind] of Object.entries(long)) for (const [width, height] of [[320, 568], [360, 640], [390, 844], [412, 785], [820, 1180], [1366, 650], [1280, 600], [1180, 800]]) await visit(night, {width, height}, async (page) => {
  const ready = await page.until(done + ' && document.documentElement.dataset.sound === "here" && document.querySelectorAll("figure canvas").length === 1'), now = {...await page.ask(state), ...await page.ask(places)}, name = kind + ' ' + width + ', long word and names';
  check(name + ': no letter is outside the window', ready && now.kind === kind && now.wide <= 0 && now.left >= 0 && now.right >= 0 && now.capitals.top >= 0, [now.kind, now.wide, now.left, now.right, now.capitals]);
  check(name + ': every credit can be read, and nothing lies on anything', now.clear && now.apart, now);
  const under = kind === 'inside' || kind === 'under' ? await page.ask(inkAt('dl > div')) : null;
  check(name + ': no stroke runs through a credit', under === null || under < .003, under);
});
const full = '2030-02-07', sheets = 'document.querySelectorAll("figure canvas").length';
for (const [width, height] of [[1440, 900], [390, 844]]) await visit(full, {hold: '*/sound', width, height}, async (page) => {
  await page.until(done + ' && ' + sheets + ' === 1');
  const name = 'a recording that is late, ' + width, before = [await page.ask(inkAt('.bar')), await page.ask(inkAt('.phrase'))];
  if (before[0] === null) return check(name + ': the bar stands under the drawing, so nothing is cleared for it', await page.ask(sheets) === 1, before);
  page.release();
  const closed = await page.until(sheets + ' === 1 && document.documentElement.dataset.room === "open"');
  const after = await page.ask(inkAt('.bar')), going = await page.ask('window.seen.going');
  // The bar comes 5 s after the page also when no recording answers (bar.js), so the drawing may have made room already. What the drawing does without a bar
  // is measured on the silent night below.
  check(name + ': no stroke runs into the sentence', before[1] < .003, before);
  check(name + ': its place opens slowly under the old drawing, and then it is clear', closed && going >= 1000 && after < .003, [closed, going, after]);
});
// The drawing of a night without music is not cleared for a bar: the strokes come as near as they do on the page whose bar has not come.
await visit(full, {}, async (page) => {
  await page.until(done + ' && document.documentElement.dataset.room === "open" && ' + sheets + ' === 1');
  const round = await page.ask(inkAt('.bar', 80)), [left, top, right, bottom] = (await page.ask(places)).bar.map((each, i) => each + (i < 2 ? -80 : 80));
  await visit(Object.keys(silent).find((each) => silent[each] === full), {}, async (page) => {
    await page.until(done + ' && ' + sheets + ' === 1');
    const near = await page.ask(inkAt('.phrase', 0, {left, top, right, bottom})), within = await page.ask(inkAt('.phrase'));
    check('no music: the drawing is not cleared for a bar, only for the sentence', near > .002 + 2 * round && within < .003, [near, round, within]);
  });
});
await visit(full, {hold: '*/sound', media: [{name: 'prefers-reduced-motion', value: 'reduce'}]}, async (page) => {
  await page.until(done);
  page.release();
  check('a recording that is late, less motion: the place is there at once', await page.until('document.documentElement.dataset.room === "open"') && await page.ask(sheets) === 1 && await page.ask(inkAt('.bar')) < .003, await page.ask(inkAt('.bar')));
});
for (const night of Object.keys(nights)) for (const [width, height] of [[1440, 900], [390, 844]]) await visit(night, {block: '*.woff2', width, height}, async (page) => {
  const ready = await page.until(done + ' && ' + sheets + ' === 1 && !document.querySelector(".word").getAnimations().length'), name = nights[night] + ' ' + width + ', no font comes';
  const got = [await page.ask('document.documentElement.dataset.face'), await page.ask(inkAt('.word')), await page.ask('getComputedStyle(document.querySelector(".word")).color === getComputedStyle(document.querySelector("figure canvas")).backgroundColor')];
  check(name + ': no stroke crosses a letter, and the word can be seen', ready && got[0] === 'other' && (got[1] === null || got[1] < .003) && got[2] === false, got);
});
// The word under a drawing: on one line on a phone even with no font (the fallback is wider). At 200% zoom of a phone (195 px) the longest word is
// at least 24 px, on two lines if it must, and never out of the window. On phones the longest words are above.
const under = (from) => Object.keys(from).find((night) => from[night].startsWith('under'));
const wordNow = '(() => { const w = document.querySelector(".word"), size = parseFloat(getComputedStyle(w).fontSize), box = w.getBoundingClientRect(); return {size, lines: Math.round(box.height / (size * 1.2)) || 1, right: box.right, wide: document.documentElement.scrollWidth - innerWidth}; })()';
await visit(under(nights), {block: '*.woff2', width: 390, height: 844}, async (page) => {
  await page.until(done + ' && ' + sheets + ' === 1');
  const got = await page.ask(wordNow);
  check('under 390, no font comes: the word stays on one line', got.lines === 1, got);
});
await visit(under(long), {width: 195, height: 422}, async (page) => {
  await page.until(done + ' && ' + sheets + ' === 1');
  const got = await page.ask(wordNow);
  check('under 195 (a phone at 200%), the longest word: at least 24 px and in the window', got.size >= 24 && got.wide <= 0 && got.right <= 195, got);
});
await visit(day, {hold: '*.woff2'}, async (page) => {
  await page.until(done + ' && ' + sheets + ' === 1');
  const before = await page.ask(inkAt('.word'));
  page.release();
  const came = await page.until('document.documentElement.dataset.face === "own" && ' + sheets + ' === 1');
  const after = await page.ask(inkAt('.word'));
  check('fonts that are late: the strokes come back round the letters they were cut for', came && before < .003 && after > .05, [came, before, after]);
});
const colours = `(() => { const probe = document.createElement('i'); probe.style.color = 'var(--word)'; document.body.append(probe); const own = getComputedStyle(probe).color; probe.remove(); return ['.word', '.phrase', '.stop'].map((name) => getComputedStyle(document.querySelector(name)).color).concat(own); })()`;
for (const [night, kind] of [...Object.entries(nights), [full, 'inside, dark']]) for (const [width, height] of [[1440, 900], [390, 844]]) await visit(night, {width, height}, async (page) => {
  await page.until(done + ' && !document.querySelector(".word").getAnimations().length');
  const name = kind + ' ' + width, screen = await page.ask(colours), [word, phrase, stop, own] = screen;
  check(name + ': the full stop has the colour that the plate gives to the word, also where the word is left free', own !== phrase && stop === own, screen);
  await page.paper(true);
  const paper = await page.ask(colours), under = await page.ask('document.querySelector(".phrase").getBoundingClientRect().top >= document.querySelector("figure").getBoundingClientRect().bottom');
  check(name + ', paper: a word in the picture keeps its colour, and every other line stands in black under it', under && paper[1] === 'rgb(0, 0, 0)' && paper[0] === (kind === 'under' ? 'rgb(0, 0, 0)' : word), [under, screen, paper]);
});
await visit(Object.keys(silent)[0], {hold: '*/drawing.*.bin'}, async (page) => {
  await page.until('document.querySelector("figure canvas")');
  await page.paper(true);
  const paper = (await page.ask(colours))[0], air = await page.ask('getComputedStyle(document.querySelector(".phrase")).marginBottom');
  check('paper before the drawing has come: the word is black on white', paper === 'rgb(0, 0, 0)', paper);
  check('paper without music: the air under the sentence is that of every night', air === '24px', air);
});
const pressed = async (page) => { await page.until('document.documentElement.dataset.sound === "here"'); await page.ask('document.querySelector(".mark").click()'); };
const bars = '[...document.querySelectorAll("meta[name=theme-color]")].map((meta) => meta.content).join()', sounds = 'document.documentElement.dataset.state === "plays"';
// A night whose drawn page has the light ground in both themes, and whose photograph page has not.
const lit = Object.keys(nights).find((each) => nights[each] === 'inside');
await visit(lit, {still: true}, async (page) => {
  await page.until('document.querySelector("footer")');
  const rest = await page.ask(bars), play = await page.ask(bars.replace('content', 'dataset.play'));
  await visit(lit, {block: '*/drawing.*.bin'}, async (page) => {
    await page.until('document.documentElement.dataset.layout !== "drawn"');
    await pressed(page);
    const ready = await page.until(sounds), loud = await page.ask(bars);
    await page.ask('document.querySelector(".mark").click()');
    await page.until('!(' + sounds + ')');
    check('after the way back the window has the colours of the photograph page, while it plays and at rest', ready && loud === play && await page.ask(bars) === rest, [rest, play, loud, await page.ask(bars)]);
  });
  await visit(lit, {hold: '*/drawing.*.bin'}, async (page) => {
    await page.until('document.documentElement.dataset.state');
    await pressed(page);
    await page.until(sounds);
    const still = await page.until('document.documentElement.dataset.layout !== "drawn"') && await page.ask(sounds), loud = await page.ask(bars);
    await page.ask('document.querySelector(".mark").click()');
    await page.until('!(' + sounds + ')');
    check('the way back while the piece plays: the same', still && loud === play && await page.ask(bars) === rest, [rest, play, loud, await page.ask(bars)]);
  });
});
await visit(day, {}, async (page) => {
  await page.until(done);
  await page.ask('(() => { const audio = document.querySelector("audio"); audio.playbackRate = 0; audio.currentTime = 9; return new Promise((done) => audio.addEventListener("seeked", done, {once: true})); })()');
  await pressed(page);
  await page.until('!document.querySelector("audio").paused');
  await wait(900);
  const label = await page.ask('document.querySelector(".mark").getAttribute("aria-label")');
  check('a press shows Pause only when the time moves, also after a jump', label.startsWith('Play '), label);
});
// A few strokes that stand by themselves are not drawn; the second of two real parts is, however far away it stands.
await visit(Object.keys(nights).find((each) => nights[each] === 'under'), {}, async (page) => {
  await page.until(done);
  const inks = await page.ask(`(async () => {
    const canvas = document.createElement('canvas'), {file, ink, night} = document.querySelector('figure').dataset, box = (a, b, c, d) => (x, y) => x > a && x < c && y > b && y < d, body = box(0, 0, 650, 900), patch = box(900, 400, 950, 450), part = box(850, 200, 1150, 600);
    canvas.style.cssText = 'position:absolute;left:0;top:0;width:1350px;height:900px';
    document.body.append(canvas);
    let weight;
    const made = await window.engraving(canvas, {file, ink, night, place: () => ({s: 1, x: 0, y: 0}), weight: (x, y) => +weight(x, y)});
    const marks = async (is, [left, top, right, bottom]) => { weight = is; await made.layout(); const scale = canvas.width / 1350, d = canvas.getContext('2d').getImageData(left * scale, top * scale, (right - left) * scale, (bottom - top) * scale).data; let count = 0; for (let i = 0; i < d.length; i += 4) if (Math.abs(d[i] - d[0]) > 60) count++; return count / (d.length / 4); };
    return [await marks((x, y) => body(x, y) || patch(x, y), [890, 390, 960, 460]), await marks((x, y) => body(x, y) || patch(x, y), [0, 0, 650, 900]), await marks((x, y) => body(x, y) || part(x, y), [840, 190, 1160, 610]), await marks((x, y) => body(x, y) || box(645, 400, 700, 450)(x, y), [650, 400, 700, 450])];
  })()`);
  check('a loose patch of strokes is not drawn; a second part and a patch that touches the body are', inks[0] === 0 && inks.slice(1).every((each) => each > .05), inks);
});
const answer = (change) => `(() => { const before = window.fetch; window.fetch = async (...all) => { const response = await before(...all); if (!String(all[0]?.url || all[0]).includes('/drawing.')) return response; const data = new Uint8Array(await response.arrayBuffer()); return new Response(${change}); }; })();`;
const faults = {
  'no drawing': {block: '*/drawing.*.bin'}, 'no colours': {block: '*/drawing-ink.*.webp'}, 'no engraving.js': {block: '*/a/engraving*'}, 'no drawn.css': {block: '*/a/drawn*.css'}, 'no drawn.js': {block: '*/a/drawn*.js'},
  'a cut drawing': {before: answer('data.slice(0, data.length >> 1)')}, 'a damaged drawing': {before: answer('(data[data.length - 9] ^= 255, data)')}, 'a browser that cannot unpack': {before: 'delete window.DecompressionStream;'}, 'no canvas': {before: 'HTMLCanvasElement.prototype.getContext = () => null;'},
  'a script that never comes': {hold: '*/a/bar*'}, 'a drawing that never comes': {before: "(() => { const before = window.fetch; window.fetch = (...all) => String(all[0]?.url || all[0]).includes('/drawing.') ? new Promise(() => {}) : before(...all); })();"}};
await visit(day, {before: answer("new Blob([data]).stream().pipeThrough(new DecompressionStream('gzip'))")}, async (page) => check('a drawing that the host has unpacked on the way is drawn too', await page.until(done) && !page.said.length, page.said));
let plain;
await visit(day, {still: true}, async (page) => { await page.until('document.querySelector("figure img")?.naturalWidth > 0'); plain = await page.ask(state); check('without a script the page is the photograph', !plain.canvas && plain.layout !== 'drawn' && plain.loaded > 0, plain); });
for (const [name, options] of Object.entries(faults)) await visit(day, options, async (page) => {
  await page.until('document.documentElement.dataset.layout !== "drawn" && document.querySelector("figure img").naturalWidth > 0');
  await wait(300);
  const now = await page.ask(state);
  check(name + ': the photograph page, whole', now.layout === plain.layout && !now.canvas && now.loaded > 0 && now.shown > 0 && now.role === null && now.theme === plain.theme && now.box === plain.box, [now, plain]);
  check(name + ': without a word about it', !page.said.some((text) => !text.startsWith('Failed to load resource')), page.said);
});
// The way back once more where the edition has its letters on the photograph, and the steps after it: the plate, and last the bare ground.
const steps = {photograph: ['*/drawing.*.bin'], plate: ['*/drawing.*.bin', '*/photo/*'], none: ['*/drawing.*.bin', '*/photo/*', '*plate*.webp']};
for (const night of Object.keys(nights)) for (const [width, height] of [[1440, 900], [390, 844]]) for (const [step, block] of Object.entries(steps)) await visit(night, {block, width, height}, async (page) => {
  await page.until(`document.documentElement.dataset.layout !== 'drawn' && (document.documentElement.dataset.photo || 'photograph') === '${step}'`);
  await wait(1500);
  const now = await page.ask(state);
  check(nights[night] + ' ' + width + ', the drawing fails and the page has the ' + step + ': nothing lies on anything', now.layout === undefined && now.space === 'whole' && (now.photo || 'photograph') === step && !now.canvas && now.apart && now.wide <= 0, now);
});
console.log(failed ? 'FAILED ' + failed : 'ALL OK');
finish(failed ? 1 : 0);
