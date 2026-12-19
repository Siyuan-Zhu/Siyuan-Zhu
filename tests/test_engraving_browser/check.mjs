// A local check of engraving.js in headless Chrome. Nothing leaves 127.0.0.1.
//   python -m tests.test_engraving_browser.make_night FOLDER
//   node tests/test_engraving_browser/check.mjs FOLDER [NIGHT]
// It draws one night, checks the canvas for ink and for colour, checks that a screen reader gets nothing from the canvas, and
// feeds the script a cut, damaged, unsealed, foreign, older and newer file, a wrong shape with a right checksum, an ink picture the
// browser cannot read, a missing file, a missing night and a canvas without a 2d context. Each must be refused with its reason.
// Chrome is found at CHROME or at the usual place on a Mac; without it the check says SKIP and ends with 0. Its profile is deleted at the end.
import fs from 'node:fs';
import http from 'node:http';
import os from 'node:os';
import path from 'node:path';
import zlib from 'node:zlib';
import {spawn} from 'node:child_process';

const here = path.dirname(new URL(import.meta.url).pathname), [folder, night = '2000-01-01'] = process.argv.slice(2);
const chrome = process.env.CHROME || '/Applications/Google Chrome.app/Contents/MacOS/Google Chrome';
if (!folder) { console.error('usage: node check.mjs FOLDER [NIGHT]'); process.exit(2) }
if (!fs.existsSync(chrome)) { console.log('SKIP: no Chrome at ' + chrome); process.exit(0) }
const wait = ms => new Promise(r => setTimeout(r, ms));
const bin = fs.readFileSync(path.join(folder, night + '.bin')), ink = fs.readFileSync(path.join(folder, night + '-ink.webp'));
const script = fs.readFileSync(path.join(here, '../../src/sound/assets/engraving.js'));

/* The files as they are served: the good pair and the ways a file goes wrong. */
const sealed = (body, inkBytes = ink) => { const f = Buffer.concat([bin.subarray(0, 40), body]); f.writeUInt32LE(f.length, 8); f.writeUInt32LE(zlib.crc32(body), 12); f.writeUInt32LE(inkBytes.length, 16); f.writeUInt32LE(zlib.crc32(inkBytes), 20); return f };
const flipped = (b, at) => { const c = Buffer.from(b); c[at] ^= 0xff; return c };
const patched = (b, at, text) => { const c = Buffer.from(b); c.fill(0, at, at + 16); c.write(text, at); return c };
const wrongShape = Buffer.from(bin.subarray(40)); wrongShape.writeUInt32LE(0x7fffffff, 0);
const files = {
  good: bin, 'good-ink': ink, cut: bin.subarray(0, bin.length - 100), 'cut-ink': ink.subarray(0, ink.length - 10), unsealed: bin.subarray(40),
  older: patched(bin, 0, 'DRAWN0'), newer: patched(bin, 0, 'DRAWN2'), foreign: patched(bin, 24, 'another-night'),
  damaged: flipped(bin, bin.length - 5), 'damaged-ink': flipped(ink, ink.length >> 1), shape: sealed(wrongShape),
  'not-a-picture': sealed(bin.subarray(40), Buffer.from('this is not a picture')), 'not-a-picture-ink': Buffer.from('this is not a picture')};
const page = '<!doctype html><meta charset=utf-8><style>body{margin:0}canvas{display:block;width:1350px;height:900px;background-color:#100d0b;color:#eef2f6}</style><body><script src=/engraving.js></script>';
const server = http.createServer((q, s) => {
  const f = files[q.url.slice(3)]; if (q.url === '/') { s.setHeader('content-type', 'text/html'); return s.end(page) }
  if (q.url === '/engraving.js') { s.setHeader('content-type', 'text/javascript'); return s.end(script) }
  if (q.url.startsWith('/f/') && f) return s.end(f); s.statusCode = 404; s.end('no') });
