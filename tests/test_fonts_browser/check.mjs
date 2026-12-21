// The word and the phrase of each night, drawn in headless Chrome twice: with the cut fonts as the site loads them, and with the whole fonts for
// every character, as before the cut. The two pictures must be the same but for anti-aliasing, and each must come from the files it names.
//   python -m tests.test_fonts_browser.make_site FOLDER
//   node tests/test_fonts_browser/check.mjs FOLDER
// Chrome is found at CHROME or at the usual place on a Mac. Without CHROME and without that Chrome the check says SKIP and ends with 0.
import fs from 'node:fs';
import http from 'node:http';
import os from 'node:os';
import path from 'node:path';
import {spawn} from 'node:child_process';

const folder = process.argv[2], chrome = process.env.CHROME || '/Applications/Google Chrome.app/Contents/MacOS/Google Chrome';
if (!folder) { console.error('usage: node check.mjs FOLDER'); process.exit(2); }
if (!fs.existsSync(chrome)) { console.log((process.env.CHROME ? 'FAIL' : 'SKIP') + ': no Chrome at ' + chrome); process.exit(process.env.CHROME ? 1 : 0); }
const wait = (ms) => new Promise((done) => setTimeout(done, ms));
const site = path.join(folder, 'site'), {nights, beyond} = JSON.parse(fs.readFileSync(path.join(folder, 'nights.json'), 'utf8'));
const kinds = {'.html': 'text/html; charset=utf-8', '.css': 'text/css', '.js': 'text/javascript', '.svg': 'image/svg+xml', '.webp': 'image/webp', '.woff2': 'font/woff2'};
// A pixel counts as different when one of its channels moves by more than NOISE of 255; at most SHARE of the pixels of a part may.
const NOISE = 48, SHARE = 0.002;

