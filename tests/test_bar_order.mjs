// When the bar comes in on a drawn page: never before the drawing is laid out (data-in="done") or has given the photograph back (data-fallback);
// on any other page as before, when the pictures on the screen are in or after 5 s. And a bar that comes or goes in the middle of the drawing
// never gives the photograph back. bar.js and drawn.js are run whole, in a page made of plain objects.
//   node tests/test_bar_order.mjs
import assert from 'node:assert/strict';
import fs from 'node:fs';
import test from 'node:test';

const read = (name) => fs.readFileSync(new URL('../src/sound/assets/' + name, import.meta.url), 'utf8');
const BAR = read('bar.js'), DRAWN = read('drawn.js');

// A page: the root with its data attributes, elements that take whatever is asked of them, a clock that the test moves, frames and observers that
// run when the test lets them.
const page = (images = []) => {
  const watchers = [], frames = [], timers = [], listeners = {};
  let clock = 0;
  // As a MutationObserver: after the change, once for each change of an attribute that it watches.
  const tell = (name) => { const attribute = 'data-' + name.replace(/[A-Z]/g, (letter) => '-' + letter.toLowerCase()); for (const {names, watch} of watchers) if (!names || names.includes(attribute)) queueMicrotask(watch); };
  const dataset = new Proxy({}, {
    set: (all, name, value) => { all[name] = String(value); tell(name); return true; },
    deleteProperty: (all, name) => { delete all[name]; tell(name); return true; },
  });
  const box = {top: 0, left: 0, right: 100, bottom: 10, width: 100, height: 10};
  const element = (more = {}) => Object.assign({
    dataset: {}, style: {setProperty() {}}, alt: 'The sea', textContent: '', clientWidth: 100, scrollWidth: 100, offsetWidth: 100, offsetHeight: 60,
    addEventListener() {}, setAttribute() {}, removeAttribute() {}, toggleAttribute() {}, getAttribute: () => null, append() {}, prepend() {}, after() {}, remove() {},
    querySelectorAll: () => [], setPointerCapture() {}, getBoundingClientRect: () => box, getContext: () => ({drawImage() {}}),
    cloneNode() { return element(); }, animate: () => ({finished: new Promise(() => {})}),
  }, more);
  const audio = element({paused: true, ended: false, currentTime: 0, readyState: 0, error: null, networkState: 0, NETWORK_LOADING: 2, play: () => Promise.resolve(), pause() {}, load() {}});
  const elements = {'.sound': element(), '.bar': element({dataset: {seconds: '185'}}), '.plain': audio, '.mark': element({dataset: {name: 'the piece'}}), '.track': element(),
    '.time': element(), '.title': element(), '.word': element(), '.phrase': element(), 'figure': element({dataset: {file: 'f', ink: 'i', night: 'n'}}), 'figure img': element(), '#back': element()};
  const root = {dataset, style: {setProperty() {}}, classList: {add() {}}};
  const script = {dataset: {ground: '#111'}};
  const document = {
    documentElement: root, images, readyState: 'loading', activeElement: null, hidden: false, get currentScript() { return script; },
    fonts: Object.assign([], {ready: Promise.resolve(), addEventListener() {}}),
    querySelector: (selector) => elements[selector] || null, querySelectorAll: () => [], createElement: () => element(),
    createRange: () => ({selectNodeContents() {}, getClientRects: () => [box], getBoundingClientRect: () => box}),
    addEventListener: (type, listener) => { (listeners[type] ||= []).push(listener); }, dispatchEvent() {},
  };
  const style = {getPropertyValue: (name) => ({'--drawn': '1', '--size': '1', '--wide': '0'})[name] || '', colorScheme: 'dark', fontFamily: 'Face', fontStyle: 'normal', fontSize: '40px'};
  const globals = {
    document, window: {addEventListener() {}}, performance: {now: () => clock}, matchMedia: () => ({matches: false, addEventListener() {}}), getComputedStyle: () => style,
    requestAnimationFrame: (step) => frames.push(step), cancelAnimationFrame() {}, setTimeout: (run, ms = 0) => timers.push({run, at: clock + ms}), clearTimeout() {},
    setInterval: () => 0, clearInterval() {}, addEventListener() {}, dispatchEvent() {}, innerHeight: 800, innerWidth: 1200,
    CustomEvent: class { constructor(type, init) { this.type = type; this.detail = init && init.detail; } }, Event: class { constructor(type) { this.type = type; } },
    ResizeObserver: class { observe() {} }, MutationObserver: class { constructor(watch) { this.watch = watch; } observe(target, {attributeFilter} = {}) { watchers.push({names: attributeFilter, watch: () => this.watch([])}); } },
  };
  const run = (source, more = {}) => { const all = {...globals, ...more}; new Function(...Object.keys(all), source)(...Object.values(all)); };
  // Lets the page go on: promises, then frames, then the timers that are due, until nothing is left before ms from now.
  const pass = async (ms = 0) => {
    const end = clock + ms;
    for (let round = 0; round < 200; round++) {
      await new Promise((done) => setImmediate(done));
      if (frames.length) { clock += 16; for (const step of frames.splice(0)) step(clock); continue; }
      timers.sort((a, b) => a.at - b.at);
      if (timers.length && timers[0].at <= end) { const next = timers.shift(); clock = Math.max(clock, next.at); next.run(); continue; }
      clock = Math.max(clock, end);
      return;
    }
  };
  const ready = () => { for (const listener of listeners.DOMContentLoaded || []) listener(); };
  return {root, dataset, run, pass, ready, audio};
};

