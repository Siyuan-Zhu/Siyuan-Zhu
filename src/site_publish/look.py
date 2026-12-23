"""Whether the site serves a set of files, byte for byte, as a browser gets them. GitHub's runner asks this after an upload. When GitHub gets no
answer at all, a small job in the owner's Google Cloud project asks the same with this file and nothing else (second_look): it reads a list of paths
and fingerprints from a bucket of its own and writes one word back.

Only the standard library is used here, because the job's image holds this file alone. Nothing printed here names a path.
"""
import gzip
import hashlib
import http.client
import json
import os
from pathlib import Path
import re
import shutil
import subprocess
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
import zlib

SITE = "https://readmeproject.app"
AGENT = "Mozilla/5.0 (compatible; site-check/1.0)"  # the same one check_live.py uses
OLD_COPY_WAIT = 300
FORMS, ROUNDS = ("identity", "gzip", "br"), 3
NIGHT = re.compile(r"(\d{4}-\d{2}-\d{2})/")
MARKED = re.compile(r"(?:a|\d{4}-\d{2}-\d{2})/.+\.[0-9a-f]{10}\.[a-z0-9]+\Z")   # a content-marked file: its name changes with its bytes
NO_ANSWER = object()   # the host said nothing about the file, which is not the same as a 404
TEST_PAGE = b"Checking your browser before accessing"   # the host's test of a visitor, which it may give to anyone for some minutes in place of a file
QUIET_NAP = 30   # seconds between rounds while the host does not answer: many requests are one reason for its test
ASKED = re.compile(r"ask/([0-9a-f]{16})\Z")   # the time in seconds, then chance
WORDS = ("equal", "not equal", "no answer")
VERSION = hashlib.sha256(Path(__file__).read_bytes()).hexdigest()   # both places must compare with the same code


class _Stay(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, *args, **kwargs):
        return None


_OPEN = urllib.request.build_opener(_Stay)


def plain(body: bytes, packing: str) -> bytes:
    if packing == "gzip":
        return gzip.decompress(body)
    if packing == "br":
        return subprocess.run([shutil.which("brotli") or "brotli", "-d", "-c"], input=body, capture_output=True, check=True).stdout
    return body


def tests_visitors(refused: urllib.error.HTTPError) -> bool:
    try:
        return TEST_PAGE in plain(refused.read(20_000_000), (refused.headers or {}).get("Content-Encoding", "identity"))
    except Exception:   # a refusal that cannot be read is a refusal
        return False


def ask(path: str, form: str) -> object:
    """One paced request. The body as a browser reads it, None for an answer that is not a 200 or cannot be read. NO_ANSWER for none, for the host's
    test of its visitors, and for its word that we ask too much. A plain 403 stays an answer, because a broken folder of ours gives it too."""
    address = SITE + "/" + (path[: -len("index.html")] if path.endswith("index.html") else path)
    request = urllib.request.Request(address, headers={"User-Agent": AGENT, "Accept-Encoding": form})
    try:
        with _OPEN.open(request, timeout=30) as answer:
            body, packing, status = answer.read(20_000_000), answer.headers.get("Content-Encoding", "identity"), answer.status
        body = plain(body, packing)
        return NO_ANSWER if TEST_PAGE in body else body if status == 200 else None
    except urllib.error.HTTPError as refused:
        return NO_ANSWER if refused.code == 429 or tests_visitors(refused) else None
    except (gzip.BadGzipFile, zlib.error, EOFError, subprocess.CalledProcessError):
        return None
    except FileNotFoundError:   # no brotli here: this machine's fault, not the host's
        raise
    except (OSError, http.client.HTTPException):   # no connection, a time-out, a line cut off
        return NO_ANSWER
    finally:
        time.sleep(1)


def fingerprint(body: bytes) -> str:
    return hashlib.sha256(body).hexdigest()


def checks(mine: dict[str, str], paths, absent=(), rounds=ROUNDS) -> dict[tuple[str, str], tuple[str | None, int]]:
    """What to ask: (path, form) to its fingerprint, or None for a path that must not answer with a page, and how many times in a row it must hold.
    A page of an older night once in each form, and a content-marked file once and plain. So the check grows by seconds a night."""
    made = {}
    newest = max((found[1] for path in mine if (found := NIGHT.match(path))), default="")
    for path in paths:
        older = (found := NIGHT.match(path)) and found[1] < newest
        for form in (("identity",) if MARKED.match(path) else FORMS):
            made[(path, form)] = (mine.get(path, "none"), 1 if older or MARKED.match(path) else rounds)
    for path in absent:
        made[(path, "identity")] = (None, rounds)
    return made


