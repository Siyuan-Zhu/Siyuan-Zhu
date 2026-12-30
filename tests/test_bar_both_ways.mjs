// The bar's outputs follow the music both ways: bar.js runs in node under a small stand-in for the page, and every output that belongs to a place of the piece
// must be the same whether the reader came to the place by playing on, by moving forward, or by moving back from further on. Playing and paused, with and
// without reduced motion, on bars 1, 2 and 3; and after the end and a new press the page is back where a first press puts it.
//   node tests/test_bar_both_ways.mjs [BAR.JS]
// No browser: the clock, the frames and the recording are this file's own.
import fs from 'node:fs';

const source = fs.readFileSync(process.argv[2] || new URL('../src/sound/assets/bar.js', import.meta.url), 'utf8');
const TOTAL = 60, WIDTH = 600, SHAPE = Array.from({length: 120}, (_, i) => Math.round(20 + 60 * Math.abs(Math.sin(i / 9))));
const flush = () => new Promise((done) => setImmediate(done));

class Node {
  constructor(name) { Object.assign(this, {name, dataset: {}, attributes: {}, listeners: {}, textContent: '', innerHTML: '', clientWidth: WIDTH, scrollWidth: 0}); this.props = {};
    this.style = {setProperty: (key, value) => { this.props[key] = String(value); }, getPropertyValue: (key) => this.props[key] ?? ''};
    this.classList = {set: new Set(), add: (name) => this.classList.set.add(name)}; }
  addEventListener(type, use) { (this.listeners[type] ||= []).push(use); }
  dispatchEvent(event) { for (const use of this.listeners[event.type] || []) use(event); return true; }
  fire(type, more = {}) { return this.dispatchEvent({type, target: this, preventDefault() {}, ...more}); }
  setAttribute(key, value) { this.attributes[key] = String(value); }
  getAttribute(key) { return this.attributes[key] ?? null; }
  removeAttribute(key) { delete this.attributes[key]; }
  toggleAttribute(key, on) { if (on) this.attributes[key] = ''; else delete this.attributes[key]; }
  append() {}
  setPointerCapture() {}
  getBoundingClientRect() { return {left: 0, top: 0, width: WIDTH, height: 44}; }
}

