// A composed page whose drawing, photograph or letters don't come (composed.js). The script is run whole, in a page made of plain objects.
//   node tests/test_composed_js.mjs
import assert from 'node:assert/strict';
import fs from 'node:fs';
import test from 'node:test';

const SCRIPT = fs.readFileSync(new URL('../src/sound/assets/composed.js', import.meta.url), 'utf8');
const DRAWING = {wide: '/w.bin', upright: '/u.bin', flat: '/f.bin', ink: '/i.webp', night: '2026-01-01'};
const soon = () => new Promise((done) => setImmediate(done));

const page = async ({drawing = false, complete = true, wide = 1200, letters = true, engraving = async () => ({arrive: async () => {}, layout: async () => {}, colour() {}, p: 0}), decode = async () => {}} = {}) => {
  const canvases = [], timers = [], element = (more = {}) => {
    const heard = {}, one = Object.assign({dataset: {}, heard, attributes: {}, append() {}, after() {}, getBoundingClientRect: () => ({top: 0}),
      addEventListener(name, run) { (heard[name] ||= []).push(run); }, setAttribute(name, value) { one.attributes[name] = String(value); },
      say: (name, event = {}) => Promise.all((heard[name] || []).map((run) => run(event)))}, more);
    return one;
  };
  const root = element({dataset: {picture: 'photograph'}, toggleAttribute(name, on) { root.attributes[name] = on; }});
  const photograph = element({complete, naturalWidth: wide, decode}), button = element();
  const figure = element({append: (canvas) => canvases.push(canvas), querySelectorAll: () => [...canvases]}), found = {figure, 'figure img': photograph, '.phrase': element(), '.word': element(), '.bar': element()};
  const canvas = () => { const one = element({offsetHeight: 800, remove: () => { const at = canvases.indexOf(one); if (at >= 0) canvases.splice(at, 1); }}); return one; };
  const document = Object.assign(element(), {documentElement: root, currentScript: {dataset: drawing ? DRAWING : {}}, body: {}, hidden: true, fonts: {load: async () => {}, check: () => letters},
    querySelector: (name) => found[name] || null, querySelectorAll: () => [...canvases], createElement: (name) => name === 'canvas' ? canvas() : button});
  const globals = {document, window: {engraving}, matchMedia: () => ({matches: false}), MutationObserver: class { observe() {} disconnect() {} }, scrollY: 0, innerWidth: 1200, innerHeight: 800, addEventListener() {},
    getComputedStyle: () => ({getPropertyValue: () => '1', fontStyle: 'normal', fontWeight: '400', fontFamily: 'Corm,serif'}), setTimeout: (run, after) => timers.push([run, after]), clearTimeout() {}, performance: {now: () => 0}, requestAnimationFrame: () => 1};
  new Function(...Object.keys(globals), SCRIPT)(...Object.values(globals));
  await document.say('DOMContentLoaded');
  await soon();
  return {root, photograph, button, canvases, timers};
};

test('a drawing takes the place of the photograph once it is laid out', async () => {
  const {root, canvases} = await page({drawing: true});
  assert.deepEqual([root.dataset.picture, root.dataset.in, root.dataset.fallback, canvases.length], ['drawing', 'done', undefined, 1]);
});

test('without its file, or without the letters that its lines were cut for, the photograph is back and no canvas is left', async () => {
  for (const [broken, why] of [[{engraving: async () => { throw Error('missing file'); }}, 'missing'], [{letters: false}, 'letters']]) {
    const {root, canvases} = await page({drawing: true, ...broken});
    assert.deepEqual([root.dataset.picture, root.dataset.in, root.dataset.fallback, canvases.length], ['photograph', 'done', why, 0]);
  }
});

test('a photograph that does not come is said on the page, so that the word takes a colour for the ground', async () => {
  assert.equal((await page({wide: 0})).root.dataset.photo, 'none');
  const later = await page({complete: false});
  assert.deepEqual([later.root.dataset.photo, later.root.dataset.wait], [undefined, '']);
  await later.photograph.say('error');
  assert.deepEqual([later.root.dataset.photo, later.root.dataset.wait], ['none', undefined]);
});

test('the arrival waits five seconds for the photograph and no longer', async () => {
  const {root, timers} = await page({complete: false});
  const [come, after] = timers.at(-1);
  come();
  assert.deepEqual([after, root.dataset.wait], [5000, undefined]);
});

test('a press on a drawing shows its photograph, and leaves the drawing where the photograph cannot be shown', async () => {
  const good = await page({drawing: true});
  await good.button.say('click', {detail: 0});
  assert.deepEqual([good.root.attributes['data-alone'], good.button.attributes['aria-pressed']], [true, 'true']);
  const bad = await page({drawing: true, decode: async () => { throw Error('gone'); }});
  await bad.button.say('click', {detail: 0});
  await soon();
  assert.deepEqual([bad.root.attributes['data-alone'], bad.button.attributes['aria-pressed']], [false, 'false']);
});
