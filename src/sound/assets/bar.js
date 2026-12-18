/* The bar drives the page's own audio element. Without this script the reader gets that element's plain controls. */
(() => {
  const root = document.documentElement, $ = (selector) => document.querySelector(selector);
  const sound = $('.sound'), bar = $('.bar'), audio = $('.plain'), mark = $('.mark'), track = $('.track'), time = $('.time');
  const title = $('.title'), status = $('[role=status]'), creditTitle = $('.ctitle');
  const total = Number(bar.dataset.seconds);
  const shape = (bar.dataset.shape || '').split(' ').filter(Boolean).map((value) => value / 100);
  const chrome = [...document.querySelectorAll('meta[name=theme-color]')].map((meta) => ({meta, rest: meta.content, play: meta.dataset.play}));
  // A reader may have started the plain player before this script came.
  let started = audio.currentTime > 0 || !audio.paused, sounding = !audio.paused && audio.readyState > 2, heard = sounding;
  let wanted = !audio.paused, broken = Boolean(audio.error), retried = false, lastSecond = -1, frame = 0, stall = 0, retry = 0;

  const clock = (value) => Math.floor(value / 60) + '′' + String(Math.floor(value % 60)).padStart(2, '0') + '″';
  const spoken = (value) => {
    const minutes = Math.floor(value / 60), seconds = Math.floor(value % 60);
    return (minutes ? minutes + (minutes === 1 ? ' minute ' : ' minutes ') : '') + seconds + (seconds === 1 ? ' second' : ' seconds');
  };
  const playing = () => !audio.paused && !audio.ended && !audio.error;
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
  const paint = () => {
    const now = audio.currentTime, part = Math.min(1, now / total), second = Math.floor(now);
    track.style.setProperty('--p', part);
    if (second === lastSecond) return;
    lastSecond = second;
    root.style.setProperty('--lv', level(part).toFixed(2));
    time.textContent = clock(started ? now : total);
    // A listener who stands on the slider hears its value every ten seconds, not every second.
    if (document.activeElement !== track || second % 10 === 0) setValue();
  };
  const show = () => {
    const on = playing(), state = started ? 'paused' : 'rest';
    bar.dataset.state = on ? 'playing' : state;
    root.dataset.state = on && sounding ? 'playing' : state;
    mark.setAttribute('aria-label', (on ? 'Pause ' : 'Play ') + mark.dataset.name);
    for (const {meta, rest, play} of chrome) meta.content = root.dataset.state === 'playing' ? play : rest;
    cancelAnimationFrame(frame);
    lastSecond = -1;
    setValue();
    paint();
    const step = () => { paint(); if (playing()) frame = requestAnimationFrame(step); };
    if (on) frame = requestAnimationFrame(step);
  };
  const toggle = () => {
    clearTimeout(retry);
    wanted = !playing();
    if (wanted) play(); else audio.pause();
  };
  const play = () => {
    if (broken) { const at = audio.currentTime; broken = false; audio.load(); audio.currentTime = at; }
    started = true;
    status.textContent = '';
    audio.play().catch((error) => { if (error.name === 'NotAllowedError') { started = audio.currentTime > 0; show(); } });
  };
  const seek = (value) => {
    started = true;
    audio.currentTime = Math.min(total - .25, Math.max(0, value));
    lastSecond = -1;
    setValue();
    paint();
  };

  mark.addEventListener('click', toggle);
  title.addEventListener('click', toggle);
  track.addEventListener('focus', setValue);
  // A finger may be scrolling the page, so touch moves the position only after 6 px sideways or on release.
  let press = null;
  const at = (event) => { const box = track.getBoundingClientRect(); return (event.clientX - box.left) / box.width * total; };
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
    if (!playing()) toggle();
  });
  for (const name of ['pointercancel', 'lostpointercapture']) track.addEventListener(name, () => { press = null; });
  track.addEventListener('keydown', (event) => {
    if (event.altKey || event.ctrlKey || event.metaKey) return;
    const now = audio.currentTime;
    const to = {ArrowRight: now + 5, ArrowUp: now + 5, ArrowLeft: now - 5, ArrowDown: now - 5, PageUp: now + 30, PageDown: now - 30, Home: 0, End: total}[event.key];
    const press = event.key === ' ' || event.key === 'Enter';
    if (to === undefined && !press) return;
    event.preventDefault();
    if (to !== undefined) seek(to); else if (!event.repeat) toggle();
  });

  audio.addEventListener('play', show);
  audio.addEventListener('playing', () => { clearTimeout(stall); sounding = heard = true; status.textContent = ''; show(); });
  audio.addEventListener('pause', () => {
    clearTimeout(stall);
    sounding = false;
    if (status.textContent === waitingText) status.textContent = '';
    show();
  });
  audio.addEventListener('seeked', show);
  // A short wait for data changes nothing on the page.
  const waitingText = 'Waiting for the music.';
  const wait = () => {
    clearTimeout(stall);
    stall = setTimeout(() => { sounding = false; status.textContent = waitingText; show(); }, 1500);
  };
  audio.addEventListener('waiting', wait);
  if (wanted && !sounding) wait();
  audio.addEventListener('ended', () => { started = sounding = false; audio.currentTime = 0; show(); });
  audio.addEventListener('error', () => {
    clearTimeout(stall);
    sounding = false;
    const gone = audio.error && audio.error.code === MediaError.MEDIA_ERR_SRC_NOT_SUPPORTED && navigator.onLine && !heard;
    // The browser gives a lost connection and a missing recording the same error, so the first one gets a second try.
    if (gone && !retried) {
      retried = broken = true;
      // Not audio.paused: the browser pauses a player whose source failed.
      if (wanted) retry = setTimeout(play, 800);
      return;
    }
    if (!gone) {
      broken = true;
      status.textContent = 'The music stopped. Press play to try again.';
      show();
      return;
    }
    const held = sound.contains(document.activeElement);
    started = false;
    show();
    sound.hidden = true;
    creditTitle.hidden = false;
    if (held) creditTitle.querySelector('a').focus();
    status.textContent = 'The music could not play.';
  });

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

  const photograph = $('figure img');
  let plate = null;
  // The plate loads first and then takes the place, so that the words never leave before it is there.
  const usePlate = () => {
    if (plate) return;
    plate = document.importNode($('.still').content, true).firstElementChild;
    plate.querySelector('img').addEventListener('load', () => {
      if (photograph.complete && photograph.naturalWidth) return;
      photograph.replaceWith(plate);
      root.dataset.photo = 'plate';
    }, {once: true});
  };
  if (photograph.complete && !photograph.naturalWidth) usePlate(); else photograph.addEventListener('error', usePlate);
  // An address that never answers, or stops halfway, raises no error.
  setTimeout(() => { if (!photograph.naturalWidth) usePlate(); }, 5000);
  setTimeout(() => { if (!photograph.complete) usePlate(); }, 12000);

  audio.controls = false;
  creditTitle.hidden = true;
  show();
  root.classList.add('ready');
})();
