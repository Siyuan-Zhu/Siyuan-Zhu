// What a hand does on the picture beyond the plain press (touch.js): how far the dark has drawn back (--open), how far the light has come in (--come), and whether the word says what it means.
// touch.js is run whole, in a page made of plain objects.
//   node tests/test_touch.mjs
import assert from 'node:assert/strict';
import fs from 'node:fs';
import test from 'node:test';

const TOUCH = fs.readFileSync(new URL('../src/sound/assets/touch.js', import.meta.url), 'utf8');

const page = (touch, moves = 'light') => {
  const element = () => ({heard: {}, attributes: {}, style: {}, addEventListener(name, run) { (this.heard[name] ||= []).push(run); }, setAttribute(name, value) { this.attributes[name] = value; },
    setPointerCapture() {}, matches: () => true, after(one) { page.button = one; }});
  let now = 0, waits = [];
  const values = {}, heard = {}, figure = element();
  const root = {dataset: {touch, moves}, style: {setProperty(name, value) { values[name] = value; }}, toggleAttribute(name, on) { const key = name.replace('data-', ''); if (on) this.dataset[key] = ''; else delete this.dataset[key]; }};
  const globals = {
    document: {documentElement: root, querySelector: () => figure, createElement: element, addEventListener(name, run) { (heard[name] ||= []).push(run); },
      querySelectorAll: () => [{getBoundingClientRect: () => ({left: 200, right: 800, top: 700, bottom: 760})}]},
    setTimeout: (run, ms) => { const one = {run, at: now + ms}; waits.push(one); return one; }, clearTimeout: (one) => { waits = waits.filter((each) => each !== one); }};
  new Function(...Object.keys(globals), TOUCH)(...Object.values(globals));
  heard.DOMContentLoaded.forEach((run) => run());
  const tick = (ms) => { const end = now + ms; for (;;) { const [next] = waits.filter((one) => one.at <= end).sort((a, b) => a.at - b.at); if (!next) break; waits = waits.filter((one) => one !== next); now = next.at; next.run(); } now = end; };
  const {button} = page, say = (name, more = {}) => button.heard[name].forEach((run) => run({timeStamp: now, pointerType: 'touch', pointerId: 1, button: 0, clientX: 500, clientY: 400, detail: 1, preventDefault() {}, ...more}));
  const hand = {down: (more) => say('pointerdown', more), move: (more) => say('pointermove', more), up: (more) => { say('pointerup', more); say('click', more); }, gone: () => say('pointercancel'), mouse: (clientX, clientY) => say('pointermove', {pointerType: 'mouse', clientX, clientY}), leave: () => say('pointerleave', {pointerType: 'mouse'})};
  return {root, values, button, hand, tick, enter: () => say('click', {detail: 0}), key: (key) => heard.keydown.forEach((run) => run({key}))};
};

const STILL = 300;

test('stay: the ground draws back where a hand rests, and closes when it leaves', () => {
  const {root, values, hand, tick} = page('stay');
  hand.mouse(300, 300); tick(STILL); assert.equal(values['--open'], 0);   // a pointer that lay there when the page came
  hand.mouse(400, 300); assert.equal(values['--open'], .16);
  tick(STILL); assert.equal(values['--open'], 1);
  hand.down({pointerType: 'mouse'}); tick(900); hand.up({pointerType: 'mouse'}); assert.equal('alone' in root.dataset, false);   // a long press isn't a press
  hand.leave(); assert.equal(values['--open'], 0);
});

test('linger: the light gathers while a hand is still and draws back when it moves', () => {
  const {values, hand, tick} = page('linger');
  hand.mouse(300, 300); hand.mouse(400, 300); assert.equal(values['--come'], .22);
  tick(STILL); assert.equal(values['--come'], 1);
  hand.mouse(403, 302); assert.equal(values['--come'], 1);   // a tremble is no movement
  hand.mouse(440, 300); assert.equal(values['--come'], .22);
  hand.leave(); assert.equal(values['--come'], 0);
});

