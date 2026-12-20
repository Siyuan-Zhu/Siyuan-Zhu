"""The photograph redrawn as an engraving, by rule. No model and no randomness: the same photograph gives the same file.

Light photographs are cut in ink on paper. Dark photographs are cut as light lines on a dark ground (white-line engraving).
Every place has two states: the ink state at rest, and the full state that the music brings.

A job calls engrave_night: photograph bytes in, the files of the night out. A photograph that gives no drawing raises NoDrawing
with a fixed reason; the page then shows the photograph.
"""

from __future__ import annotations

import heapq
import io
import math
import os
import json
import re
import struct
import subprocess
import sys
import time
import zlib
from array import array
from collections import deque
from dataclasses import dataclass, replace
from pathlib import Path
from typing import Dict, List, NamedTuple, Optional, Sequence, Tuple, Union

import numpy as np
from PIL import Image, ImageFilter, ImageOps

W, H, SEP = 1350, 900, 4.4
BOW = math.radians(62)  # the direction of every line where the photograph has no form of its own
LIGHT_FROM = .545  # mean lightness (OKLab) from which a photograph is drawn on paper
# Paper and ink for mixing the colours of the full state; a page brings its own ground.
GROUND = {"paper": ("#f6f2e8", "#1b1e22"), "night": ("#100d0b", "#eef2f6")}
REST = .84  # at rest a stroke has this part of its full thickness
DETAIL = .6  # more fine detail than this is noise, stripes or a grid; real nights have at most .39
SW, SH = 450, 300  # the colour map
VERSION = 1
SEAL = b"DRAWN%d\0\0" % VERSION
NIGHT = re.compile(r"[A-Za-z0-9-]{1,16}")
FORMATS = ("JPEG", "PNG", "WEBP")
HEX = re.compile(r"#[0-9a-fA-F]{6}")
# What one drawing may take. The memory of 600 MB is kept by the two limits on the picture, which are made before it is decoded:
# at 12 million points the worst case measured (a 16-bit grey picture) peaked at about 535 MB, a plain one at about 440 MB.
MAX_BYTES = 16 * 2 ** 20
MAX_PIXELS = 12_000_000
SECONDS = 60
# How much of the whole sheet is ink, at rest: less reads as empty, more as a dark patch.
INK_SHARE = (.145, .62)
CHROMA_LEAST = .03  # below it the photograph has no colour for the music to bring (the rule of the layouts)
KILOBYTES = 400
LEAST = (675, 450)  # the least size of the picture once it is cut to the sheet: from half the sheet down, the lines are drawn on a blur
# Every reason a drawing can be refused for; a child that answers with another one is not believed.
REASONS = ("not_a_picture", "too_small", "damaged", "too_large", "file_too_big", "one_tone", "noise", "no_strokes", "too_slow",
           "too_much_memory", "ink_too_light", "ink_too_dark", "colour_too_flat", "drawing_too_big", "child_died")
# A drawing that was too slow or took too much memory is asked once more with the photograph brought down to this long side (in pixels),
# when the photograph is longer than that.
RETRY_AT = ("too_slow", "too_much_memory")
REDUCED = 2400
ANSWER = b"DRAWNANS"  # what a child that draws answers with, and what is asked of it


class NoDrawing(ValueError):
    """This photograph gives no drawing. reason is a fixed code; the page then shows the photograph."""

    def __init__(self, reason: str, detail: str = "") -> None:
        super().__init__(f"{reason}: {detail}" if detail else reason)
        self.reason = reason
        self.detail = detail


class Watch:
    """The time one drawing may take. check() raises NoDrawing once it is over."""

    def __init__(self, seconds: float) -> None:
        self.until = time.monotonic() + seconds

    def check(self) -> None:
        if time.monotonic() > self.until:
            raise NoDrawing("too_slow")


def smooth(x, start, end):
    t = np.clip((x - start) / (end - start), 0, 1)
    return t * t * (3 - 2 * t)


def low(y):
    """The words stand low on the page: the colour neither starts there nor counts it much."""
    return 1 - .8 * smooth(y, .55, .74)