/* One page: bar.js on a fresh stand-in. Its clock moves only when the case moves it (go), in frames of 16 ms. */
const page = async ({bar, calm}) => {
  let clock = 0, frames = [], timers = [], next = 1, events = [];
  const root = new Node('html'), doc = new Node('document'), win = new Node('window');
  Object.assign(root.dataset, {bar: String(bar), state: 'ready', layout: 'photograph'});
  const parts = Object.fromEntries(['.sound', '.bar', '.plain', '.mark', '.track', '.time', '.title'].map((name) => [name, new Node(name)]));
  const barNode = parts['.bar'], audio = parts['.plain'], mark = parts['.mark'], track = parts['.track'];
  Object.assign(barNode.dataset, {seconds: String(TOTAL), shape: SHAPE.join(' '), state: 'ready'});
  mark.dataset.name = 'the piece';
  const metas = ['#fcefee', '#170d0c'].map((rest, i) => Object.assign(new Node('meta'), {content: rest, dataset: {play: ['#e9dedc', '#0a0403'][i]}}));
  // The recording: events come a moment after what caused them, as in a browser.
  let at = 0;
  Object.assign(audio, {paused: true, ended: false, error: null, readyState: 4, networkState: 1, NETWORK_LOADING: 2, duration: TOTAL,
    play() { this.paused = false; this.ended = false; events.push('play', 'playing'); return Promise.resolve(); },
    pause() { if (!this.paused) { this.paused = true; events.push('pause'); } }, load() {}});
  Object.defineProperty(audio, 'currentTime', {get: () => at, set: (value) => { at = Math.max(0, Math.min(TOTAL, value)); if (at < TOTAL) audio.ended = false; events.push('timeupdate', 'seeked'); }});
  Object.assign(doc, {documentElement: root, images: [], fonts: {ready: Promise.resolve()}, activeElement: null, readyState: 'complete', hidden: false,
    querySelector: (name) => parts[name] || null, querySelectorAll: (name) => name === 'meta[name=theme-color]' ? metas : [], createElement: (name) => new Node(name)});
  const media = {matches: calm, addEventListener() {}};
  const later = (use, ms, every) => { timers.push({id: next, due: clock + ms, use, every}); return next++; };
  const drop = (id) => { timers = timers.filter((timer) => timer.id !== id); };
  const names = {document: doc, window: win, performance: {now: () => clock}, matchMedia: () => media, CustomEvent: class { constructor(type, {detail} = {}) { this.type = type; this.detail = detail; } },
    requestAnimationFrame: (use) => { frames.push({id: next, use}); return next++; }, cancelAnimationFrame: (id) => { frames = frames.filter((frame) => frame.id !== id); },
    setTimeout: (use, ms = 0) => later(use, ms), setInterval: (use, ms) => later(use, ms, ms), clearTimeout: drop, clearInterval: drop,
    addEventListener: (...all) => win.addEventListener(...all), innerHeight: 900, ResizeObserver: class { observe() {} }};
  new Function(...Object.keys(names), source)(...Object.values(names));
  const reached = [];
  doc.addEventListener('reach', ({detail}) => reached.push(detail.reach));
  let sinceUpdate = 0;
  const tick = async (ms = 16) => {
    await flush();
    for (const type of events.splice(0)) audio.fire(type);
    if (!audio.paused && !audio.ended) {
      at = Math.min(TOTAL, at + ms / 1000);
      sinceUpdate += ms;
      if (sinceUpdate >= 250) { sinceUpdate = 0; audio.fire('timeupdate'); }
      if (at >= TOTAL) { audio.ended = true; audio.paused = true; audio.fire('timeupdate'); audio.fire('pause'); audio.fire('ended'); }
    }
    clock += ms;
    for (const frame of frames.splice(0)) frame.use(clock);
    for (const timer of timers.filter((each) => each.due <= clock)) { if (timer.every) timer.due += timer.every; else drop(timer.id); timer.use(); }
    for (const type of events.splice(0)) audio.fire(type);
  };
  const go = async (ms) => { for (let spent = 0; spent < ms; spent += 16) await tick(); };
  const p = {audio, reached,
    go, press: async () => { mark.fire('click'); await go(48); },
    // Play on until the piece is at this second, in frames of 100 ms (a busy phone), then one of 16 ms.
    playTo: async (second) => { for (let i = 0; i < 1e5 && at < second - .1; i++) await tick(100); for (let i = 0; i < 100 && at < second; i++) await tick(); await go(16); },
    // The reader's mouse on the slider: pressed and let go at this second.
    slide: async (second) => { const clientX = second / TOTAL * WIDTH; track.fire('pointerdown', {button: 0, clientX, pointerType: 'mouse', pointerId: 1}); track.fire('pointerup', {button: 0, clientX, pointerId: 1}); await go(32); },
    // The reader's hand on the slider, step by step, and what the browser would do of itself meanwhile: select the page's text, or drag what is selected.
    hand: (type, second, pointerType = 'mouse') => track.fire(type, {button: 0, clientX: second / TOTAL * WIDTH, pointerType, pointerId: 1}),
    lets: (type) => { let may = true; doc.fire(type, {preventDefault() { may = false; }}); return may; },
    // A move that the bar does not make itself (a media key, the lock screen): the browser sets the time and tells the page.
    jump: async (second) => { audio.currentTime = second; await go(32); },
    key: async (key) => { barNode.fire('keydown', {key, target: track}); await go(32); },
    read: () => ({at: +at.toFixed(3), p: +(track.props['--p'] ?? 0), lv: root.props['--lv'] === undefined ? null : +root.props['--lv'], reach: +(root.props['--reach'] ?? 0),
      time: parts['.time'].textContent, now: track.getAttribute('aria-valuenow'), text: track.getAttribute('aria-valuetext'), state: root.dataset.state, bar: barNode.dataset.state,
      theme: metas.map((meta) => meta.content).join(' '), label: mark.getAttribute('aria-label'), wait: 'data-wait' in barNode.attributes})};
  await go(32);
  return p;
};

let failed = 0;
const check = (name, ok, got) => { console.log((ok ? 'ok   ' : 'FAIL ') + name + (ok ? '' : '  got ' + JSON.stringify(got))); if (!ok) failed++; };
// The outputs that belong to the place of the piece, and how near two readings must be.
const NUMBERS = {p: .01, lv: .02, reach: .01}, WORDS = ['time', 'now', 'text', 'state', 'bar', 'theme', 'label', 'wait'];
const differ = (a, b, skip = []) => [...Object.entries(NUMBERS).filter(([key, most]) => !skip.includes(key) && !(Math.abs((a[key] ?? -1) - (b[key] ?? -1)) <= most)).map(([key]) => key),
  ...WORDS.filter((key) => !skip.includes(key) && a[key] !== b[key])];
