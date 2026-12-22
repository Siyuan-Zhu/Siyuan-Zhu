// The pace of the colour on a drawn page: how much of the sheet has its colour when the reader has reached a share of the piece.
// These are the pure functions between "pace: begin" and "pace: end" in src/sound/assets/drawn.js, run as that file has them.
//   node tests/test_drawn_pace.mjs
import assert from 'node:assert/strict';
import fs from 'node:fs';
import test from 'node:test';

const source = fs.readFileSync(new URL('../src/sound/assets/drawn.js', import.meta.url), 'utf8');
const block = /\/\/ pace: begin[\s\S]*?\/\/ pace: end/.exec(source);
assert.ok(block, 'drawn.js has no block between "pace: begin" and "pace: end"');
const {share, PACES, PACE} = new Function(block[0] + '\nreturn {share, PACES, PACE};')();

const SECONDS = 185, TIMES = [0, 1.5, 4, 30, 90, SECONDS];
// An invented loudness: quiet at the start, loud in the middle, quiet again at the end, one value in 100 for each part of the piece.
const SHAPE = Array.from({length: 120}, (_, i) => Math.round(8 + 80 * Math.sin(Math.PI * i / 119) ** 2));
const at = (name, seconds, shape = SHAPE) => share(name, seconds / SECONDS, SECONDS, shape);
const close = (got, want, why) => assert.ok(Math.abs(got - want) < 1e-9, why + ': got ' + got + ', want ' + want);

test('the switch knows five paces, and the prototype\'s is the one that it gives by default', () => {
  assert.deepEqual([...PACES].sort(), ['answer', 'even', 'music', 'press', 'prototype']);
  assert.equal(PACE, 'prototype');
  for (const t of [...TIMES, 2, 60]) close(share(undefined, t / SECONDS, SECONDS, SHAPE), at('prototype', t), 'no name at ' + t + ' s');
  for (const t of [...TIMES, 2, 60]) close(share('something else', t / SECONDS, SECONDS, SHAPE), at('prototype', t), 'an unknown name at ' + t + ' s');
});

