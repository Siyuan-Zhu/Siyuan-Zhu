/* The bar drives the page's own audio element, which is hidden. The bar comes in at load; a recording that answers with an error takes it away. */
(() => {
  const root = document.documentElement, $ = (selector) => document.querySelector(selector);
  const sound = $('.sound'), bar = $('.bar'), audio = $('.plain'), mark = $('.mark'), track = $('.track'), time = $('.time'), title = $('.title');
  // The status for a screen reader, in the page from the start so that a change in it is read (clipped off the screen: .said in page.css).
  const said = document.createElement('span');
  said.className = 'said';
  said.setAttribute('role', 'status');
  bar.append(said);
  const total = Number(bar.dataset.seconds);
  // The browser's media controls (a lock screen, a headset) name the piece from the first play on, with what the bar holds. Nothing before it,
  // and nothing in a browser without them.
  let told = false;
  const tell = () => {
    if (told) return;
    told = true;
    if (typeof navigator !== 'object' || !('mediaSession' in navigator) || !window.MediaMetadata) return;
    const {title, artist, album} = bar.dataset;
    // On a drawn night a square of the drawing at four sizes, none once the page shows the photograph; else the square of the night's icon, when it has one.
    // It lies in a template, so no browser loads it before now.
    const art = $('#art'), picture = art && (root.dataset.picture !== 'photograph' || 'photograph' in art.dataset) && art.content.querySelector('img');
    const artwork = picture ? (picture.getAttribute('srcset') || '').split(',').map((part) => part.trim().split(/\s+/)).filter(([src, wide]) => src && /^\d+w$/.test(wide || ''))
      .map(([src, wide]) => ({src, sizes: parseInt(wide, 10) + 'x' + parseInt(wide, 10), type: 'image/webp'})) : [];
    navigator.mediaSession.metadata = new window.MediaMetadata(artwork.length ? {title, artist, album, artwork} : {title, artist, album});
  };
  const shape = (bar.dataset.shape || '').split(' ').filter(Boolean).map((value) => value / 100);
  const chrome = document.querySelectorAll('meta[name=theme-color]');
  // The three states of the sound: ready, plays, paused. Once the time has moved in this play the state is "plays" until the reader stops it, the browser
  // pauses it, the piece ends, or the page gives up for good (the second 12 s): a standstill does not change what a press does. Before the first
  // movement it stays ready (after a first press) or paused (after a pause), and the mark says Play. At the end the bar is ready again.
  const MOVING = 450, GIVE_UP = 12000;
  const now = () => performance.now();
  let stale = false, wanted = false, started = false, state = 'ready', stillSince = now(), lastMove = -Infinity, moved = false, lastTime = 0, resumeAt = 0, tries = 0;
  let pressedAt = 0, lastSecond = -1, frame = 0, watchdog = 0, again = 0, loading = false, reloading = false, arrived = false, broken = false;

  const clock = (value) => Math.floor(value / 60) + '′' + String(Math.floor(value % 60)).padStart(2, '0') + '″';
  const spoken = (value) => {
    const minutes = Math.floor(value / 60), seconds = Math.floor(value % 60);
    return (minutes ? minutes + (minutes === 1 ? ' minute ' : ' minutes ') : '') + seconds + (seconds === 1 ? ' second' : ' seconds');
  };
  const sounding = () => wanted && moved && !audio.paused && !audio.ended;
  // The recent movement of the time decides about giving up only (check), never what the mark shows.
  const recent = () => now() - lastMove < MOVING;
  // After a first press the bar stays ready until the time moves; a stop in the middle of the piece, or a pause, shows paused.
  const current = () => audio.ended ? 'ready' : sounding() ? 'plays' : wanted && state === 'ready' ? 'ready' : started ? 'paused' : 'ready';
  const setValue = () => {
    track.setAttribute('aria-valuenow', Math.floor(audio.currentTime));
    track.setAttribute('aria-valuetext', spoken(audio.currentTime) + ' of ' + spoken(total));
  };
  // How loud the recording is around this moment, 0 to 1. The ground follows it.
  const level = (part) => {
    if (!shape.length) return .5;
    const middle = part * (shape.length - 1), near = shape.slice(Math.max(0, Math.floor(middle) - 2), Math.ceil(middle) + 3);
    return near.reduce((sum, value) => sum + value, 0) / near.length;
  };
  // The picture follows the place of the music, back as well as forth, the same with reduced motion. At the end the page goes back to 0 by itself
  // (started is false then): the picture stays whole until the next press or seek.
  const calm = matchMedia('(prefers-reduced-motion:reduce)');
  let reach = 0, shown = 0;
  const follow = (part = Math.min(1, audio.currentTime / total)) => {
    if (started) reach = part;
    if (reach === shown) return;
    shown = reach;
    root.style.setProperty('--reach', reach.toFixed(4));
    document.dispatchEvent(new CustomEvent('reach', {detail: {reach}}));
  };
  // Strokes: the piece counted in fives, five seconds a stroke. A stroke is drawn while its seconds sound.
  const EACH = 5;
  let strokes = [], counted = -1;
  const count = (part) => {
    if (!strokes.length || part === counted) return;
    counted = part;
    strokes.forEach((stroke, i) => { stroke.style.strokeDashoffset = 1 - Math.max(0, Math.min(1, part * strokes.length - i)); });
  };
  const counting = (part) => started ? part : reach;   // a count that is complete stands until the next press or seek, as the picture does
  const paint = () => {
    const at = audio.currentTime, part = Math.min(1, at / total), second = Math.floor(at);
    follow(part);
    track.style.setProperty('--p', part);
    count(counting(part));
    if (second === lastSecond) return;
    lastSecond = second;
    root.style.setProperty('--lv', level(part).toFixed(2));
    time.textContent = clock(started ? at : total);
    // A listener who stands on the slider hears its value every ten seconds, not every second.
    if (document.activeElement !== track || second % 10 === 0) setValue();
  };
  const show = () => {
    const next = current();
    if (next !== state) {
      state = bar.dataset.state = root.dataset.state = next;
      // Read now and not at the start: a drawn page that goes back to the photograph changes these colours.
      for (const meta of chrome) { const {dataset} = meta; dataset.rest ??= meta.content; meta.content = next === 'plays' ? dataset.play : dataset.rest; }
      lastSecond = -1;
      setValue();
    }
    // Pressed, and the time has not moved yet: the mark waits, without a word.
    bar.toggleAttribute('data-wait', wanted && !moved);
    if (wanted && !moved) mark.setAttribute('aria-busy', 'true'); else mark.removeAttribute('aria-busy');
    // A press that has waited 1 s for the recording: one word for a screen reader, in a status that nobody sees; gone once it plays.
    const word = wanted && !moved && now() - pressedAt > 1000 ? 'Loading' : '';
    if (said.textContent !== word) said.textContent = word;
    const label = (state === 'plays' ? 'Pause ' : 'Play ') + mark.dataset.name;
    if (mark.getAttribute('aria-label') !== label) mark.setAttribute('aria-label', label);
    cancelAnimationFrame(frame);
    const step = () => { paint(); if (wanted) frame = requestAnimationFrame(step); };
    if (wanted) frame = requestAnimationFrame(step); else paint();
  };

  // A press, a try again by itself, and the end of the tries: the sound stops, the bar stays, the mark shows play.
  const start = () => {
    wanted = started = true;
    tell();
    stillSince = pressedAt = now();
    // The bar shows Pause when the time moves in this play, not from the last one. "Has not moved" is never recent: the clock counts from the page's start.
    lastMove = -Infinity;
    lastTime = audio.currentTime;
    moved = false;
    clearInterval(watchdog);
    watchdog = setInterval(check, 200);
    loading = true;
    audio.play().catch((error) => { if (error.name === 'NotAllowedError') { stop(); started = audio.currentTime > 0; show(); } }).finally(() => { loading = reloading = false; });
  };
  const stop = () => { wanted = false; broken = false; clearInterval(watchdog); clearTimeout(again); };
  const reload = () => {
    const at = resumeAt;
    stale = false;
    broken = false;
    loading = reloading = true;
    audio.load();
    audio.currentTime = at;
    lastTime = at;
    lastMove = -Infinity;
    start();
  };
  const giveUp = () => {
    // The first try again keeps what the mark shows: the sound is still wanted, and the reader may stop it at any time.
    if (tries === 0) { tries = 1; const was = moved; reload(); moved = was; } else { stale = true; stop(); audio.pause(); show(); }
  };
  // Every 200 ms while the reader wants sound: has the time moved in the last 12 s? Bytes that come in do not count: a line can bring a few and never enough to play.
  const check = () => {
    if (!wanted) return show();
    const at = audio.currentTime;
    if (at !== lastTime) { lastTime = at; lastMove = stillSince = now(); moved = true; }
    if (audio.readyState > 0 && !loading) resumeAt = at;
    // The 12 s count starts when the recording's metadata is there (a slow line can take 12 s for it), or at an error, or 30 s after the press.
    if (!arrived && !audio.error && now() - pressedAt < 30000) stillSince = now();
    if (recent() && !audio.paused) tries = 0;
    else if (now() - stillSince >= GIVE_UP) { stillSince = now(); giveUp(); return; }
    show();
  };
  const toggle = () => {
    clearTimeout(again);
    // The mark says what a press does: while it shows Pause, a press stops the sound, even if the page was busy a moment ago and the time has not been seen to move.
    // While the first press still loads the mark says Play, and a press on Play does not start the download again; only a sound that has gone stale (12 s) is loaded anew.
    // A press while the line is broken is the one try again, at once: it counts as the retry, so a second break ends in Play.
    if (state === 'plays') { stop(); audio.pause(); } else if (stale) { tries = 0; reload(); } else if (broken) { tries = 1; reload(); } else if (!wanted) start();
    show();
  };
  const seek = (value) => {
    started = true;
    audio.currentTime = Math.min(total - .25, Math.max(0, value));
    lastTime = resumeAt = audio.currentTime;
    follow();
    stillSince = now();
    lastSecond = -1;
    setValue();
    paint();
    show();
  };

  // Space and Enter belong to the play control alone (a button does this itself); on the slider and elsewhere Space scrolls the page.
  mark.addEventListener('click', toggle);
  track.addEventListener('focus', setValue);
  // A finger may be scrolling the page, so touch moves the position only after 6 px sideways or on release.
  let press = null;
  // A count in rows (strokes) is read like lines of writing: a press in a lower row is a later place.
  const at = (event) => {
    const box = track.getBoundingClientRect(), rows = Number(track.dataset.rows) || 1, row = rows > 1 ? Math.max(0, Math.min(rows - 1, Math.floor((event.clientY - box.top) / box.height * rows))) : 0;
    return (row + Math.max(0, Math.min(1, (event.clientX - box.left) / box.width))) / rows * total;
  };
  track.addEventListener('pointerdown', (event) => {
    if (event.button) return;
    press = {x: event.clientX, moving: event.pointerType !== 'touch'};
    track.setPointerCapture(event.pointerId);
    if (press.moving) seek(at(event));
  });
  track.addEventListener('pointermove', (event) => {
    if (!press) return;
    press.moving ||= Math.abs(event.clientX - press.x) > 6;
    if (press.moving) seek(at(event));
  });
  track.addEventListener('pointerup', (event) => {
    if (!press) return;
    press = null;
    seek(at(event));
    if (!wanted) toggle();
  });
  for (const name of ['pointercancel', 'lostpointercapture']) track.addEventListener(name, () => { press = null; });
  // While the line is held the browser may not select the page's text, nor drag a selection: a drag would take the hand from the line.
  for (const name of ['selectstart', 'dragstart']) document.addEventListener(name, (event) => { if (press) event.preventDefault(); });
  // The arrows move 5 s from the play control and from the slider; the slider also takes the larger steps.
  bar.addEventListener('keydown', (event) => {
    if (event.altKey || event.ctrlKey || event.metaKey || event.shiftKey) return;
    const here = audio.currentTime, onSlider = event.target === track;
    const to = {ArrowRight: here + 5, ArrowUp: here + 5, ArrowLeft: here - 5, ArrowDown: here - 5, PageUp: onSlider ? here + 30 : undefined, PageDown: onSlider ? here - 30 : undefined, Home: onSlider ? 0 : undefined, End: onSlider ? total : undefined}[event.key];
    if (to === undefined) return;
    event.preventDefault();
    seek(to);
  });

  audio.addEventListener('timeupdate', () => { follow(); check(); });
  // A hidden window draws no frames, a turned phone changes the size: either way the picture is brought up to the place at once.
  for (const [target, name] of [[document, 'visibilitychange'], [window, 'resize'], [window, 'orientationchange'], [window, 'pageshow'], [calm, 'change']]) target.addEventListener(name, () => { shown = -1; follow(); });
  // A play that someone else asked for (a media key): the page follows it. The event comes a moment after the call, so a pause in between has already been seen.
  audio.addEventListener('play', () => { if (!wanted && !audio.paused) { start(); show(); } });
  // Chrome pauses the audio after an error that comes while the sound is wanted, and load() pauses it in a try again; neither pause is the reader's.
  // A play that never settles (a part that never comes) does not hide a pause from a media key or the lock screen.
  audio.addEventListener('pause', () => { if (wanted && !audio.ended && !reloading && !broken) { stop(); show(); } });
  audio.addEventListener('seeked', show);
  audio.addEventListener('ended', () => { follow(1); stop(); started = false; audio.currentTime = 0; lastTime = resumeAt = 0; show(); });
  // The browser gives a lost connection and a missing recording the same error: either way the page tries again, a little later.
  audio.addEventListener('error', () => { if (wanted) { broken = true; clearTimeout(again); again = setTimeout(() => { stillSince = -Infinity; check(); }, 800); } });

  // Bar 3: the recording's loudness as thin strokes, a dot where it is nearly silent.
  if (root.dataset.bar === '3') {
    let drawn = 0;
    const draw = () => {
      const width = Math.round(track.clientWidth);
      if (!width || Math.abs(width - drawn) < 2) return;
      drawn = width;
      const count = Math.max(20, Math.min(shape.length, Math.floor(width / 4))), step = shape.length / count, pitch = width / count;
      let marks = '';
      for (let i = 0; i < count; i++) {
        const part = shape.slice(Math.floor(i * step), Math.max(Math.floor(i * step) + 1, Math.floor((i + 1) * step)));
        const loud = Math.sqrt(part.reduce((sum, value) => sum + value * value, 0) / part.length), x = (i + .5) * pitch, height = Math.max(2.2, loud * 10);
        marks += loud < .14 ? '<circle cx="' + x.toFixed(2) + '" cy="9.1" r=".85"/>'
          : '<rect x="' + (x - .65).toFixed(2) + '" y="' + (10 - height).toFixed(2) + '" width="1.3" height="' + height.toFixed(2) + '" rx=".65"/>';
      }
      track.innerHTML = ['base', 'played'].map((name) => '<svg class="' + name + '" viewBox="0 0 ' + width +
        ' 10" preserveAspectRatio="none" fill="currentColor" aria-hidden="true">' + marks + '</svg>').join('');
    };
    draw();
    new ResizeObserver(draw).observe(track);
  }

  // Loudness on a composed page: how quietly the piece speaks, one hair every four pixels round a middle line, never higher than the title's letters.
  if (root.dataset.bar === 'loudness') {
    const draw = () => {
      const width = Math.round(track.clientWidth), high = track.clientHeight, n = Math.max(20, Math.floor(width / 4));
      if (!width) return;
      let marks = '';
      for (let i = 0; i < n; i++) {
        const place = (i + .5) / n * shape.length - .5, low = Math.max(0, Math.floor(place)), loud = shape.length ? shape[low] + ((shape[low + 1] ?? shape[low]) - shape[low]) * Math.max(0, place - low) : .3;
        marks += 'M' + (Math.round(i * width / n) + .5) + ' ' + (high / 2 - 1 - loud * 8).toFixed(1) + 'V' + (high / 2 + 1 + loud * 8).toFixed(1);
      }
      track.innerHTML = ['base', 'played'].map((name) => '<svg class="' + name + '" viewBox="0 0 ' + width + ' ' + high + '" preserveAspectRatio="none" aria-hidden="true"><path d="' + marks + '" stroke="currentColor"/></svg>').join('');
    };
    draw();
    new ResizeObserver(draw).observe(track);
  }
  if (root.dataset.bar === 'strokes') {
    const all = Math.max(1, Math.round(total / EACH)), fives = Math.ceil(all / 5);
    let size = '';
    const draw = () => {
      const width = Math.round(track.clientWidth), high = track.clientHeight, first = root.dataset.begun === undefined;   // until the bar has come (composed.js), the strokes still have their arrival before them
      if (!width || size === `${width} ${high}`) return;
      size = `${width} ${high}`;
      // three fives in a row, or more where so many rows would not fit
      const across = Math.max(3, Math.ceil(fives / Math.max(1, Math.floor(high / 28)))), rows = Math.ceil(fives / across), row = high / rows, tall = Math.min(row - 14, 34), gap = Math.min(width / (across - .28) * .18, tall * .8), step = (width - 4 * gap) / (across - 1), one = [];
      // an upright stroke stands in the middle of a pixel, so that all are equally sharp
      const left = track.getBoundingClientRect().left % 1, sharp = (x) => (Math.floor(x + left) + .5 - left).toFixed(2);
      for (let i = 0; i < all; i++) {
        const five = Math.floor(i / 5), k = i % 5, x = five % across * step, y = Math.floor(five / across) * row + (row - tall) / 2;
        one.push(k < 4 ? `M${sharp(x + (k + .5) * gap)} ${y.toFixed(1)}v${tall.toFixed(1)}` : `M${x.toFixed(1)} ${(y + tall * .8).toFixed(1)}L${(x + 4 * gap).toFixed(1)} ${(y + tall * .2).toFixed(1)}`);
      }
      track.dataset.rows = rows;
      let marks = '';
      for (let five = 0; five < fives; five++) marks += '<g>' + ['', ' class="heard"'].map((kind) => one.slice(five * 5, five * 5 + 5).map((d) => `<path${kind} pathLength="1" d="${d}"/>`).join('')).join('') + '</g>';
      track.innerHTML = `<svg class="count"${first ? ' data-first' : ''} viewBox="0 0 ${width} ${high}" width="${width}" preserveAspectRatio="none" aria-hidden="true">${marks}</svg>`;
      track.querySelectorAll('g').forEach((five, i) => five.style.setProperty('--i', i));   // the arrival comes five by five, once
      strokes = [...track.querySelectorAll('.heard')];
      counted = -1;
      count(counting(Math.min(1, audio.currentTime / total)));
    };
    draw();
    new ResizeObserver(draw).observe(track);
  }

  // Sleeve: the bar stands low at the right only while the title fits there on one line.
  if (root.dataset.slot === '1') {
    const fit = () => {
      root.dataset.slot = '1';
      if (title.scrollWidth > title.clientWidth + 1 || bar.scrollWidth > bar.clientWidth + 1) root.dataset.slot = '0';
    };
    addEventListener('resize', fit);
    document.fonts.ready.then(fit);
    fit();
  }

  show();
  // The ground may now change colour in a slow step (page.css, html.ready).
  requestAnimationFrame(() => root.classList.add('ready'));

  // The bar comes in last, from the length of the piece (data-seconds): when the pictures are in or given up, or after 5 s.
  // It does not wait for the recording: on a slow line its metadata can take 12 s. A press before then starts the sound when it comes.
  // So it waits for the pictures (in or given up), and not for the window's load event, which waits for the recording's metadata too.
  // Whoever asks second finds it here: to set the mark again would bring the bar in a second time (drawn.js).
  // On a drawn page it also waits for the drawing: laid out (data-in="done"), given back as the photograph (data-fallback) or stopped where it is
  // (data-frozen), as drawn.js says, and 20 s at the most: the bar always comes. So a bar that comes or goes does not meet a drawing in the middle of its
  // cut. The photograph that the drawing stands in for is not asked for, so it is not waited for.
  const drawing = () => root.dataset.layout === 'drawn' || root.dataset.picture === 'drawing', drawn = drawing();
  let waited = false;
  const settled = () => waited || !drawing() || root.dataset.in === 'done' || root.dataset.fallback !== undefined || root.dataset.frozen !== undefined;
  let due = false;
  const open = () => { due = true; if (settled()) requestAnimationFrame(() => { if (root.dataset.sound === 'here' || root.dataset.music === 'gone') return; root.dataset.begun = ''; root.dataset.sound = 'here'; }); };   // begun stays, whatever becomes of the recording: an arrival comes once
  if (drawn) new MutationObserver(() => { if (due) open(); }).observe(root, {attributeFilter: ['data-in', 'data-fallback', 'data-frozen', 'data-layout', 'data-picture']});
  if (drawn) setTimeout(() => { waited = true; open(); }, 20000);
  const pictures = [...document.images].filter((image) => !image.complete && !(drawn && image.closest('figure')) && image.getBoundingClientRect().top < innerHeight);
  Promise.all(pictures.map((image) => new Promise((done) => { image.addEventListener('load', done, {once: true}); image.addEventListener('error', done, {once: true}); }))).then(open);
  setTimeout(open, 5000);
  // An answer counts when the browser has the recording's metadata or its first bytes: the events loadedmetadata, loadeddata, canplay and
  // durationchange, or a readyState above 0 when this script runs. An error before an answer or a press takes the bar and the credit row
  // for the music away (the page's own end moves up), and nothing is said.
  const gone = () => { if (arrived || started) return; delete root.dataset.sound; root.dataset.music = 'gone'; };
  for (const name of ['loadedmetadata', 'loadeddata', 'canplay', 'durationchange']) audio.addEventListener(name, () => { arrived = !audio.error; });
  arrived = !audio.error && audio.readyState >= 1;
  audio.addEventListener('error', gone);
  if (audio.error) gone();
  // A browser that offers nothing before a press (Safari on an iPhone, in low power mode) gets one audio.load() after the page has loaded.
  // The bar is there either way; a press starts the recording. Nothing is fetched by range and nothing is guessed. No real iPhone was tried.
  let asked = false;
  // Never while a download runs (a slow line) or after a press: load() would start the download again and drop the play.
  const ask = () => { if (asked || arrived || started || audio.error || audio.readyState >= 1 || audio.networkState === audio.NETWORK_LOADING) return; asked = true; audio.load(); };
  if (document.readyState === 'complete') setTimeout(ask, 1500); else addEventListener('load', () => setTimeout(ask, 1500), {once: true});
})();
