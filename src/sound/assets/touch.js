/* What a hand finds on the picture (data-touch, touch.css). This script only says where the hand is (data-hand), how far the ground has drawn back (--open), how far the light has come in (--come),
   and whether the word says what it means (data-says).
   stay: where a hand rests, the ground draws back from the photograph. linger: the light gathers while a hand is still, and draws back when it moves. sense: the sentence gives its place to what the word
   itself says, and a word that a light stands beside is lit. The photograph keeps its own light.
   A pointer that lies still rests, so does a finger that stays, and so does the keyboard's focus. A short press takes the word away, as on every page; a finger's press on the word asks it instead. */
(() => {
  const root = document.documentElement, {touch, moves} = root.dataset, GONE = {x: Infinity, y: 0}, STILL = 280, PRESS = 600, MOVED = 8, AFTER = 1600;
  const OPEN = {near: .16, rest: 1, held: 1}, COME = {near: .22, rest: 1, held: 1};
  document.addEventListener('DOMContentLoaded', () => {
    const button = document.createElement('button');
    let hand = 'away', down = null, late = false, alone = false, asked = false, still = 0, spot = null;
    const set = (name, value) => root.style.setProperty(name, value);
    const show = (next = hand) => {
      root.dataset.hand = hand = next;
      if (touch === 'stay') set('--open', alone ? 1 : OPEN[hand] || 0);   // without its word the page shows the photograph, wherever the hand is
      if (moves === 'light' && touch !== 'stay') set('--come', asked ? 1 : COME[hand] || 0);
      if (touch === 'sense') root.toggleAttribute('data-says', !alone && (asked || hand === 'rest' || hand === 'held'));
      root.toggleAttribute('data-alone', alone);
      button.setAttribute('aria-pressed', alone);
    };
    const later = (next, after) => { clearTimeout(still); still = setTimeout(() => show(next), after); };
    const leave = (after = 0) => { if (after) later('away', after); else { clearTimeout(still); show('away'); } };
    // A mouse is near when it moves and rests when it lies still; a tremble is no movement, nor is the first word of a pointer that lay there when the page came.
    const near = ({clientX, clientY}) => {
      if (!spot) { spot = {x: clientX, y: clientY}; return; }
      if (Math.hypot(clientX - spot.x, clientY - spot.y) < (hand === 'rest' ? MOVED : 2)) return;
      spot = {x: clientX, y: clientY};
      if (hand !== 'near') show('near');
      later('rest', STILL);
    };
    const onWord = ({x, y}) => [...document.querySelectorAll('.word span, .phrase')].some((one) => { const box = one.getBoundingClientRect(); return x > box.left && x < box.right && y > box.top && y < box.bottom; });

    button.type = 'button';
    button.className = 'alone';
    button.style.touchAction = 'manipulation';
    button.setAttribute('aria-label', 'Show the photograph without the word');
    button.addEventListener('pointerdown', (event) => {
      if (event.button) return;
      down = {x: event.clientX, y: event.clientY, at: event.timeStamp, finger: event.pointerType !== 'mouse'};
      button.setPointerCapture(event.pointerId);
      if (hand === 'away') show('near');
      later('held', STILL);   // a thumb that only scrolls past is not yet a hand that rests
    });
    button.addEventListener('pointermove', (event) => { if (!(down && !down.over) && event.pointerType === 'mouse') near(event); });
    // The light that a finger's tap has called stays for a moment, or a tap would show nothing. A word that was asked says so by itself, and falls silent at once.
    button.addEventListener('pointerup', (event) => {
      if (!down) return;
      const brief = event.timeStamp - down.at <= PRESS && Math.hypot(event.clientX - down.x, event.clientY - down.y) <= MOVED;
      late = !brief;
      if (!down.finger) { show('near'); later('rest', STILL); } else if (brief && touch !== 'sense') { show('rest'); leave(AFTER); } else leave();
      down = {...down, over: true};
    });
    button.addEventListener('pointerleave', (event) => { if (event.pointerType === 'mouse' && !(down && !down.over)) { spot = GONE; leave(); } });
    button.addEventListener('pointercancel', () => { down = null; leave(); });
    button.addEventListener('contextmenu', (event) => { if (down && !down.over) event.preventDefault(); });
    // The keyboard's press has no detail and always counts.
    button.addEventListener('click', ({detail}) => {
      const from = detail ? down : null;
      down = null;
      if (detail && late) { late = false; return; }
      if (asked) asked = false; else if (touch === 'sense' && !alone && from?.finger && onWord(from)) asked = true; else alone = !alone;
      show();
    });
    button.addEventListener('focus', () => { if (button.matches(':focus-visible')) show('rest'); });
    button.addEventListener('blur', () => leave());
    document.addEventListener('keydown', (event) => { if (event.key === 'Escape') { alone = asked = false; show(); } });
    show();
    document.querySelector('figure').after(button);
  });
})();
