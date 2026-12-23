/* engraving(canvas, options): the drawn picture. It knows nothing about the page around it.
   options.file, options.ink   the two files that engrave.py makes
   options.progress()          called for each chunk of the two files that arrives, so that a page can tell a slow line from a stopped one
   options.night               the night they must belong to. Required: the file must be sealed by engrave.py (its version, length, checksums and night)
   options.place(w, h)         where the 1350 x 900 sheet stands in the canvas, in CSS px: {s: scale, x, y}. Default: cover, centred
   options.weight(x, y)        0 to 1 at a place of the canvas, in CSS px: thins the strokes down to a hairline; at 0 they end. With options.loose each ends a little before or after its neighbour. Default: 1
   options.keep(x, y)          true where no stroke may stand. (Strokes that bend round a place are made in engrave.py: pack(photo, keep=...).)
   options.from                [left, top, right, bottom] in shares of the sheet: the colour starts in this box and spreads evenly round it. Default: where the first strokes took colour
   The ground is the canvas's background-color, the ink its color.
   Returns a promise of {layout(), arrive(ms), colour(p), p, strokes, map}. p goes from 0 (ink) to 1 (every stroke has the photograph's colour) and is the share of the strokes that has it; in between the colour is one soft area that grows from where the first strokes took it.
   The promise fails, and nothing is drawn, for a file that is missing, cut, damaged, not sealed, of another night or of another version, for an ink picture the browser cannot read,
   and for a canvas that gives no 2d context. The page then shows the photograph. The canvas is a picture for the eye only: it is hidden from a screen reader. */
