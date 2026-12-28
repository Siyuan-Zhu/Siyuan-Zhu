"""The world of the night's publish on a GitHub runner: the checkout of main, the private store, the launch tools
(tools/launch), the host tool and the private bucket that keeps the last nights.

Everything private comes from the environment: the hidden path (SITE_HIDDEN_PATH), the private list (PRIVATE_WORDS),
the host token (HOSTINGER_API_TOKEN). Nothing printed here names any of them.
"""
import datetime as dt
from html import unescape
import json
import os
from pathlib import Path
import re
import secrets
import shutil
import subprocess
import sys
import tempfile
import time
import urllib.error
import urllib.request
from zoneinfo import ZoneInfo

from src.site_publish import first_copy, look
from src.site_publish.kinds import kind_of
from src.site_publish.look import ROUNDS
from src.site_publish.nightly import SAME_KIND, TAKEN, Built, Red, Unread, Unseen, Unsent, playing, served
from src.sound.by_itself import starts
from src.sound.space import arrangement_of
from src.sound.tab_icon import same_picture

ET = ZoneInfo("America/New_York")
TREE = Path(os.environ.get("GITHUB_WORKSPACE") or Path(__file__).resolve().parents[2])
LAUNCH = TREE / "tools/launch"
PY = sys.executable
DOMAIN = "readmeproject.app"
FIRST_PAGE = "2026-12-19"   # the first night with a listening page


# What a tool may see of this run's environment: the machine, the store, the cloud login. Never a token or the private list;
# a step that needs one is handed it by name (env=...).
PASSED = ("PATH", "HOME", "LANG", "LC_ALL", "TMPDIR", "RUNNER_TEMP", "GITHUB_WORKSPACE", "PYTHONPATH", "PYTHONDONTWRITEBYTECODE",
          "STATE_STORE_BACKEND", "GCP_PROJECT_ID", "GOOGLE_CLOUD_PROJECT", "FIRESTORE_PROJECT_ID", "FIRESTORE_DATABASE_ID",
          "FIRESTORE_COLLECTION_PREFIX", "GOOGLE_APPLICATION_CREDENTIALS", "CLOUDSDK_CONFIG", "CLOUDSDK_AUTH_CREDENTIAL_FILE_OVERRIDE",
          "GOOGLE_GHA_CREDS_PATH", "CLOUDSDK_CORE_PROJECT", "CLOUDSDK_PROJECT",
          "CLOUD_RUN_JOB")   # in Google Cloud a helper signs in to the store as its job does (src/cloud_identity.py)


def tool_env(extra: dict | None = None) -> dict:
    return {**{k: v for k, v in os.environ.items() if k in PASSED}, **(extra or {})}


def run(*words, cwd=None, env=None, timeout=900) -> subprocess.CompletedProcess:
    return subprocess.run([str(w) for w in words], cwd=cwd, env=tool_env(env), capture_output=True, text=True, timeout=timeout)


UPLOAD_SECONDS = 900
# The steps of "hostinger up" (v10.0.0), by how its error begins or by the address of the API that it names. The site changes only in the last one.
UPLOAD_STEPS = (("unpack", re.compile(r"/deploy[)\"]")), ("upload_address", re.compile(r"/files/upload-urls[)\"]|the file server gave no upload URL")),
                ("upload_start", re.compile(r"starting upload: ")), ("upload_refused", re.compile(r"upload rejected: ")),
                ("upload_broken_off", re.compile(r"upload failed")), ("find_the_site", re.compile(r"/api/hosting/v1/")))
BEFORE_THE_SITE = ("find_the_site", "upload_address", "upload_start", "upload_refused", "upload_broken_off")
UPLOAD_CAUSES = (("no_name", "no such host"), ("no_connection", "dial tcp"), ("no_secure_line", "TLS"), ("no_secure_line", "x509"), ("no_answer", "awaiting response headers"),
                 ("no_answer", "Client.Timeout"), ("cut_off", "connection reset"), ("cut_off", "broken pipe"), ("cut_off", "EOF"))


