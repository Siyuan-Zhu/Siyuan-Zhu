// The press on the photograph (picture.js): what takes the word away and what doesn't. picture.js is run whole, in a page made of plain objects.
//   node tests/test_press.mjs
import assert from 'node:assert/strict';
import fs from 'node:fs';
import test from 'node:test';

const PICTURE = fs.readFileSync(new URL('../src/sound/assets/picture.js', import.meta.url), 'utf8');

const page = () => {
  let button, now = 0;
  const heard = {}, root = {dataset: {space: 'room', layout: 'scene'}, attributes: new Set(), hasAttribute(name) { return this.attributes.has(name); }, removeAttribute(name) { this.attributes.delete(name); },
    toggleAttribute(name, on) { if (on) this.attributes.add(name); else this.attributes.delete(name); }};
  const photograph = {complete: true, naturalWidth: 1200, addEventListener() {}}, figure = {append(one) { button = one; }};
  const element = () => ({heard: {}, addEventListener(name, run) { this.heard[name] = run; }, setAttribute() {}});
  const document = {documentElement: root, querySelector: (name) => name === 'figure' ? figure : photograph, createElement: element, addEventListener(name, run) { heard[name] = run; }};
  new Function('document', 'setTimeout', PICTURE)(document, () => {});
  const say = (name, x, y, detail) => button.heard[name]({clientX: x, clientY: y, timeStamp: now, detail});
  return {alone: () => root.attributes.has('data-alone'), wait: (ms) => { now += ms; }, down: (x = 500, y = 300) => say('pointerdown', x, y, 0), up: (x = 500, y = 300) => say('click', x, y, 1), enter: () => say('click', 0, 0, 0),
    escape: () => heard.keydown({key: 'Escape'})};
};

test('a short press takes the word away, and the next one brings it back', () => {
  const {alone, wait, down, up} = page();
  down(); wait(120); up(502, 301); assert.equal(alone(), true);
  down(); wait(400); up(); assert.equal(alone(), false);   // a slow finger is still a press
});

test('a hand that rests or is drawn across the photograph takes nothing away', () => {
  const {alone, wait, down, up} = page();
  down(); wait(3000); up(); assert.equal(alone(), false);
  down(300, 300); wait(200); up(700, 310); assert.equal(alone(), false);
  down(); wait(100); up(); assert.equal(alone(), true);    // and the next press counts at once
});

test('the keyboard always counts, also after a hand let go outside the photograph', () => {
  const {alone, wait, down, enter, escape} = page();
  down(); wait(5000); enter(); assert.equal(alone(), true);
  escape(); assert.equal(alone(), false);
});
