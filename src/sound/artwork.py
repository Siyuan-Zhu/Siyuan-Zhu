"""The picture that the browser's media controls show on a drawn night with music: a square of the night's drawing in its ink state (before any colour).

engrave.py gives strokes, not pixels, and the page paints them (assets/engraving.js). This module paints the same strokes the same way, for the ink
state only, with the edge fade and the loose ends of drawn.js for a drawing under or inside the word. The page's clearing round its lettering is not
painted. A check in headless Chrome compares it with engraving.js (tests/test_drawn_browser/artwork_parity.py).

The square is chosen by one rule, never by eye (crop_of), and painted from the strokes at 1024 px, then brought down to 512, 256, 128 and 64.
"""
from __future__ import annotations

import gzip
import io
import math
import struct

import numpy as np
from PIL import Image, ImageDraw, ImageFilter

W, H, SUB, REST, FINE = 1350, 900, 4, .84, .62
GAP, PART, CELL, PAD = 10, .01, 2, 30
HEAD = 40
SIZES = (64, 128, 256, 512)
# The crop, in units of the sheet: room round the keep boxes, the least side (a share of the short side), the largest side (the short side).
ROOM, FLOOR, CAP = 0.06 * H, 0.57 * H, H
DEVICE, SS = 1024, 6
# The finish at each size: a contrast stretch about the drawing's own ground and a lift of its colour; small sizes are sharpened a little.
K = {512: 1.0, 256: 1.1, 128: 1.3, 64: 1.6}
SAT = {512: 1.0, 256: 1.1, 128: 1.4, 64: 1.8}


def hexrgb(colour: str) -> np.ndarray:
    return np.array([int(colour[i:i + 2], 16) for i in (1, 3, 5)], float)


def soft(v):
    x = np.clip(v, 0, 1)
    return x * x * (3 - 2 * x)