def compared(asked: dict, *, ask=ask, clock=time.monotonic, nap=time.sleep) -> str:
    """equal when every check holds as many times in a row as it must. One that holds is not asked again. It gives up only after OLD_COPY_WAIT
    seconds in which no check newly held, because a host serves old copies for a while: not equal when one check that is left got a wrong answer
    in the last round, else no answer."""
    streak, last_progress = {key: 0 for key in asked}, clock()
    while open_checks := [key for key in asked if streak[key] < asked[key][1]]:
        progressed, wrong, quiet = False, False, False
        for key in open_checks:
            (want, times), body = asked[key], ask(*key)
            holds = body is None if want is None else isinstance(body, bytes) and fingerprint(body) == want
            streak[key] = streak[key] + 1 if holds else 0
            progressed |= holds and streak[key] >= times
            quiet |= body is NO_ANSWER
            wrong |= not holds and body is not NO_ANSWER
        if progressed:
            last_progress = clock()
        elif clock() - last_progress > OLD_COPY_WAIT:
            return "not equal" if wrong else "no answer"
        if any(streak[key] < asked[key][1] for key in asked):
            nap(QUIET_NAP if quiet else 5)
    return "equal"


def silent(asked: dict, *, ask=ask, times=3) -> bool:
    """Whether the host gives no answer at all from here: the front page and two more paths, asked in turn, three times. One answer of any kind ends it."""
    paths = ["index.html", *sorted({path for path, _ in asked} - {"index.html"})[:2]]
    return all(ask(path, "identity") is NO_ANSWER for _ in range(times) for path in paths)


def verdict(asked: dict, *, ask=ask, clock=time.monotonic, nap=time.sleep) -> str:
    """compared, but at once no answer from a host that is silent from the start: there is a second place to ask."""
    return "no answer" if silent(asked, ask=ask) else compared(asked, ask=ask, clock=clock, nap=nap)


def packed(asked: dict) -> bytes:
    return json.dumps({"version": VERSION, "checks": [[path, form, want, times] for (path, form), (want, times) in asked.items()]}).encode()


def unpacked(text: bytes) -> dict | None:
    """None for a list that another version of this file made."""
    given = json.loads(text)
    return {(path, form): (want, times) for path, form, want, times in given["checks"]} if given["version"] == VERSION else None


class Notes:
    """The bucket between the publisher and the job, over Google's own web address for objects. token() gives the caller's access token."""

    API = "https://storage.googleapis.com"

    def __init__(self, bucket: str, token, open_=urllib.request.urlopen):
        self.bucket, self.token, self.open = bucket, token, open_

    def _call(self, address: str, data: bytes | None = None):
        kind = {"Content-Type": "application/json"} if data is not None else {}
        with self.open(urllib.request.Request(self.API + address, data=data, headers={"Authorization": "Bearer " + self.token(), **kind}), timeout=60) as answer:
            return answer.read()

    def put(self, name: str, text: bytes) -> None:
        self._call(f"/upload/storage/v1/b/{self.bucket}/o?uploadType=media&ifGenerationMatch=0&name={urllib.parse.quote(name, safe='')}", text)

    def names(self, prefix: str) -> list[str]:
        found = json.loads(self._call(f"/storage/v1/b/{self.bucket}/o?prefix={urllib.parse.quote(prefix, safe='')}&fields=items(name)"))
        return [item["name"] for item in found.get("items", [])]

    def get(self, name: str) -> bytes:
        return self._call(f"/storage/v1/b/{self.bucket}/o/{urllib.parse.quote(name, safe='')}?alt=media")


def machine_token() -> str:
    """The token of the job's own account, from the machine that it runs on."""
    address = "http://metadata.google.internal/computeMetadata/v1/instance/service-accounts/default/token"
    with urllib.request.urlopen(urllib.request.Request(address, headers={"Metadata-Flavor": "Google"}), timeout=10) as answer:
        return json.loads(answer.read())["access_token"]


def second_look(notes: Notes, *, look=verdict) -> int:
    """The job: the newest list gets its word, unless it has one. Older lists are left: nobody waits for them. Prints how many checks and the word."""
    newest = max((found[1] for name in notes.names("ask/") if (found := ASKED.match(name))), default=None)
    if newest is None or notes.names("word/" + newest):
        print("nothing to look at")
        return 0
    asked = unpacked(notes.get("ask/" + newest))
    word = look(asked) if asked is not None else "another version"
    try:
        notes.put("word/" + newest, word.encode())
    except urllib.error.HTTPError as fault:
        if fault.code != 412:   # 412: another start of the job wrote it first
            raise
    print(f"{len(asked or ())} checks: {word}")
    return 0


if __name__ == "__main__":
    try:
        sys.exit(second_look(Notes(os.environ["LOOK_BUCKET"], machine_token)))
    except Exception as fault:   # its message may hold a path
        print(f"failed {type(fault).__name__}")
        sys.exit(1)