test('stay: as long as the word is away the photograph stays open, wherever the hand is, and it closes once the word is back', () => {
  for (const by of ['mouse', 'touch']) {
    const {root, values, hand, tick} = page('stay'), state = () => ['alone' in root.dataset, values['--open']], tap = () => { hand.down({pointerType: by}); tick(60); hand.up({pointerType: by}); };
    tap(); assert.deepEqual(state(), [true, 1]);
    hand.leave(); tick(5000); assert.deepEqual(state(), [true, 1], by);
    tap(); hand.leave(); tick(5000); assert.deepEqual(state(), [false, 0], by);
    hand.down({pointerType: by}); tick(1500); hand.up({pointerType: by}); hand.leave(); tick(5000); assert.deepEqual(state(), [false, 0], by);   // a long rest takes nothing away
    tap(); hand.leave(); tick(5000); assert.deepEqual(state(), [true, 1], by);   // and the short press after it counts
  }
  const {root, values, key, hand} = page('stay');
  hand.down(); hand.up(); key('Escape'); hand.leave(); assert.deepEqual(['alone' in root.dataset, values['--open']], [false, 0]);
});

test('a finger calls the light, it stays for a moment after a tap, and the tap takes the word away', () => {
  const {root, values, hand, tick} = page('linger');
  hand.down(); tick(120); hand.up(); assert.equal(values['--come'], 1); assert.equal('alone' in root.dataset, true);
  tick(1700); assert.equal(values['--come'], 0);
  hand.down(); tick(2000); assert.equal(values['--come'], 1); hand.up(); assert.equal(values['--come'], 0); assert.equal('alone' in root.dataset, true);   // a long rest changes nothing about the word
});

test('sense: the word says what it means where a hand rests, and a thumb that scrolls past asks nothing', () => {
  const {root, hand, tick} = page('sense'), says = () => 'says' in root.dataset;
  hand.mouse(300, 300); hand.mouse(400, 300); assert.equal(says(), false); tick(STILL); assert.equal(says(), true);
  hand.leave(); assert.equal(says(), false);
  hand.mouse(500, 720); tick(STILL); assert.equal(says(), true); hand.leave();   // a quick hand comes back in one step
  hand.mouse(500, 300); hand.down({pointerType: 'mouse'}); tick(80); hand.up({pointerType: 'mouse'}); tick(STILL); assert.equal(says(), false);   // a word that isn't there says nothing
  hand.down({pointerType: 'mouse'}); tick(80); hand.up({pointerType: 'mouse'}); hand.leave();
  hand.down(); tick(100); assert.equal(says(), false); hand.gone(); tick(STILL); assert.equal(says(), false);
  hand.down(); tick(STILL); assert.equal(says(), true); hand.gone(); assert.equal(says(), false);
});

test('sense: a tap on the word asks it until the next tap, and a tap beside it takes the word away', () => {
  const {root, hand, tick} = page('sense'), tap = (clientY) => { hand.down({clientY}); tick(80); hand.up({clientY}); tick(20); };
  tap(720); assert.deepEqual(['says' in root.dataset, 'alone' in root.dataset], [true, false]);
  tap(720); assert.deepEqual(['says' in root.dataset, 'alone' in root.dataset], [false, false]);
  tap(300); assert.deepEqual(['says' in root.dataset, 'alone' in root.dataset], [false, true]);
  tap(720); assert.deepEqual(['says' in root.dataset, 'alone' in root.dataset], [false, false]);   // what isn't there can't be asked
  hand.down({pointerType: 'mouse', clientY: 720}); tick(80); hand.up({pointerType: 'mouse', clientY: 720}); assert.equal('alone' in root.dataset, true);   // a mouse has asked by resting
});

test('without a light only the line answers', () => {
  const {root, values, hand, tick} = page('sense', 'nothing');
  hand.mouse(300, 300); hand.mouse(400, 300); tick(STILL); assert.equal('says' in root.dataset, true); assert.equal(values['--come'], undefined);
});

test('the keyboard: its focus rests on the picture, Enter takes the word away, Escape brings it back', () => {
  for (const touch of ['stay', 'linger', 'sense']) {
    const {root, button, enter, key} = page(touch);
    button.heard.focus.forEach((run) => run()); assert.equal(root.dataset.hand, 'rest');
    enter(); assert.equal('alone' in root.dataset, true); assert.equal(button.attributes['aria-pressed'], true);
    key('Escape'); assert.equal('alone' in root.dataset, false);
    button.heard.blur.forEach((run) => run()); assert.equal(root.dataset.hand, 'away');
  }
});