window.engraving = async (cv, o) => {
cv.setAttribute('aria-hidden', 'true'); cv.removeAttribute('role'); cv.removeAttribute('aria-label');
const W = 1350, H = 900, SUB = 4, VERSION = 1, HEAD = 40, REST = .84, cx = cv.getContext('2d') /* not {alpha: false}: that is black until the first stroke */, hash = i => (i * .6180339887) % 1;
if (!cx) throw Error('no canvas'); if (!o || !o.night) throw Error('no night');
/* Both files are checked before a line is drawn: seal, version, night, length and checksum (engrave.py, seal()), then the shape of the drawing itself. A cut, wrong or foreign file is an error, never a wrong picture. */
const get = u => fetch(u).then(async r => { if (!r.ok) throw Error('missing ' + u); const rd = r.body.getReader(), part = []; for (let c; !(c = await rd.read()).done;) { part.push(c.value); o.progress?.() } return new Blob(part).arrayBuffer() }), crc = b => { const t = crc.t ||= Uint32Array.from({length: 256}, (_, i) => { for (let k = 0; k < 8; k++) i = i & 1 ? 0xEDB88320 ^ i >>> 1 : i >>> 1; return i }); let c = -1; for (const x of new Uint8Array(b)) c = t[(c ^ x) & 255] ^ c >>> 8; return ~c >>> 0 };
/* A page sends the drawing packed (gzip); a host or a browser may have unpacked it on the way. */
const plain = b => { const [a, z] = new Uint8Array(b); return a === 0x1F && z === 0x8B ? new Response(new Blob([b]).stream().pipeThrough(new DecompressionStream('gzip'))).arrayBuffer() : b };
const [file, picture] = await Promise.all([get(o.file).then(plain), get(o.ink)]), text = (a, b) => new TextDecoder().decode(new Uint8Array(file, a, b)).replace(/\0+$/, '');
const seal = /^DRAWN(\d+)$/.exec(file.byteLength >= HEAD + 8 ? text(0, 8) : '');
if (!seal) throw Error('not sealed'); if (+seal[1] < VERSION) throw Error('older version'); if (+seal[1] > VERSION) throw Error('newer version');
const [long, sum, inkLong, inkSum] = new Uint32Array(file, 8, 4); if (text(24, 16) !== o.night) throw Error('foreign file');
if (long !== file.byteLength || inkLong !== picture.byteLength) throw Error('cut file'); const buffer = file.slice(HEAD); if (crc(buffer) !== sum || crc(picture) !== inkSum) throw Error('damaged file');
{ /* the lengths first: no typed array is made over a size the file does not hold */
  const [n, m] = new Uint32Array(buffer, 0, 2), room = buffer.byteLength - 8 - 12 * n - 5 * m; let steps = 0, tones = 0;
  if (!n || m < 2 * n || room < 0) throw Error('damaged file');
  const heads = new Uint16Array(buffer, 8, 6 * n); for (let i = 0; i < n; i++) { const k = heads[2 * n + i]; if (k < 2 || heads[3 * n + i] >= k) throw Error('damaged file'); steps += k; tones += (k - 1) * SUB + 1 }
  if (steps !== m || tones !== room) throw Error('damaged file') }
let map; try { map = await createImageBitmap(new Blob([picture])) } catch { throw Error('unreadable ink picture') }
const [n, m] = new Uint32Array(buffer, 0, 2), head = new Uint16Array(buffer, 8, n * 6), S = []; {
  let at = 8 + n * 12; const take = T => { const a = new T(buffer, at, m); at += m; return a }, dx = take(Int8Array), dy = take(Int8Array), gl = take(Uint8Array), gr = take(Uint8Array), fl = take(Uint8Array), tone = new Uint8Array(buffer, at); let k0 = 0, t0 = 0;
  for (let i = 0; i < n; i++) {
    const k = head[2 * n + i], q = (k - 1) * SUB + 1, nx = new Float32Array(k), ny = new Float32Array(k), s = {n: q, start: head[4 * n + i] / 65535, lay: head[5 * n + i] / 65535, X: new Float32Array(q), Y: new Float32Array(q), L: new Float32Array(q), R: new Float32Array(q), F: new Float32Array(q), T: new Float32Array(q)};
    let x = head[i] / 32 - 16, y = head[n + i] / 32 - 16; for (let j = 0; j < k; j++) { nx[j] = x += dx[k0 + j] / 8; ny[j] = y += dy[k0 + j] / 8 }
    const g = j => j < 0 ? 0 : j > k - 1 ? k - 1 : j;
    for (let j = 0; j < q; j++) {
      const a = Math.min(k - 2, j / SUB | 0), u = j / SUB - a, u2 = u * u, u3 = u2 * u, c0 = -.5 * u3 + u2 - .5 * u, c1 = 1.5 * u3 - 2.5 * u2 + 1, c2 = -1.5 * u3 + 2 * u2 + .5 * u, c3 = .5 * u3 - .5 * u2, mix = b => b[k0 + a] * (1 - u) + b[k0 + a + 1] * u;
      s.X[j] = c0 * nx[g(a - 1)] + c1 * nx[a] + c2 * nx[a + 1] + c3 * nx[g(a + 2)]; s.Y[j] = c0 * ny[g(a - 1)] + c1 * ny[a] + c2 * ny[a + 1] + c3 * ny[g(a + 2)];
      s.L[j] = mix(gl) / 32; s.R[j] = mix(gr) / 32; s.F[j] = mix(fl) / 255; s.T[j] = tone[t0 + j] / 255
    }
    k0 += k; t0 += q; S.push(s)
  }
}
let w = 0, h = 0, d = 1, P = 0, ink = null, full = null, job = 0, arriving = 0;
const sheet = () => { const c = document.createElement('canvas'); c.width = cv.width; c.height = cv.height; return c };
const cover = (w, h) => { const s = Math.max(w / W, h / H); return {s, x: (w - W * s) / 2, y: (h - H * s) / 2} };
/* half the share of the room that the stroke fills at each sample, for one state */
const widths = (s, c, room, on, thin) => { const q = s.n, e = new Float32Array(q); let last = -1; for (let j = 0; j < q; j++) { if (!on[j]) last = j; e[j] = j - last } last = q; for (let j = q - 1; j >= 0; j--) { if (!on[j]) last = j; e[j] = Math.min(e[j], last - j) * 3 + .5 }
  for (let j = 0; j < q; j++) e[j] = on[j] ? Math.max(c[j] * Math.min(1, e[j] / 14) ** .8, thin[j] * Math.min(1, e[j] / 9) / Math.max(room[j], .01)) / 2 : 0; return e };
/* A line finer than a screen can draw breaks up into dots. Below .62 of a device pixel it keeps that width and has less ink instead, in 32 steps, so that a fade shows no bands. */
const FINE = .62, inked = (ps, o, a, b) => { const {l, r, tint} = o; for (let j = a; j < b;) { const t = tint[j]; if (!t || !tint[j + 1]) { j++; continue } let e = j + 1; while (e < b && tint[e] === t && tint[e + 1]) e++; const p = ps[t]; p.any = 1; p.moveTo(l[2 * j], l[2 * j + 1]); for (let i = j + 1; i <= e; i++) p.lineTo(l[2 * i], l[2 * i + 1]); for (let i = e; i >= j; i--) p.lineTo(r[2 * i], r[2 * i + 1]); p.closePath(); j = e } };
const pots = () => Array.from({length: 34}, () => new Path2D), pour = (c, ps) => { for (let t = 1; t < 34; t++) if (ps[t].any) { c.globalAlpha = t > 32 ? 1 : t / 32; c.fill(ps[t]) } c.globalAlpha = 1 };
/* A few strokes that stand by themselves, away from the rest, look like a fault. Strokes nearer than GAP units of the sheet are one group, and a group that holds
   less than PART of the ink is not drawn. (A drawing of two things on white has two groups, and each holds far more.) */
const GAP = 10, PART = .01, CELL = 2, PAD = 30, across = (W + 2 * PAD) / CELL, down = (H + 2 * PAD) / CELL, near = []; for (let y = -GAP / CELL; y <= GAP / CELL; y++) for (let x = -GAP / CELL; x <= GAP / CELL; x++) if (Math.hypot(x, y) * CELL <= GAP) near.push(y * across + x);
const alone = () => {
  const ink = new Float32Array(across * down), group = new Int32Array(across * down), sums = [0], cell = (s, j) => Math.round((s.Y[j] + PAD) / CELL) * across + Math.round((s.X[j] + PAD) / CELL); let all = 0;
  for (const s of S) for (let j = 0; j < s.n; j++) if (s.on[j]) { const i = j || 1, much = 1e-9 + s.c0[j] * (s.L[j] + s.R[j]) * Math.hypot(s.X[i] - s.X[i - 1], s.Y[i] - s.Y[i - 1]); ink[cell(s, j)] += much; all += much }
  for (let i = 0; i < ink.length; i++) if (ink[i] && !group[i]) {
    const todo = [i]; let sum = 0; group[i] = sums.length;
    while (todo.length) { const at = todo.pop(); sum += ink[at]; for (let m = 0; m < near.length; m++) { const k = at + near[m]; if (ink[k] && !group[k]) { group[k] = sums.length; todo.push(k) } } }
    sums.push(sum);
  }
  for (const s of S) { s.seen = false; for (let j = 0; j < s.n; j++) if (s.on[j]) { if (sums[group[cell(s, j)]] < PART * all) s.on[j] = 0; else s.seen = true } }
};
const shape = () => {
  const pl = (o.place || cover)(w, h), k = pl.s * d, ox = pl.x * d, oy = pl.y * d;
  S.forEach((s, i) => {
    const q = s.n, on = new Uint8Array(q), c0 = new Float32Array(q), c1 = new Float32Array(q), room = new Float32Array(q), thin = new Float32Array(q), lim = o.loose ? .10 + .42 * hash(i + 1) : .004;
    for (let j = 0; j < q; j++) {
      const x = s.X[j] * pl.s + pl.x, y = s.Y[j] * pl.s + pl.y, t = s.T[j]; room[j] = (s.L[j] + s.R[j]) / 2; if (x < -12 || y < -12 || x > w + 12 || y > h + 12) continue;
      const g = o.weight ? o.weight(x, y) : 1; if (g < lim || (t < .045 && s.F[j] < .05) || (o.keep && o.keep(x, y))) continue;
      on[j] = 1; thin[j] = .24 * Math.min(1, 4.5 * g); c0[j] = (t > .998 ? 1 : t > .12 ? Math.max(.12, t * REST) : t) * g; c1[j] = Math.max(c0[j], s.F[j] * g) /* the music makes no stroke wider that it does not colour: a dark page is not whitened */
    }
    Object.assign(s, {on, c0, c1, room, thin});
  });
  alone();
  const many = new Float32Array(FW * FH) /* the room that the colour takes in each cell of the soft area: for the table of the colour shown */;
  for (const s of S) {
    const {n: q, on, c0, c1, room, thin} = s; if (!s.seen) { s.a = s.b = null; continue }
    const e0 = widths(s, c0, room, on, thin), e1 = widths(s, c1, room, on, thin), side = () => ({l: new Float32Array(2 * q), r: new Float32Array(2 * q), on, tint: new Uint8Array(q)}); s.a = side(); s.b = side();
    for (let j = 0; j < q; j++) {
      const a = Math.max(0, j - 1), b = Math.min(q - 1, j + 1); let vx = s.X[b] - s.X[a], vy = s.Y[b] - s.Y[a]; const v = Math.hypot(vx, vy) || 1; vx /= v; vy /= v; const X = s.X[j] * k + ox, Y = s.Y[j] * k + oy;
      if (on[j]) { const x = s.X[j] / W * FW | 0, y = s.Y[j] / H * FH | 0; if (x >= 0 && y >= 0 && x < FW && y < FH) many[y * FW + x] += (s.L[j] + s.R[j]) * Math.max(e0[j], e1[j]) * k * k * v / (b - a || 1) }
      for (let [t, e] of [[s.a, e0[j]], [s.b, e1[j]]]) { const wide = (s.L[j] + s.R[j]) * e * k; t.tint[j] = wide >= FINE ? 33 : Math.round(wide / FINE * 32); if (wide > 0 && wide < FINE) e *= FINE / wide; const l = s.L[j] * e * k, r = s.R[j] * e * k; t.l[2 * j] = X - vy * l; t.l[2 * j + 1] = Y + vx * l; t.r[2 * j] = X + vy * r; t.r[2 * j + 1] = Y - vx * r }
    }
  } table(many); return {k, ox, oy} };
const fillAll = (c, key, from, to) => { const p = pots(); for (let i = from; i < to; i++) if (S[i].seen) inked(p, S[i][key], 0, S[i].n - 1); pour(c, p) };
const breathe = () => new Promise(r => setTimeout(r));
/* The two whole states, drawn a few strokes at a time so that nothing on the page waits for them. */
const build = async (T, quick) => {
  const me = ++job, st = getComputedStyle(cv), gr = st.backgroundColor, ik = st.color, A = sheet(), B = sheet(), a = A.getContext('2d', {alpha: false}), b = B.getContext('2d'); if (!a || !b) throw Error('no canvas'); a.fillStyle = gr; a.fillRect(0, 0, A.width, A.height); a.fillStyle = ik; b.fillStyle = '#000';
  for (const [c, key] of [[a, 'a'], [b, 'b']]) for (let i = 0; i < n; i += 50) { fillAll(c, key, i, Math.min(n, i + 50)); if (!quick) { await breathe(); if (me !== job) return false } }
  b.globalCompositeOperation = 'source-in'; b.imageSmoothingQuality = 'high'; b.drawImage(map, T.ox, T.oy, W * T.k, H * T.k); b.globalCompositeOperation = 'destination-over'; b.fillStyle = gr; b.fillRect(0, 0, B.width, B.height);
  ink = A; full = B; at0 = T; return true };
/* The colour comes as a soft area and not stroke by stroke, so that a calm sky has no stripes. Its order is that of the strokes, made smooth:
   one area that grows from the place where the first strokes took colour. */
// colour amount: begin
const FW = 90, FH = 60, EDGE = .30, from = o.from, turn = (() => { let a = new Float32Array(FW * FH), b = new Float32Array(FW * FH); for (const s of S) for (let j = 0; j < s.n; j += 2) { const x = s.X[j] / W * FW | 0, y = s.Y[j] / H * FH | 0; if (x >= 0 && y >= 0 && x < FW && y < FH) { a[y * FW + x] += s.start; b[y * FW + x]++ } }
  const blur = v => { for (const [n1, n2, d1, d2] of [[FH, FW, FW, 1], [FW, FH, 1, FW]]) { const o = new Float32Array(v.length), R = 4; for (let i = 0; i < n1; i++) for (let j = 0; j < n2; j++) { let t = 0; for (let k = -R; k <= R; k++) t += v[i * d1 + Math.max(0, Math.min(n2 - 1, j + k)) * d2]; o[i * d1 + j * d2] = t / (2 * R + 1) } v = o } return v };
  a = blur(blur(a)); b = blur(blur(b)); const v = a.map((x, i) => x / (b[i] + .01)), o = [...v.keys()].sort((i, j) => v[i] - v[j]), r = new Float32Array(v.length); o.forEach((i, k) => r[i] = k / v.length); const c = o[0] % FW, d = o[0] / FW | 0, [L0, T0, R0, B0] = from || [], far = r.map((x, i) => { const X = (i % FW + .5) / FW, Y = ((i / FW | 0) + .5) / FH; return from ? .06 * x + Math.hypot(Math.max(0, L0 - X, X - R0) * W, Math.max(0, T0 - Y, Y - B0) * H) / W : .3 * x + .7 * Math.hypot(i % FW - c, (i / FW | 0) - d) / 70 }), rk = [...far.keys()].sort((i, j) => far[i] - far[j]); rk.forEach((i, k) => r[i] = k / v.length); return blur(r) })();
/* The colour of one cell of the soft area when its front stands at f, from 0 to 1. */
const edge = (f, i) => { const q = Math.max(0, Math.min(1, (f * (1 + EDGE) - turn[i]) / EDGE)); return q * q * (3 - 2 * q) };
/* p is the share of the drawn strokes, by the room their colour takes on the canvas, that has its colour. The soft edge alone would show 2 % of it at
   p = .1 and nearly all at .9, so the front stands where that share lies behind it: a table of the colour shown for each place of the front, read
   backwards. Each layout makes it anew from the strokes that it draws (table(many), many: that room in each cell); strokes cut off by the page do not
   count. 0 and 1 stay exact. */
const K = 128; let shown = null, asked = -1, given = 0;
const table = many => { const cells = []; let all = 0; for (let i = 0; i < many.length; i++) if (many[i] > 0) { cells.push(i); all += many[i] }
  shown = new Float64Array(K + 1); for (let k = 1; k < K; k++) { let sum = 0; for (const i of cells) sum += many[i] * edge(k / K, i); shown[k] = all ? sum / all : k / K } shown[K] = 1; asked = -1 };
const front = p => { if (p <= 0) return 0; if (p >= 1 || !shown) return Math.min(1, p); if (p !== asked) { let k = 0; while (k < K - 1 && shown[k + 1] < p) k++; asked = p; given = (k + Math.min(1, (p - shown[k]) / (shown[k + 1] - shown[k] || 1))) / K } return given };
/* The colour of one cell of the soft area at p. */
const amount = (p, i) => edge(front(p), i);
// colour amount: end
const veil = document.createElement('canvas'), vx = veil.getContext('2d'), dots = vx && vx.createImageData(FW, FH); if (!vx) throw Error('no canvas'); veil.width = FW; veil.height = FH; let wet = null, at0 = null;
const show = () => { if (!ink) return; cx.drawImage(P >= 1 ? full : ink, 0, 0); if (P <= 0 || P >= 1) return; for (let i = 0; i < turn.length; i++) dots.data[4 * i + 3] = 255 * amount(P, i); vx.putImageData(dots, 0, 0);
  if (!wet || wet.width !== cv.width || wet.height !== cv.height) wet = sheet(); const c = wet.getContext('2d'); c.globalCompositeOperation = 'copy'; c.imageSmoothingQuality = 'high'; c.drawImage(veil, at0.ox, at0.oy, W * at0.k, H * at0.k); c.globalCompositeOperation = 'source-in'; c.drawImage(full, 0, 0); cx.drawImage(wet, 0, 0) };
const size = () => { w = cv.offsetWidth; h = cv.offsetHeight; d = Math.min(devicePixelRatio || 1, 2, Math.sqrt(5.6e6 / (w * h))); cv.width = Math.round(w * d); cv.height = Math.round(h * d) };
const me = {
  strokes: n, map, get p() { return P }, seconds() {} /* kept for a page that calls it: the pace of the colour is that of the piece, through colour(p) */,
  /* Draws the whole sheet anew for the canvas's present size and colours, at the present p. */
  async layout() { arriving = 0; size(); const T = shape(); if (await build(T, true)) show(); return me },
  /* The plate is cut: outlines, then the heavy strokes, then the light ones; each stroke runs from end to end. */
  async arrive(ms = 2200) {
    size(); const T = shape(), st = getComputedStyle(cv), turn = arriving = performance.now(), colour = st.color; cx.fillStyle = st.backgroundColor; cx.fillRect(0, 0, cv.width, cv.height); for (const s of S) s.cut = 0; let t0 = 0;
    const made = build(T, false), cut = new Promise((done, no) => { const step = t => { try { if (arriving !== turn) return done(); t0 ||= t; const u = (t - t0) / ms, p = pots(); let left = false;
      for (const s of S) { if (!s.seen || s.cut >= s.n - 1) continue; const L = .16 + .12 * Math.min(1, s.n / 160), v = Math.min(1, Math.max(0, (u - s.lay * (1 - L)) / L)), e = Math.round((1 - (1 - v) * (1 - v)) * (s.n - 1)); if (e > s.cut) { inked(p, s.a, s.cut, e); s.cut = e } if (e < s.n - 1) left = true }
      cx.fillStyle = colour; pour(cx, p); left ? requestAnimationFrame(step) : done() } catch (e) { arriving = 0; no(e) } }; requestAnimationFrame(step) });
    const [, whole] = await Promise.all([cut, made]); if (whole && arriving === turn) { arriving = 0; show() } return me },
  /* Brings the picture to p. A change of less than a thousandth is not painted. */
  colour(p) { p = Math.max(0, Math.min(1, p)); if (!ink || arriving) { P = p; return } if (p === P || (Math.abs(p - P) < .0008 && p > 0 && p < 1)) return; P = p; show() }
};
return me };