await new Promise(r => server.listen(0, '127.0.0.1', r)); const origin = 'http://127.0.0.1:' + server.address().port;

const profile = fs.mkdtempSync(path.join(process.env.TMPDIR || os.tmpdir(), 'engraving-check-')), child = spawn(chrome, ['--headless=new', '--remote-debugging-port=0', '--user-data-dir=' + profile, '--no-first-run',
  '--no-default-browser-check', '--disable-background-networking', '--disable-component-update', '--disable-sync', '--hide-scrollbars', '--window-size=1440,1000', '--host-resolver-rules=MAP * ~NOTFOUND, EXCLUDE 127.0.0.1', 'about:blank'], {stdio: 'ignore'});
const finish = code => { try { child.kill('SIGKILL') } catch {} try { server.close() } catch {} try { fs.rmSync(profile, {recursive: true, force: true, maxRetries: 8, retryDelay: 150}) } catch {} process.exit(code) };
setTimeout(() => { console.log('FAIL: took more than 240 s'); finish(1) }, 240000);
let port; for (let i = 0; i < 150 && !port; i++) { await wait(100); try { port = fs.readFileSync(path.join(profile, 'DevToolsActivePort'), 'utf8').split('\n')[0] } catch {} }
const ws = new WebSocket((await (await fetch('http://127.0.0.1:' + port + '/json/version')).json()).webSocketDebuggerUrl); await new Promise(r => ws.onopen = r);
let id = 0; const open = new Map(); ws.onmessage = m => { const d = JSON.parse(m.data); if (d.id) { const p = open.get(d.id); open.delete(d.id); p(d.result || d.error) } };
const raw = (method, params = {}, sessionId) => new Promise(a => { open.set(++id, a); ws.send(JSON.stringify({id, method, params, sessionId})) });
const target = (await raw('Target.createTarget', {url: 'about:blank'})).targetId, session = (await raw('Target.attachToTarget', {targetId: target, flatten: true})).sessionId, send = (m, p) => raw(m, p, session);
await send('Emulation.setDeviceMetricsOverride', {width: 1440, height: 1000, deviceScaleFactor: 1, mobile: false}); await send('Page.navigate', {url: origin + '/'}); await wait(800);
const evaluate = async x => { const r = await send('Runtime.evaluate', {expression: x, returnByValue: true, awaitPromise: true}); return r.exceptionDetails ? 'EXCEPTION ' + JSON.stringify(r.exceptionDetails).slice(0, 300) : r.result.value };

let failed = 0; const check = (name, ok, got) => { console.log((ok ? 'ok   ' : 'FAIL ') + name + (ok ? '' : '  got ' + JSON.stringify(got))); if (!ok) failed++ };
const attempt = (file, inkFile, options = '') => evaluate('(async()=>{const c=document.createElement("canvas");c.id="try";c.setAttribute("role","img");c.setAttribute("aria-label","a drawing");document.body.append(c);' + (options.includes('nocontext') ? 'c.getContext=()=>null;' : '') + 'try{await engraving(c,{file:"/f/' + file + '",ink:"/f/' + inkFile + '",night:' + (options.includes('nonight') ? 'undefined' : JSON.stringify(night)) + '});return "drawn"}catch(e){return String(e.message)}finally{c.remove()}})()');

