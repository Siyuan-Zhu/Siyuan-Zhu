// The browser's media controls on a music night (Media Session): bar.js names the piece, its maker and the edition on the first play,
// never before it, and does nothing where the browser has no media session. bar.js is run whole, in a page made of plain objects.
//   node tests/test_bar_media.mjs
import assert from 'node:assert/strict';
import fs from 'node:fs';
import test from 'node:test';

const BAR = fs.readFileSync(new URL('../src/sound/assets/bar.js', import.meta.url), 'utf8');

const page = ({session = true} = {}) => {
  const element = (more = {}) => Object.assign({
    dataset: {}, style: {setProperty() {}}, textContent: '', clientWidth: 100, scrollWidth: 100, addEventListener() {}, setAttribute() {}, removeAttribute() {},
    toggleAttribute() {}, getAttribute: () => null, append() {}, setPointerCapture() {}, getBoundingClientRect: () => ({left: 0, width: 100, top: 0}),
  }, more);
  const audioListeners = {}, markListeners = {};
  const audio = element({paused: true, ended: false, currentTime: 0, readyState: 0, error: null, networkState: 0, NETWORK_LOADING: 2,
    play: () => Promise.resolve(), pause() {}, load() {}, addEventListener: (type, listener) => { (audioListeners[type] ||= []).push(listener); }});
  const bar = element({dataset: {seconds: '185', title: 'Slow Water', artist: 'Ana Lee', album: 'Commensality · 20 December 2026'}});
  const elements = {'.sound': element(), '.bar': bar, '.plain': audio, '.track': element(), '.time': element(), '.title': element(),
    '.mark': element({dataset: {name: 'the piece'}, addEventListener: (type, listener) => { (markListeners[type] ||= []).push(listener); }})};
  const root = {dataset: {}, style: {setProperty() {}}, classList: {add() {}}};
  const document = {documentElement: root, images: [], readyState: 'loading', activeElement: null, fonts: {ready: Promise.resolve()},
    querySelector: (selector) => elements[selector] || null, querySelectorAll: () => [], createElement: () => element(), addEventListener() {}, dispatchEvent() {}};
  const mediaSession = {metadata: null};
  const told = [];
  class MediaMetadata { constructor(init) { told.push(init); Object.assign(this, init); } }
  const window = session ? {addEventListener() {}, MediaMetadata} : {addEventListener() {}};
  const navigator = session ? {mediaSession} : {};
  const globals = {document, window, navigator, MediaMetadata: session ? MediaMetadata : undefined, performance: {now: () => 0},
    matchMedia: () => ({matches: false, addEventListener() {}}), requestAnimationFrame: () => 0, cancelAnimationFrame() {}, setTimeout: () => 0, clearTimeout() {},
    setInterval: () => 0, clearInterval() {}, addEventListener() {}, innerHeight: 800, CustomEvent: class {}, ResizeObserver: class { observe() {} }, MutationObserver: class { observe() {} }};
  new Function(...Object.keys(globals), BAR)(...Object.values(globals));
  const press = () => { for (const listener of markListeners.click || []) listener({}); };
  const play = () => { audio.paused = false; for (const listener of audioListeners.play || []) listener({}); };
  return {mediaSession, told, press, play};
};

test('nothing is told to the media controls before the first play', () => {
  const at = page();
  assert.equal(at.mediaSession.metadata, null);
  assert.equal(at.told.length, 0);
});

test('the first press names the piece, its maker and the edition, from what the page holds', () => {
  const at = page();
  at.press();
  assert.equal(at.told.length, 1);
  const {title, artist, album} = at.mediaSession.metadata;
  assert.deepEqual({title, artist, album}, {title: 'Slow Water', artist: 'Ana Lee', album: 'Commensality · 20 December 2026'});
});

test('only the first play tells it: a pause and a second play do not tell it again', () => {
  const at = page();
  at.press();
  at.press();
  at.press();
  assert.equal(at.told.length, 1);
});

test('a play from a media key counts as the first play', () => {
  const at = page();
  at.play();
  assert.equal(at.told.length, 1);
  assert.equal(at.mediaSession.metadata.title, 'Slow Water');
});

test('a browser without a media session gets nothing, and the bar still plays', () => {
  const at = page({session: false});
  assert.doesNotThrow(() => at.press());
  assert.equal(at.told.length, 0);
});
