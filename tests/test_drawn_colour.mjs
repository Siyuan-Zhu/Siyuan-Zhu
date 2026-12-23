// How much of a drawn sheet shows its colour, against the pace of the colour. engraving.colour(p) is asked for p, the share of the sheet that has its
// colour (drawn.js, share()); the soft area of colour must then cover that share, from 0 at the start to all of it at the end.
// These are the blocks between "colour amount: begin" and "colour amount: end" in engraving.js, and between "pace" and "colour" in drawn.js.
//   node tests/test_drawn_colour.mjs
import assert from 'node:assert/strict';
import fs from 'node:fs';
import test from 'node:test';

const read = (name) => fs.readFileSync(new URL('../src/sound/assets/' + name, import.meta.url), 'utf8');
const engraving = read('engraving.js'), drawn = read('drawn.js');
const cut = (source, name) => { const found = new RegExp('// ' + name + ': begin[\\s\\S]*?// ' + name + ': end').exec(source); assert.ok(found, 'no block "' + name + '"'); return found[0]; };
const pace = cut(drawn, 'pace'), round = cut(drawn, 'colour'), amounts = cut(engraving, 'colour amount');
const {share} = new Function(pace + '\nreturn {share};')();

// An invented sheet of 1350 x 900: 3000 short strokes, each with the place in the order of the plate (start) that engrave.py gives it. The order runs out
// from one corner, from left to right, or in no order at all.
const W = 1350, H = 900;
const strokes = (order) => {
  let seed = 7;
  const random = () => { seed = (seed * 1664525 + 1013904223) >>> 0; return seed / 4294967296; };
  return Array.from({length: 3000}, () => {
    const x = random() * W, y = random() * H, start = order === 'corner' ? Math.hypot(x - 400, y - 300) / 1500 : order === 'across' ? x / W : random();
    return {n: 9, start, X: Float32Array.from({length: 9}, (_, j) => x + 3 * j), Y: new Float32Array(9).fill(y)};
  });
};
// The share of the drawn strokes that has its colour at p: each sample of a drawn stroke counts once, with the colour of its cell of the soft area.
// The page does not draw them all: none in a block of lettering near the place where the colour begins, none beyond the right edge of a narrow screen.
// The layout gives the table the room of the strokes that it draws, cell by cell (table(many)).
const drawnOnly = (s) => !(s.X[0] < 640 && s.Y[0] < 460) && s.X[0] < 1180;
const area = (order, options = {}) => {
  const S = strokes(order), {amount, table, FW, FH} = new Function('S', 'W', 'H', 'o', amounts + "\nreturn {amount, FW, FH, table: typeof table === 'function' ? table : null};")(S, W, H, options);
  const cells = S.filter(drawnOnly).flatMap((s) => Array.from(s.X, (x, j) => (s.Y[j] / H * FH | 0) * FW + Math.min(FW - 1, x / W * FW | 0)));
  const many = new Float32Array(FW * FH);
  for (const cell of cells) many[cell]++;
  if (table) table(many);
  return {cells, amount, FW, FH};
};
const sheet = (order, options) => {
  const {cells, amount} = area(order, options);
  return (p) => p <= 0 ? 0 : p >= 1 ? 1 : cells.reduce((sum, cell) => sum + amount(p, cell), 0) / cells.length;
};

const SECONDS = 185, LOUD = Array.from({length: 120}, (_, i) => Math.round(8 + 80 * Math.sin(Math.PI * i / 119) ** 2) / 100);
const near = (got, want, why) => assert.ok(Math.abs(got - want) <= .1 * want + 1e-9, why + ': the sheet shows ' + got.toFixed(3) + ' of its colour, the pace asks ' + want.toFixed(3));

test('the colour that the sheet shows is the share that the pace asks, within a tenth of it, at 0, 25, 50, 75 and 100 % of the piece', () => {
  for (const order of ['corner', 'across', 'any']) {
    const shows = sheet(order);
    for (const reach of [0, .25, .5, .75, 1]) {
      const asked = share('prototype', reach, SECONDS, LOUD);
      near(shows(asked), asked, order + ', at ' + reach * 100 + ' % of the piece');
    }
  }
});

test('the colour begins in the box that the night names, spreads round it, and keeps the pace', () => {
  const from = [.7, .6, .8, .7], {amount, FW, FH} = area('corner', {from}), at = (x, y) => amount(.12, Math.floor(y * FH) * FW + Math.floor(x * FW));
  assert.ok(at(.75, .65) > .8 && at(.85, .65) > .5 && at(.1, .1) < .02 && at(.27, .33) < .02, [at(.75, .65), at(.85, .65), at(.1, .1), at(.27, .33)].join(' '));
  for (const reach of [.25, .5, .75]) near(sheet('corner', {from})(reach), reach, 'from a box, at ' + reach);
});

test('the share at a quarter, a half and three quarters of the piece is clearly different', () => {
  const [quarter, half, three] = [.25, .5, .75].map((reach) => sheet('corner')(share('prototype', reach, SECONDS, LOUD)));
  assert.ok(half - quarter > .2 && three - half > .2, 'a quarter ' + quarter.toFixed(3) + ', a half ' + half.toFixed(3) + ', three quarters ' + three.toFixed(3));
});

test('a seek from 90 % back to 10 % of the piece: the sheet shows the share of 10 %, within a tenth of it, with and without reduced motion', () => {
  for (const calm of [false, true]) {
    const heard = {}, frames = [], painted = [], shows = sheet('corner');
    let clock = 0;
    const document = {addEventListener: (type, listener) => { (heard[type] ||= []).push(listener); }};
    const bar = {dataset: {seconds: String(SECONDS), shape: LOUD.map((value) => Math.round(value * 100)).join(' ')}};
    // The page finds the bar with a function whose name is one character, char code 36.
    const names = ['document', 'calm', 'pace', String.fromCharCode(36), 'engraving', 'requestAnimationFrame', 'performance'];
    new Function(...names, pace + '\n' + round)(document, {matches: calm}, undefined, () => bar, {colour: (p) => painted.push(p)}, (step) => frames.push(step), {now: () => clock});
    for (const reach of [.9, .1]) {
      for (const listener of heard.reach) listener({detail: {reach}});
      for (let i = 0; i < 1000 && frames.length; i++) { clock += 16; frames.shift()(clock); }
    }
    near(shows(painted[painted.length - 1]), share('prototype', .1, SECONDS, LOUD), (calm ? 'reduced motion' : 'normal play') + ', at 10 % after 90 %');
  }
});
