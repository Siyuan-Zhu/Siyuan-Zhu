"""Look at the public page once: is it still as it was sealed, and are its music and its licence still as stored? Reads only.

  check_live.py OUT NAME                                           the public site, at most one request a second
  check_live.py OUT NAME --local http://127.0.0.1:PORT --stand-in http://127.0.0.1:PORT [--pace 0]
  check_live.py OUT NAME --in FOLDER                               the same, where the site holds other nights beside this one

With --in, FOLDER is the whole site that went up: the files that speak for all nights (SHARED) are held against FOLDER's, every other against the seal.
The source of the music is not asked then: the publisher asked it before the build, and its silence says nothing about our files.

NAME is the folder that should be up: PAGE, QUIET, HIDDEN, HIDDEN-QUIET, PAGE-AND-HIDDEN or QUIET-AND-HIDDEN. One line, and an exit code:
0 all as stored; 1 a fault; 2 wrong use; 3 something could not be read, so nothing is proven (try again in an hour, then look by hand).
Unknown addresses must lead to the front page, a missing file of ours stays a 404, and the policy may name our two outside hosts only.
hidden= says if the hidden test page is up: with_bar, without_bar or gone. cookie= names what the host sets from our address; that is no fault.
Each page is asked plain, in gzip and in brotli. All must be as sealed in three whole rounds in a row, 5 seconds apart. An old copy is waited for
up to 5 minutes (late= says how many seconds after the start the last one was seen); then it is a fault.
The licence is read from Jamendo's own answer when JAMENDO_CLIENT_ID is in the environment, else from the track's page. A track page that
names no licence gives licence=not_read and exit code 3 (licence=no_key when the key was missing): the tool does not say "still as stored"
of something it did not read.
With --local no address outside this machine is asked; the stand-in answers for the other places.
"""
import argparse
from dataclasses import dataclass, field
from html.parser import HTMLParser
import gzip
import http.client
import json
import os
from pathlib import Path
import re
import secrets
import shutil
import subprocess
import time
import urllib.error
import urllib.request
from urllib.parse import quote, urlencode, urljoin, urlsplit
import zlib

from folders import SITE, WITH_HIDDEN, Refused, checked, run_tool

AGENT = "Mozilla/5.0 (compatible; site-check/1.0)"
HERE_ONLY = re.compile(r"http://127\.0\.0\.1:\d{1,5}")
MOST = 20_000_000
LICENCE = re.compile(r"https?://creativecommons\.org/((?:licenses|publicdomain)/[\w-]+/[\d.]+)")
GONE = {404, 410, 451}
ICON = re.compile(r"\d{4}-\d{2}-\d{2}/tab-\d+\.[0-9a-f]{10}\.png")
PICTURE = re.compile(rb"\x89PNG\r\n\x1a\n|RIFF....WEBP|\xff\xd8\xff", re.S)  # how a PNG, a WebP and a JPEG begin
# The host keeps a copy of a page for each way of packing, and each edge its own (OLD-COPY.md).
FORMS = {"identity": "plain", "gzip": "gzip", "br": "br"}
ROUNDS, APART, LATE = 3, 5, 300  # whole rounds in a row; seconds between them; seconds that an old copy may stay after an upload
BROTLI_FALLBACK = ("/opt/homebrew/bin", "/usr/local/bin")  # only when PATH has none (a Homebrew install that is not on PATH)


def find_brotli(path: str | None = None, fallback=BROTLI_FALLBACK) -> str | None:
    """The brotli program from PATH first, else from the fallback folders."""
    return shutil.which("brotli", path=path) or (shutil.which("brotli", path=os.pathsep.join(fallback)) if fallback else None)


BROTLI = find_brotli()
SHARED = (".htaccess", "LICENCES.txt", "privacy/index.html")  # one of each for the whole site: they change when an older night has music
OUTSIDE = {"https://images.unsplash.com", "https://prod-1.storage.jamendo.com"}
# None of them exists. Each leads to the newest edition; only an address with the ending of our own files stays a plain 404.
UNKNOWN = ("/2000-01-01/", "/2026.12.18", "/index.php", "/a/", "/fonts/", "/nothing")


@dataclass(frozen=True)
class Answer:
    status: int  # 0: no answer
    headers: dict[str, str] = field(default_factory=dict)
    body: bytes = b""


