// How the piece and a hand open the shade over the photograph (shade.js), run whole in a page made of plain objects.
//   node tests/test_shade_js.mjs
import assert from 'node:assert/strict';
import fs from 'node:fs';
import test from 'node:test';

const [SHADE, COMPOSED] = ['shade', 'composed'].map((name) => fs.readFileSync(new URL(`../src/sound/assets/${name}.js`, import.meta.url), 'utf8'));
const COURSE = '[[0,0],[0.2,0.1],[0.25,0.5],[0.9,1]]';

const page = ({displayed = 'block'} = {}) => {
  let now = 0, waits = [], ready = false, seen = false, mask = null;
  class Image { constructor() { mask = this; } decode() { return new Promise((come, fail) => Object.assign(this, {come, fail})); } }
  const hearing = () => ({heard: {}, addEventListener(name, run, how) { (this.heard[name] ||= []).push({run, how}); },
    say(name, event = {}) { (this.heard[name] || []).forEach(({run, how}) => { if (name === 'touchmove' && how?.passive !== false) event.preventDefault = () => {}; run(event); }); }});   // a browser lets no other listener stop a scroll
  const styled = (more = {}) => ({...hearing(), attributes: {}, values: {}, inside: [], get style() { const {values} = this; return {setProperty(name, value) { values[name] = value; }}; },
    setAttribute(name, value) { this.attributes[name] = value; }, append(one) { this.inside.push(one); }, ...more});
  const image = {alt: 'A room', cloneNode: () => ({alt: 'A room'})}, letters = {left: 100, right: 500, top: 100, bottom: 200, width: 400}, hidden = {left: 0, right: 0, top: 0, bottom: 0, width: 0};
  const root = styled({dataset: {}}), button = styled({matches: () => seen}), shade = styled(), figure = styled({querySelector: () => image, getBoundingClientRect: () => ({left: 10, top: 20})}), frame = hearing();
  const document = {...hearing(), documentElement: root, currentScript: {dataset: {course: COURSE, cover: '/night/shade.webp'}}, hidden: false, createElement: () => styled(), querySelector: (what) => ({'figure': figure, '.shade': shade, '.alone': ready ? button : null})[what],
    querySelectorAll: () => [letters, hidden].map((box) => ({getBoundingClientRect: () => box}))};
  const globals = {document, innerWidth: 1440, Image, getComputedStyle: () => ({display: displayed}), addEventListener: frame.addEventListener.bind(frame),
    setTimeout: (run, ms) => { const one = {run, at: now + ms}; waits.push(one); return one; }, clearTimeout: (one) => { waits = waits.filter((each) => each !== one); }};
  new Function(...Object.keys(globals), SHADE)(...Object.values(globals));
  const atFirst = root.dataset.shade;
  document.addEventListener('DOMContentLoaded', () => { ready = true; });   // composed.js, which stands after shade.js, makes the button here
  document.say('DOMContentLoaded');
  frame.say('DOMContentLoaded');
  const tick = (ms) => { now += ms; const due = waits.filter(({at}) => at <= now); waits = waits.filter(({at}) => at > now); due.forEach(({run}) => run()); };
  const event = (more) => ({pointerType: 'touch', pointerId: 1, isPrimary: true, button: 0, clientX: 800, clientY: 600, touches: [], stopped: false, prevented: false, cancelable: true, detail: 1, target: button,
    preventDefault() { this.prevented = true; }, stopImmediatePropagation() { this.stopped = true; }, ...more});
  const on = (name, more) => { const one = event(more); button.say(name, one); return one; }, over = (name, more) => { const one = event(more); frame.say(name, one); return one; };
  const keyboard = (there) => { seen = there; button.say(there ? 'focus' : 'blur'); };
  return {mask, root, button, document, keyboard, tick, on, over, atFirst, under: () => figure.inside[0], shade: () => root.dataset.shade, out: () => shade.values['--opened'], reach: (reach) => document.say('reach', {detail: {reach}})};
};

test('the shade is there before the page is read, and the piece opens it along its corners and never closes it again', () => {
  const {atFirst, out, reach} = page();
  assert.equal(atFirst, '');
  for (const [place, way] of [[0, 0], [.1, .05], [.2, .1], [.225, .3], [.25, .5], [.575, .75], [.4, .75], [.9, 1], [1, 1], [0, 1]]) { reach(place); assert.equal(Number(out()), way, `at ${place}`); }
});

test('the shade covers the whole photograph until its mask is there, also when the mask never comes', async () => {
  for (const [comes, cover] of [[true, ''], [false, undefined]]) {
    const {mask, root} = page();
    assert.deepEqual([mask.src, mask.crossOrigin, root.dataset.cover], ['/night/shade.webp', 'anonymous', undefined]);
    if (comes) mask.come(); else mask.fail();
    await new Promise(setImmediate);
    assert.equal(root.dataset.cover, cover);
  }
});

test('a mouse shows the photograph where it is, and leaves the shade closed when it goes', () => {
  const {on, shade, under} = page(), mouse = {pointerType: 'mouse'};
  assert.equal(under().attributes['aria-hidden'], 'true');
  assert.equal(under().inside[0].alt, '');
  on('pointermove', mouse);
  assert.equal(shade(), 'hand');
  assert.deepEqual([under().values['--hx'], under().values['--hy'], under().values['--hr']], ['790px', '580px', '302px']);
  on('pointerleave', mouse);
  assert.equal(shade(), '');
});