// Before the cut: no rule for a cut file, and the whole font for every character.
// No web font at all: the control that shows the check can tell faces apart.
const none = (css) => css.replace(/@font-face\{[^}]*\}/g, '');
const whole = (css) => css.replace(/@font-face\{[^}]*url\(\/a\/(?![\w-]*-all\.)(?!marcellus)[\w-]+\.[0-9a-f]{10}\.woff2\)[^}]*\}/g, '').replace(/;unicode-range:[^}]+\}/g, '}');
let mode = 'cut';
const server = http.createServer((request, response) => {
  const address = request.url.split('?')[0], give = (data, kind, code = 200) => { response.writeHead(code, {'content-type': kind, 'content-length': data.length, 'cache-control': 'no-store'}); response.end(data); };
  if (address === '/photo.jpg') return give(fs.readFileSync(path.join(folder, 'photo.jpg')), 'image/jpeg');
  let name = path.join(site, address);
  if (fs.existsSync(name) && fs.statSync(name).isDirectory()) name = path.join(name, 'index.html');
  if (!fs.existsSync(name)) return give(Buffer.from('no'), 'text/plain', 404);
  let data = fs.readFileSync(name);
  if (name.endsWith('.html')) data = Buffer.from(data.toString().replace(/https:\/\/images\.unsplash\.com\/[^"\s]+/g, '/photo.jpg'));
  // Before the cut the page preloaded the whole files: here it preloads none, so that only what the style sheet asks for comes.
  if (mode !== 'cut' && name.endsWith('.html')) data = Buffer.from(data.toString().replace(/<link rel="preload"[^>]*as="font"[^>]*>\n?/g, ''));
  if (mode !== 'cut' && /\/page\.[0-9a-f]{10}\.css$/.test(address)) data = Buffer.from((mode === 'whole' ? whole : none)(data.toString()));
  return give(data, kinds[path.extname(name)] || 'application/octet-stream');
});
await new Promise((done) => server.listen(0, '127.0.0.1', done));
const origin = 'http://127.0.0.1:' + server.address().port;

const profile = fs.mkdtempSync(path.join(process.env.TMPDIR || os.tmpdir(), 'fonts-check-'));
const child = spawn(chrome, ['--headless=new', '--remote-debugging-port=0', '--user-data-dir=' + profile, '--no-first-run', '--disable-background-networking', '--hide-scrollbars',
  ...(process.platform === 'linux' ? ['--no-sandbox'] : []), '--host-resolver-rules=MAP * ~NOTFOUND, EXCLUDE 127.0.0.1', 'about:blank'], {stdio: 'ignore'});
const finish = (code) => { try { child.kill('SIGKILL'); } catch {} server.close(); try { fs.rmSync(profile, {recursive: true, force: true, maxRetries: 8, retryDelay: 150}); } catch {} process.exit(code); };
setTimeout(() => { console.log('FAIL took more than 240 s'); finish(1); }, 240000);
let port;
for (let i = 0; i < 600 && !port; i++) { await wait(100); try { port = fs.readFileSync(path.join(profile, 'DevToolsActivePort'), 'utf8').split('\n')[0]; } catch {} }
const ws = new WebSocket((await (await fetch('http://127.0.0.1:' + port + '/json/version')).json()).webSocketDebuggerUrl);
await new Promise((done) => { ws.onopen = done; });
let id = 0;
const waiting = new Map();
const raw = (method, params = {}, sessionId) => new Promise((done) => { waiting.set(++id, done); ws.send(JSON.stringify({id, method, params, sessionId})); });
ws.onmessage = ({data}) => { const message = JSON.parse(data); if (message.id) { waiting.get(message.id)(message.result || message.error); waiting.delete(message.id); } };

let failed = 0;
const check = (name, ok, got) => { console.log((ok ? 'ok   ' : 'FAIL ') + name + (ok ? '' : '  got ' + JSON.stringify(got))); if (!ok) failed++; };

// Only the letters: the picture, the bar and the credits are hidden, so that nothing but the fonts can differ.
const still = 'figure,picture,img,.sound,footer,.still{visibility:hidden!important}*{transition:none!important;animation:none!important}';
const shoot = async (night, width) => {
  const browserContextId = (await raw('Target.createBrowserContext')).browserContextId, targetId = (await raw('Target.createTarget', {url: 'about:blank', browserContextId})).targetId;
  const session = (await raw('Target.attachToTarget', {targetId, flatten: true})).sessionId, send = (method, params) => raw(method, params, session);
  for (const domain of ['Runtime', 'Page', 'Network']) await send(domain + '.enable');
  await send('Network.setCacheDisabled', {cacheDisabled: true});
  await send('Emulation.setDeviceMetricsOverride', {width, height: width > 700 ? 900 : 844, deviceScaleFactor: 1, mobile: width < 700});
  await send('Emulation.setEmulatedMedia', {features: [{name: 'prefers-reduced-motion', value: 'reduce'}, {name: 'prefers-color-scheme', value: 'light'}]});
  await send('Page.addScriptToEvaluateOnNewDocument', {source: 'document.addEventListener("DOMContentLoaded", () => { const s = document.createElement("style"); s.textContent = ' + JSON.stringify(still) + '; document.head.append(s); });'});
  const ask = async (expression) => { const r = await send('Runtime.evaluate', {expression, returnByValue: true, awaitPromise: true}); return r.exceptionDetails ? 'EXCEPTION ' + JSON.stringify(r.exceptionDetails).slice(0, 300) : r.result.value; };
  await send('Page.navigate', {url: origin + '/' + night + '/'});
  for (const end = Date.now() + 15000; Date.now() < end; await wait(100)) if (await ask('document.readyState === "complete" && !!document.querySelector("#end")') === true) break;
  await ask('document.fonts.ready.then(() => new Promise((done) => requestAnimationFrame(() => requestAnimationFrame(done))))');
  await wait(300);
  const fonts = await ask('performance.getEntriesByType("resource").map((entry) => entry.name).filter((name) => name.endsWith(".woff2")).map((name) => name.split("/").pop().replace(/\\.[0-9a-f]{10}\\.woff2$/, "")).sort()');
  const parts = {};
  for (const part of ['.word', '.phrase']) {
    const box = await ask('(() => { const b = document.querySelector("' + part + '").getBoundingClientRect(); return {x: Math.floor(b.left + scrollX), y: Math.floor(b.top + scrollY), width: Math.ceil(b.width) + 2, height: Math.ceil(b.height) + 2}; })()');
    parts[part] = {box, png: (await send('Page.captureScreenshot', {format: 'png', clip: {...box, scale: 1}, captureBeyondViewport: true})).data};
  }
  await raw('Target.disposeBrowserContext', {browserContextId});
  return {fonts, parts};
};

// The two pictures compared in a page of their own: the share of pixels that differ by more than NOISE, and the greatest difference of a channel.
const compare = async (a, b) => {
  const browserContextId = (await raw('Target.createBrowserContext')).browserContextId, targetId = (await raw('Target.createTarget', {url: 'about:blank', browserContextId})).targetId;
  const session = (await raw('Target.attachToTarget', {targetId, flatten: true})).sessionId;
  const expression = '(async () => { const read = async (data) => { const image = new Image(); image.src = "data:image/png;base64," + data; await image.decode(); const c = new OffscreenCanvas(image.width, image.height); const g = c.getContext("2d"); g.drawImage(image, 0, 0); return g.getImageData(0, 0, image.width, image.height); };' +
    'const [x, y] = await Promise.all([read(' + JSON.stringify(a) + '), read(' + JSON.stringify(b) + ')]); if (x.width !== y.width || x.height !== y.height) return {size: [x.width, x.height, y.width, y.height]};' +
    'let most = 0, over = 0, any = 0, ink = 0; for (let i = 0; i < x.data.length; i += 4) { let d = 0, e = 0; for (let k = 0; k < 3; k++) { d = Math.max(d, Math.abs(x.data[i + k] - y.data[i + k])); e = Math.max(e, Math.abs(x.data[i + k] - x.data[k])); } most = Math.max(most, d); if (d) any++; if (d > ' + NOISE + ') over++; if (e > ' + NOISE + ') ink++; }' +
    'return {pixels: x.width * x.height, most, any, over, ink}; })()';
  const r = await raw('Runtime.evaluate', {expression, returnByValue: true, awaitPromise: true}, session);
  await raw('Target.disposeBrowserContext', {browserContextId});
  return r.result.value;
};

let most = 0;
for (const night of nights) {
  for (const width of [1280, 390]) {
    mode = 'cut';
    const cut = await shoot(night, width);
    mode = 'whole';
    const before = await shoot(night, width);
    if (width === 1280) console.log('     fonts ' + night + ' ' + cut.fonts.join(' '));
    if (beyond.includes(night)) check(night + ' at ' + width + ': a character outside the set loads the whole font of its face', cut.fonts.includes('corm-all') && cut.fonts.includes('corm'), cut.fonts);
    else check(night + ' at ' + width + ': the cut page loads only cut files (and Marcellus)', cut.fonts.length > 0 && cut.fonts.every((name) => !name.endsWith('-all')), cut.fonts);
    check(night + ' at ' + width + ': the page before the cut loads only whole files', before.fonts.length > 0 && before.fonts.every((name) => name.endsWith('-all') || name === 'marcellus'), before.fonts);
    for (const part of ['.word', '.phrase']) {
      const seen = await compare(cut.parts[part].png, before.parts[part].png);
      most = Math.max(most, seen.most || 0);
      check(night + ' at ' + width + ' ' + part + ': same box', JSON.stringify(cut.parts[part].box) === JSON.stringify(before.parts[part].box), [cut.parts[part].box, before.parts[part].box]);
      check(night + ' at ' + width + ' ' + part + ': same pixels but for anti-aliasing (' + JSON.stringify(seen) + ')', !seen.size && seen.over <= seen.pixels * SHARE, seen);
      check(night + ' at ' + width + ' ' + part + ': the picture holds letters', seen.ink >= 50, seen);
    }
  }
}
// The control: without the web fonts the same night must look different, or the comparison above could not see a font.
mode = 'cut';
const control = await shoot(nights[0], 1280);
mode = 'none';
const bare = await shoot(nights[0], 1280);
for (const part of ['.word', '.phrase']) {
  const seen = await compare(control.parts[part].png, bare.parts[part].png);
  check(nights[0] + ' ' + part + ': without the web fonts the picture differs (' + JSON.stringify(seen) + ')', !!seen.size || seen.over > seen.pixels * SHARE, seen);
}
console.log('greatest difference of a channel: ' + most + ' of 255; allowed: ' + (SHARE * 100) + '% of pixels beyond ' + NOISE);
console.log(failed ? failed + ' FAILED' : 'all passed');
finish(failed ? 1 : 0);
