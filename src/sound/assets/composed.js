/* The composed page (composed.css). It stands in the head: before the first paint it says whether a drawing takes the photograph's place, so that nothing is
   shown twice. engraving.js draws, bar.js says how far the piece is. Whatever fails, the photograph is there. */
(() => {
  const root = document.documentElement, state = root.dataset, given = {...document.currentScript.dataset}, $ = (selector) => document.querySelector(selector);
  const calm = matchMedia('(prefers-reduced-motion:reduce)'), upright = matchMedia('(max-aspect-ratio:1/1)'), flat = matchMedia('(max-height:480px) and (min-aspect-ratio:3/2)');
  const soft = (value) => { const x = Math.max(0, Math.min(1, value)); return x * x * (3 - 2 * x); };
  if (given.wide) Object.assign(state, {picture: 'drawing', in: 'wait'});
  // A word that has a place on the photograph on a phone stands at its foot on an upright tablet, on the ground, and the light falls on it from there (data-tablet).
  if ('tablet' in state) {
    const tablet = matchMedia('(max-aspect-ratio:1/1) and (min-width:700px)'), falls = state.falls;
    const stand = () => { if (tablet.matches) state.phone = 'foot'; else delete state.phone; if (falls) state.falls = tablet.matches ? state.tablet : falls; };
    stand();
    tablet.addEventListener('change', stand);
  }
  const back = (why) => { if (state.picture === 'photograph') return; Object.assign(state, {picture: 'photograph', fallback: why, in: 'done'}); document.querySelectorAll('figure canvas').forEach((canvas) => canvas.remove()); };

  // An arrival comes once: whatever becomes of the recording later, the page keeps that its bar was there.
  new MutationObserver((_, mine) => { if (state.sound === 'here') { state.begun = ''; mine.disconnect(); } }).observe(root, {attributeFilter: ['data-sound']});

  // How much of the drawing has its colour at a place of the piece: a first answer in four seconds, then as much as has sounded, loud passages more.
  const share = (reach) => {
    const {seconds, shape = ''} = $('.bar').dataset, loud = shape.split(' ').filter(Boolean).map((value) => .3 + value / 100);
    if (reach <= 0 || reach >= 1) return Math.min(1, Math.max(0, reach));
    let heard = reach;
    if (loud.length) {
      const at = reach * loud.length, whole = Math.floor(at), sum = (values) => values.reduce((all, value) => all + value, 0);
      heard = (sum(loud.slice(0, whole)) + (at - whole) * (loud[whole] || 0)) / sum(loud);
    }
    return .08 * (1 - (1 - Math.min(1, reach * seconds / 4)) ** 2) + .92 * heard;
  };
  let made = null, goal = 0, colour = 0, frame = 0, last = 0, turnOf = 0;
  // Without a piece, or when its recording doesn't load, nothing would ever bring the colour. Then it comes by itself in four seconds, and the page stands as after the last sound.
  const silent = () => !$('.bar') || state.music === 'gone';
  const step = (now) => {
    const since = Math.min(100, now - last);
    colour = calm.matches || Math.abs(goal - colour) < .003 ? goal : silent() ? Math.min(goal, colour + since / 4000) : colour + (goal - colour) * (1 - Math.exp(-since / 160));
    last = now;
    made.colour(colour);
    frame = colour === goal ? 0 : requestAnimationFrame(step);
  };
  const follow = () => { if (given.from && silent()) goal = 1; if (made && !frame && colour !== goal) { last = performance.now(); frame = requestAnimationFrame(step); } };
  document.addEventListener('reach', ({detail: {reach}}) => { if (given.from) goal = share(reach); follow(); });
  new MutationObserver(follow).observe(root, {attributeFilter: ['data-music']});

  const draw = async (first) => {
    follow();   // with less motion the drawing is laid out at once, and in its colour when no piece will bring it
    const turn = ++turnOf, figure = $('figure'), style = getComputedStyle(document.body), [base, seen, left, size, bear, ...focus] = ['--wky', '--seen', '--wkx', '--wk', '--bear', '--fx', '--fy'].map((name) => Number(style.getPropertyValue(name)));
    const file = flat.matches ? given.flat : upright.matches ? state.phone ? given.flat : given.upright : given.wide, canvas = document.createElement('canvas'), {fontStyle, fontWeight, fontFamily} = getComputedStyle($('.word')), letters = `${fontStyle} ${fontWeight} 40px ${fontFamily.split(',')[0]}`;
    canvas.hidden = !first;   // after a change of the window the old drawing stays until the new one is laid out (composed-where.css keeps the room)
    figure.append(canvas);
    // The lines grow thin toward the foot and stay under it as a trace, so that the ground is the picture's own and small letters can be read on it. A sentence under the word has a calm ground of its own
    // (composed-picture.css), so the drawing goes on below it.
    const low = state.sentence === 'bar' ? '.phrase' : $('.sound') ? '.sound' : 'footer';
    let foot = 0;
    // On a wide window the style has moved the sheet until the word is seen whole, so there the lines go by the word. Its box begins --bear before its first letter.
    const place = (w, h) => {
      if (flat.matches) return aside(w, h);
      const s = Math.max(w / 1350, h / 900), apart = state.phone && upright.matches;
      foot = apart ? Infinity : $(low).getBoundingClientRect().top + scrollY + h * .01;
      if (upright.matches) return {s, x: (w - 1350 * s) * focus[0], y: (h - 900 * s) * focus[1]};
      const word = $('.word').getBoundingClientRect(), room = figure.getBoundingClientRect();
      return {s, x: word.left - room.left - 1350 * s * (left - size * bear), y: word.top - room.top - 900 * s * base};
    };
    const aside = (w, h) => { const box = w * .57, s = Math.max(box / 1350, h / 900), wide = 1350 * s, held = (value, least, most) => Math.max(least, Math.min(most, value)), y = (h - 900 * s) * focus[1]; foot = Infinity; return {s, y, x: state.flat ? held(w - box * .36 - wide * seen, w - wide, w - box) : held(box * .36 - wide * seen, box - wide, 0)}; };
    const weight = (x, y) => .1 + .9 * soft((foot - y) / (canvas.offsetHeight * .3));
    const [next] = await Promise.all([window.engraving(canvas, {file, ink: given.ink, night: given.night, from: given.from && JSON.parse(given.from), place, weight}),
      Promise.race([document.fonts.load(letters), new Promise((done) => setTimeout(done, 4000))])]);
    // The lines were cut for the word's own letters. Without them the photograph is the better page.
    if (!document.fonts.check(letters)) throw Error('letters');
    if (turn !== turnOf) return canvas.remove();
    state.in = 'cut';
    if (first && !calm.matches && !document.hidden) await next.arrive(2400); else { next.colour(goal); await next.layout(); }
    if (turn !== turnOf) return canvas.remove();
    canvas.hidden = false;
    for (const old of figure.querySelectorAll('canvas')) if (old !== canvas) old.remove();
    made = next;
    colour = made.p;
    state.in = 'done';
    follow();
  };
  const drawn = (first) => { const mine = turnOf + 1; draw(first).catch((error) => { if (mine === turnOf) back(String(error.message).split(' ')[0] || 'failed'); }); };

  document.addEventListener('DOMContentLoaded', () => {
    const photograph = $('figure img');
    // The arrival of the photograph starts when it is there, or after five seconds.
    if (!given.wide && !photograph.complete) {
      state.wait = '';
      const come = () => { delete state.wait; };
      photograph.addEventListener('load', come);
      photograph.addEventListener('error', come);
      setTimeout(come, 5000);
    }
    const gone = () => { state.photo = 'none'; };
    photograph.addEventListener('error', gone);
    if (photograph.complete && !photograph.naturalWidth && !given.wide) gone();
    // A press on the picture shows it without the word: of a drawing, the photograph that it was made from. The next press, or Escape, brings the word back.
    // On a night whose file names another touch, touch.js makes the button.
    if (state.touch) return;
    const button = document.createElement('button');
    button.type = 'button';
    button.className = 'alone';
    button.setAttribute('aria-label', 'Show the photograph without the word');
    // The photograph behind a drawing is asked for by the hand that comes near, and the drawing stays until it can be shown.
    let pressed = false;
    const press = async (on) => {
      pressed = on;
      button.setAttribute('aria-pressed', on);
      if (on && state.picture === 'drawing') {
        photograph.loading = 'eager';
        const there = await photograph.decode().then(() => true, () => false);
        if (!pressed) return;
        if (!there) return press(false);
      }
      root.toggleAttribute('data-alone', on);
    };
    // A short press on one spot counts. A hand that rested on the photograph or was drawn across it asked for nothing. The keyboard's press has no detail and always counts.
    let down = null;
    button.addEventListener('pointerdown', ({clientX: x, clientY: y, timeStamp: at}) => { down = {x, y, at}; });
    button.addEventListener('click', ({detail, clientX, clientY, timeStamp}) => {
      const rested = detail && down && (timeStamp - down.at > 600 || Math.hypot(clientX - down.x, clientY - down.y) > 8);
      down = null;
      if (!rested) press(!pressed);
    });
    button.addEventListener('pointerenter', () => { photograph.loading = 'eager'; });
    document.addEventListener('keydown', (event) => { if (event.key === 'Escape') press(false); });
    press(false);
    $('figure').after(button);
    if (!given.wide) return;
    drawn(true);
    let wait = 0, seen = [innerWidth, innerHeight, upright.matches];
    addEventListener('resize', () => {
      clearTimeout(wait);
      wait = setTimeout(() => {
        // The address bar of a phone comes and goes; the picture does not follow it.
        if (state.picture === 'photograph' || (innerWidth === seen[0] && upright.matches === seen[2] && Math.abs(innerHeight - seen[1]) < (innerWidth < 700 && upright.matches ? 120 : 1))) return;
        seen = [innerWidth, innerHeight, upright.matches];
        drawn(false);
      }, 150);
    });
  });
})();
