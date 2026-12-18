"""Jamendo's public API: list pages, the live check of one track, the stream check and the loudness.

The client id comes from the environment and appears only in the request address. It is never
stored, logged or put in an error text.
"""

from __future__ import annotations

import html
import json
import os
import re
import time
import urllib.error
import urllib.parse
import urllib.request

API = "https://api.jamendo.com/v3.0/tracks/"
STREAM = "https://prod-1.storage.jamendo.com/?trackid={id}&format=mp32"
TRACK_PAGE = "https://www.jamendo.com/track/{id}"
CLIENT_ID_VARIABLE = "JAMENDO_CLIENT_ID"
USER_AGENT = "Mozilla/5.0"
PAGE_SIZE = 200
REQUEST_SECONDS = 40
PAGE_BYTES = 4_000_000
TRACK_BYTES = 1_000_000
PROBE_BYTES = 2001
# The terms allow one request a second at most; a little more for safety.
GAP_SECONDS = 1.1
PEAKS = 960
LOUDNESS_VALUES = 120

_ID = re.compile(r"\d{1,12}")


class JamendoError(Exception):
    """A request failed. The text never holds the client id or the address."""


def https_licence(url: object) -> str:
    """The licence address with https, or an empty string."""
    return url.replace("http://", "https://", 1) if isinstance(url, str) else ""


def plain_title(name: object) -> str:
    """A title as people read it: HTML entities turned back into characters."""
    return html.unescape(name).strip() if isinstance(name, str) else ""


def stream_url(track_id: str) -> str:
    if not _ID.fullmatch(str(track_id)):
        raise ValueError("track id must be digits")
    return STREAM.format(id=track_id)


def loudness(waveform: object) -> list[int] | None:
    """120 whole numbers from 0 to 100, each the mean of eight of the 960 peaks; None if unusable."""
    try:
        peaks = json.loads(waveform)["peaks"] if isinstance(waveform, str) else None
    except (ValueError, KeyError, TypeError):
        return None
    if not isinstance(peaks, list) or len(peaks) != PEAKS:
        return None
    if any(type(p) not in (int, float) for p in peaks):
        return None
    step = PEAKS // LOUDNESS_VALUES
    means = (sum(peaks[i : i + step]) / step for i in range(0, PEAKS, step))
    return [min(100, max(0, round(m))) for m in means]
