/* The drawn page. The answer of the server is the photograph page. Before the first paint this script turns it into the drawn one;
   whatever fails after that, it gives the photograph page back, without a word. engraving.js draws; bar.js says how far the piece is. */
(() => {
  const root = document.documentElement, state = root.dataset, ground = document.currentScript.dataset.ground, began = performance.now();
  // The pace of the colour while the piece plays: prototype (the default), press, even, answer or music. See "pace: begin" below.
  const pace = document.currentScript.dataset.pace;
  const before = {space: 'whole', place: state.place, side: state.side, template: state.template, credits: state.credits};
  const bars = [...document.querySelectorAll('meta[name=theme-color]')].map((meta) => ({meta, content: meta.content, play: meta.dataset.play}));
  const calm = matchMedia('(prefers-reduced-motion:reduce)');
  const soft = (value) => { const x = Math.max(0, Math.min(1, value)); return x * x * (3 - 2 * x); };
  const style = () => getComputedStyle(root);
  const $ = (selector) => document.querySelector(selector);
  for (const name of Object.keys(before)) delete state[name];
  state.layout = 'drawn';
  state.in = 'wait';
  for (const {meta} of bars) meta.content = meta.dataset.play = ground;
  let figure, photograph, canvas, engraving, late = 0, given = false, painted = false, fed = began, seen;

  // The one way back: the photograph page, as the server sent it. The photograph is asked for only now. Only before the drawing has painted anything:
  // after that a failure keeps what is drawn, however far it came, and frozen says why.
  const back = (why) => {
    if (given) return;
    // A bar that waits for room (data-room "wait" hides it) gets it now: no refit will come.
    if (painted) { state.frozen ??= why; if (state.room === 'wait') state.room = 'open'; return; }
    given = true;
    stop();
    if (figure) { for (const each of figure.querySelectorAll('canvas')) each.remove(); figure.removeAttribute('role'); figure.removeAttribute('aria-label'); }
    for (const {meta, content, play} of bars) { Object.assign(meta.dataset, {play, rest: content}); meta.content = state.state === 'plays' ? play : content; }
    for (const name of ['in', 'layout', 'room', 'face']) delete state[name];
    Object.assign(state, before, {picture: 'photograph', fallback: why});
    document.dispatchEvent(new Event('photograph'));
    dispatchEvent(new Event('resize'));
  };
  // From now on, and not from the end of the page: a script that never comes would keep the whole page waiting. Until then the ground and the words stand
  // in their drawn places, the drawing's area empty. Before the first paint the drawing is given up only when it stops arriving: 8 s without a new byte of the
  // drawing file (engraving.js calls alive for each chunk), or, until the drawing is asked for, without a resource of the page that has finished. Never while bytes come.
  const alive = () => { fed = performance.now(); };
  const stop = () => { clearTimeout(late); seen?.disconnect(); };
  const guard = () => { late = setTimeout(() => performance.now() - fed < 8000 ? guard() : back('late'), Math.max(50, fed + 8000 - performance.now())); };
  try { seen = new PerformanceObserver(alive); seen.observe({type: 'resource', buffered: true}); } catch {}
  guard();

  // The strokes were cut for the word's own face. Letters of another one, when that face is late or never comes, need a place cleared for them.
  const own = () => {
    const {fontFamily, fontStyle} = getComputedStyle($('.word')), plain = (name) => name.replace(/["']/g, '').trim().toLowerCase(), family = plain(fontFamily.split(',')[0]);
    return [...document.fonts].some((face) => face.status === 'loaded' && face.style === fontStyle && plain(face.family) === family);
  };

  // The share of a stroke that stays near some boxes of lettering: nothing in them, then more and more.
  const round = (boxes, sheet, unit) => {
    const spots = boxes.map(([left, top, right, bottom]) => [(left + right) / 2 - sheet.left, (top + bottom) / 2 - sheet.top, (right - left) / 2 + 32 * unit, (bottom - top) / 2 + 26 * unit]);
    const heart = spots[1] || spots[0];
    return (x, y) => {
      let near = 0;
      for (const [cx, cy, a, b] of spots) {
        const q = Math.pow(Math.abs((x - cx) / a) ** 2.5 + Math.abs((y - cy) / b) ** 2.5, .4);
        near += q <= 1 ? 1 : Math.exp(-Math.hypot(x - cx, y - cy) * (1 - 1 / q) / (30 * unit));
      }
      if (!near) return 1;
      if (near >= 1) return 0;
      // Uneven round the block, as a hand stops, and never a hole.
      const turn = Math.atan2(y - heart[1], x - heart[0]), hand = .84 + .3 * Math.sin(3 * turn + 1) + .22 * Math.sin(7 * turn + 2) + .08 * Math.sin(13 * turn);
      const far = Math.min(1, -Math.log(near) * 30 / 250 * Math.max(.2, hand));
      return far ** 1.5 * (2.1 - 1.1 * far);
    };
  };

  // Where the drawing thins out and ends, in CSS pixels of the canvas: at the edge of its sheet, round each line of lettering, above the credits.
  // The music has a place only when its bar is on the page. fitted tells what the drawing was measured for.
  let weigh = () => 1, fitted = '';
  const measure = () => {
    const kind = state.drawing, sheet = canvas.getBoundingClientRect(), unit = sheet.height / 900, wide = style().getPropertyValue('--wide').trim() === '1';
    const range = document.createRange(), tops = [], lines = [], mine = own(), within = kind === 'sky' || kind === 'free';
    const add = (box) => { if (box.width > 1) { tops.push(box.top); lines.push([box.left, box.top, box.right, box.bottom]); } };
    const word = $('.word').getBoundingClientRect(), size = parseFloat(getComputedStyle($('.word')).fontSize), middle = (word.top + word.bottom) / 2;
    const note = (...of) => { fitted = JSON.stringify([kind, wide, mine, of.flat(2).map(Math.round)]); };
    state.face = mine ? 'own' : 'other';
    if (!within) lines.push([word.left, middle - size * .38, word.right, middle + size * .42]);
    range.selectNodeContents($('.phrase'));
    for (const box of range.getClientRects()) add(box);
    if (state.sound === 'here' && $('.title')) { range.selectNodeContents($('.title')); add(range.getBoundingClientRect()); add($('.bar').getBoundingClientRect()); }
    if (within) {
      // These drawings have no soft edge round the word, so the place for strange letters reaches beyond the corners of their box.
      const air = (word.right - word.left) * .17, clear = mine ? () => 1 : round([[word.left - air, middle - size * .6, word.right + air, middle + size * .6]], sheet, unit);
      const foot = kind === 'free' && wide ? Math.min(...tops) - sheet.top : 0;
      weigh = foot ? (x, y) => (soft((foot + 6 * unit - y) / (210 * unit)) * .96 + .04 * soft((foot + 50 * unit - y) / (50 * unit))) * clear(x, y) : clear;
      return note(foot, mine ? [] : [word.left - sheet.left, word.right - sheet.left]);
    }
    // The drawing ends above the highest of the small lines: a long name takes several.
    const small = [$('#back'), ...document.querySelectorAll('dl > div')].map((each) => each.getBoundingClientRect()).filter((box) => box.height);
    const foot = wide ? Math.min(...small.map((box) => box.top)) - sheet.top : 1e5, low = style().colorScheme === 'light' ? 190 : 70;
    const inside = lines.filter((box) => box[1] < sheet.bottom);
    if (kind === 'inside' && inside.length) {
      // No crumbs of drawing between the lettering and an edge that is near.
      const left = Math.min(...inside.map((box) => box[0])), right = Math.max(...inside.map((box) => box[2])), last = inside[inside.length - 1];
      for (const box of inside) {
        if (left - sheet.left < 170 * unit) box[0] = left;
        if (sheet.right - right < 170 * unit) box[2] = right;
      }
      if (sheet.bottom - last[3] < 190 * unit) last[3] = sheet.bottom;
    }
    const clear = round(inside, sheet, unit);
    weigh = (x, y) => {
      const u = x / unit, v = y / unit, side = Math.min(u, 1350 - u) / 210, end = Math.min(v / 150, (900 - v) / low);
      const edge = soft(1 - Math.hypot(Math.max(0, 1 - side), Math.max(0, 1 - end))) * soft((foot - y) / (36 * unit));
      return edge && edge * clear(x, y);
    };
    note(foot, inside.map(([left, top, right, bottom]) => [left - sheet.left, top - sheet.top, right - sheet.left, bottom - sheet.top]));
  };

  // The colour follows the place of the music (bar.js sends it), back as well as forth. How fast it comes is the pace that the switch names (PACE, or
  // data-pace on this script). With reduced motion the share is the same; each change appears at once, without easing (step).
  // pace: begin
  // How much of the sheet has its colour when the reader has reached this share of the piece. Each pace gives 0 at the start and 1 at the end, and
  // never less for a later place. press (until 20 December): in the first 4 seconds more than a quarter of the sheet opens, so that the press is answered where
  // the reader sees it; the piece brings the rest. even: the share of the time. answer: 5 % in the first 1.5 s, then the rest in even steps.
  // music: the share of the loudness (data-shape on the bar) that has sounded; without a loudness it is even. prototype: the rule of the approved
  // prototype pages (18-19 December): 5.5 % in the 4 s after the sound starts, then the rest at a rate that grows with the loudness and with how much a
  // passage stands out from the 7 s round it; nothing in silence; whole 1.2 s before the end. The loudness is from 0 to 1.
  const PACES = ['press', 'even', 'answer', 'music', 'prototype'], PACE = 'prototype';
  // A missing or unknown name gets the default.
  const named = (name) => PACES.includes(name) ? name : PACE;
  const rates = new WeakMap();
  const heard = (shape, seconds) => {
    if (!shape || !shape.length || !shape.every((value) => value >= 0)) return null;
    let made = rates.get(shape);
    if (made && made.seconds === seconds) return made;
    const n = shape.length, dt = seconds / n, k = Math.max(1, Math.round(7 / dt));
    const mean = (values) => { const sums = [0]; for (const value of values) sums.push(sums[sums.length - 1] + value); return values.map((_, i) => { const a = Math.max(0, i - k), b = Math.min(n, i + k + 1); return (sums[b] - sums[a]) / (b - a); }); };
    const near = mean(shape), spread = mean(shape.map((value, i) => Math.abs(value - near[i]))), sum = [0];
    for (let i = 0; i < n; i++) sum.push(sum[i] + (shape[i] < .02 ? 0 : (.3 + .7 * shape[i]) * (.3 + .7 * (1 + Math.tanh(1.3 * (shape[i] - near[i]) / (spread[i] + .03))))));
    made = sum[n] > 0 ? {seconds, sum, onset: Math.min(1.5, Math.max(0, shape.findIndex((value) => value > .04) * dt))} : null;
    if (made) rates.set(shape, made);
    return made;
  };
  const share = (asked, reach, seconds, shape) => {
    const name = named(asked);
    if (reach >= 1) return 1;
    if (name === 'even') return reach;
    if (name === 'answer') {
      const joint = 1.5 / seconds;
      if (!(joint < 1)) return reach;
      return reach < joint ? .05 * (1 - (1 - reach / joint) ** 2) : .05 + .95 * (reach - joint) / (1 - joint);
    }
    if (name === 'music') {
      const sum = shape && shape.length && shape.every((value) => value >= 0) ? shape.reduce((all, value) => all + value, 0) : 0;
      if (!(sum > 0)) return reach;
      const place = reach * shape.length, whole = Math.floor(place);
      let heard = (place - whole) * (shape[whole] || 0);
      for (let i = 0; i < whole; i++) heard += shape[i];
      return heard / sum;
    }
    if (name === 'prototype') {
      const t = reach * seconds, end = Math.max(1, seconds - 1.2), made = heard(shape, seconds);
      if (t >= end) return 1;
      if (t <= 0) return 0;
      let played = t / end, onset = 0;
      if (made) {
        const {sum} = made, n = sum.length - 1, x = t / end * n, i = Math.min(n - 1, Math.floor(x));
        played = (sum[i] + (sum[i + 1] - sum[i]) * (x - i)) / sum[n];
        onset = made.onset;
      }
      // A piece too short for the 4 s (never one that the chooser takes) opens over what it has, so that nothing jumps at the end.
      const opening = Math.max(0, Math.min(1, (t - onset) / Math.max(.5, Math.min(4, end - onset))));
      return .055 * (1 - (1 - opening) ** 2) + .945 * played;
    }
    return .28 * (1 - (1 - Math.min(1, reach * seconds / 4)) ** 2) + .72 * reach;
  };
  // pace: end
  // colour: begin
  const total = () => Number($('.bar').dataset.seconds);
  let loudness;
  const shape = () => loudness ??= ($('.bar').dataset.shape || '').split(' ').filter(Boolean).map((value) => value / 100);
  let goal = 0, colour = 0, frame = 0, last = 0;
  const step = (now) => {
    const part = calm.matches ? 1 : 1 - Math.exp(-Math.min(100, now - last) / 110);
    last = now;
    colour = Math.abs(goal - colour) < .003 ? goal : colour + (goal - colour) * part;
    engraving.colour(colour);
    frame = colour === goal ? 0 : requestAnimationFrame(step);
  };
  const follow = () => { if (engraving && !frame && colour !== goal) { last = performance.now(); frame = requestAnimationFrame(step); } };
  document.addEventListener('reach', ({detail: {reach}}) => {
    goal = share(pace, reach, total(), shape());
    follow();
  });
  // colour: end
  // Without a piece, or when its recording doesn't load, nothing would ever bring the colour. Then it comes by itself in four seconds, and the page stands as after the last sound.
  let filled = 0;
  const fill = (now = performance.now()) => {
    if (!engraving || goal >= 1 || ($('.bar') && state.music !== 'gone')) return;
    filled ||= now;
    goal = calm.matches ? 1 : Math.min(1, (now - filled) / 4000);
    follow();
    requestAnimationFrame(fill);
  };
  new MutationObserver(() => fill()).observe(root, {attributeFilter: ['data-music']});

  // The bar or the type has come after the drawing was measured. The old drawing lies over the new one and goes slowly, and the bar comes into its place.
  const refit = () => {
    const was = fitted;
    measure();
    if (fitted !== was) {
      const old = canvas.cloneNode(), gone = () => old.remove();
      old.getContext('2d').drawImage(canvas, 0, 0);
      canvas.after(old);
      engraving.layout().catch(() => back('canvas'));
      if (calm.matches) gone(); else old.animate([{opacity: 1}, {opacity: 0}], {duration: 1400, easing: 'ease-in-out', fill: 'forwards'}).finished.then(gone, gone);
    }
    if (state.room === 'wait') state.room = 'open';
  };
  const changed = () => { if (!given && engraving && !state.frozen) try { refit(); } catch { back('canvas'); } };
  new MutationObserver(() => {
    // Only a drawing that is laid out makes room at once (refit); in its cut, or frozen, it never would, and the bar would stay hidden.
    if (given || state.sound !== 'here' || state.in !== 'done' || state.frozen) return;
    state.room = 'wait';
    changed();
  }).observe(root, {attributeFilter: ['data-sound']});

  const draw = async () => {
    if (given) return;
    figure = $('figure');
    photograph = $('figure img');
    if (style().getPropertyValue('--drawn').trim() !== '1' || !style().getPropertyValue('--size').trim()) return back('no style');
    if (!window.engraving) return back('no script');
    canvas = document.createElement('canvas');
    figure.setAttribute('role', 'img');
    figure.setAttribute('aria-label', 'An engraving of ' + photograph.alt.replace(/^The /, 'the '));
    figure.prepend(canvas);
    // From here only the drawing's own bytes count: other requests that a loaded page makes say nothing about the drawing.
    seen?.disconnect();
    alive();
    const [made] = await Promise.all([
      window.engraving(canvas, {file: figure.dataset.file, ink: figure.dataset.ink, night: figure.dataset.night, loose: state.drawing === 'under' || state.drawing === 'inside',
        place: (width) => ({s: width / 1350, x: 0, y: 0}), weight: (x, y) => weigh(x, y), progress: alive}),
      Promise.race([document.fonts.ready, new Promise((done) => setTimeout(done, 1200))]),
    ]);
    if (given) return;
    stop();
    measure();
    // Words that a slow line has shown already do not come a second time.
    state.in = performance.now() - began < 700 ? 'cut' : 'late';
    // The cut paints from its first frame; a layout (reduced motion, a hidden tab) has painted only once it is done, and before that a failure is the photograph.
    const quick = calm.matches || document.hidden;
    painted = !quick;
    // A failure in the cut keeps what is drawn (back), and the colour goes on following the music with what the drawing can still show.
    try { await (quick ? made.layout() : made.arrive(2200)); } catch (error) { if (painted) { engraving = made; follow(); } throw error; }
    painted = true;
    if (given) return;
    engraving = made;
    state.in = 'done';
    follow();
    fill();
    refit();
    document.fonts.addEventListener('loadingdone', changed);
    let wait = 0, width = innerWidth, height = innerHeight;
    const again = () => { if (state.frozen) return; try { measure(); made.layout().catch(() => back('canvas')); } catch { back('canvas'); } };
    addEventListener('resize', () => {
      clearTimeout(wait);
      wait = setTimeout(() => {
        // The address bar of a phone comes and goes; the picture does not follow it.
        if (given || (innerWidth === width && innerWidth < 700 && Math.abs(innerHeight - height) < 120)) return;
        width = innerWidth;
        height = innerHeight;
        again();
      }, 120);
    });
    canvas.addEventListener('contextrestored', again);
  };
  document.addEventListener('DOMContentLoaded', () => draw().catch((error) => back(String(error.message).split(' ')[0] || 'failed')));
})();
