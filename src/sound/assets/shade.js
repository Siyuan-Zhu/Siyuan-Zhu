/* Opens the shade over the photograph (shade.css): with the piece, along the corners in data-course (shade.py; data-cover is the mask), and where a hand rests on the picture. What the piece has opened stays open.
   It stands in the head, so that the shade is there before the photograph is. data-shade says who opens it: nobody but the piece (empty), a hand, or the keyboard, which opens all. */
(() => {
  const root = document.documentElement, state = root.dataset, {course: corners, cover} = document.currentScript.dataset, course = JSON.parse(corners);
  const HOLD = 260, MOVED = 10, LEAST = 80, reaches = () => Math.max(170, Math.min(340, innerWidth * .21));
  state.shade = '';
  const open = (reach) => {
    const next = course.findIndex(([place]) => place > reach);
    if (next < 0) return 1;
    const [[from, was], [to, is]] = [course[next - 1], course[next]];
    return was + (is - was) * (reach - from) / (to - from);
  };
  let opened = 0;
  document.addEventListener('reach', ({detail: {reach}}) => {
    opened = Math.max(opened, open(reach));
    document.querySelector('.shade').style.setProperty('--opened', opened.toFixed(4));
  });

  // The button on the photograph is made when the document is ready (composed.js), and the window hears of that last.
  addEventListener('DOMContentLoaded', () => {
    // A browser draws nothing of a layer whose mask is still on its way, and the room would show whole and then go dark. So the shade lies over all of it until the mask is there.
    const mask = new Image();
    mask.crossOrigin = 'anonymous';   // asked for as the style asks, so that it comes once
    mask.src = cover;
    mask.decode().then(() => { state.cover = ''; }, () => {});
    const figure = document.querySelector('figure'), button = document.querySelector('.alone');
    if (!button) return;
    const under = document.createElement('span'), again = figure.querySelector('img').cloneNode();
    under.className = 'under';
    under.setAttribute('aria-hidden', 'true');
    again.alt = '';
    under.append(again);
    figure.append(under);

    let finger = null, start = null, wait = 0, rests = false, rested = false;
    // What a hand opens ends before the letters, so that their ground stays even.
    const closed = () => button.matches(':focus-visible') ? 'all' : '';
    const show = ({clientX: x, clientY: y}) => {
      const boxes = [...document.querySelectorAll('.word span,.phrase,.sound,footer')].map((one) => one.getBoundingClientRect()).filter(({width}) => width), place = figure.getBoundingClientRect();
      const far = Math.min(reaches(), ...boxes.map((box) => Math.hypot(Math.max(box.left - x, 0, x - box.right), Math.max(box.top - y, 0, y - box.bottom))));
      if (far < LEAST) { state.shade = closed(); return; }
      for (const [name, value] of [['--hx', x - place.left], ['--hy', y - place.top], ['--hr', far]]) under.style.setProperty(name, `${Math.round(value)}px`);
      state.shade = 'hand';
    };
    const leave = () => { clearTimeout(wait); finger = null; rests = false; state.shade = closed(); };

    button.addEventListener('pointerdown', (event) => {
      if (event.button || !event.isPrimary || event.pointerType === 'mouse') return;   // a second finger moves nothing
      leave();
      rested = false;
      finger = event.pointerId;
      start = {x: event.clientX, y: event.clientY};
      if (opened === 1 || 'alone' in state || getComputedStyle(under).display === 'none') return;   // nothing is left to open
      wait = setTimeout(() => { show(event); rests = rested = state.shade === 'hand'; }, HOLD);   // a finger that scrolls or taps asks for nothing
    });
    button.addEventListener('pointermove', (event) => {
      if (event.pointerType === 'mouse') { rested = false; show(event); return; }
      if (event.pointerId !== finger) return;
      if (rests) show(event); else if (Math.hypot(event.clientX - start.x, event.clientY - start.y) > MOVED) clearTimeout(wait);
    });
    // While a finger rests, the browser must not take it for a scroll.
    button.addEventListener('touchmove', (event) => { if (rests && event.cancelable) event.preventDefault(); }, {passive: false});
    button.addEventListener('contextmenu', (event) => { if (finger !== null) event.preventDefault(); });
    // A page isn't always told that a finger is gone, so every sign of it counts.
    for (const name of ['pointerup', 'pointercancel', 'lostpointercapture']) addEventListener(name, (event) => { if (event.pointerId === finger) leave(); }, true);
    for (const name of ['touchend', 'touchcancel']) addEventListener(name, (event) => { if (!event.touches.length && finger !== null) leave(); }, true);
    for (const name of ['blur', 'pagehide']) addEventListener(name, leave);
    document.addEventListener('visibilitychange', () => { if (document.hidden) leave(); });
    button.addEventListener('pointerleave', ({pointerType}) => { if (pointerType === 'mouse') leave(); });
    // The lift of a finger that rested is no press on the photograph (composed.js).
    addEventListener('click', (event) => { if (rested && event.detail && event.target === button) event.stopImmediatePropagation(); rested = false; }, true);
    for (const name of ['focus', 'blur']) button.addEventListener(name, leave);
  });
})();