test('what a hand opens ends before the letters, and on them nothing opens', () => {
  const {on, shade, under} = page(), mouse = {pointerType: 'mouse'};
  on('pointermove', {...mouse, clientX: 300, clientY: 290});
  assert.equal(under().values['--hr'], '90px');
  on('pointermove', {...mouse, clientX: 300, clientY: 230});
  assert.equal(shade(), '');
});

test('a finger has to rest first: a tap and a swipe open nothing and stay what they are', () => {
  const {on, over, shade, tick} = page();
  on('pointerdown'); tick(100); over('pointerup');
  tick(500); assert.equal(shade(), '');
  assert.equal(over('click').stopped, false);
  on('pointerdown'); on('pointermove', {clientY: 560}); tick(500);
  assert.equal(shade(), '');
  assert.equal(on('touchmove').prevented, false);
  assert.equal(on('contextmenu').prevented, true);
  over('pointerup');
  assert.equal(on('contextmenu').prevented, false);
});

test('a finger that rests opens it, moves it without scrolling, and its lift is no press', () => {
  const {on, over, shade, tick, under} = page();
  on('pointerdown'); tick(260); assert.equal(shade(), 'hand');
  assert.equal(on('touchmove').prevented, true);
  on('pointermove', {clientX: 700}); assert.equal(under().values['--hx'], '690px');
  over('pointerup'); assert.equal(shade(), '');
  assert.equal(over('click').stopped, true);
  assert.equal(over('click').stopped, false);
  on('pointerdown'); tick(260); over('pointerup');
  assert.equal(over('click', {detail: 0}).stopped, false);   // the keyboard's press always counts
  on('pointerdown'); tick(260); over('pointerup');
  assert.equal(over('click', {target: {}}).stopped, false);   // a press on anything else is its own
  on('pointerdown'); tick(260); over('pointerup');
  on('pointerdown'); over('pointerup');
  assert.equal(over('click').stopped, false);   // the next short press counts again
});

test('a slow press that opens nothing stays a press', () => {
  const slow = ({on, over, tick, shade}, more) => { on('pointerdown', more); tick(400); assert.equal(shade(), ''); assert.equal(on('touchmove').prevented, false); over('pointerup'); return over('click').stopped; };
  assert.equal(slow(page(), {clientX: 300, clientY: 150}), false);   // on the letters
  assert.equal(slow(page({displayed: 'none'})), false);              // with less motion
  const heard = page(); heard.reach(1); assert.equal(slow(heard), false);
  const alone = page(); alone.root.dataset.alone = ''; assert.equal(slow(alone), false);
});

test('a second finger moves nothing', () => {
  const {on, over, shade, tick, under} = page();
  on('pointerdown'); tick(260);
  on('pointerdown', {pointerId: 2, isPrimary: false}); on('pointermove', {pointerId: 2, clientX: 900});
  assert.equal(under().values['--hx'], '790px');
  over('pointerup', {pointerId: 2}); assert.equal(shade(), 'hand');
  over('touchend', {touches: [{}]}); assert.equal(shade(), 'hand');
  over('touchend'); assert.equal(shade(), '');
});

test('every sign that the finger or the page is gone closes it', () => {
  for (const gone of [({over}) => over('pointercancel'), ({over}) => over('lostpointercapture'), ({over}) => over('touchcancel'), ({over}) => over('blur'), ({over}) => over('pagehide'), ({on}) => on('blur'),
    ({document}) => { document.hidden = true; document.say('visibilitychange'); }]) {
    const all = page();
    all.on('pointerdown'); all.tick(260); assert.equal(all.shade(), 'hand');
    gone(all); assert.equal(all.shade(), '', String(gone));
    all.tick(1000); assert.equal(all.shade(), '');
  }
});

test('the keyboard opens all of it', () => {
  const {button, keyboard, on, shade} = page(), mouse = {pointerType: 'mouse'};
  button.say('focus'); assert.equal(shade(), '');   // a press gives the button the focus too, and nobody sees it
  keyboard(true); assert.equal(shade(), 'all');
  on('pointermove', mouse); assert.equal(shade(), 'hand');
  on('pointerleave', mouse); assert.equal(shade(), 'all');
  keyboard(false); assert.equal(shade(), '');
});

test('it finds the button that the page itself makes', () => {
  const plain = (more = {}) => ({heard: {}, dataset: {}, style: {setProperty() {}}, inside: [], complete: true, naturalWidth: 1, setAttribute() {}, toggleAttribute() {}, append(one) { this.inside.push(one); }, matches: () => false,
    addEventListener(name, run) { (this.heard[name] ||= []).push(run); }, cloneNode: () => plain(), ...more});
  let button = null;
  const image = plain(), figure = plain({querySelector: () => image, after(one) { button = one; }}), root = plain({dataset: {moves: 'shade'}}), frame = plain();
  const document = plain({documentElement: root, createElement: () => plain(), querySelectorAll: () => [], querySelector: (what) => ({'figure': figure, 'figure img': image, '.alone': button})[what] ?? null});
  const globals = {document, Image: class { decode() { return Promise.resolve(); } }, matchMedia: () => plain({matches: false}), MutationObserver: class { observe() {} disconnect() {} }, addEventListener: frame.addEventListener.bind(frame), setTimeout, clearTimeout, innerWidth: 400, innerHeight: 800};
  for (const [script, dataset] of [[SHADE, {course: COURSE}], [COMPOSED, {}]]) { document.currentScript = {dataset}; new Function(...Object.keys(globals), script)(...Object.values(globals)); }
  for (const {heard} of [document, frame]) heard.DOMContentLoaded.forEach((run) => run());
  assert.equal(figure.inside[0].className, 'under');
  assert.ok(button.heard.pointermove);
});
