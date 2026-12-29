// The bars of a composed page (bar.js, data-bar). The count of a piece in fives ("strokes"): five seconds a stroke, as many rows as the place asks for, and a place that is only read again
// keeps what stands there. bar.js is run whole, in a page made of plain objects.
//   node tests/test_bar_count.mjs
import assert from 'node:assert/strict';
import fs from 'node:fs';
import test from 'node:test';

const BAR = fs.readFileSync(new URL('../src/sound/assets/bar.js', import.meta.url), 'utf8');

const page = (seconds, width, high, marks = {bar: 'strokes', picture: 'photograph'}, shape = '') => {
  const element = (more = {}) => Object.assign({
    dataset: {}, style: {setProperty() {}}, textContent: '', clientWidth: 100, scrollWidth: 100, addEventListener() {}, setAttribute() {}, removeAttribute() {},
    toggleAttribute() {}, getAttribute: () => null, append() {}, getBoundingClientRect: () => ({left: 0, width, top: 0, height: high}), querySelectorAll: () => []}, more);
  const written = [], observers = [], heard = {}, hand = {}, watching = [], frames = [], strokes = Array.from({length: Math.round(seconds / 5)}, () => ({style: {}}));
  const track = element({clientWidth: width, clientHeight: high, querySelectorAll: (name) => name === '.heard' ? strokes : [], addEventListener(name, run) { hand[name] = run; }, setPointerCapture() {}});
  const audio = element({paused: true, currentTime: 0, load() {}, pause() {}, play() { this.paused = false; return Promise.resolve(); }, addEventListener(name, run) { (heard[name] ||= []).push(run); }});
  Object.defineProperty(track, 'innerHTML', {set: (html) => written.push(html)});
  const elements = {'.sound': element(), '.bar': element({dataset: {seconds: String(seconds), shape}}), '.plain': audio, '.track': track, '.time': element(), '.title': element(), '.mark': element({dataset: {name: 'the piece'}})};
  const root = {dataset: {...marks}, style: {setProperty() {}}, classList: {add() {}}};
  const globals = {
    document: {documentElement: root, images: [], readyState: 'loading', fonts: {ready: Promise.resolve()}, querySelector: (name) => elements[name] || null, querySelectorAll: () => [], createElement: () => element(), addEventListener() {}, dispatchEvent() {}},
    window: {addEventListener() {}}, navigator: {}, performance: {now: () => 0}, matchMedia: () => ({matches: false, addEventListener() {}}), requestAnimationFrame: (run) => { frames.push(run); return 0; }, cancelAnimationFrame() {}, setTimeout: () => 0, clearTimeout() {},
    setInterval: () => 0, clearInterval() {}, addEventListener() {}, innerHeight: 800, CustomEvent: class {}, ResizeObserver: class { constructor(run) { this.run = run; } observe() { observers.push(this.run); } }, MutationObserver: class { constructor(run) { watching.push(run); } observe() {} }};
  new Function(...Object.keys(globals), BAR)(...Object.values(globals));
  const again = () => observers.forEach((run) => run());
  const say = (name) => heard[name].forEach((run) => run());
  const change = async () => { await new Promise((done) => setImmediate(done)); watching.forEach((run) => run()); while (frames.length) frames.shift()(); };
  return {root, track, written, again, audio, say, hand, change, drawn: () => strokes.reduce((sum, {style}) => sum + 1 - (style.strokeDashoffset ?? 1), 0)};
};
const count = (html, what) => html.split(what).length - 1;

test('a stroke stands for five seconds, five strokes make a group', () => {
  const {written: [html]} = page(223, 900, 54);
  assert.equal(count(html, 'class="heard"'), 45);
  assert.equal(count(html, '<g>'), 9);
});

test('one row on a wide place, three groups a row on a phone, more groups a row for a long piece', () => {
  for (const [seconds, width, high, rows] of [[223, 900, 54, 1], [223, 310, 116, 3], [400, 310, 116, 4], [600, 310, 116, 4], [12, 310, 116, 1]]) {
    const {track, written: [html]} = page(seconds, width, high);
    assert.equal(track.dataset.rows, rows, `${seconds} s`);
    const places = [...html.matchAll(/M(-?[\d.]+) (-?[\d.]+)/g)];
    assert(places.every(([, x, y]) => x >= 0 && x <= width && y >= 0 && y <= high), `${seconds} s leaves its place`);
  }
});