def upload_fault(printed: str) -> tuple[str, str]:
    """Where the host's tool stopped and why, in words of our own: its own text can name the account and an address, and the log is public."""
    try:
        text = str(json.loads(printed)["error"])
    except (ValueError, KeyError, TypeError):
        return "no_step", "no_reason"
    step = next((name for name, shape in UPLOAD_STEPS if shape.search(text)), "other_step")
    if status := re.search(r"\bHTTP ([1-5][0-9]{2})\b", text):
        return step, "http_" + status[1]
    return step, next((name for name, words in UPLOAD_CAUSES if words in text), "other_reason")


def said_no(text: str, tool: str) -> bool:
    """A tool's own refusal: a line that starts with NOT READY, also above an "[tool] ok"; its fixed status line when it prints one ("[tool] ok" or
    "[tool] refused=<code>"); else a line that starts with refused. A reason that merely mentions a refused layout is not a refusal."""
    if any(line.startswith("NOT READY") for line in text.splitlines()):
        return True
    status = [line for line in text.splitlines() if line.startswith(f"[{tool}] ")]
    if status:
        return status[-1].strip() != f"[{tool}] ok"
    return any(line.startswith("refused") for line in text.splitlines())


ICON = re.compile(r"\d{4}-\d{2}-\d{2}/tab-\d+\.[0-9a-f]{10}\.png")
KINDS = (("png", rb"\x89PNG"), ("webp", rb"RIFF....WEBP"), ("jpeg", rb"\xff\xd8"), ("avif", rb"....ftypavif"), ("html", rb"\s*<(?:!doctype )?html"))


def sizes(sent: bytes, got: bytes) -> str:
    kind = next((kind for kind, start in KINDS if re.match(start, got, re.S | re.I)), "other")
    return f"sent {len(sent)} bytes, got {len(got)} of {kind}"


def differences(ours: dict[str, bytes], asked: dict, last: dict, most=8) -> list[str]:
    """One line for each file whose last answer was not ours, for the public log: its ending, both sizes and the kind that came back."""
    def said(path, form):
        body, want = last.get((path, form)), asked[path, form][0]
        if want is None:
            return "gone from the site, and still answered" if body is not None and body is not look.NO_ANSWER else None
        if body is look.NO_ANSWER:
            return "no answer"
        if body is None:
            return "refused or not there"
        if body == ours.get(path):
            return None
        return sizes(ours.get(path, b""), body)
    lines = [f"not as made: {Path(path).suffix or 'no ending'} ({form}): {why}" for path, form in asked if (why := said(path, form))]
    return lines[:most] + ([f"not as made: {len(lines) - most} more"] if len(lines) > most else [])


def live_equals(folder: Path, paths, absent=(), rounds=ROUNDS, *, elsewhere=None, ask=look.ask, clock=time.monotonic, nap=time.sleep) -> bool:
    """Each of our files (or the paths given) is served with our bytes, and no path in absent answers with a page. When this machine gets no answer
    at all, elsewhere(checks) gives the word of a second place: equal, not equal, or no answer from there either. No answer is Unseen: it says
    nothing about the files.

    The host may pack a PNG again, so a night's icon counts as ours when it shows our picture. The second place compares bytes only: icons stay out
    of its list. What came back changed is printed by its ending, never by its path."""
    ours = {p.relative_to(folder).as_posix(): p.read_bytes() for p in folder.rglob("*") if p.is_file()}
    icons, last = {path for path in ours if ICON.fullmatch(path)}, {}

    def as_ours(path, form):
        body = ask(path, form)
        if path in icons and isinstance(body, bytes) and body != ours[path] and same_picture(ours[path], body):
            print(f"packed again by the host: {Path(path).suffix}: {sizes(ours[path], body)}")
            body = ours[path]
        last[path, form] = body
        return body
    asked = look.checks({path: look.fingerprint(body) for path, body in ours.items()}, served(ours if paths is None else paths), served(absent), rounds)
    word = (look.verdict if elsewhere else look.compared)(asked, ask=as_ours, clock=clock, nap=nap)
    if word == "no answer" and elsewhere:
        word = elsewhere({key: check for key, check in asked.items() if key[0] not in icons})
        if icons & {path for path, _ in asked}:
            print("the icons were not looked at: the second place compares bytes only")
    elif word == "not equal":
        for line in differences(ours, asked, last):
            print(line)
    if word == "no answer":
        raise Unseen("neither GitHub nor Google Cloud gets an answer from the site" if elsewhere else "GitHub gets no answer from the site")
    return word == "equal"