test('press (until 20 December): the formula that the page had before the switch, unchanged', () => {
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

// The rule of the approved prototype pages (18-19 Dec), with the loudness in 0 to 1.
const LOUD = SHAPE.map((value) => value / 100);
const proto = (t, seconds = SECONDS, shape = LOUD) => share('prototype', t / seconds, seconds, shape);

test('prototype: a 5.5 % opening in the 4 s after the sound starts, then the rest as the music stands out', () => {
  close(proto(0), 0, 'prototype at 0 s');
  // The opening is the prototype's: 5.5 % eased over 4 s from the onset, plus what the music has brought by then.
  const onset = LOUD.findIndex((value) => value > .04) * SECONDS / LOUD.length;
  assert.ok(onset >= 0 && onset <= 1.5);
  assert.ok(proto(onset + 4) >= .055 && proto(onset + 4) < .1, 'prototype at 4 s after the onset: ' + proto(onset + 4));
  assert.ok(proto(1.5) > 0 && proto(1.5) < .055, 'prototype at 1.5 s: ' + proto(1.5));
  for (const t of [30, 90]) assert.ok(proto(t) > .055 && proto(t) < 1, 'prototype at ' + t + ' s: ' + proto(t));
  // Complete 1.2 s before the end, and so at the end.
  close(proto(SECONDS - 1.2), 1, 'prototype 1.2 s before the end');
  close(proto(SECONDS), 1, 'prototype at the end');
});

test('prototype: a passage that stands out from its surroundings opens more colour than an even one', () => {
  const even = Array(60).fill(.5), standing = even.map((value, i) => i >= 30 && i < 36 ? .95 : value);
  const gain = (shape) => share('prototype', 36 / 60, 120, shape) - share('prototype', 30 / 60, 120, shape);
  assert.ok(gain(standing) > 1.5 * gain(even), 'the loud passage opens ' + gain(standing) + ', the even one ' + gain(even));
  // Silence (below .02) opens nothing beyond the opening.
  const quiet = even.map((value, i) => i >= 20 && i < 40 ? 0 : value);
  close(share('prototype', 39 / 60, 120, quiet), share('prototype', 21 / 60, 120, quiet), 'silence holds the colour');
});

test('prototype without a loudness it can use: the opening, then even steps to 1.2 s before the end', () => {
  for (const shape of [undefined, [], [0, 0, 0], [NaN, .3]]) {
    close(share('prototype', 90 / SECONDS, SECONDS, shape), .055 + .945 * 90 / (SECONDS - 1.2), 'shape ' + JSON.stringify(shape) + ' at 90 s');
    close(share('prototype', 1, SECONDS, shape), 1, 'shape ' + JSON.stringify(shape) + ' at the end');
  }
});

// The page round the pace (between "colour: begin" and "colour: end"): the place that bar.js sends becomes the colour of the drawing. Run here with a
// bar of SECONDS and LOUD, a drawing that notes each colour it is given, frames that come when they are called for, and reduced motion on or off.
const round = /\/\/ colour: begin[\s\S]*?\/\/ colour: end/.exec(source);
assert.ok(round, 'drawn.js has no block between "colour: begin" and "colour: end"');
const sheet = (calm, pace) => {
  const heard = {}, frames = [], painted = [];
  let clock = 0;
  const document = {addEventListener: (type, listener) => { (heard[type] ||= []).push(listener); }};
  const bar = {dataset: {seconds: String(SECONDS), shape: SHAPE.join(' ')}};
  const engraving = {colour: (p) => painted.push(p)};
  // The page finds the bar with a function whose name is one character, char code 36.
  const names = ['document', 'calm', 'pace', String.fromCharCode(36), 'engraving', 'requestAnimationFrame', 'performance'];
  new Function(...names, block[0] + '\n' + round[0])(document, {matches: calm}, pace, () => bar, engraving, (step) => frames.push(step), {now: () => clock});
  // The reader is at this second of the piece: what the drawing shows once the frames have run, and how many frames it took.
  return (seconds) => {
    const before = painted.length;
    for (const listener of heard.reach) listener({detail: {reach: seconds / SECONDS}});
    for (let i = 0; i < 1000 && frames.length; i++) { clock += 16; frames.shift()(clock); }
    return {colour: painted[painted.length - 1], frames: painted.length - before};
  };
};

test('reduced motion: the same share of the drawing at the same point in the music as in normal play, for every pace', () => {
  for (const name of PACES) {
    const moving = sheet(false, name), calm = sheet(true, name);
    for (const t of [20, 60, 120]) close(calm(t).colour, moving(t).colour, name + ' at ' + t + ' s, reduced motion against normal play');
  }
});

test('reduced motion: the colour moves with the music, and each step appears at once, without easing', () => {
  const calm = sheet(true, 'prototype');
  const early = calm(20), later = calm(60);
  close(early.colour, share('prototype', 20 / SECONDS, SECONDS, LOUD), 'reduced motion at 20 s');
  close(later.colour, share('prototype', 60 / SECONDS, SECONDS, LOUD), 'reduced motion at 60 s');
  assert.ok(early.colour > 0 && later.colour > early.colour && later.colour < 1, 'the colour moves with the music: ' + early.colour + ' then ' + later.colour);
  assert.equal(later.frames, 1, 'one frame, no easing');
});

test('a seek back takes the colour back to the share of that place, with and without reduced motion', () => {
  for (const calm of [false, true]) for (const name of PACES) {
    const at = sheet(calm, name);
    at(60);
    close(at(10).colour, share(name, 10 / SECONDS, SECONDS, LOUD), name + (calm ? ', reduced motion' : '') + ': at 10 s after 60 s');
  }
});

test('every pace: 0 at the start, exactly 1 at the end, never back, never a jump', () => {
  for (const name of PACES) for (const [seconds, shape] of [[SECONDS, name === 'prototype' ? LOUD : SHAPE], [185, undefined], [3, LOUD], [600, [0, 0, .09, 0, .01]], [616, LOUD.concat(LOUD, LOUD)]]) {
    // The press pace has never had room for a piece shorter than its 4 s: it jumps to the end. It stays as it was.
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
