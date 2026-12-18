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
from typing import Callable

API = "https://api.jamendo.com/v3.0/tracks/"
STREAM_HOST = "prod-1.storage.jamendo.com"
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
_MARK = re.compile(r"[A-Za-z0-9%_.~-]{1,200}")


class JamendoError(Exception):
    """A request failed. The text never holds the client id or the address."""


def https_licence(url: object) -> str:
    """The licence address with https, or an empty string."""
    return url.replace("http://", "https://", 1) if isinstance(url, str) else ""


def plain_title(name: object) -> str:
    """A title as people read it: HTML entities turned back into characters."""
    return html.unescape(name).strip() if isinstance(name, str) else ""


def checked_stream(address: object, track_id: str, client_id: str = "") -> str | None:
    """The stream address exactly as Jamendo gave it, or None if it is not the one shape we accept.

    The shape: https, our host, path "/", the parameters trackid (this track) and format=mp32 once each and at most
    one "from" mark of 1 to 200 safe characters. An address that holds the client id, plain or percent-coded, is refused.
    """
    if not isinstance(address, str) or not address.isascii() or not address.isprintable() or " " in address:
        return None
    if not _ID.fullmatch(str(track_id)):
        return None
    if client_id:
        decoded = urllib.parse.unquote(address)
        if any(client_id.lower() in text.lower() for text in (address, decoded, urllib.parse.unquote(decoded))):
            return None
    parts = urllib.parse.urlsplit(address)
    if (parts.scheme, parts.netloc, parts.path, parts.fragment) != ("https", STREAM_HOST, "/", ""):
        return None
    found: dict[str, str] = {}
    for pair in parts.query.split("&"):
        key, equals, value = pair.partition("=")
        if not equals or key in found or key not in ("trackid", "format", "from"):
            return None
        found[key] = value
    if found.get("trackid") != str(track_id) or found.get("format") != "mp32":
        return None
    if "from" in found and not _MARK.fullmatch(found["from"]):
        return None
    return address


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


def urllib_transport(url: str, headers: dict, timeout: float, limit: int) -> tuple[int, dict, bytes]:
    """One GET. Returns the status, the lower-cased headers and at most limit + 1 bytes."""
    request = urllib.request.Request(url, headers=headers)
    try:
        with urllib.request.urlopen(request, timeout=timeout) as answer:
            return answer.status, {k.lower(): v for k, v in answer.headers.items()}, answer.read(limit + 1)
    except urllib.error.HTTPError as error:
        return error.code, {}, b""