const same = (name, a, b, skip) => { const off = differ(a, b, skip); check(name + (off.length ? ' (' + off.join(', ') + ' differ)' : ''), !off.length, {a, b}); };

const X = [6, 30], Y = 54;
for (const bar of [1, 2, 3]) for (const calm of [false, true]) {
  const kind = 'bar ' + bar + (calm ? ', less motion' : '');
  for (const x of X) {
    const where = x / TOTAL * 100 + ' %';
    // Playing: on from the start, a move forward, a move back from 90 %.
    const on = await page({bar, calm}); await on.press(); await on.playTo(x);
    const forward = await page({bar, calm}); await forward.press(); await forward.go(500); await forward.slide(x);
    const back = await page({bar, calm}); await back.press(); await back.go(500); await back.slide(Y); await back.go(1000); await back.slide(x);
    const played = on.read();
    same(kind + ', playing at ' + where + ': moved forward = played on', forward.read(), played);
    same(kind + ', playing at ' + where + ': moved back from 90 % = played on', back.read(), played);
    // Paused: played on and paused, paused and moved forward, paused at 90 % and moved back.
    await on.press();
    const stopped = await page({bar, calm}); await stopped.press(); await stopped.go(500); await stopped.press(); await stopped.jump(x);
    const stoppedBack = await page({bar, calm}); await stoppedBack.press(); await stoppedBack.slide(Y); await stoppedBack.go(500); await stoppedBack.press(); await stoppedBack.jump(x);
    const paused = on.read();
    same(kind + ', paused at ' + where + ': moved forward = played on', stopped.read(), paused);
    same(kind + ', paused at ' + where + ': moved back from 90 % = played on', stoppedBack.read(), paused);
    // The reader's own keys back: from 90 %, Home and then the right arrow to the place (5 s a step).
    if (x % 5 === 0) {
      const keys = await page({bar, calm}); await keys.press(); await keys.slide(Y); await keys.go(500); await keys.press(); await keys.key('Home');
      for (let s = 0; s < x; s += 5) await keys.key('ArrowRight');
      same(kind + ', paused at ' + where + ': back by the keys = played on', keys.read(), paused);
    }
  }
  // The end and a new press: the bar is as it was before the first press, and a press plays from the start as the first press did.
  const first = await page({bar, calm}), before = first.read(); await first.press(); await first.go(1000);
  const again = await page({bar, calm}); await again.press(); await again.slide(Y); await again.playTo(TOTAL); await again.go(200);
  const ended = again.read();
  // The picture may stay whole until the next press (PR 237): the place is checked after that press.
  same(kind + ', after the end: the bar is as before the first press', ended, before, ['reach']);
  await again.press(); await again.go(1000 - 48);
  same(kind + ', after the end and a new press: as after a first press', again.read(), first.read());
  check(kind + ', after the end and a new press: the picture follows from the start again', again.reached.at(-1) < .05, again.reached.slice(-4));
}
// While a hand holds the line, the page's text is neither selected nor dragged: the browser would take the hand from the line. Before and after it the text is the reader's.
for (const [kind, end] of [['mouse', 'pointerup'], ['touch', 'pointerup'], ['mouse', 'pointercancel'], ['mouse', 'lostpointercapture']]) {
  const one = await page({bar: 2, calm: false}), may = () => ['selectstart', 'dragstart'].map(one.lets).join(' ');
  await one.press(); await one.go(500);
  check(kind + ': the text can be selected and dragged before the line is touched', may() === 'true true', may());
  one.hand('pointerdown', 10, kind); one.hand('pointermove', 20, kind);
  check(kind + ': not while the line is held', may() === 'false false', may());
  one.hand('pointermove', 40, kind); await one.go(32);
  check(kind + ': the held line follows the hand', Math.abs(one.read().at - 40) < .2, one.read().at);
  one.hand(end, 40, kind); await one.go(32);
  check(kind + ': and again after ' + end, may() === 'true true', may());
}

console.log(failed ? 'FAILED ' + failed : 'ALL OK');
process.exit(failed ? 1 : 0);