def parse(data: bytes) -> list[dict]:
    """The strokes of a sealed drawing file, as engraving.js reads them. Lengths are checked before any array is made over them."""
    if data[:2] == b"\x1f\x8b":  # the page's packed copy
        data = gzip.decompress(data)
    raw = data[HEAD:] if data[:5] == b"DRAWN" else data
    if len(raw) < 8:
        raise ValueError("damaged")
    n, m = struct.unpack_from("<2I", raw)
    room = len(raw) - 8 - 12 * n - 5 * m
    if not n or m < 2 * n or room < 0:
        raise ValueError("damaged")
    head = np.frombuffer(raw, "<u2", 6 * n, 8).reshape(6, n).astype(int)
    steps, tones = head[2].sum(), ((head[2] - 1) * SUB + 1).sum()
    if (head[2] < 2).any() or (head[3] >= head[2]).any() or steps != m or tones != room:
        raise ValueError("damaged")
    at = 8 + 12 * n
    dx = np.frombuffer(raw, "i1", m, at).astype(float); at += m
    dy = np.frombuffer(raw, "i1", m, at).astype(float); at += m
    gl = np.frombuffer(raw, "u1", m, at).astype(float); at += m
    gr = np.frombuffer(raw, "u1", m, at).astype(float); at += m
    fl = np.frombuffer(raw, "u1", m, at).astype(float); at += m
    tone = np.frombuffer(raw, "u1", -1, at).astype(float)
    found, k0, t0 = [], 0, 0
    for i in range(n):
        k = int(head[2, i]); q = (k - 1) * SUB + 1
        nx = head[0, i] / 32 - 16 + np.cumsum(dx[k0:k0 + k] / 8)
        ny = head[1, i] / 32 - 16 + np.cumsum(dy[k0:k0 + k] / 8)
        j = np.arange(q)
        a = np.minimum(k - 2, j // SUB); u = j / SUB - a; u2 = u * u; u3 = u2 * u
        c0, c1, c2, c3 = -.5 * u3 + u2 - .5 * u, 1.5 * u3 - 2.5 * u2 + 1, -1.5 * u3 + 2 * u2 + .5 * u, .5 * u3 - .5 * u2
        g = lambda v: np.clip(v, 0, k - 1)  # noqa: E731
        mix = lambda b: b[k0 + a] * (1 - u) + b[k0 + a + 1] * u  # noqa: E731
        found.append({"n": q, "X": c0 * nx[g(a - 1)] + c1 * nx[a] + c2 * nx[a + 1] + c3 * nx[g(a + 2)],
                      "Y": c0 * ny[g(a - 1)] + c1 * ny[a] + c2 * ny[a + 1] + c3 * ny[g(a + 2)],
                      "L": mix(gl) / 32, "R": mix(gr) / 32, "F": mix(fl) / 255, "T": tone[t0:t0 + q] / 255})
        k0 += k; t0 += q
    return found


class Painter:
    """The ink state of a drawing, as the page paints it: ground and ink are the page's colours, night a drawing on the night ground (its foot
    fades over 70 units, not 190), loose and fade as drawn.js asks for a drawing under or inside the word."""

    def __init__(self, data: bytes, ground: str, ink: str, night: bool = False, loose: bool = True, fade: bool = True) -> None:
        self.S = parse(data)
        self.ground, self.ink = hexrgb(ground), hexrgb(ink)
        self.low, self.fade = (70 if night else 190), fade
        for i, s in enumerate(self.S):
            X, Y, T, F = s["X"], s["Y"], s["T"], s["F"]
            if fade:
                side = np.minimum(X, W - X) / 210
                end = np.minimum(Y / 150, (H - Y) / self.low)
                g = soft(1 - np.hypot(np.maximum(0, 1 - side), np.maximum(0, 1 - end)))
            else:
                g = np.ones_like(X)
            lim = .10 + .42 * (((i + 1) * .6180339887) % 1) if loose else .004
            on = ~((g < lim) | ((T < .045) & (F < .05)) | (X < -12) | (Y < -12) | (X > W + 12) | (Y > H + 12))
            c0 = np.where(T > .998, 1, np.where(T > .12, np.maximum(.12, T * REST), T)) * g
            s.update(on=on, c0=np.where(on, c0, 0), room=(s["L"] + s["R"]) / 2, thin=.24 * np.minimum(1, 4.5 * g))
        self._alone()
        for s in self.S:
            if s["seen"]:
                s["e0"] = self._widths(s)

    def _alone(self) -> None:
        """engraving.js alone(): strokes nearer than GAP are one group, and a group with less than PART of the ink is not drawn."""
        across, down = (W + 2 * PAD) // CELL, (H + 2 * PAD) // CELL
        N = across * down
        ink, cells, total = np.zeros(N), [], 0.
        for s in self.S:
            X, Y, on = s["X"], s["Y"], s["on"]
            c = np.clip((np.floor((Y + PAD) / CELL + .5) * across + np.floor((X + PAD) / CELL + .5)).astype(np.int64), 0, N - 1)
            i = np.maximum(np.arange(s["n"]), 1)
            much = 1e-9 + s["c0"] * (s["L"] + s["R"]) * np.hypot(X[i] - X[i - 1], Y[i] - Y[i - 1])
            np.add.at(ink, c[on], much[on]); total += much[on].sum()
            cells.append(c)
        r = GAP // CELL
        near = [y * across + x for y in range(-r, r + 1) for x in range(-r, r + 1) if math.hypot(x, y) * CELL <= GAP]
        occ, big, P = ink > 0, np.int64(N + 5), max(abs(o) for o in near)
        lab = np.where(occ, np.arange(N), big)
        while True:
            pad = np.full(N + 2 * P, big); pad[P:P + N] = lab
            new = lab.copy()
            for o in near:
                new = np.minimum(new, pad[P + o:P + o + N])
            new = np.where(occ, new, big)
            for _ in range(4):
                idx = np.where(occ, new, 0); new = np.where(occ, np.minimum(new, new[np.minimum(idx, N - 1)]), big)
            if np.array_equal(new, lab):
                break
            lab = new
        sums = np.bincount(lab[occ], weights=ink[occ], minlength=N)
        for s, c in zip(self.S, cells):
            keep = s["on"] & (sums[np.minimum(lab[c], N - 1)] >= PART * total)
            s["on"], s["seen"] = keep, bool(keep.any())

    @staticmethod
    def _widths(s: dict) -> np.ndarray:
        q, on, c = s["n"], s["on"], s["c0"]
        idx = np.arange(q)
        prev = np.maximum.accumulate(np.where(~on, idx, -1))
        nxt = np.minimum.accumulate(np.where(~on, idx, q)[::-1])[::-1]
        e = np.minimum(idx - prev, nxt - idx) * 3 + .5
        out = np.maximum(c * np.minimum(1, e / 14) ** .8, s["thin"] * np.minimum(1, e / 9) / np.maximum(s["room"], .01)) / 2
        return np.where(on, out, 0)

    def ink_state(self, k: float, ox: float, oy: float, w: int, h: int, ss: int = 3) -> np.ndarray:
        """The ink state on a canvas of w x h px where the sheet stands at scale k and offset (ox, oy): RGB floats, h x w x 3."""
        pots: dict[int, list] = {t: [] for t in range(1, 34)}
        for s in self.S:
            if not s["seen"]:
                continue
            q = s["n"]; X = s["X"] * k + ox; Y = s["Y"] * k + oy
            if X.max() < -20 or Y.max() < -20 or X.min() > w + 20 or Y.min() > h + 20:
                continue
            a = np.maximum(0, np.arange(q) - 1); b = np.minimum(q - 1, np.arange(q) + 1)
            vx = s["X"][b] - s["X"][a]; vy = s["Y"][b] - s["Y"][a]; v = np.hypot(vx, vy); v[v == 0] = 1; vx /= v; vy /= v
            e = s["e0"].copy()
            wide = (s["L"] + s["R"]) * e * k
            tint = np.where(wide >= FINE, 33, np.round(wide / FINE * 32)).astype(int)
            fine = (wide > 0) & (wide < FINE)
            e[fine] *= FINE / wide[fine]
            # Pillow fills a polygon with its edge pixels, so each side gives back half a supersampled pixel, and the sheet moves by half a pixel
            # so that pixel centres agree with a canvas.
            l = np.maximum(s["L"] * e * k - .5 / ss, 0); r = np.maximum(s["R"] * e * k - .5 / ss, 0)  # noqa: E741
            lx, ly, rx, ry = X - vy * l, Y + vx * l, X + vy * r, Y - vx * r
            j, end = 0, q - 1
            while j < end:
                t = tint[j]
                if not t or not tint[j + 1]:
                    j += 1; continue
                e2 = j + 1
                while e2 < end and tint[e2] == t and tint[e2 + 1]:
                    e2 += 1
                pots[t].append(list(zip(lx[j:e2 + 1] * ss - .5, ly[j:e2 + 1] * ss - .5)) + list(zip(rx[j:e2 + 1][::-1] * ss - .5, ry[j:e2 + 1][::-1] * ss - .5)))
                j = e2
        A = np.empty((h, w, 3)); A[:] = self.ground
        for t in range(1, 34):
            if not pots[t]:
                continue
            mask = Image.new("L", (w * ss, h * ss), 0); draw = ImageDraw.Draw(mask)
            for points in pots[t]:
                draw.polygon(points, fill=255)
            cover = np.asarray(mask.resize((w, h), Image.BOX), float) / 255 * (1 if t > 32 else t / 32)
            A = A * (1 - cover[..., None]) + self.ink * cover[..., None]
        return A


def centroid(painter: Painter) -> tuple[float, float]:
    """The ink-weighted centre of the ink state (its distance from the ground), painted at a fifth of the sheet."""
    k = .2
    A = painter.ink_state(k, 0, 0, round(W * k), round(H * k), ss=2)
    lum = np.array([.2126, .7152, .0722])
    ink = np.abs(A @ lum - painter.ground @ lum)
    if not ink.sum():
        raise ValueError("no ink")
    yy, xx = np.mgrid[0:ink.shape[0], 0:ink.shape[1]] + .5
    return float((ink * xx).sum() / ink.sum() / k), float((ink * yy).sum() / ink.sum() / k)


def usable(painter: Painter) -> tuple[float, float, float, float]:
    """The part of the sheet that the page draws at more than half weight: half of each faded band counts as outside."""
    return (105., 75., W - 105., H - painter.low / 2) if painter.fade else (0., 0., float(W), float(H))


def place(x0: float, y0: float, side: float, R) -> list[float]:
    """On an axis where the square fits inside R it is kept inside R; where it does not, the fade is not counted there. Then inside the sheet."""
    out = []
    for v, lo, hi, full in ((x0, R[0], R[2], W), (y0, R[1], R[3], H)):
        if hi - lo >= side:
            v = min(max(v, lo), hi - side)
        out.append(min(max(v, 0), full - side))
    return out


def to_sheet(facts, size: tuple[int, int]):
    """The focus and keep boxes (shares of the photograph) in units of the sheet: engrave.py cuts the photograph to 3:2 in its middle."""
    w, h = size
    if w / h > W / H:
        d = int((w - h * W / H) / 2)
        fx, fy = (lambda x: (x * w - d) / (w - 2 * d) * W), (lambda y: y * H)
    else:
        d = int((h - w * H / W) / 2)
        fx, fy = (lambda x: x * W), (lambda y: (y * h - d) / (h - 2 * d) * H)
    boxes = []
    for x0, y0, x1, y1 in facts.keep:
        b = [min(max(fx(x0), 0), W), min(max(fy(y0), 0), H), min(max(fx(x1), 0), W), min(max(fy(y1), 0), H)]
        if b[2] > b[0] and b[3] > b[1]:
            boxes.append(b)
    return (fx(facts.focus[0]), fy(facts.focus[1])), boxes


def crop_of(painter: Painter, facts, size) -> tuple[int, int, int]:
    """The square (x0, y0, side) in units of the sheet. With facts of the photograph: the tight square round what must be kept, on the focus.
    Without them (or without the photograph's size): the sheet's height on the ink-weighted centre."""
    R = usable(painter)
    if facts is None or not size:
        cx, cy = centroid(painter)
        x0, y0 = place(cx - CAP / 2, cy - CAP / 2, CAP, R)
        return int(round(x0)), int(round(y0)), int(CAP)
    (fx, fy), boxes = to_sheet(facts, size)
    if not boxes:
        side = FLOOR
        x0, y0 = fx - side / 2, fy - side / 2
    else:
        U = [min(b[0] for b in boxes), min(b[1] for b in boxes), max(b[2] for b in boxes), max(b[3] for b in boxes)]
        side = min(max(max(U[2] - U[0], U[3] - U[1]) + 2 * ROOM, FLOOR), CAP)
        x0, y0 = fx - side / 2, fy - side / 2
        x0 = min(max(x0, U[2] + ROOM - side), U[0] - ROOM) if U[2] - U[0] + 2 * ROOM <= side else (U[0] + U[2]) / 2 - side / 2
        y0 = min(max(y0, U[3] + ROOM - side), U[1] - ROOM) if U[3] - U[1] + 2 * ROOM <= side else (U[1] + U[3]) / 2 - side / 2
    side = int(round(side))
    x0, y0 = place(x0, y0, side, R)
    return int(round(x0)), int(round(y0)), side


def finish(square: np.ndarray, size: int, ground: np.ndarray) -> Image.Image:
    image = Image.fromarray(np.clip(square, 0, 255).round().astype(np.uint8)).resize((size, size), Image.LANCZOS)
    a = np.asarray(image, float) - ground
    lum = a.mean(2, keepdims=True)
    image = Image.fromarray(np.clip(ground + (lum + (a - lum) * SAT[size]) * K[size], 0, 255).astype(np.uint8))
    if size <= 128:
        image = image.filter(ImageFilter.UnsharpMask(radius=0.8, percent=50 if size == 128 else 70, threshold=0))
    return image


def squares(data: bytes, ground: str, ink: str, night: bool, kind: str, facts=None, size=None) -> dict[int, bytes]:
    """The four webp files, by size, for a drawing of this layout kind on this ground. Raises on a drawing that cannot be painted."""
    under = kind in {"under", "inside"}
    painter = Painter(data, ground, ink, night=night, loose=under, fade=under)
    x0, y0, side = crop_of(painter, facts, size)
    k = DEVICE / side
    square = painter.ink_state(k, -x0 * k, -y0 * k, DEVICE, DEVICE, ss=SS)
    out = {}
    for each in SIZES:
        buffer = io.BytesIO()
        finish(square, each, painter.ground).save(buffer, "WEBP", quality=88, method=6)
        out[each] = buffer.getvalue()
    return out