# make_first's own lines, printed in a public log only when they have exactly these shapes
COMPOSED = re.compile(r"(PAGE|QUIET) (drawn: (in the sky|left free|inside|under)|space: (across|aside|corner|edge|facing|light|room|spine|whole|window)|composed)( \([a-z0-9 ,:_-]{0,80}\))?\Z")
FALLBACK = re.compile(r"(PAGE|QUIET) drawing fell back to photograph, reason: [a-z0-9_-]{1,40}\Z")
# and what it says of the night's icon (compose.py, _icons)
ICONS = ("color", "ink", "not chosen", "no subject reads at 16 px", "the file is not right", "failed")
# what the night's row says of a page that took another arrangement than the page before it
TURNED = "another arrangement than the last page"
# a page by its name, as compose names it, and make_first's own word for why it refused
PAGE_NAME = re.compile(r"(drawn: (in the sky|left free|inside|under)|space: (across|aside|corner|edge|facing|light|room|spine|whole|window)|composed)\Z")
REFUSED = re.compile(r"^\[make_first\] (?:refused=\d+ code|failed=\d+ error)=([\w-]{1,40})\n", re.M)
# the licences that a piece may have, as the public log names them
LICENCE = re.compile(r"(CC BY [0-9.]{3}( [A-Z]{2,8})?|CC0 1\.0|Public Domain Mark 1\.0)\Z")
# what make_first.py listen says of the piece's recording
RECORDINGS = ("the same recording", "another recording", "recording not compared")
# the last line of make_first listen when it gives no piece
NO_MUSIC = re.compile(r"(quiet: [a-z0-9_ ]{1,80}|waiting: [a-z0-9_ ]{1,40}|error: \w{1,60})\Z")
HOST_TEST = "the host tests its visitors"   # check_live.py says so when the host gave its test in place of a page
# the credit on a page with a piece, as the builder writes it (src/sound/listen_page.py, _music_credit)
CREDIT = re.compile(r'<div class="music-credit">.*?<span class="nb">(?:played by )?(?P<maker>[^<]*)</span>.*?<a [^>]*href="(?P<url>[^"]*)">(?P<source>[^<]*)</a>', re.S)


def stand_in_answers(music: dict | None) -> dict:
    """What the local stand-in says for the track's page: the licence that the piece has. By itself it names one fixed licence."""
    return {music["url"]: {"body": f'<a rel="license" href="{music["licence_url"]}">licence</a>'}} if music else {}


def host_token() -> str:
    return os.environ.get("HOSTINGER_API_TOKEN", "").strip()


def switch(name: str) -> bool:
    """A switch is a repository variable holding the word on; anything else, or none, is off."""
    return os.environ.get(name, "").strip().lower() == "on"


def access_token() -> str:
    """The token of the account that this run is signed in as at Google."""
    done = run("gcloud", "auth", "print-access-token", timeout=60)
    if done.returncode or not done.stdout.strip():
        raise Red("Google gives this run no access token")
    return done.stdout.strip()


class Bucket:
    """The kept nights and their log in the private bucket, copied whole each way. Work folders and the lock (dot names) stay out.

    They lie in a folder of the bucket. Copying to or from a bare bucket first asks for the bucket itself, and the job's account may only touch
    what lies in it. gcloud refuses to copy from a folder that holds nothing, so pull first asks whether this one holds anything."""

    def __init__(self, where: str, run=lambda words: run(*words).returncode, ask=None):
        bucket, _, folder = where.removeprefix("gs://").strip("/").partition("/")
        self.name, folder = bucket, folder or "kept"
        self.where, self.run, self.ask = f"gs://{bucket}/{folder}", run, ask or look.Notes(bucket, access_token)._call
        self.listing = f"/storage/v1/b/{bucket}/o?prefix={folder}/&maxResults=1&fields=nextPageToken,items(name)"

    def pull(self, kept: Path):
        kept.mkdir(parents=True, exist_ok=True)
        try:
            answer = json.loads(self.ask(self.listing))
        except urllib.error.HTTPError as fault:
            raise Red(f"the kept nights could not be listed: Google answers {fault.code}") from None
        except OSError:
            raise Red("the kept nights could not be listed: no answer from Google") from None
        # Google may send an empty page with a token for the next one: that is not an empty folder
        if (answer.get("items") or answer.get("nextPageToken")) and self.run(["gcloud", "storage", "rsync", "--recursive", "--quiet", self.where, str(kept)]):
            raise Red("the kept nights could not be read from the bucket")

    def push(self, kept: Path):
        """The sites first, then the seals and the log that point at them, then what is to go: a push that breaks off anywhere leaves whole nights.
        The first pattern stands in brackets because gcloud reads a value that starts with ^X^ as a list whose items X separates."""
        for words in ([r"--exclude=(^\.|^(.*/)?SEAL\Z|^LOG\.jsonl\Z)"], [r"--exclude=^\."], ["--delete-unmatched-destination-objects", r"--exclude=^\."]):
            if self.run(["gcloud", "storage", "rsync", "--recursive", "--quiet", *words, str(kept), self.where]):
                raise Red("the kept nights could not be written to the bucket")