class Jamendo:
    """One client, one request at a time, a second apart."""

    def __init__(
        self,
        client_id: str,
        *,
        transport: Callable = urllib_transport,
        clock: Callable[[], float] = time.monotonic,
        sleep: Callable[[float], None] = time.sleep,
    ):
        self._client_id = client_id
        self._transport = transport
        self._clock = clock
        self._sleep = sleep
        self._last: float | None = None
        # The stream address each live track came with, to probe it as given.
        self._streams: dict[str, str] = {}

    def __repr__(self) -> str:
        return "Jamendo()"

    def _get(self, url: str, headers: dict, limit: int) -> tuple[int, dict, bytes]:
        if self._last is not None:
            wait = GAP_SECONDS - (self._clock() - self._last)
            if wait > 0:
                self._sleep(wait)
        try:
            status, answer_headers, body = self._transport(
                url, {"User-Agent": USER_AGENT, **headers}, REQUEST_SECONDS, limit
            )
        except Exception as error:
            raise JamendoError(f"request failed: {type(error).__name__}") from None
        finally:
            self._last = self._clock()
        if len(body) > limit:
            raise JamendoError("answer too large")
        return status, answer_headers, body

    def _results(self, query: dict, limit: int) -> list:
        url = API + "?" + urllib.parse.urlencode({"client_id": self._client_id, "format": "json", **query})
        status, _, body = self._get(url, {}, limit)
        if status != 200:
            raise JamendoError(f"status {status}")
        try:
            answer = json.loads(body)
            header, results = answer["headers"], answer["results"]
        except (ValueError, KeyError, TypeError):
            raise JamendoError("answer is not the expected JSON") from None
        if not isinstance(header, dict) or header.get("status") != "success" or not isinstance(results, list):
            code = header.get("code") if isinstance(header, dict) else None
            raise JamendoError(f"Jamendo refused the request (code {code})")
        return results

    def list_page(self, year: int, offset: int) -> tuple[list[dict], bool]:
        """Up to 200 instrumental tracks released in a year whose licence needs no share-alike.

        Records that lack an id, a title, a maker or a length are left out. The flag says whether
        another page may follow: the page was full before the unusable records were dropped.
        """
        query = {
            "vocalinstrumental": "instrumental", "ccnc": "false", "ccnd": "false", "ccsa": "false",
            "limit": str(PAGE_SIZE), "offset": str(offset), "order": "id", "type": "single albumtrack",
            "datebetween": f"{year}-01-01_{year}-12-31",
        }
        raws = self._results(query, PAGE_BYTES)
        return [track for track in map(_basic, raws) if track], len(raws) >= PAGE_SIZE

    def live_track(self, track_id: str) -> dict | None:
        """The track as Jamendo shows it now, or None if it is gone."""
        if not _ID.fullmatch(str(track_id)):
            raise ValueError("track id must be digits")
        query = {"id": str(track_id), "include": "musicinfo lyrics", "limit": "1"}
        for raw in self._results(query, TRACK_BYTES):
            track = _basic(raw)
            if not track or track["id"] != str(track_id):
                continue
            info = raw.get("musicinfo") if isinstance(raw.get("musicinfo"), dict) else {}
            tags = info.get("tags") if isinstance(info.get("tags"), dict) else {}
            address = checked_stream(raw.get("audio"), track["id"], self._client_id)
            if address:
                self._streams[track["id"]] = address
            else:
                self._streams.pop(track["id"], None)
            return {
                **track,
                "maker": plain_title(raw.get("artist_name")),
                "url": TRACK_PAGE.format(id=track["id"]),
                "stream_url": address,
                "tags": {str(tag) for group in tags.values() if isinstance(group, list) for tag in group},
                "lang": str(info.get("lang") or ""),
                "gender": str(info.get("gender") or ""),
                "vocalinstrumental": str(info.get("vocalinstrumental") or ""),
                "lyrics": bool(str(raw.get("lyrics") or "").strip()),
                "facts": {
                    "speed": str(info.get("speed") or ""), "acoustic": str(info.get("acousticelectric") or ""),
                    "genres": _words(tags.get("genres")), "instruments": _words(tags.get("instruments")),
                    "moods": _words(tags.get("vartags")),
                },
                "loudness": loudness(raw.get("waveform")),
            }
        return None

    def stream_ok(self, track_id: str) -> bool:
        """True when the stream answers a short range request with 206 and audio/mpeg."""
        address = self._streams.get(str(track_id))
        if not address:
            return False
        try:
            status, headers, _ = self._get(address, {"Range": "bytes=0-2000"}, PROBE_BYTES)
        except JamendoError:
            return False
        return status == 206 and headers.get("content-type", "").split(";")[0].strip().lower() == "audio/mpeg"


def _words(value: object) -> list[str]:
    """The text items of a list the source gave, or an empty list."""
    return [item for item in value if isinstance(item, str)] if isinstance(value, list) else []


def _basic(raw: object) -> dict | None:
    if not isinstance(raw, dict):
        return None
    track_id, maker_id, seconds = str(raw.get("id")), str(raw.get("artist_id")), raw.get("duration")
    title = plain_title(raw.get("name"))
    if not (_ID.fullmatch(track_id) and _ID.fullmatch(maker_id) and title and type(seconds) is int):
        return None
    return {
        "id": track_id, "title": title, "maker_id": maker_id, "seconds": seconds,
        "licence_url": https_licence(raw.get("license_ccurl")),
    }


def client_from_environment() -> Jamendo:
    client_id = os.environ.get(CLIENT_ID_VARIABLE, "").strip()
    if not client_id:
        raise JamendoError(f"{CLIENT_ID_VARIABLE} is not set")
    return Jamendo(client_id)
