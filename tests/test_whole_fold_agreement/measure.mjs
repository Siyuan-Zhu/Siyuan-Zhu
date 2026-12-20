// Where the word and the sentence stand on the first screen of the whole-photograph page, in headless Chrome. Nothing leaves 127.0.0.1.
//   python -m tests.test_whole_fold_agreement.make_site FOLDER
//   node tests/test_whole_fold_agreement/measure.mjs FOLDER
//   python -m tests.test_whole_fold_agreement.compare FOLDER
// For every night at every window of fold.WINDOWS it writes FOLDER/measured.json: the baselines of the word's and the sentence's last lines,
// in px from the top of the window. Chrome is found at CHROME or at the usual place on a Mac; without it the check says SKIP and ends with 0,
// but on CI it fails. Its profile is deleted at the end.
import fs from 'node:fs';
import http from 'node:http';
import os from 'node:os';
import path from 'node:path';
import {spawn} from 'node:child_process';

const folder = process.argv[2], chrome = process.env.CHROME || '/Applications/Google Chrome.app/Contents/MacOS/Google Chrome';
if (!folder) { console.error('usage: node measure.mjs FOLDER'); process.exit(2); }
if (!fs.existsSync(chrome)) { console.log((process.env.CI ? 'FAIL' : 'SKIP') + ': no Chrome at ' + chrome); process.exit(process.env.CI ? 1 : 0); }
const wait = (ms) => new Promise((done) => setTimeout(done, ms));
const site = path.join(folder, 'site'), records = JSON.parse(fs.readFileSync(path.join(folder, 'records.json'), 'utf8'));
const windows = JSON.parse(fs.readFileSync(path.join(folder, 'windows.json'), 'utf8'));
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

const profile = fs.mkdtempSync(path.join(process.env.TMPDIR || os.tmpdir(), 'fold-measure-'));
const child = spawn(chrome, ['--headless=new', '--mute-audio', '--remote-debugging-port=0', '--user-data-dir=' + profile, '--no-first-run', '--disable-background-networking',
  '--hide-scrollbars', '--host-resolver-rules=MAP * ~NOTFOUND, EXCLUDE 127.0.0.1', 'about:blank'], {stdio: 'ignore'});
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

// The baseline of an element's last line: a box of no size at its end stands on that baseline.
const measure = `(async () => {
  await document.fonts.ready;
  const img = document.querySelector('figure img');
  for (let i = 0; i < 100 && !(img.complete && img.naturalWidth); i++) await new Promise((done) => setTimeout(done, 50));
  await new Promise((done) => setTimeout(done, 200));
  const base = (one) => { const probe = document.createElement('span'); probe.style.cssText = 'display:inline-block;width:0;height:0;vertical-align:baseline';
    one.append(probe); const y = probe.getBoundingClientRect().bottom; probe.remove(); return y; };
  const phrase = document.querySelector('.phrase'), word = document.querySelector('.word'), root = document.documentElement.dataset;
  const lines = new Set([...phrase.getClientRects()].length ? (() => { const r = document.createRange(); r.selectNodeContents(phrase); return [...r.getClientRects()].map((one) => Math.round(one.bottom)); })() : []).size;
  return {vh: innerHeight, space: root.space, place: root.place, side: root.side, word: base(word), phrase: base(phrase), lines,
    figure: document.querySelector('figure').getBoundingClientRect().bottom, measure: phrase.getBoundingClientRect().width, sound: document.querySelector('.sound')?.getBoundingClientRect().width || 0, texts: (() => { const r = document.createRange(), out = []; const walk = document.createTreeWalker(phrase, NodeFilter.SHOW_TEXT); let n; while ((n = walk.nextNode())) for (let i = 0; i < n.length; i++) { r.setStart(n, i); r.setEnd(n, i + 1); const b = Math.round(r.getBoundingClientRect().bottom); if (!out.length || out[out.length - 1][0] !== b) out.push([b, '']); out[out.length - 1][1] += n.data[i]; } return out.map((one) => one[1]); })(), word_px: parseFloat(getComputedStyle(word).fontSize), phrase_px: parseFloat(getComputedStyle(phrase).fontSize)};
})()`;

const rows = [];
for (const record of records.filter((one) => one.label.includes(process.env.ONLY || ''))) for (const [width, height] of windows) {
  await send('Emulation.setDeviceMetricsOverride', {width, height, deviceScaleFactor: 1, mobile: width < 600});
  await send('Emulation.setEmulatedMedia', {features: [{name: 'prefers-reduced-motion', value: 'reduce'}]});
  await send('Page.navigate', {url: origin + '/' + record.date + '/'});
  for (let i = 0; i < 300 && (await ask('document.readyState')) !== 'complete'; i++) await wait(50);
  const m = await ask(measure);
  if (m.error || m.space !== 'whole') { console.log('FAIL ' + record.label + ' ' + width + 'x' + height + ': ' + JSON.stringify(m)); finish(1); }
  rows.push({date: record.date, label: record.label, width, height, ...m});
}
fs.writeFileSync(path.join(folder, 'measured.json'), JSON.stringify(rows, null, 1));
console.log('ok ' + rows.length + ' pages');
finish(0);