test('on a drawn page the bar waits for the drawing: not when the pictures are in, not at 5 s, but once the drawing is laid out', async () => {
  const at = page();
  Object.assign(at.dataset, {layout: 'drawn', in: 'cut'});
  at.run(BAR);
  await at.pass(6000);
  assert.notEqual(at.dataset.sound, 'here', 'the bar came in while the drawing was still being cut');
  at.dataset.in = 'done';
  await at.pass();
  assert.equal(at.dataset.sound, 'here');
});

test('on a drawn page the bar does not wait for the photograph that the drawing stands in for (it is never asked for)', async () => {
  const photograph = {complete: false, getBoundingClientRect: () => ({top: 0}), closest: (selector) => selector === 'figure' ? {} : null, addEventListener() {}};
  const at = page([photograph]);
  Object.assign(at.dataset, {layout: 'drawn', in: 'done'});
  at.run(BAR);
  await at.pass(100);
  assert.equal(at.dataset.sound, 'here', 'the bar waited for the photograph');
});

test('on a drawn page that gives the photograph back, the bar comes in then', async () => {
  const at = page();
  Object.assign(at.dataset, {layout: 'drawn', in: 'wait'});
  at.run(BAR);
  await at.pass(6000);
  assert.notEqual(at.dataset.sound, 'here');
  // What back() in drawn.js does.
  delete at.dataset.layout;
  delete at.dataset.in;
  Object.assign(at.dataset, {picture: 'photograph', fallback: 'late'});
  await at.pass();
  assert.equal(at.dataset.sound, 'here');
});

test('on a page that is not drawn the bar comes in as before, when the pictures are in', async () => {
  for (const layout of [undefined, 'whole', 'note']) {
    const at = page();
    if (layout) at.dataset.layout = layout;
    at.run(BAR);
    await at.pass();
    assert.equal(at.dataset.sound, 'here', 'layout ' + layout);
  }
});

test('on a drawn page whose drawing is laid out already, the bar comes in with the pictures', async () => {
  const at = page();
  Object.assign(at.dataset, {layout: 'drawn', in: 'done'});
  at.run(BAR);
  await at.pass();
  assert.equal(at.dataset.sound, 'here');
});

// drawn.js with an engraving whose plate is cut when the test says so.
const drawing = async () => {
  const at = page();
  const calls = {layout: 0}, cut = {};
  const made = {layout: async () => { calls.layout++; return made; }, arrive: () => new Promise((done) => { cut.done = () => done(made); }), colour() {}};
  at.run(DRAWN, {window: {addEventListener() {}, engraving: async () => made}});
  at.ready();
  await at.pass();
  return {at, calls, cut};
};

test('a bar that comes in while the plate is being cut (between measure and arrive) does not give the photograph back or lay the drawing out', async () => {
  const {at, calls, cut} = await drawing();
  assert.ok(['cut', 'late'].includes(at.dataset.in), 'the plate is being cut: ' + at.dataset.in);
  at.dataset.sound = 'here';
  await at.pass();
  assert.equal(calls.layout, 0, 'laid out while the plate was being cut');
  assert.equal(at.dataset.picture, undefined);
  assert.equal(at.dataset.fallback, undefined);
  cut.done();
  await at.pass();
  assert.equal(at.dataset.in, 'done');
  assert.equal(at.dataset.layout, 'drawn');
  assert.notEqual(at.dataset.room, 'wait', 'the bar stays hidden after the drawing is laid out');
  assert.equal(at.dataset.fallback, undefined);
});

test('a bar that goes (the recording answered with an error) while the plate is being cut does not give the photograph back or lay the drawing out', async () => {
  const {at, calls, cut} = await drawing();
  at.dataset.sound = 'here';
  await at.pass();
  // What gone() in bar.js does.
  delete at.dataset.sound;
  at.dataset.music = 'gone';
  await at.pass();
  assert.equal(calls.layout, 0, 'laid out while the plate was being cut');
  assert.equal(at.dataset.fallback, undefined);
  cut.done();
  await at.pass();
  assert.equal(at.dataset.in, 'done');
  assert.equal(at.dataset.layout, 'drawn');
  assert.notEqual(at.dataset.room, 'wait');
  assert.equal(at.dataset.fallback, undefined);
});