class SecondPlace:
    """The job in Google Cloud that looks at the site for this runner (look.second_look). Asked with a list of paths and fingerprints; gives its word."""

    WAIT = 2400   # the job may take 30 minutes, and starts within a few

    def __init__(self, bucket: str, job: str, token=access_token, open_=urllib.request.urlopen, clock=time.monotonic, nap=time.sleep):
        self.notes, self.job, self.token, self.open, self.clock, self.nap = look.Notes(bucket, token, open_), job, token, open_, clock, nap

    def __call__(self, asked: dict) -> str:
        """A fault on the way there is not a word about the site: it counts as no answer. One failed look into the bucket is only a missed look."""
        name = f"{int(time.time()):08x}{secrets.token_hex(4)}"
        try:
            self.notes.put("ask/" + name, look.packed(asked))
            self.open(urllib.request.Request(f"https://run.googleapis.com/v2/{self.job}:run", data=b"{}", method="POST",
                                             headers={"Authorization": "Bearer " + self.token(), "Content-Type": "application/json"}), timeout=60).close()
        except Exception:
            return "no answer"
        until = self.clock() + self.WAIT
        while self.clock() < until:
            self.nap(15)
            try:
                if self.notes.names("word/" + name):
                    word = self.notes.get("word/" + name).decode()
                    return word if word in look.WORDS else "no answer"
            except Exception:
                pass
        return "no answer"


def free_port() -> int:
    import socket
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


def answers(port: int) -> bool:
    try:
        urllib.request.urlopen(f"http://127.0.0.1:{port}/", timeout=1).close()
        return True
    except urllib.error.HTTPError:
        return True
    except Exception:
        return False


