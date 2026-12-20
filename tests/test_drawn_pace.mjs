// The pace of the colour on a drawn page: how much of the sheet has its colour when the reader has reached a share of the piece.
// These are the pure functions between "pace: begin" and "pace: end" in src/sound/assets/drawn.js, run as that file has them.
//   node tests/test_drawn_pace.mjs
import assert from 'node:assert/strict';
import fs from 'node:fs';
import test from 'node:test';

const source = fs.readFileSync(new URL('../src/sound/assets/drawn.js', import.meta.url), 'utf8');
const block = /\/\/ pace: begin[\s\S]*?\/\/ pace: end/.exec(source);
assert.ok(block, 'drawn.js has no block between "pace: begin" and "pace: end"');
const {share, PACES} = new Function(block[0] + '\nreturn {share, PACES};')();

const SECONDS = 185, TIMES = [0, 1.5, 4, 30, 90, SECONDS];
// An invented loudness: quiet at the start, loud in the middle, quiet again at the end, one value in 100 for each part of the piece.
const SHAPE = Array.from({length: 120}, (_, i) => Math.round(8 + 80 * Math.sin(Math.PI * i / 119) ** 2));
const at = (name, seconds, shape = SHAPE) => share(name, seconds / SECONDS, SECONDS, shape);
const close = (got, want, why) => assert.ok(Math.abs(got - want) < 1e-9, why + ': got ' + got + ', want ' + want);

test('the switch knows four paces, and today\'s is the one that it gives by default', () => {
  assert.deepEqual([...PACES].sort(), ['answer', 'even', 'music', 'press']);
  for (const t of TIMES) close(share(undefined, t / SECONDS, SECONDS, SHAPE), at('press', t), 'no name at ' + t + ' s');
  for (const t of TIMES) close(share('something else', t / SECONDS, SECONDS, SHAPE), at('press', t), 'an unknown name at ' + t + ' s');
});

test('press (today): the formula that the page had before the switch, unchanged', () => {
  const before = (reach) => reach >= 1 ? reach : .28 * (1 - (1 - Math.min(1, reach * SECONDS / 4)) ** 2) + .72 * reach;
  for (const t of [...TIMES, .5, 2, 3.9, 100, 184.9]) close(at('press', t), before(t / SECONDS), 'press at ' + t + ' s');
});

test('even: the share of colour is the share of the time', () => {
  for (const t of TIMES) close(at('even', t), t / SECONDS, 'even at ' + t + ' s');
});

test('answer: 5 % in the first 1.5 s, then the rest in even steps to the end', () => {
  close(at('answer', 0), 0, 'answer at 0 s');
  close(at('answer', 1.5), .05, 'answer at 1.5 s');
  assert.ok(at('answer', .5) > .05 / 3, 'the first answer comes quickly: ' + at('answer', .5));
  for (const t of [4, 30, 90]) close(at('answer', t), .05 + .95 * (t - 1.5) / (SECONDS - 1.5), 'answer at ' + t + ' s');
  close(at('answer', SECONDS), 1, 'answer at the end');
  // No jump at the joint.
  assert.ok(Math.abs(at('answer', 1.5 + 1e-6) - at('answer', 1.5 - 1e-6)) < 1e-6, 'answer jumps at 1.5 s');
  // A piece of 1.5 s or less has no room for the answer: it is even.
  for (const seconds of [1, 1.5]) close(share('answer', .5, seconds, SHAPE), .5, 'a piece of ' + seconds + ' s');
});

test('music: the share of the loudness that has sounded up to the playhead', () => {
  const sum = SHAPE.reduce((a, b) => a + b, 0);
  for (const t of TIMES) {
    const place = t / SECONDS * SHAPE.length, whole = Math.floor(place);
    const heard = SHAPE.slice(0, whole).reduce((a, b) => a + b, 0) + (place - whole) * (SHAPE[whole] || 0);
    close(at('music', t), heard / sum, 'music at ' + t + ' s');
  }
  close(share('music', .5, 10, [1, 3]), .25, 'a quiet first half holds a quarter');
  close(share('music', .75, 10, [1, 3]), .625, 'inside a part it moves in even steps');
  close(share('music', .3, 10, [5, 5, 5, 5]), .3, 'an even loudness is the even pace');
  // A silent stretch holds the colour where it is.
  close(share('music', .2, 10, [0, 4]), 0, 'silence at the start');
  close(at('music', SECONDS), 1, 'music at the end');
});

test('music without a shape it can use is the even pace', () => {
  for (const shape of [undefined, null, [], [0, 0, 0], [NaN, 3], [-1, 1]]) for (const t of TIMES) close(share('music', t / SECONDS, SECONDS, shape), t / SECONDS, 'shape ' + JSON.stringify(shape) + ' at ' + t + ' s');
});

test('every pace: 0 at the start, exactly 1 at the end, never back, never a jump', () => {
  for (const name of PACES) for (const [seconds, shape] of [[SECONDS, SHAPE], [185, undefined], [3, SHAPE], [600, [0, 0, 9, 0, 1]]]) {
    // Today's pace has never had room for a piece shorter than its 4 s: it jumps to the end. It stays as it was.
    if (name === 'press' && seconds < 4) continue;
    assert.equal(share(name, 0, seconds, shape), 0, name + ' at 0');
    assert.equal(share(name, 1, seconds, shape), 1, name + ' at the end');
    let last = 0;
    for (let i = 1; i <= 20000; i++) {
      const now = share(name, i / 20000, seconds, shape);
      assert.ok(now >= last - 1e-12 && now <= 1, name + ' (' + seconds + ' s) goes back or past 1 at ' + i / 20000 + ': ' + last + ' to ' + now);
      assert.ok(now - last < .01, name + ' (' + seconds + ' s) jumps at ' + i / 20000 + ': ' + last + ' to ' + now);
      last = now;
    }
  }
});