test('a phone whose address bar comes and goes keeps its strokes, and only the first ones arrive', () => {
  const {root, track, written, again} = page(223, 310, 116);
  assert.equal(count(written[0], 'data-first'), 1);
  again();
  assert.equal(written.length, 1);
  track.clientWidth = 700;
  again();
  assert.equal(written.length, 2);
  assert.equal(count(written[1], 'data-first'), 1);   // letters that came late moved it: nobody has seen it arrive yet
  root.dataset.begun = '';
  track.clientWidth = 310;
  again();
  assert.equal(count(written[2], 'data-first'), 0);
});

test('an arrival comes once, also when the recording fails after the bar has come', async () => {
  const COMPOSED = fs.readFileSync(new URL('../src/sound/assets/composed.js', import.meta.url), 'utf8');
  let watch, watched, left = 0;
  const root = {dataset: {bar: 'strokes', picture: 'photograph'}, style: {}};
  const globals = {
    document: {documentElement: root, currentScript: {dataset: {}}, querySelector: () => null, addEventListener() {}}, matchMedia: () => ({matches: false}),
    // the page watches the recording's end too (data-music); this test is about its arrival
    MutationObserver: class { constructor(run) { this.run = run; } observe(target, {attributeFilter}) { if (attributeFilter[0] === 'data-sound') { watched = [target, attributeFilter]; watch = () => this.run([], this); } } disconnect() { left += 1; } }};
  new Function(...Object.keys(globals), COMPOSED)(...Object.values(globals));
  assert.deepEqual(watched, [root, ['data-sound']]);
  watch();
  assert.equal(root.dataset.begun, undefined);
  root.dataset.sound = 'here';
  watch();
  delete root.dataset.sound;
  assert.deepEqual([root.dataset.begun, left], ['', 1]);
});

test('a count that is complete stands until the piece is played again', () => {
  const {audio, say, drawn, track, again} = page(225, 900, 54);
  assert.equal(drawn(), 0);
  say('play');
  audio.paused = false;
  say('play');
  audio.currentTime = 50;
  say('pause');
  assert.equal(Math.round(drawn()), 10);
  audio.currentTime = 225;
  say('ended');
  assert.equal(audio.currentTime, 0);
  assert.equal(drawn(), 45);
  track.clientWidth = 700;   // a turned phone draws it anew
  again();
  assert.equal(drawn(), 45);
  say('play');
  say('pause');
  assert.equal(drawn(), 0);
});

test('a press in a lower row of strokes is a later place of the piece', () => {
  const {track, hand, audio} = page(240, 300, 90);
  assert.ok(track.dataset.rows > 1);
  const each = 240 / track.dataset.rows;
  for (const row of [0, track.dataset.rows - 1]) {
    hand.pointerdown({button: 0, pointerId: 1, clientX: 150, clientY: (row + .5) * 90 / track.dataset.rows});
    assert.equal(audio.currentTime, (row + .5) * each);
  }
});

test('loudness is one hair every four pixels, longer where the piece is louder', () => {
  const {written: [html]} = page(100, 400, 40, {bar: 'loudness', picture: 'photograph'}, Array.from({length: 100}, (_, i) => i).join(' '));
  assert.deepEqual(['class="base"', 'class="played"'].map((name) => count(html, name)), [1, 1]);
  const hairs = [...html.slice(0, html.indexOf('</svg>')).matchAll(/M[\d.]+ ([\d.]+)V([\d.]+)/g)].map(([, from, to]) => to - from);
  assert.equal(hairs.length, 100);
  assert.ok(hairs[99] > hairs[50] + 5 && hairs[50] > hairs[0] + 5 && hairs[99] < 40, hairs.join(' '));
});

test('the bar of a composed drawing waits until the drawing is laid out, and that of a photograph does not', async () => {
  const drawing = page(100, 400, 40, {bar: 'line', layout: 'composed', picture: 'drawing', in: 'wait'}), photograph = page(100, 400, 40, {bar: 'line', layout: 'composed', picture: 'photograph'});
  await Promise.all([drawing.change(), photograph.change()]);
  assert.deepEqual([drawing.root.dataset.sound, photograph.root.dataset.sound], [undefined, 'here']);
  drawing.root.dataset.in = 'done';
  await drawing.change();
  assert.equal(drawing.root.dataset.sound, 'here');
});