class RunnerWorld:
    def __init__(self):
        self.commit = run("git", "-C", TREE, "rev-parse", "HEAD").stdout.strip()
        self.photograph, self.composed, self.fallback, self.icon, self.music, self.choice, self.dropped = None, None, None, None, None, None, False
        self.before, self.turn = None, None   # where the page before had its words, and what came of it for this one
        self.seen_before, self.kind = (None, None), None   # the night of the page that a visitor saw last and its kind, and the kind of tonight's
        self.repeat = None   # that tonight's is of that kind all the same
        self.checked_from = "GitHub"
        self._words = None

    def now(self):
        return dt.datetime.now(ET)

    def private_words(self) -> Path:
        """The private list from its secret into a file only this run can read; removed when the run ends (close)."""
        if self._words is None:
            text = os.environ.get("PRIVATE_WORDS", "")
            if not text.strip():
                raise Red("no private list: a public page is never built without it")
            handle, name = tempfile.mkstemp(prefix="words-")
            with os.fdopen(handle, "w") as out:
                out.write(text)
            self._words = Path(name)
        return self._words

    def close(self):
        if self._words is not None:
            self._words.unlink(missing_ok=True)

    def edition_ready(self, day):
        feed = json.loads((TREE / "data/pulse_feed.json").read_text("utf-8"))
        return any(entry.get("date") == day for entry in feed.get("entries", [])) and (TREE / f"assets/pulse/{day}.webp").exists()

    def seal(self, day):
        done = run(PY, "scripts/seal_night.py", day, cwd=TREE, timeout=300)
        word = done.stdout.strip().splitlines()[-1] if done.stdout.strip() else ""
        if done.returncode or word not in ("sealed", "exists", "no_posts"):
            return f"failed exit {done.returncode}"
        return word

    def first_count(self) -> str:
        sys.path.insert(0, str(TREE))
        from src.sound import withdrawn
        from src.state_store import get_state_store
        try:
            return "counted before" if withdrawn.first_count(get_state_store(repo_root=TREE)) is None else "counted"
        except Exception:
            raise Red("the list of take-downs cannot be counted") from None

    def first_copy(self, into: Path) -> tuple[list[str], list[str]]:
        nights = [entry["date"] for entry in json.loads((TREE / "data/pulse_feed.json").read_text("utf-8"))["entries"] if entry["date"] >= FIRST_PAGE]
        return first_copy.read(into, TREE / "src/sound/assets", nights, os.environ.get("SITE_HIDDEN_PATH", "").strip())

    def take_downs(self):
        sys.path.insert(0, str(TREE))
        from src.sound import withdrawn
        from src.state_store import get_state_store
        try:
            return withdrawn.checked(get_state_store(repo_root=TREE))
        except Exception:
            raise Red("the list of take-downs cannot be read") from None

    def away(self) -> frozenset[str]:
        """The nights whose whole page was taken down."""
        return frozenset(self.take_downs().pages)

    def signed_in(self):
        """Whether the host takes our token, asked with a plan of an upload: it looks the site up and changes nothing. "auth status" says only that
        a token is set, never that it is a right one. Red when the plan fails for another reason."""
        if not host_token():
            return False
        with tempfile.TemporaryDirectory(prefix="plan-") as made:
            (Path(made) / "index.html").write_text("a plan, never uploaded")
            done = run("hostinger", "up", made, "--domain", DOMAIN, "--type", "static", "--dry-run", "--no-input", "--format", "json", cwd=made,
                       env={"HOSTINGER_API_TOKEN": host_token()}, timeout=120)
        if done.returncode == 3:
            return False
        try:
            plan = json.loads(done.stdout)
            if done.returncode == 0 and plan["dryRun"] is True and plan["target"] == DOMAIN and plan["data"]["created"] is False:
                return True
        except (ValueError, KeyError, TypeError):
            pass
        raise Red(f"the host tool could not look the site up (exit {done.returncode})")   # its words are not repeated

    def photo_address(self, day):
        sys.path.insert(0, str(TREE))
        from src.state_store import get_state_store
        try:
            row = get_state_store(repo_root=TREE).load_run_record(f"photo_address:{day}")
        except Exception:
            raise Red("the store could not be read for the photo address") from None
        row = {k: row.get(k) for k in ("date", "number", "src")} if row else None
        return row if row and row.get("src") else None

    def store_photo_address(self, day):
        if not switch("SITE_STORE_PHOTO_ADDRESS"):
            raise Red("no photo address in the store, and the job may not write one (SITE_STORE_PHOTO_ADDRESS is off)")
        if self.photo_address(day):
            return  # one record a night: an existing one is never written again
        done = run(PY, "scripts/store_photo_addresses.py", day, cwd=TREE, env={"UNSPLASH_ACCESS_KEY": os.environ.get("UNSPLASH_ACCESS_KEY", "")}, timeout=300)
        if done.returncode:
            raise Red(f"storing the photo address failed: exit {done.returncode}")

    def make_half(self, day, address, out: Path):
        """The page's half from main, with the stored photograph: both plates must equal main's byte for byte."""
        made = out.parent / "half-out"
        shutil.rmtree(made, ignore_errors=True)
        (out.parent / "ADDRESS.json").write_text(json.dumps(address))
        done = run(PY, TREE / "src/site_publish/run_half.py", day, made, "--address", out.parent / "ADDRESS.json", cwd=TREE, timeout=1800)
        if done.returncode or "checksums: both plates equal main's" not in done.stdout:
            raise Red(f"the half does not give main's plates: exit {done.returncode}")
        shutil.copy2(made / f"half-{day}.json", out)
        self.photograph = next(made.glob("photograph*"), None)
        return out

    def piece(self, day, folder: Path) -> list:
        """The night's piece as the words that make_first build takes, or none. listen asks Jamendo for its licence and its sound. music says what
        came of it, for a public log: never which piece, only its licence."""
        if not starts(TREE) and self.choice_file(day).get("music") is not True:   # one named night may play while the music doesn't start by itself
            self.music = "off"
            return []
        try:
            done = run(PY, LAUNCH / "make_first.py", "listen", day, "--out", folder, "--main", self.commit, "--repo", TREE, cwd=LAUNCH,
                       env={"JAMENDO_CLIENT_ID": os.environ.get("JAMENDO_CLIENT_ID", "")}, timeout=300)
            said = (done.stdout.strip().splitlines() or [""])[-1]
        except subprocess.TimeoutExpired:
            said = "error: timeout"
        if said.startswith("music: "):
            known = said.partition(", ")[2]
            self.music = f"yes, {self.licence(folder / 'FACTS.json')}{f', {known}' if known in RECORDINGS else ''}"
            return ["--track", folder / "TRIAL.json", "--facts", folder / "FACTS.json"]
        self.music = said if NO_MUSIC.match(said) else "error: unknown"
        return []

    @staticmethod
    def choice_file(day) -> dict:
        """data/page_choice/DATE.json, what somebody chose for that night; empty when there is none, or none that can be read."""
        try:
            given = json.loads((TREE / f"data/page_choice/{day}.json").read_text("utf-8"))
        except (OSError, ValueError, RecursionError):
            return {}
        return given if isinstance(given, dict) else {}

    @staticmethod
    def licence(facts: Path) -> str:
        """The name of the piece's licence as Jamendo gave it tonight."""
        try:
            name = json.loads(facts.read_text("utf-8"))["piece"]["licence"]
        except (OSError, ValueError, KeyError, TypeError):
            return "licence not read"
        return name if isinstance(name, str) and LICENCE.match(name) else "licence not a known name"

    def drop_choice(self) -> bool:
        """After a page that did not pass its walk: whether it was another one than the usual. From then on this run builds the usual page."""
        if self.choice == TAKEN:
            self.choice = "not taken: the walk"
        elif self.turn == TURNED:
            self.turn = "like the last page: the walk"
        else:
            return False
        self.dropped = True
        return True

    def keep_choice(self) -> None:
        """Before the page without the piece: whatever was dropped beside the piece may be tried again."""
        self.choice, self.turn, self.dropped = None, None, False

    def chosen(self, day) -> list:
        """The night's page as somebody chose it, as words for make_first, from data/page_choice/DATE.json: {"pick": a page by its name}, and, for a
        page that needs it, what was seen in the photograph: focus, keep and tones together. "composed" picks the page that the file itself holds
        under "page" (composition.py). Nothing when there is no such file, when it picks no page or is not right, when its page is of the kind that a
        visitor saw last (kinds.py), or when the choice was dropped. {"repeat": true} lets such a page up all the same: it is for a page that was asked for
        by name, and never for a pick."""
        path, given = TREE / f"data/page_choice/{day}.json", self.choice_file(day)
        if not path.exists() or self.dropped or given and "pick" not in given:
            return []
        if not self.photograph:
            self.choice = "not taken: no photograph"
            return []
        pick = given.get("pick")
        if not isinstance(pick, str) or not PAGE_NAME.match(pick):
            self.choice = "not taken: the file is not right"
            return []
        night, before = self.seen_before
        self.kind, self.repeat = kind_of(given), None
        if self.kind and self.kind == (before or kind_of(self.choice_file(night))):   # an older row says no kind
            if given.get("repeat") is not True:
                self.choice = SAME_KIND + self.kind
                return []
            self.repeat = "like the page before, asked for by name"
        return ["--compose", self.photograph, "--pick", pick, *(["--photo-facts", path] if {"focus", "moves", "icon", "page"} & set(given) else [])]

    def build(self, day, half, out: Path, piece: list):
        """PAGE with the words of piece, QUIET without any: as somebody chose it, else the usual page, or another one when the usual page would have
        its words where the last page had them."""
        name = "PAGE" if piece else "QUIET"
        hidden = os.environ.get("SITE_HIDDEN_PATH", "").strip()
        if not hidden:
            raise Red("no hidden path: SITE_HIDDEN_PATH is not set")
        private = {"PRIVATE_WORDS_FILE": str(self.private_words()), "SITE_HIDDEN_PATH": hidden}
        doctor = run(PY, LAUNCH / "make_first.py", "doctor", "--public", cwd=LAUNCH, env=private, timeout=300)
        if doctor.returncode:
            raise Red(f"the builder's doctor says the public build cannot run: exit {doctor.returncode}")

        def build_into(folder: Path, *more, timeout):
            return run(PY, LAUNCH / "make_first.py", "build", day, "--branch", self.commit, "--main", self.commit, "--repo", TREE, "--half", half,
                       "--out", folder, *(piece or ["--no-music"]), "--hidden-path", hidden, *more, cwd=LAUNCH, env=private, timeout=timeout)

        def attempt(folder: Path, more: list) -> tuple[Built | None, str | None]:
            """A page that never holds the night back: the page, or why there is none."""
            try:
                done = build_into(folder, *more, timeout=900)
            except subprocess.TimeoutExpired:
                return None, "too slow"
            text = done.stdout + done.stderr
            if done.returncode or said_no(text, "make_first"):
                return None, (REFUSED.search(text) or ["", "no reason given"])[1]
            try:
                return self.read(folder, name, text, piece), None
            except (OSError, ValueError, KeyError):
                return None, "no seal"

        if chosen := self.chosen(day):
            built, why = attempt(out, chosen)
            self.choice = f"not taken: {why}" if why else TAKEN
            if built:
                return built
            shutil.rmtree(out, ignore_errors=True)
        done = build_into(out, *(["--photograph", self.photograph] if self.photograph else []), timeout=1800)
        text = done.stdout + done.stderr
        if done.returncode or said_no(text, "make_first"):
            why = REFUSED.search(text)   # the builder's fixed code, which holds nothing of the page or the piece
            raise Red(f"the build: exit {done.returncode}{f', {why[1]}' if why else ''}" if done.returncode else "the build refused or said NOT READY")
        usual = self.read(out, name, text, piece)
        if self.dropped or not self.photograph or not self.before or self.stands(usual, day) != self.before:
            return usual
        said = self.composed, self.fallback
        other, why = attempt(out.with_name(out.name + "-other"), ["--compose", self.photograph, "--unlike", self.before])
        if other and self.stands(other, day) != self.before:
            self.turn = TURNED
            return other
        self.turn, (self.composed, self.fallback) = f"like the last page: {why or 'no other fits'}", said
        return usual

    @staticmethod
    def stands(built: Built, day) -> str | None:
        """Where a page that was just built has its words; None when that cannot be said."""
        try:
            return arrangement_of((built.folder / day / "index.html").read_text("utf-8"))
        except (OSError, ValueError):
            return None

    def read(self, out: Path, name: str, text: str, piece: list) -> Built:
        """A finished build, and what it said of its page."""
        said = next((l.split(":", 1)[1].strip() for l in text.splitlines() if l.startswith(f"composed: {name} ")), None)
        self.composed = said if said and COMPOSED.match(said) else ("not a known shape" if said else None)   # it is printed in a public log
        fell = next((l.split(":", 1)[1].strip() for l in text.splitlines() if l.startswith(f"fallback: {name} ")), None)
        self.icon = next((said for said in ICONS if f"icon: {name} {said}" in text.splitlines()), None)
        self.fallback = fell if fell and FALLBACK.match(fell) else ("not a known shape" if fell else None)
        seals = json.loads((out / "SEALS.json").read_text())["seals"]
        return Built(out / name, name, seals[name], out / "QUIET" if piece else None)   # with a piece make_first builds both

    def walk(self, built: Built):
        page, stand_in = free_port(), free_port()
        answers_as = built.folder.parent / "STAND-IN.json"   # beside the sealed folders, never in one
        answers_as.write_text(json.dumps(stand_in_answers(json.loads((built.folder.parent / "SEALS.json").read_text()).get("music"))))
        server = subprocess.Popen([PY, LAUNCH / "local_server.py", built.folder, str(page), str(stand_in), str(answers_as)], cwd=LAUNCH,
                                  env=tool_env({"APACHE_BIN": "/usr/sbin/apache2", "APACHE_MODULES": "/usr/lib/apache2/modules"}),
                                  stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, start_new_session=True)
        try:
            for _ in range(40):
                if answers(page):
                    break
                time.sleep(0.25)
            else:
                raise Red("the local server did not answer")
            done = run(PY, LAUNCH / "check_live.py", built.folder.parent, built.name, "--local", f"http://127.0.0.1:{page}", "--stand-in", f"http://127.0.0.1:{stand_in}", "--pace", "0", cwd=LAUNCH, env={"APACHE_BIN": "/usr/sbin/apache2", "APACHE_MODULES": "/usr/lib/apache2/modules"}, timeout=900)
        finally:
            try:
                os.killpg(server.pid, 15)
            except ProcessLookupError:
                pass
            server.wait(timeout=30)
        if done.returncode:
            raise Red("the walk: " + f"exit {done.returncode}")

    def upload(self, folder: Path):
        touched = run(PY, LAUNCH / "make_first.py", "touch", folder, cwd=LAUNCH)
        if touched.returncode:
            raise Red("touch before the upload failed")
        up = Path(tempfile.mkdtemp(prefix="up-"))   # the host tool leaves a file where it is started: never in a folder that goes up
        if (folder / ".hostinger").exists():
            raise Red("the folder holds the host tool's own folder: it is never uploaded")
        had_tool_folder = False
        began = time.monotonic()
        try:
            done = run("hostinger", "up", folder, "--domain", DOMAIN, "--type", "static", "--yes", "--no-input", "--format", "json", cwd=up,
                       env={"HOSTINGER_API_TOKEN": host_token()}, timeout=UPLOAD_SECONDS)
        except subprocess.TimeoutExpired:
            raise Red(f"the upload was stopped after {UPLOAD_SECONDS} s") from None   # the fault itself holds what the tool had printed
        finally:
            if not had_tool_folder:
                shutil.rmtree(folder / ".hostinger", ignore_errors=True)   # the tool may leave it in the folder; the checks refuse unknown files
        if done.returncode:
            step, cause = upload_fault(done.stdout)
            said = f"the upload ended with exit {done.returncode} after {time.monotonic() - began:.0f} s: {step}, {cause}"
            raise Unsent(said) if step in BEFORE_THE_SITE else Red(said)

    def verify(self, built: Built):
        done = run(PY, LAUNCH / "make_first.py", "verify", built.folder.parent, built.name, built.seal, cwd=LAUNCH)
        if done.returncode:
            raise Red("the front is not as its builder sealed it")

    def check_front(self, built: Built, front: Path) -> bool | None:
        """check_live.py on the sealed folder, inside the whole site that went up: plain, gzip and brotli, three whole rounds. Exit 3 (could not
        read) is tried twice more. None when the host tests or does not answer this machine: at once with a second place to ask, else after the last try."""
        for attempt in range(3):
            done = run(PY, LAUNCH / "check_live.py", built.folder.parent, built.name, "--in", front, cwd=LAUNCH, timeout=900)
            if done.returncode != 3:
                return done.returncode == 0
            refused = HOST_TEST in done.stdout or look.silent({("LICENCES.txt", "identity"): None, ("privacy/index.html", "identity"): None})
            if refused and self.elsewhere() is not None:
                return None
            time.sleep(120)
        return None if refused else False

    def live_equals(self, folder: Path, paths, absent=(), rounds=ROUNDS):
        """checked_from says afterwards which place gave the answer."""
        place = self.elsewhere()
        self.checked_from = "GitHub"

        def there(asked):
            self.checked_from = "Google Cloud"
            return place(asked)
        return live_equals(folder, paths, absent, rounds, elsewhere=place and there)

    def elsewhere(self):
        """The second place to look from, when its switch is on and it is there."""
        bucket, job = (os.environ.get(name, "").strip() for name in ("SITE_LOOK_BUCKET", "SITE_LOOK_JOB"))
        return SecondPlace(bucket.removeprefix("gs://"), job) if switch("SITE_SECOND_LOOK") and bucket and job else None

    def taken_down(self, site: Path) -> list[str]:
        """The nights of a kept site whose piece a take-down names, by the credit on each page. Unread, with the nights that are named for sure,
        when a credit or a part of the list cannot be read; Red when the list cannot be read at all."""
        pieces, unread = {}, None
        for night in playing(site):
            credit = CREDIT.search((site / night / "index.html").read_text("utf-8"))
            if credit is None:
                unread = "the music credit of a kept page cannot be read"
                continue
            pieces[night] = {name: unescape(text) for name, text in credit.groupdict().items()}
        if not pieces:
            if unread:
                raise Unread(unread, [])
            return []
        taken = self.take_downs()
        if taken.unread or taken.nameless:
            unread = "the list of take-downs has an entry that nobody can read"
        nights = sorted(night for night, piece in pieces.items() if taken.name(night, piece))
        if unread:
            raise Unread(unread, nights)
        return nights

    def front_switch(self):
        return switch("SITE_FRONT")