/* The good night: ink, then colour, and nothing for a screen reader. */
const stats = 'const px=(c)=>{const d=c.getContext("2d").getImageData(0,0,c.width,c.height).data;let ink=0,col=0;for(let i=0;i<d.length;i+=4){if(Math.abs(d[i]-16)+Math.abs(d[i+1]-13)+Math.abs(d[i+2]-11)>60)ink++;if(Math.max(d[i],d[i+1],d[i+2])-Math.min(d[i],d[i+1],d[i+2])>40)col++}return{ink:ink/(d.length/4),colour:col/(d.length/4)}};';
const good = JSON.parse(await evaluate('(async()=>{' + stats + 'const c=document.createElement("canvas");c.id="good";c.setAttribute("role","img");c.setAttribute("aria-label","a drawing");document.body.append(c);const e=await engraving(c,{file:"/f/good",ink:"/f/good-ink",night:' + JSON.stringify(night) + '});const t=performance.now();await e.arrive(600);const arrival=performance.now()-t;const rest=px(c);e.colour(.5);const half=px(c);e.colour(1);const full=px(c);e.colour(0);const back=px(c);return JSON.stringify({strokes:e.strokes,arrival,rest,half,full,back,hidden:c.getAttribute("aria-hidden"),role:c.getAttribute("role"),label:c.getAttribute("aria-label")})})()'));
check('the night is drawn', good.strokes > 100, good.strokes);
check('at rest it is ink on the ground', good.rest.ink > .1 && good.rest.ink < .6 && good.rest.colour < .01, good.rest);
check('in full it has colour', good.full.colour > .02, good.full);
check('half way it has some of it, as one area', good.half.colour > good.rest.colour && good.half.colour < good.full.colour, good.half);
check('back at nothing it is ink again', good.back.colour < .01, good.back);
check('it arrives in about the time given', good.arrival > 400 && good.arrival < 4000, good.arrival);
check('the canvas is hidden from a screen reader', good.hidden === 'true' && good.role === null && good.label === null, good);
await send('Accessibility.enable'); const doc = await send('DOM.getDocument', {depth: 0}), node = await send('DOM.querySelector', {nodeId: doc.root.nodeId, selector: '#good'}), described = await send('DOM.describeNode', {nodeId: node.nodeId});
const tree = (await send('Accessibility.getFullAXTree')).nodes, seen = tree.filter(n => n.backendDOMNodeId === described.node.backendNodeId && !n.ignored);
check('the accessibility tree has no node for the canvas', seen.length === 0 && !tree.some(n => !n.ignored && ['image', 'img', 'canvas'].includes(n.role?.value)), seen.map(n => n.role?.value));

/* The refusals. */
const refused = {
  'a cut file': ['cut', 'good-ink', 'cut file'], 'a cut ink picture': ['good', 'cut-ink', 'cut file'], 'a file that is not sealed': ['unsealed', 'good-ink', 'not sealed'],
  'an older version': ['older', 'good-ink', 'older version'], 'a newer version': ['newer', 'good-ink', 'newer version'], 'a file of another night': ['foreign', 'good-ink', 'foreign file'],
  'a damaged file': ['damaged', 'good-ink', 'damaged file'], 'a damaged ink picture': ['good', 'damaged-ink', 'damaged file'],
  'a wrong shape with a right checksum': ['shape', 'good-ink', 'damaged file'], 'an ink picture the browser cannot read': ['not-a-picture', 'not-a-picture-ink', 'unreadable ink picture'],
  'a missing file': ['gone', 'good-ink', 'missing']};
for (const [name, [file, inkFile, reason]] of Object.entries(refused)) { const got = await attempt(file, inkFile); check(name + ' is refused: ' + reason, got.startsWith(reason), got) }
check('a missing night is refused', (await attempt('good', 'good-ink', 'nonight')) === 'no night');
check('a canvas without a 2d context is refused', (await attempt('good', 'good-ink', 'nocontext')) === 'no canvas');
check('a refused canvas is hidden from a screen reader too', await evaluate('(async()=>{const c=document.createElement("canvas");c.setAttribute("aria-label","x");try{await engraving(c,{file:"/f/cut",ink:"/f/good-ink",night:' + JSON.stringify(night) + '})}catch{}return c.getAttribute("aria-hidden")+"/"+c.getAttribute("aria-label")})()') === 'true/null', null);
console.log(failed ? 'FAILED ' + failed : 'ALL OK'); finish(failed ? 1 : 0);