def blur(a, s):
    if s >= 6:  # a wide blur is made on a smaller copy: the same picture, many times faster
        f = min(6, int(s // 3))
        h, w = a.shape
        small = Image.fromarray(a.astype("f4")).resize((-(-w // f), -(-h // f)), Image.BOX)
        soft = blur(np.asarray(small, float), s / f)
        return np.asarray(Image.fromarray(soft.astype("f4")).resize((w, h), Image.BILINEAR), float)
    r = int(s * 3 + 1)
    x = np.arange(-r, r + 1)
    k = np.exp(-x * x / (2 * s * s))
    k /= k.sum()
    for ax in (0, 1):
        p = [(0, 0), (0, 0)]
        p[ax] = (r, r)
        b = np.pad(a, p, mode="edge")
        n = a.shape[ax]
        out = np.zeros_like(a)
        for i, w in enumerate(k):
            out += w * (b[i:i + n] if ax == 0 else b[:, i:i + n])
        a = out
    return a


def oklab(rgb):
    c = np.where(rgb <= .04045, rgb / 12.92, ((rgb + .055) / 1.055) ** 2.4)
    l = np.cbrt(c @ np.array([[.4122214708, .2119034982, .0883024619], [.5363325363, .6806995451, .2817188376],
                              [.0514459929, .1073969566, .6299787005]]))
    return l @ np.array([[.2104542553, 1.9779984951, .0259040371], [.7936177850, -2.4285922050, .7827717662],
                         [-.0040720468, .4505937099, -.8086757660]])


def srgb(lab):
    l = lab @ np.array([[1, 1, 1], [.3963377774, -.1055613458, -.0894841775], [.2158037573, -.0638541728, -1.2914855480]])
    c = np.clip((l ** 3) @ np.array([[4.0767416621, -1.2684380046, -.0041960863],
                                     [-3.3077115913, 2.6097574011, -.7034186147],
                                     [.2309699292, -.3413193965, 1.7076147010]]), 0, 1)
    return np.where(c <= .0031308, c * 12.92, 1.055 * c ** (1 / 2.4) - .055)


def linear(c):
    return np.where(c <= .04045, c / 12.92, ((c + .055) / 1.055) ** 2.4)


def gamma(c):
    return np.where(c <= .0031308, c * 12.92, 1.055 * np.maximum(c, 1e-9) ** (1 / 2.4) - .055)


def rgb(colour: str):
    return np.array([int(colour[i:i + 2], 16) / 255 for i in (1, 3, 5)])


def decode(data: bytes, longest: Optional[int] = None) -> Image.Image:
    """Any readable picture as a plain 8-bit RGB one: turned as the camera held it, transparency on grey, 16 bits scaled.
    With longest, a JPEG that is longer is read at a reduced scale (the less memory) where it can be."""
    if len(data) > MAX_BYTES:
        raise NoDrawing("file_too_big", f"{len(data)} bytes")
    try:
        im = Image.open(io.BytesIO(data), formats=FORMATS)
    except Image.DecompressionBombError:
        raise NoDrawing("too_large") from None
    except MemoryError:
        raise
    except Exception as error:  # a decoder may raise what it likes
        raise NoDrawing("not_a_picture", type(error).__name__) from None
    if im.width * im.height > MAX_PIXELS:
        raise NoDrawing("too_large", f"{im.width} x {im.height}")
    if im.width < 8 or im.height < 8:
        raise NoDrawing("too_small", f"{im.width} x {im.height}")
    if longest and max(im.size) > longest:
        im.draft("RGB", (longest, longest))
    try:
        return plain(im)
    except MemoryError:
        raise
    except Exception as error:  # a damaged file, or a damaged turn in it
        raise NoDrawing("damaged", type(error).__name__) from None


def plain(im: Image.Image) -> Image.Image:
    im = ImageOps.exif_transpose(im)
    im.load()
    if im.mode in ("I;16", "I;16B", "I;16L", "I"):
        a = np.asarray(im)
        im = Image.fromarray(np.clip(a >> 8 if a.max() > 255 else a, 0, 255).astype("uint8")).convert("RGB")
    elif im.mode in ("RGBA", "LA", "PA") or "transparency" in im.info:
        im = im.convert("RGBA")
        im = Image.alpha_composite(Image.new("RGBA", im.size, (128, 128, 128, 255)), im).convert("RGB")
    elif im.mode != "RGB":
        im = im.convert("RGB")
    return im


def detail(im: Image.Image) -> float:
    """The share of a picture that is finer than a stroke can follow."""
    g = im.convert("L")
    a = np.asarray(g, float)
    s = a.std()
    if s < 1e-6:
        return 0.
    return float((a - np.asarray(g.filter(ImageFilter.GaussianBlur(1.5)), float)).std() / s)


def sheet(im: Image.Image) -> Image.Image:
    """The picture cut to the proportions of the sheet and brought to its size."""
    w, h = im.size
    t = W / H
    if w / h > t:
        d = int((w - h * t) / 2)
        im = im.crop((d, 0, w - d, h))
    else:
        d = int((h - w / t) / 2)
        im = im.crop((0, d, w, h - d))
    return im.resize((W, H), Image.LANCZOS)


def tone(L, ground: str):
    """The share of its room that a stroke fills at each place (0 to .88), from the photograph's own lightness."""
    lo, hi = max(.15, np.percentile(L, 1)), np.percentile(L, 99.3)
    x = np.clip((L - lo) / (hi - lo + 1e-6), 0, 1)
    if ground == "paper":
        x = 1 - x
    # One exponent for the whole sheet brings the amount of line near that of the other nights; it is limited, so that a night stays a night.
    small = x[::6, ::6].ravel()
    want = min(.46, max(.27, small.mean()))
    a, b = .50, 1.7
    for _ in range(30):
        g = (a + b) / 2
        if (small ** g).mean() > want:
            a = g
        else:
            b = g
    x = x ** g
    s = np.sort(x[::3, ::3].ravel())
    x = np.where(x > .004, .84 * x + .16 * np.interp(x, s, np.linspace(0, 1, len(s))) * smooth(x, 0, .12), 0)
    near = blur(x, .9)
    wide = blur(x, 30)
    dev = np.sqrt(blur((x - wide) ** 2, 30))
    sure = smooth(dev, .015, .07)
    v = near + (near - wide) * .10 / (dev + .10) * sure + (near - blur(x, 4)) * .8 * smooth(blur(np.abs(near - blur(x, 4)), 6), .004, .02)
    v = np.clip(v, 0, 1)
    calm = blur(v, 7)
    k = smooth(calm, .06, .22)  # near empty places the tone is taken from a wider look: no torn edges
    v = v * k + calm * (1 - k)
    # Nothing is left bare: a fine line runs through the brightest paper and the deepest night, as an engraver lays a sky.
    # A very dark sheet gets a little more of it, until a fifth is line.
    v = .88 * v ** 1.04
    floor = .068 if ground == "night" else .052
    while np.maximum(v, floor)[::4, ::4].mean() < .225 and floor < .16:
        floor += .006
    return np.maximum(v, floor), x


def structure(t, pull: float):
    """The direction of the line at each place, as two maps (p, q), from two looks at the photograph:
    a near one for firm edges, a far one that keeps small things (leaves, print) from turning the line."""
    nx, ny = math.sin(BOW), math.cos(BOW)
    A = B = C = 0
    for pre, s, w in ((2.0, 7, .55), (5, 16, 1.0)):
        b = blur(t, pre)
        gy, gx = np.gradient(b)
        m = np.sqrt(gx * gx + gy * gy) + 1e-6
        top = np.percentile(m, 96) + 1e-6
        q = np.clip((m - .10 * top) / top, 0, 1) ** .8 / m
        gx, gy = gx * q, gy * q
        a, bb, c = blur(gx * gx, s), blur(gx * gy, s), blur(gy * gy, s)
        agree = np.sqrt((a - c) ** 2 + 4 * bb * bb) / (a + c + 1e-6)
        k = w * agree ** 1.8
        A, B, C = A + a * k, B + bb * k, C + c * k
    unit = np.percentile(A + C, 80)
    lam = pull * unit
    A, B, C = A + lam * nx * nx, B + lam * nx * ny, C + lam * ny * ny
    return blur((A - C) / (A + C + 1e-9), 7), blur(2 * B / (A + C + 1e-9), 7)


def turn_between(a, b):
    return (b - a + math.pi) % (2 * math.pi) - math.pi


def calm_swirls(p, q):
    """A swirl is a place round which the direction turns a half circle. There the line gives up the small form and follows what surrounds it."""
    for s in (14, 18, 24, 32, 42):
        n = 6
        th = np.arctan2(q, p)[::n, ::n]
        turn = (turn_between(th[:-1, :-1], th[:-1, 1:]) + turn_between(th[:-1, 1:], th[1:, 1:])
                + turn_between(th[1:, 1:], th[1:, :-1]) + turn_between(th[1:, :-1], th[:-1, :-1]))
        hit = np.abs(turn) > 3
        if not hit.sum():
            break
        m = np.zeros((H, W))
        j, i = np.nonzero(hit)
        m[np.minimum(H - 1, j * n + 3), np.minimum(W - 1, i * n + 3)] = 1
        m = np.minimum(1, blur(m, s * .8) * 2 * math.pi * (s * .8) ** 2 * 1.6)
        p, q = p * (1 - m) + blur(p, s) * m, q * (1 - m) + blur(q, s) * m
    return p, q


def field(t, pull: float = .30):
    """The direction of the line at each place, as its cosine and sine. Where the photograph has an edge, the line runs
    along it; where it has none, the line keeps to the bow."""
    p, q = calm_swirls(*structure(t, pull))
    th = .5 * np.arctan2(q, p) + math.pi / 2
    return np.cos(th), np.sin(th)


def flow(vx, vy, watch: Watch, sep: float = 4.4, stop: float = .60, step: float = 2.0, shortest: float = 26):
    """Evenly spaced lines along the field (after Jobard and Lefer, 1997)."""
    cell = sep
    M = 6
    gw, gh = int(W / cell) + 6, int(H / cell) + 6
    grid: List[list] = [[] for _ in range(gw * gh)]
    stride = W + 2 * M

    def table(a, kind: str, dtype: str):  # flat, and as small as its numbers: a list of the same map is five times larger
        padded = array(kind)
        padded.frombytes(np.pad(a, M, mode="edge").astype(dtype).tobytes())
        return padded

    VX, VY = table(vx, "d", "f8"), table(vy, "d", "f8")
    def within(x, y):
        return -M < x < W + M - 1 and -M < y < H + M - 1

    def near(x, y, d, own, n):
        cx, cy = int(x / cell + 2), int(y / cell + 2)
        d *= d
        for j in (cy - 1, cy, cy + 1):
            if j < 0 or j >= gh:
                continue
            for i in (cx - 1, cx, cx + 1):
                if i < 0 or i >= gw:
                    continue
                for px, py, o, k in grid[j * gw + i]:
                    if (px - x) ** 2 + (py - y) ** 2 < d and (o != own or abs(k - n) > 9):
                        return True
        return False

    lines: List[list] = []

    def trace(x, y):
        me = len(lines)
        pts = [(x, y)]
        mine = []
        grid[int(y / cell + 2) * gw + int(x / cell + 2)].append((x, y, me, 0))
        mine.append(int(y / cell + 2) * gw + int(x / cell + 2))
        for s in (1, -1):
            px, py = x, y
            dx, dy = VX[int(y + M) * stride + int(x + M)] * s, VY[int(y + M) * stride + int(x + M)] * s
            n = 0
            while len(pts) < 700:
                mx, my = px + dx * step / 2, py + dy * step / 2
                if not within(mx, my):
                    break
                ex, ey = VX[int(my + M) * stride + int(mx + M)], VY[int(my + M) * stride + int(mx + M)]
                if ex * dx + ey * dy < 0:
                    ex, ey = -ex, -ey
                if ex * dx + ey * dy < .80:
                    break
                qx, qy = px + ex * step, py + ey * step
                n += s
                if not within(qx, qy) or near(qx, qy, sep * stop, me, n):
                    break
                c = int(qy / cell + 2) * gw + int(qx / cell + 2)
                grid[c].append((qx, qy, me, n))
                mine.append(c)
                pts.append((qx, qy)) if s > 0 else pts.insert(0, (qx, qy))
                px, py, dx, dy = qx, qy, ex, ey
        if (len(pts) - 1) * step < shortest:
            for c in mine:
                grid[c] = [g for g in grid[c] if g[2] != me]
            return False
        lines.append(pts)
        return True

    todo: deque = deque()

    def seeds(p):
        for i in range(0, len(p), 3):
            x, y = p[i]
            a, b = VX[int(y + M) * stride + int(x + M)], VY[int(y + M) * stride + int(x + M)]
            for s in (1, -1):
                todo.append((x - b * sep * s, y + a * sep * s))

    def grow(x, y):
        if within(x, y) and not near(x, y, sep * .96, -1, 0) and trace(x, y):
            seeds(lines[-1])

    if within(W * .382, H * .618) and trace(W * .382, H * .618):
        seeds(lines[0])
    while todo:
        grow(*todo.popleft())
    for y in range(2, H, 5):
        watch.check()
        for x in range(2, W, 5):
            grow(x, y)
            while todo:
                grow(*todo.popleft())
    return lines


def join(lines, watch: Watch, reach: float = 9.5):
    """Two lines that meet end to end and point the same way are one line."""
    L = [list(p) for p in lines]
    live = set(range(len(L)))

    def way(p, tail):
        a, b = (p[-4], p[-1]) if tail else (p[3], p[0])
        d = math.hypot(b[0] - a[0], b[1] - a[1]) or 1
        return (b[0] - a[0]) / d, (b[1] - a[1]) / d

    again = True
    while again:
        watch.check()
        again = False
        ends = [(L[i][-1 if t else 0], way(L[i], t), i, t) for i in sorted(live) if len(L[i]) > 8 for t in (0, 1)]
        best = []
        cell: Dict[Tuple[int, int], List[int]] = {}
        for k, (p, w, i, t) in enumerate(ends):
            cell.setdefault((int(p[0] // 10), int(p[1] // 10)), []).append(k)
        for k, (p, w, i, t) in enumerate(ends):
            cx, cy = int(p[0] // 10), int(p[1] // 10)
            for m in (m for a in (-1, 0, 1) for b in (-1, 0, 1) for m in cell.get((cx + a, cy + b), ())):
                if m <= k or ends[m][2] == i:
                    continue
                q, v, j, s = ends[m]
                d = math.hypot(q[0] - p[0], q[1] - p[1])
                if d > reach or w[0] * v[0] + w[1] * v[1] > -.93:
                    continue
                side = abs((q[0] - p[0]) * w[1] - (q[1] - p[1]) * w[0])
                if side < 2.6 and (q[0] - p[0]) * w[0] + (q[1] - p[1]) * w[1] > -3:
                    best.append((d + side, i, t, j, s))
        used = set()
        for d, i, t, j, s in sorted(best):
            if i in used or j in used:
                continue
            used |= {i, j}
            a = L[i] if t else L[i][::-1]
            b = L[j][::-1] if s else L[j]
            a, b = a[:-2], b[2:]
            n = max(1, int(math.hypot(b[0][0] - a[-1][0], b[0][1] - a[-1][1]) / 2))
            bridge = [(a[-1][0] + (b[0][0] - a[-1][0]) * k / n, a[-1][1] + (b[0][1] - a[-1][1]) * k / n) for k in range(1, n)]
            L[i] = a + bridge + b
            live.discard(j)
            again = True
    return [L[i] for i in sorted(live)]


def gaps(lines, watch: Watch, sep: float, far: float = 2.3):
    """How far it is to the next line on each side, at each point. The width of a stroke fills that gap in proportion,
    so that a tone stays even where lines part or close."""
    cell = sep * 1.5
    gw, gh = int(W / cell) + 7, int(H / cell) + 7
    grid: List[list] = [[] for _ in range(gw * gh)]

    def at_edge(q):
        return q[0] < 1 or q[1] < 1 or q[0] > W - 1 or q[1] > H - 1

    for o, p in enumerate(lines):
        for x, y in p[0 if at_edge(p[0]) else 4:len(p) if at_edge(p[-1]) else -4]:
            grid[int(y / cell + 3) * gw + int(x / cell + 3)].append((x, y, o))
    out = []
    R = sep * far
    for o, p in enumerate(lines):
        watch.check()
        a = np.array(p)
        d = np.gradient(a, axis=0)
        d /= np.linalg.norm(d, axis=1)[:, None] + 1e-9
        g = np.full((len(p), 2), R)
        idx = range(0, len(p), 3)
        for i in idx:
            x, y = p[i]
            ux, uy = d[i]
            cx, cy = int(x / cell + 3), int(y / cell + 3)
            l = r = R
            for j in range(cy - 2, cy + 3):
                if j < 0 or j >= gh:
                    continue
                for c in range(cx - 2, cx + 3):
                    if c < 0 or c >= gw:
                        continue
                    for px, py, q in grid[j * gw + c]:
                        if q == o:
                            continue
                        ax, ay = px - x, py - y
                        t = ax * ux + ay * uy
                        if t > 2.2 or t < -2.2:
                            continue
                        n = -ax * uy + ay * ux
                        if n > 0:
                            if n < l:
                                l = n
                        elif -n < r:
                            r = -n
            g[i] = l, r
        ii = list(idx)
        g = np.stack([np.interp(np.arange(len(p)), ii, g[ii, k]) for k in (0, 1)], 1)
        k = min(5, len(p) // 2 * 2 - 1)
        if k >= 3:
            g = np.stack([np.convolve(np.pad(g[:, c], k // 2, mode="edge"), np.ones(k) / k, "valid") for c in (0, 1)], 1)
        out.append(np.minimum(g, sep * 2))
    return out


def sample(t, x, y):
    x = min(W - 1.001, max(0, x))
    y = min(H - 1.001, max(0, y))
    i, j = int(x), int(y)
    a, b = x - i, y - j
    return (t[j, i] * (1 - a) + t[j, i + 1] * a) * (1 - b) + (t[j + 1, i] * (1 - a) + t[j + 1, i + 1] * a) * b


def read_map(a, x, y):
    """A small map read at sheet places."""
    h, w = a.shape
    return a[np.clip((np.asarray(y) * h / H).astype(int), 0, h - 1), np.clip((np.asarray(x) * w / W).astype(int), 0, w - 1)]


def colours(im: Image.Image, cov, ground: str):
    """The photograph's colours as inks. An ink is solved, not guessed: laid with this much line on this ground, it gives the eye
    the photograph's colour at that place. A place without colour keeps the ink it has, so a black and white photograph stays in ink.
    Returns the colour map, the floor of the full state, the colourfulness, the lightness and how far the colour is seen from the ink state."""
    a = np.asarray(im.filter(ImageFilter.GaussianBlur(2.0)).resize((SW, SH), Image.BOX), float) / 255
    lab = oklab(a)
    L = lab[..., 0]
    A, B = blur(lab[..., 1], 1.2), blur(lab[..., 2], 1.2)
    c = np.hypot(A, B) + 1e-6
    # Colour in the deep dark is the camera's noise; faint colour is the paper's. Both go to nothing, softly.
    sure = smooth(blur(L, 1.5), .13, .32) * smooth(np.maximum(blur(c, 1.5), blur(c, 7)), .010, .032)
    sat = smooth(c * sure, .018, .105)
    small = np.asarray(Image.fromarray(cov.astype("f4")).resize((SW, SH), Image.BOX), float)
    floor = (.46 if ground == "paper" else .34) * sat  # bright and coloured: the fine lines there grow to hold the colour
    full = np.maximum(small, floor)
    gr, ink = (rgb(h) for h in GROUND[ground])
    gl, il = linear(gr), linear(ink)
    base = oklab(ink[None, None])[0, 0]
    # The hue is the photograph's. The lightness is that of an ink: dark enough to print on paper, light enough to stand on the night.
    # The strength grows because paper or night stands between the lines.
    l = .36 + .27 * L if ground == "paper" else .94 - (.94 - np.maximum(L, .60)) * smooth(c, .015, .11)
    ch = np.minimum(c * (1.45 if ground == "paper" else np.clip(l / np.maximum(L, .05), 1, 1.9) * .95),
                    .185 if ground == "paper" else .165) * sure
    for _ in range(12):  # what a screen cannot show loses strength, never hue
        q = np.stack([l, A / c * ch, B / c * ch], -1)
        z = q @ np.array([[1, 1, 1], [.3963377774, -.1055613458, -.0894841775], [.2158037573, -.0638541728, -1.2914855480]])
        z = (z ** 3) @ np.array([[4.0767416621, -1.2684380046, -.0041960863], [-3.3077115913, 2.6097574011, -.7034186147],
                                 [.2309699292, -.3413193965, 1.7076147010]])
        ch = np.where((z.min(-1) < -.002) | (z.max(-1) > 1.002), ch * .92, ch)
    q = np.stack([l, A / c * ch, B / c * ch], -1)
    k = smooth(sure * np.maximum(c, blur(c, 5)), .003, .024)
    if ground == "paper":  # in a coloured picture the light greys are not cut with black
        k = np.maximum(k, .85 * smooth(np.percentile(c * sure, 90), .025, .05) * smooth(L, .52, .72))
    k = k[..., None]
    q = base * (1 - k) + q * k
    out = srgb(q)
    rest = (small * REST)[..., None]
    seen = np.abs(gamma(linear(out) * full[..., None] + gl * (1 - full[..., None])) - gamma(il * rest + gl * (1 - rest))).mean(-1)
    return Image.fromarray((out * 255 + .5).astype("uint8")), floor, sat, L, seen


def chroma(im: Image.Image, ground: str) -> float:
    """The colour a reader can see in the drawn places: the strength that three hundredths of them pass."""
    lab = oklab(np.asarray(im.resize((SW, SH), Image.BOX), float) / 255)
    cov, _ = tone(lab[..., 0], ground)
    c = np.hypot(blur(lab[..., 1], 2), blur(lab[..., 2], 2))
    seen = c[cov > .12]
    return round(float(np.percentile(seen, 97)), 3) if seen.size else 0.


def hues(ink: Image.Image, im: Image.Image, ground: str, own, top: float) -> Image.Image:
    """The colour map of the full state. The music adds hue and nothing else. Where the photograph has no colour the ink stays the
    page's own (own, as three numbers from 0 to 1); where it has, the ink keeps its lightness or gets darker (on paper, lighter),
    and takes the photograph's hue, a faint one strengthened up to twice (top is the chroma of the photograph)."""
    night = ground == "night"
    q = oklab(np.asarray(ink.convert("RGB"), float) / 255)
    base = oklab(own[None, None])[0, 0]
    a = np.asarray(im.filter(ImageFilter.GaussianBlur(2)).resize(ink.size, Image.BOX), float) / 255
    lab = oklab(a)
    A, B = blur(lab[..., 1], 2.5), blur(lab[..., 2], 2.5)
    c = np.hypot(A, B) + 1e-6
    sure = smooth(blur(lab[..., 0], 1.5), .10, .26) * smooth(c, .010, .026)
    ch = np.minimum(np.maximum(np.hypot(q[..., 1], q[..., 2]), c * min(2.2, max(1, .11 / max(top, .02)))), .16 if night else .17) * sure
    L = np.where(sure > 0, np.minimum(base[0], q[..., 0]) if night else np.maximum(base[0], q[..., 0]), base[0])
    L = base[0] + (L - base[0]) * smooth(ch, .01, .08)
    L = L - (smooth(ch, .03, .12) * .07 if night else 0)
    k = smooth(ch, .004, .05)
    la = np.stack([L, base[1] * (1 - k) + A / c * ch, base[2] * (1 - k) + B / c * ch], -1)
    return Image.fromarray((srgb(la) * 255 + .5).astype("uint8"))


def travel(L, sat):
    """When the colour reaches each place: it starts where the picture's light is and runs on through what is light
    and coloured first, into the dark last."""
    n = 5

    def less(a):
        return np.asarray(Image.fromarray(a.astype("f4")).resize((SW // n, SH // n), Image.BOX), float)

    l, s = less(L), less(sat)
    l = (l - l.min()) / (np.ptp(l) + 1e-6)
    h, w = l.shape
    glow = blur(l * (.35 + s), 2.2) * low(np.arange(h)[:, None] / h)
    cost = 1 / (.10 + .55 * l + .75 * s)
    seeds = []
    g = glow.copy()
    yy, xx = np.mgrid[:h, :w]
    for _ in range(4):
        j, i = np.unravel_index(g.argmax(), g.shape)
        if seeds and g[j, i] < .62 * glow.max():
            break
        seeds.append((int(j), int(i)))
        g = g * (1 - np.exp(-((yy - j) ** 2 + (xx - i) ** 2) / (2 * 13 ** 2)))
    far = np.full((h, w), np.inf)
    heap = []
    for k, (j, i) in enumerate(seeds):
        far[j, i] = k * 4
        heap.append((k * 4., j, i))
    heapq.heapify(heap)
    C = cost.tolist()
    F = far.tolist()
    while heap:
        d, j, i = heapq.heappop(heap)
        if d > F[j][i]:
            continue
        for a, b, r in ((0, 1, 1), (0, -1, 1), (1, 0, 1), (-1, 0, 1), (1, 1, 1.414), (1, -1, 1.414), (-1, 1, 1.414), (-1, -1, 1.414)):
            y, x = j + a, i + b
            if 0 <= y < h and 0 <= x < w:
                e = d + r * (C[y][x] + C[j][i]) / 2
                if e < F[y][x]:
                    F[y][x] = e
                    heapq.heappush(heap, (e, y, x))
    return np.array(F)


class Stroke(NamedTuple):
    head: Tuple[int, int, int, int]  # where it starts (1/32 px), its steps, the step where its colour enters
    nodes: List[Tuple[int, int, int, int, int]]  # each step: turn (1/8 px), room on both sides (1/32 px), colour floor
    tones: List[int]  # four tones for each step, 0 to 255
    when: float  # when the colour reaches it
    mass: float  # how much colour it holds
    edge: float  # how sharp the outline along it is
    dark: float  # its mean tone
    area: float  # the sheet it covers at rest, in px


def runs(on) -> List[Tuple[int, int, bool]]:
    """The runs of equal values in a list, as (first, end, value)."""
    j = 0
    found = []
    while j < len(on):
        e = j
        while e < len(on) and on[e] == on[j]:
            e += 1
        found.append((j, e, bool(on[j])))
        j = e
    return found


def one_gesture(tv) -> None:
    """A stroke is one gesture: no hole shorter than 18 px, no crumb shorter than 24 px."""
    for j, e, o in runs(tv >= .05):
        if not o and e - j < 6 and j and e < len(tv):
            tv[j:e] = np.maximum(tv[j:e], .07)
    for j, e, o in runs(tv >= .05):
        if o and e - j < 8 and e - j < len(tv):
            tv[j:e] = 0


def stroke(p, g, cov, floor, far, seen, cross) -> Stroke:
    """One line as steps of 12 px with the room on both sides, four tones for each step and one colour floor for each step."""
    p = np.array(p)
    n = max(2, int(round((len(p) - 1) * 2 / 12)) + 1)
    at = np.linspace(0, len(p) - 1, n)
    fine = np.linspace(0, len(p) - 1, (n - 1) * 4 + 1)
    ii = np.arange(len(p))
    X, Y = np.interp(at, ii, p[:, 0]), np.interp(at, ii, p[:, 1])
    gl, gr = np.interp(at, ii, g[:, 0]), np.interp(at, ii, g[:, 1])
    x0, y0 = int(round((X[0] + 16) * 32)), int(round((Y[0] + 16) * 32))
    cx, cy = x0 / 32 - 16, y0 / 32 - 16
    nodes = []
    fl = read_map(floor, X, Y)
    for k in range(n):
        dx, dy = int(round((X[k] - cx) * 8)), int(round((Y[k] - cy) * 8))
        cx += dx / 8
        cy += dy / 8
        nodes.append((dx, dy, min(255, int(gl[k] * 32)), min(255, int(gr[k] * 32)), int(round(255 * fl[k]))))
    fx, fy = np.interp(fine, ii, p[:, 0]), np.interp(fine, ii, p[:, 1])
    tv = np.array([sample(cov, u, v) for u, v in zip(fx, fy)])
    one_gesture(tv)
    t = read_map(far, X, Y)
    rest = np.where(tv > .12, np.maximum(.12, tv * REST), tv)
    room = np.interp(fine, at, (gl + gr) / 2)
    length = float(np.hypot(*np.diff(p, axis=0).T).sum()) / (len(fine) - 1)
    return Stroke(
        (x0, y0, n, int(t.argmin())), nodes, np.clip(np.round(tv * 255), 0, 255).astype(int).tolist(),
        float(np.percentile(t, 20)), float((read_map(seen, X, Y) * low(Y / H) * (gl + gr) / 2).sum() * 12) + 8,
        float(np.percentile(read_map(cross, X, Y), 70)) * min(1, n / 8), float(tv.mean()),
        float((np.where(tv >= .05, rest, 0) * room).sum() * length))


def place(a):
    """The place of each value among all of them, from 0 to 1."""
    return np.argsort(np.argsort(a, kind="stable"), kind="stable") / max(1, len(a) - 1)


def pack_strokes(strokes: Sequence[Stroke]) -> bytes:
    """One file: the order of the colour is that of the light's way through the picture, but the front is never a closed one:
    some strokes wait a little, others run ahead. The order of the cutting is the engraver's: outlines, then the heavy strokes,
    then the light ones."""
    when = [s.when for s in strokes]
    rank = place(when) + .16 * ((np.arange(len(when)) * .6180339887) % 1 - .5)
    o = np.argsort(rank, kind="stable")
    e, d = place(-np.array([s.edge for s in strokes])), place(-np.array([s.dark for s in strokes]))
    lay = np.where(e < .22, e / .22 * .34, .26 + .74 * d)
    m = np.array([s.mass for s in strokes])[o]
    start = (np.cumsum(m) - m) / m.sum()
    N = np.array([q for i in o for q in strokes[i].nodes])
    hd = np.array([strokes[i].head for i in o], "<u2")
    return (np.array([len(o), len(N)], "<u4").tobytes() + hd.T.tobytes()
            + np.round(start * 65535).astype("<u2").tobytes() + np.round(lay[o] * 65535).astype("<u2").tobytes()
            + N[:, 0].astype("i1").tobytes() + N[:, 1].astype("i1").tobytes()
            + b"".join(N[:, k].astype("u1").tobytes() for k in (2, 3, 4))
            + np.array([q for i in o for q in strokes[i].tones], "u1").tobytes())


@dataclass(frozen=True)
class Drawing:
    """The drawing of one photograph. ink is the colour map; ink_share and chroma are the numbers of the marks."""

    raw: bytes
    ink: Image.Image
    ground: str  # 'paper' or 'night': the page must take that ground
    light: float
    strokes: int
    nodes: int
    detail: float
    ink_share: float  # the part of the sheet that the strokes cover at rest, 0 to 1
    chroma: float  # the colour a reader can see in the drawn places: the strength that three hundredths of them pass


def draw(im: Image.Image, L, watch: Watch, own: Optional[str] = None) -> Drawing:
    """The drawing of a picture of the size of the sheet; L is its lightness."""
    mean = float(L.mean())
    ground = "paper" if mean >= LIGHT_FROM else "night"
    cov, x = tone(L, ground)
    watch.check()
    vx, vy = field(x)
    watch.check()
    lines = join(flow(vx, vy, watch, SEP), watch)
    G = gaps(lines, watch, SEP)
    ink, floor, sat, l, seen = colours(im, cov, ground)
    top = chroma(im, ground)
    ink = hues(ink, im, ground, rgb(own or GROUND[ground][1]), top)
    far = travel(l, sat)
    gy, gx = np.gradient(blur(cov, 2))
    cross = np.abs(-gx * vy + gy * vx)  # how sharply the light changes across the line: an outline
    strokes = []
    for p, g in zip(lines, G):
        watch.check()
        if len(p) >= 11:
            strokes.append(stroke(p, g, cov, floor, far, seen, cross))
    if not strokes:
        raise NoDrawing("no_strokes")
    return Drawing(pack_strokes(strokes), ink, ground, round(mean, 3), len(strokes), sum(len(s.nodes) for s in strokes), 0.,
                   sum(s.area for s in strokes) / (W * H), top)


def seal(raw: bytes, ink: bytes, night: str) -> bytes:
    """The file as a page takes it: its own length and checksum, those of its ink picture (the bytes of the .webp), and the night it belongs to."""
    n = night.encode()[:16].ljust(16, b"\0")
    return SEAL + np.array([40 + len(raw), zlib.crc32(raw), len(ink), zlib.crc32(ink)], "<u4").tobytes() + n + raw


def frame(header: dict, *blobs: bytes) -> bytes:
    """What the parent and its child say to each other: ANSWER, the length of a json header, the header (with the sizes of the blobs), the blobs."""
    head = json.dumps({**header, "sizes": [len(blob) for blob in blobs]}).encode()
    return ANSWER + struct.pack("<I", len(head)) + head + b"".join(blobs)


def unframe(data: bytes) -> Tuple[dict, List[bytes]]:
    """The header and the blobs of a frame, or ValueError when it is cut or does not add up."""
    if data[:8] != ANSWER or len(data) < 12:
        raise ValueError("not a frame")
    (length,) = struct.unpack("<I", data[8:12])
    if length > 4096 or 12 + length > len(data):
        raise ValueError("cut header")
    header = json.loads(data[12:12 + length])
    sizes = header.get("sizes") if isinstance(header, dict) else None
    if not isinstance(sizes, list) or any(type(n) is not int or n < 0 for n in sizes) or sum(sizes) != len(data) - 12 - length:
        raise ValueError("blobs do not add up")
    blobs, at = [], 12 + length
    for n in sizes:
        blobs.append(data[at:at + n])
        at += n
    return header, blobs


def number(value, kind):
    if type(value) is not kind or (kind is float and not math.isfinite(value)):
        raise ValueError("not a number")
    return value


def ask_child(command: Sequence[str], request: bytes, seconds: float) -> Drawing:
    """Run command with the request on its standard input and read its answer. The child is killed when the time is over; whatever else
    goes wrong (it dies, Linux kills it for its memory, it says what it should not) gives NoDrawing('child_died') and no half drawing."""
    try:
        done = subprocess.run(command, input=request, capture_output=True, timeout=seconds)
    except subprocess.TimeoutExpired:
        raise NoDrawing("too_slow") from None
    except OSError as error:
        raise NoDrawing("child_died", type(error).__name__) from None
    if done.returncode < 0:
        raise NoDrawing("child_died", f"signal {-done.returncode}")
    if done.returncode:
        raise NoDrawing("child_died", f"exit {done.returncode}")
    try:
        header, blobs = unframe(done.stdout)
        if header.get("status") == "refused" and not blobs and header.get("reason") in REASONS:
            detail = header.get("detail")
            refused = NoDrawing(header["reason"], detail if isinstance(detail, str) and len(detail) < 100 and detail.isprintable() else "")
        elif header.get("status") == "ok" and len(blobs) == 2 and header.get("ground") in GROUND:
            ink = Image.frombytes("RGB", (SW, SH), blobs[1])
            return Drawing(blobs[0], ink, header["ground"], number(header.get("light"), float), number(header.get("strokes"), int),
                           number(header.get("nodes"), int), number(header.get("detail"), float),
                           number(header.get("ink_share"), float), number(header.get("chroma"), float))
        else:
            raise ValueError("not an answer")
    except Exception:
        raise NoDrawing("child_died", "answer") from None
    raise refused


def draw_photograph(photograph: bytes, seconds: float = SECONDS, own: Optional[str] = None, longest: Optional[int] = None) -> Drawing:
    """The drawing of a photograph, or NoDrawing with the reason. It is made in a child process (this file run as a program), which is
    killed when the seconds are over: a picture that is slow to read, or takes too much memory for the machine, can then do no harm here.
    own is the page's own ink as '#rrggbb' (the ink of the ground by default). longest, when given, is the long side in pixels that the photograph
    is brought down to first (see Engraver)."""
    if own is not None and not HEX.fullmatch(own):
        raise ValueError("own is a colour as #rrggbb")
    if longest is not None and (type(longest) is not int or longest < 1):
        raise ValueError("longest is a number of pixels")
    request = frame({"seconds": max(seconds - 1, 0), "own": own, "longest": longest}, photograph)
    return ask_child([sys.executable, "-I", str(Path(__file__).resolve())], request, seconds)


class Engraver:
    """The engraving of one photograph for one night, asked once and kept. Every drawn layout of the night is made from the same drawing (all
    are made on the sheet of the same size, and the page's own ink is the one thing that can differ: it is part of what is asked). A drawing
    that was too slow or took too much memory is asked once more with the photograph brought down to REDUCED; the answer of that, the drawing
    or its refusal, is kept, so a night is asked twice at most however many layouts ask. A refusal is kept and raised again for each layout."""

    def __init__(self, photograph: bytes, seconds: float = SECONDS) -> None:
        self.photograph, self.seconds = photograph, seconds
        self.kept: Dict[Optional[str], Union[Drawing, NoDrawing]] = {}

    def drawing(self, own: Optional[str] = None) -> Drawing:
        if own not in self.kept:
            self.kept[own] = self.ask(own)
        kept = self.kept[own]
        if isinstance(kept, NoDrawing):
            raise NoDrawing(kept.reason, kept.detail) from None  # a new error for each layout: it holds no frame of an earlier layout
        return kept

    def ask(self, own: Optional[str]) -> Union[Drawing, NoDrawing]:
        try:
            try:
                return draw_photograph(self.photograph, self.seconds, own)
            except NoDrawing as heavy:
                if heavy.reason not in RETRY_AT or not self.longer_than_reduced():
                    raise
                return draw_photograph(self.photograph, self.seconds, own, REDUCED)
        except NoDrawing as refused:
            return NoDrawing(refused.reason, refused.detail)  # kept without its traceback, which holds the frames of the drawing

    def longer_than_reduced(self) -> bool:
        """Whether a retry at REDUCED would make the picture smaller; a photograph whose size cannot be read is asked again."""
        try:
            with Image.open(io.BytesIO(self.photograph)) as im:
                return max(im.size) > REDUCED
        except Exception:
            return True


def draw_here(photograph: bytes, seconds: float = SECONDS, own: Optional[str] = None, longest: Optional[int] = None) -> Drawing:
    """draw_photograph in this process: the child's work, and what the tests of the drawing call."""
    if own is not None and not HEX.fullmatch(own):
        raise ValueError("own is a colour as #rrggbb")
    if longest is not None and (type(longest) is not int or longest < 1):
        raise ValueError("longest is a number of pixels")
    watch = Watch(seconds)
    try:
        im = decode(photograph, longest)
        if min(im.width, im.height * W / H) < LEAST[0] or min(im.height, im.width * H / W) < LEAST[1]:
            raise NoDrawing("too_small", f"{im.width} x {im.height}")
        if longest and max(im.size) > longest:
            scale = longest / max(im.size)
            im = im.resize((max(1, round(im.width * scale)), max(1, round(im.height * scale))), Image.LANCZOS)
        return drawing_of(sheet(im), watch, own)
    except MemoryError:
        raise NoDrawing("too_much_memory") from None


def drawing_of(im: Image.Image, watch: Watch, own: Optional[str]) -> Drawing:
    """The drawing of a picture of the size of the sheet, if the picture has a form and not too fine a detail."""
    L = oklab(np.asarray(im, float) / 255)[..., 0]
    form = float((np.abs(L - np.median(L)) > .04).mean())
    fine = detail(im)
    if form < .02:
        raise NoDrawing("one_tone", f"{100 - 100 * form:.1f} per cent of the picture is one tone")
    if fine > DETAIL:
        raise NoDrawing("noise", f"fine detail {fine:.2f}")
    return replace(draw(im, L, watch, own), detail=round(fine, 3))


def breaks_marks(drawing: Drawing, size: int) -> Optional[str]:
    """None when the drawing keeps the numbers of the marks, else the reason for the photograph page. size is the bytes of its files.
    The ink is read from the strokes of the whole sheet at rest, not from a drawn page; it reads a little low
    (28.1 against 24.9 per cent on a generated picture), which sends a faint drawing to the photograph rather than a dense one."""
    if drawing.ink_share < INK_SHARE[0]:
        return "ink_too_light"
    if drawing.ink_share > INK_SHARE[1]:
        return "ink_too_dark"
    if drawing.chroma < CHROMA_LEAST:
        return "colour_too_flat"
    if size >= KILOBYTES * 1024:
        return "drawing_too_big"
    return None


def write_whole(files: Dict[Path, bytes]) -> None:
    """Every file is there whole or not at all: each is written under a temporary name beside it and then renamed.
    A fault before the first rename leaves the folder as it was; one after it removes every file, old ones too, which no longer fit."""
    parts = {path: path.with_name(path.name + ".part") for path in files}
    renamed = False
    try:
        for path, data in files.items():
            parts[path].write_bytes(data)
        for path in files:
            os.replace(parts[path], path)
            renamed = True
    except BaseException:
        for path in files:
            parts[path].unlink(missing_ok=True)
            if renamed:
                path.unlink(missing_ok=True)
        raise


def engrave_night(photograph: bytes, night: str, folder: Path, seconds: float = SECONDS, own: Optional[str] = None) -> Drawing:
    """What a job calls: the photograph's bytes in, the two files of the night out, NIGHT.bin (sealed with the version and the night)
    and NIGHT-ink.webp, written into the folder. The .bin is renamed last, because it holds the checksum of the ink picture.
    A photograph that gives no drawing, or one that breaks the numbers of the marks, raises NoDrawing and leaves no file of that night behind."""
    if not NIGHT.fullmatch(night):
        raise ValueError("a night is 1 to 16 letters, digits or hyphens")
    drawing_file, ink_file = folder / f"{night}.bin", folder / f"{night}-ink.webp"
    try:
        drawing = draw_photograph(photograph, seconds=seconds, own=own)
        out = io.BytesIO()
        drawing.ink.save(out, "WEBP", quality=88)
        ink = out.getvalue()
        file = seal(drawing.raw, ink, night)
        reason = breaks_marks(drawing, len(file) + len(ink))
        if reason:
            raise NoDrawing(reason)
    except NoDrawing:
        for path in (drawing_file, ink_file):
            path.unlink(missing_ok=True)
        raise
    write_whole({ink_file: ink, drawing_file: file})
    return drawing


def child() -> None:
    """What the child does: read the request on the standard input, write the answer on the standard output."""
    header, (photograph,) = unframe(sys.stdin.buffer.read())
    try:
        drawing = draw_here(photograph, float(header["seconds"]), header["own"], header.get("longest"))
        answer = frame({"status": "ok", "ground": drawing.ground, "light": drawing.light, "strokes": drawing.strokes, "nodes": drawing.nodes,
                        "detail": drawing.detail, "ink_share": drawing.ink_share, "chroma": drawing.chroma},
                       drawing.raw, drawing.ink.tobytes())
    except NoDrawing as refused:
        answer = frame({"status": "refused", "reason": refused.reason, "detail": refused.detail})
    sys.stdout.buffer.write(answer)
    sys.stdout.buffer.flush()


if __name__ == "__main__":
    child()