def _headers(given) -> dict[str, str]:
    found = {name.lower(): value for name, value in given.items()}
    return found | ({"set-cookie": "\n".join(given.get_all("set-cookie"))} if "set-cookie" in found else {})


def unpacked(answer: Answer) -> bytes | None:
    """The body as a browser reads it. None: packed in brotli, and this machine has no brotli."""
    packing = answer.headers.get("content-encoding", "identity").strip().lower()
    try:
        if packing == "gzip":
            return gzip.decompress(answer.body)
        if packing == "br":
            return subprocess.run([BROTLI, "-dc"], input=answer.body, capture_output=True, check=True, timeout=20).stdout if BROTLI else None
    except (OSError, EOFError, zlib.error, subprocess.SubprocessError):
        return b""
    return answer.body


def _read(error: urllib.error.HTTPError, most: int) -> bytes:
    try:
        return error.read(most)
    except (OSError, http.client.HTTPException):
        return b""


class _NoFollow(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, *_: object) -> None:
        return None


class Asker:
    """One request at a time, pace seconds apart over all hosts. With local, our address and all others go to this machine."""

    def __init__(self, local: str | None, stand_in: str | None, pace: float = 1.0) -> None:
        self.local, self.stand_in, self.pace, self.last, self.count = local, stand_in, pace, None, 0
        self.cookies: set[str] = set()  # names only
        self.tested = False  # the host gave us its test of a visitor, or said that we ask too much, in place of an answer
        # No proxy from the environment: a local check must not leave this machine by one.
        self.open = urllib.request.build_opener(_NoFollow, *([urllib.request.ProxyHandler({})] if local else [])).open

    def get(self, address: str, headers: dict[str, str] | None = None, most: int = MOST) -> Answer:
        wanted = urlsplit(address)
        answer = self._ask(address, headers, most)
        if wanted.netloc.removeprefix("www.") == urlsplit(SITE).netloc:
            self.tested |= answer.status == 429 or b"hecking your browser" in (unpacked(answer) or b"")
            self.cookies |= {re.sub(r"[^\w.-]", "?", cookie.split("=")[0].strip())[:40] for cookie in answer.headers.get("set-cookie", "").splitlines()}
        return answer

    def _ask(self, address: str, headers: dict[str, str] | None, most: int) -> Answer:
        if self.local:
            address = self.local + address[len(SITE):] if address.startswith(SITE + "/") else f"{self.stand_in}/{quote(address, safe='')}"
        if self.last is not None:
            time.sleep(max(0, self.last + self.pace - time.monotonic()))
        self.last, self.count = time.monotonic(), self.count + 1
        request = urllib.request.Request(address, headers={"User-Agent": AGENT, **(headers or {})})
        try:
            with self.open(request, timeout=20) as reply:
                return Answer(reply.status, _headers(reply.headers), reply.read(most))
        except urllib.error.HTTPError as error:
            return Answer(error.code, _headers(error.headers), _read(error, most))
        except (OSError, ValueError, urllib.error.URLError):
            return Answer(0)
        except Exception:  # an answer that breaks off in the middle
            return Answer(0)

    def twice(self, address: str, headers: dict[str, str] | None = None, most: int = MOST) -> Answer:
        """Again once when the answer says nothing about the thing itself."""
        answer = self.get(address, headers, most)
        return self.get(address, headers, most) if unclear(answer.status) else answer


def leads_home(answer: Answer) -> bool:
    address = urlsplit(urljoin(SITE + "/", answer.headers.get("location", "x")))
    ours = address.netloc == urlsplit(SITE).netloc or HERE_ONLY.fullmatch(f"{address.scheme}://{address.netloc}")
    return 300 <= answer.status < 400 and address.path == "/" and bool(ours)


def well_known_is_the_hosts(rules: str) -> bool:
    """Our first rewrite rule lets .well-known pass untouched."""
    first = re.search(r"^\s*Rewrite(?:Rule|Cond) .*$", rules, re.M)
    return first is not None and first[0].split()[1:] == [r"^\.well-known/", "-", "[L]"]


def unclear(status: int) -> bool:
    return status not in GONE and not 200 <= status < 400


def policy_faults(policy: str) -> list[str]:
    """What a content policy lets in besides our own files and the two outside hosts."""
    named = [word for part in policy.split(";") for word in part.split()[1:]]
    return [word for word in named if not re.fullmatch(r"'(?:self|none)'", word) and word not in OUTSIDE] if named else ["no policy"]


class _Addresses(HTMLParser):
    def __init__(self, html: str) -> None:
        super().__init__()
        self.found: dict[str, str] = {}
        self.feed(html)

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        values = dict(attrs)
        kind = {"audio": "music", "img": "picture", "source": "picture"}.get(tag, "link")
        named = [values.get("href"), values.get("src"), *(part.split()[0] for part in (values.get("srcset") or "").split(",") if part.strip())]
        for address in filter(None, named):
            self.found.setdefault(address, kind)


class Check:
    def __init__(self, found: dict[str, bytes], facts: dict, name: str, asker: Asker, ask_music: bool = True) -> None:
        self.found, self.facts, self.name, self.asker = found, facts, name, asker
        self.faults: list[str] = []
        self.unsure: list[str] = []
        self.night = facts["hidden"] if name.startswith("HIDDEN") else facts["date"]
        self.music, self.licence, self.hidden, self.late = "none", "none", "not_read", 0
        self.plays = name in ("PAGE", "PAGE" + WITH_HIDDEN) or name == "HIDDEN" and facts["hidden_track"]
        self.unasked = () if ask_music or not self.plays else {facts["music"][name] for name in ("address", "url", "licence_url")}
        self.repair = "upload " + ("HIDDEN-QUIET" if name == "HIDDEN" else name.replace("PAGE", "QUIET"))

    def pages(self) -> None:
        """Each page, and the list that names the music, in each form, until all are as sealed in three whole rounds in a row. An old copy is late first, and after five minutes a fault."""
        every = [(path, form) for path in self.found if path.endswith(".html") or path == "LICENCES.txt" for form in FORMS]
        began, asks, good = time.monotonic(), every, 0
        while True:
            wrong = {}
            for path, form in asks:
                answer = self.asker.twice(f"{SITE}/{path.removesuffix('index.html')}", {"Accept-Encoding": form})
                body, where = unpacked(answer), f"/{path.removesuffix('index.html')} in {FORMS[form]}"
                if b"hecking your browser" in (body or b"") or unclear(answer.status):
                    self.unsure.append(f"{where} cannot be read ({answer.status})")
                elif body is None:
                    self.unsure.append(f"{where} cannot be read: this machine has no brotli")
                elif answer.status != 200 or body != self.found[path]:
                    wrong[path, form] = f"{where} is an old copy or another page ({answer.status})"
            if self.unsure:  # no waiting for a host that tests the visitor
                self.faults += wrong.values()
                return
            now = time.monotonic() - began
            if wrong:
                self.late, good = round(now), 0
                if now >= LATE * self.asker.pace:
                    self.faults += wrong.values()
                    return
            elif asks is every:
                good += 1
                if good == ROUNDS:
                    return
            asks = list(wrong) or every
            time.sleep(APART * self.asker.pace)

    def own_files(self) -> None:
        """Every other file by its bytes, and each page once past any cache. The host may pack a PNG again, so an icon only has to be a picture here;
        the publisher compares what it shows (live_equals in src/site_publish/runner.py)."""
        for path in self.found:
            if path == ".htaccess":
                continue
            address, page = "/" + path.removesuffix("index.html"), path.endswith("index.html")
            answer = self.asker.twice(SITE + address + (f"?check={secrets.token_hex(6)}" if page else ""))
            if answer.status == 200 and (answer.body == self.found[path] or ICON.fullmatch(path) and PICTURE.match(answer.body)):
                continue
            where = address + (" past the cache" if page else "")
            if b"hecking your browser" in answer.body or unclear(answer.status):
                self.unsure.append(f"{where} cannot be read ({answer.status})")
            else:
                self.faults.append(f"{where} is not as sealed ({answer.status})")

    def rules(self) -> None:
        """The host obeys the folder's own rules: headers, the redirect of a lost address, and nothing hidden is open."""
        rules = self.found[".htaccess"].decode("utf-8")
        for path in ("/", f"/{self.night}/"):
            headers = self.asker.get(SITE + path).headers
            wanted = {name.lower(): value for name, value in re.findall(r'Header always set ([\w-]+) "([^"]*)"(?! env)', rules)}
            told = headers.get("cache-control", "")
            kept = re.search(r"max-age=(\d+)", told)
            # A page is asked for again each time, or kept 10 minutes at most (the builder's own live check says the same).
            fresh = "no-cache" in told or (kept is not None and int(kept[1]) <= 600)
            wrong = [name for name, value in wanted.items() if headers.get(name) != value] + ([] if fresh else ["cache-control"])
            if wrong:
                self.faults.append(f"{path} does not keep the rules: {', '.join(wrong)}")
            if more := policy_faults(headers.get("content-security-policy", "")):
                self.faults.append(f"{path}: the policy names {', '.join(more)}")
        for path in UNKNOWN:
            lost = self.asker.twice(SITE + path)
            if lost.status != 302 or not leads_home(lost) or "no-store" not in lost.headers.get("cache-control", ""):
                self.faults.append(f"a lost address does not lead to the front page: {path} ({lost.status})")
        if (status := self.asker.twice(SITE + "/nothing.js").status) != 404:
            self.faults.append(f"/nothing.js answers {status}")
        # The host renews its certificate there. A 404 of its own looks like one of ours, so the sealed rules are read too.
        own = self.asker.get(SITE + "/.well-known/")
        if leads_home(own) or own.body and own.body == self.found["index.html"] or not well_known_is_the_hosts(rules):
            self.faults.append(f"/.well-known/ is answered by our rules ({own.status})")
        elif own.status == 0 or own.status >= 500:
            self.unsure.append(f"/.well-known/ cannot be read ({own.status})")
        for path in ("/.git/config", "/.htaccess"):  # 404 is our rule's answer, 403 the host's own: both serve nothing
            if (status := self.asker.twice(SITE + path).status) not in (403, 404):
                self.faults.append(f"{path} answers {status}")
        if not self.asker.local:  # this machine has neither https nor a second name
            bare = urlsplit(SITE).netloc
            for address in (f"http://{bare}/", f"https://www.{bare}/"):
                answer = self.asker.get(address)
                if answer.status not in (301, 308) or answer.headers.get("location") != SITE + "/":
                    self.faults.append(f"{address} does not lead to {SITE}/ ({answer.status})")

    def hidden_page(self) -> None:
        """Whether the hidden page is there, and that it is there only when the folder carries it. Its address stays out of the line."""
        answer = self.asker.twice(f"{SITE}/{self.facts['hidden']}/")
        if answer.status == 200:
            self.hidden = "with_bar" if b"<audio" in answer.body else "without_bar"
            if f"{self.facts['hidden']}/index.html" not in self.found:
                self.faults.append("the hidden page is still up and this folder does not hold it")
        elif not unclear(answer.status):
            self.hidden = "gone"

    def others(self) -> None:
        addresses: dict[str, str] = {}
        for path, raw in self.found.items():
            if path.endswith(".html"):
                addresses |= {address: kind for address, kind in _Addresses(raw.decode("utf-8")).found.items() if address.startswith("http") and not address.startswith(SITE)}
        track = self.facts["music"]["url"] if self.plays else None
        for address, kind in addresses.items():
            if address in self.unasked:
                continue
            if kind == "music":
                self.recording(address)
                continue
            answer = self.asker.twice(address, most=2_000_000 if address == track else 2048)
            if answer.status in GONE or (kind == "picture" and answer.status == 200 and not answer.headers.get("content-type", "").startswith("image/")):
                self.faults.append(f"{address[:90]} answers {answer.status}")
            elif unclear(answer.status):
                self.unsure.append(f"{address[:90]} answers {answer.status}")
            if address == track:
                self.read_licence(address, answer)
        tone = f"{self.night}/tone.m4a"
        if tone in self.found:
            answer = self.asker.get(f"{SITE}/{tone}", {"Range": "bytes=0-99"})
            self.music = "tone"
            if answer.status != 206 or answer.body != self.found[tone][:100] or not answer.headers.get("content-type", "").startswith("audio/"):
                self.faults.append(f"the tone does not answer as a recording ({answer.status})")

    def recording(self, address: str) -> None:
        answer = self.asker.twice(address, {"Range": "bytes=0-1023"}, 1024)
        if unclear(answer.status):
            self.music = "no_answer"
            self.unsure.append(f"the music address answers {answer.status}")
        elif answer.status not in (200, 206) or not answer.headers.get("content-type", "").startswith("audio/") or not answer.body:
            self.music = "gone"
            self.faults.append(f"the music address gives no sound ({answer.status}): {self.repair}")
        else:
            self.music = "ok"

    def read_licence(self, address: str, page: Answer) -> None:
        stored = LICENCE.match(self.facts["music"]["licence_url"])[1]
        if key := os.environ.get("JAMENDO_CLIENT_ID", "").strip():
            query = urlencode({"client_id": key, "format": "json", "id": address.rpartition("/")[2]})
            try:
                results = json.loads(self.asker.twice(f"https://api.jamendo.com/v3.0/tracks/?{query}").body)["results"]
                named = [LICENCE.match(str(track.get("license_ccurl")))[1] for track in results]
            except (ValueError, KeyError, TypeError, AttributeError):
                named = None
            if named == []:
                self.licence = "track_gone"
                self.faults.append(f"Jamendo does not have the track any more: {self.repair}")
                return
        else:
            for _ in range(2):  # the page may have a longer address
                if 300 <= page.status < 400 and urlsplit(onward := urljoin(address, page.headers.get("location", ""))).netloc == urlsplit(address).netloc:
                    page = self.asker.twice(onward, most=2_000_000)
            named = sorted(set(LICENCE.findall(page.body.decode("utf-8", "replace"))))
        if not named:
            self.licence = "not_read" if key else "no_key"
            self.unsure.append("the licence cannot be read at its source" + ("" if key else " (no JAMENDO_CLIENT_ID)"))
        elif stored in named:
            self.licence = "ok"
        else:
            self.licence = "changed"
            self.faults.append(f"the licence is now {named[0]}, stored was {stored}: {self.repair}")

    def run(self) -> tuple[int, str]:
        began = time.monotonic()
        for part in (self.pages, self.own_files, self.rules, self.hidden_page, self.others):
            known = list(self.faults)
            part()
            if self.asker.tested:  # what this part found is about the test and not about our page, and the parts after it would find the same
                self.faults = known
                self.unsure.insert(0, "the host tests its visitors")  # first, because the line names five things at most
                break
        word, code = ("fault", 1) if self.faults else ("unsure", 3) if self.unsure else ("ok", 0)
        line = f"live={word} folder={self.name} date={self.facts['date']} files={len(self.found)} music={self.music} licence={self.licence} hidden={self.hidden} cookie={','.join(sorted(self.asker.cookies)) or 'none'} late={self.late} requests={self.asker.count} seconds={time.monotonic() - began:.0f}"
        said = self.faults + self.unsure
        return code, line + (" | " + "; ".join(said[:5]) + (f"; and {len(said) - 5} more" if len(said) > 5 else "") if said else "")


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("out", type=Path)
    parser.add_argument("name")
    parser.add_argument("--local")
    parser.add_argument("--stand-in")
    parser.add_argument("--pace", type=float, default=1.0)
    parser.add_argument("--in", dest="site", type=Path)
    options = parser.parse_args()
    try:
        for address in (options.local, options.stand_in):
            if address is not None and not HERE_ONLY.fullmatch(address):
                raise Refused("--local and --stand-in take http://127.0.0.1:PORT only")
        if (options.local is None) != (options.stand_in is None):
            raise Refused("--local needs --stand-in, so that no other place is asked")
        if options.pace < 1 and not options.local:
            raise Refused("never faster than one request a second")
        found, facts = checked(options.out, options.name)
        if options.site is not None:
            try:
                found |= {path: (options.site / path).read_bytes() for path in SHARED}
            except OSError:
                raise Refused("--in names a folder without the files of the whole site") from None
    except Refused as stop:
        print(f"refused: {stop}")
        return 2
    code, line = Check(found, facts, options.name, Asker(options.local, options.stand_in, options.pace), ask_music=options.site is None).run()
    print(line)
    return code


if __name__ == "__main__":
    raise SystemExit(run_tool("check_live", main))
