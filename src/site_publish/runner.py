"""The world of the night's publish on a GitHub runner: the checkout of main, the private store, the launch tools
(tools/launch), the host tool and the private bucket that keeps the last nights.

Everything private comes from the environment: the hidden path (SITE_HIDDEN_PATH), the private list (PRIVATE_WORDS),
the host token (HOSTINGER_API_TOKEN). Nothing printed here names any of them.
"""
import datetime as dt
import gzip
from html import unescape
import json
import os
from pathlib import Path
import re
import shutil
import subprocess
import sys
import tempfile
import time
import urllib.error
import urllib.request
from zoneinfo import ZoneInfo

from src.site_publish import first_copy
from src.site_publish.nightly import Built, Red, Unread, playing, served

ET = ZoneInfo("America/New_York")
TREE = Path(os.environ.get("GITHUB_WORKSPACE") or Path(__file__).resolve().parents[2])
LAUNCH = TREE / "tools/launch"
PY = sys.executable
SITE = "https://readmeproject.app"
DOMAIN = "readmeproject.app"
AGENT = "Mozilla/5.0 (compatible; site-check/1.0)"  # the same one check_live.py uses
OLD_COPY_WAIT = 300
FORMS, ROUNDS = ("identity", "gzip", "br"), 3
BROTLI = shutil.which("brotli")
FIRST_PAGE = "2026-12-19"   # the first night with a listening page


# What a tool may see of this run's environment: the machine, the store, the cloud login. Never a token or the private list;
# a step that needs one is handed it by name (env=...).
PASSED = ("PATH", "HOME", "LANG", "LC_ALL", "TMPDIR", "RUNNER_TEMP", "GITHUB_WORKSPACE", "PYTHONPATH", "PYTHONDONTWRITEBYTECODE",
          "STATE_STORE_BACKEND", "GCP_PROJECT_ID", "GOOGLE_CLOUD_PROJECT", "FIRESTORE_PROJECT_ID", "FIRESTORE_DATABASE_ID",
          "FIRESTORE_COLLECTION_PREFIX", "GOOGLE_APPLICATION_CREDENTIALS", "CLOUDSDK_CONFIG", "CLOUDSDK_AUTH_CREDENTIAL_FILE_OVERRIDE",
          "GOOGLE_GHA_CREDS_PATH", "CLOUDSDK_CORE_PROJECT", "CLOUDSDK_PROJECT")


def tool_env(extra: dict | None = None) -> dict:
    return {**{k: v for k, v in os.environ.items() if k in PASSED}, **(extra or {})}


def run(*words, cwd=None, env=None, timeout=900) -> subprocess.CompletedProcess:
    return subprocess.run([str(w) for w in words], cwd=cwd, env=tool_env(env), capture_output=True, text=True, timeout=timeout)


def said_no(text: str, tool: str) -> bool:
    """A tool's own refusal: a line that starts with NOT READY, also above an "[tool] ok"; its fixed status line when it prints one ("[tool] ok" or
    "[tool] refused=<code>"); else a line that starts with refused. A reason that merely mentions a refused layout is not a refusal."""
    if any(line.startswith("NOT READY") for line in text.splitlines()):
        return True
    status = [line for line in text.splitlines() if line.startswith(f"[{tool}] ")]
    if status:
        return status[-1].strip() != f"[{tool}] ok"
    return any(line.startswith("refused") for line in text.splitlines())


NIGHT = re.compile(r"(\d{4}-\d{2}-\d{2})/")
MARKED = re.compile(r"(?:a|\d{4}-\d{2}-\d{2})/.+\.[0-9a-f]{10}\.[a-z0-9]+\Z")   # a content-marked file: its name changes with its bytes


def live_equals(folder: Path, paths, absent=(), rounds=ROUNDS, *, ask, clock, nap) -> bool:
    """Each of our files (or the paths given) is served with our bytes, and no path in absent answers with a page.
    Each check must hold rounds times in a row; a page of an older night once in each form, and a content-marked file once and plain, since its
    name changes with its bytes. So the check grows by seconds a night. A check that holds is not asked again. It gives up only after OLD_COPY_WAIT seconds with no check newly holding."""
    mine = {p.relative_to(folder).as_posix(): p.read_bytes() for p in folder.rglob("*") if p.is_file()}
    checks = {}
    newest = max((found[1] for path in mine if (found := NIGHT.match(path))), default="")
    for path in served(mine if paths is None else paths):
        older = (found := NIGHT.match(path)) and found[1] < newest
        for form in (("identity",) if MARKED.match(path) else FORMS):
            checks[(path, form, "here")] = 1 if older or MARKED.match(path) else rounds
    for path in served(absent):
        checks[(path, "identity", "gone")] = rounds
    streak, last_progress = {key: 0 for key in checks}, clock()
    while True:
        open_checks = [key for key in checks if streak[key] < checks[key]]
        if not open_checks:
            return True
        progressed = False
        for key in open_checks:
            path, form, want = key
            body = ask(path, form)
            holds = body == mine.get(path) if want == "here" else body is None
            streak[key] = streak[key] + 1 if holds else 0
            if holds and streak[key] >= checks[key]:
                progressed = True
        if progressed:
            last_progress = clock()
        elif clock() - last_progress > OLD_COPY_WAIT:
            return False
        if any(streak[key] < checks[key] for key in checks):
            nap(5)


# make_first's own lines, printed in a public log only when they have exactly these shapes
COMPOSED = re.compile(r"(PAGE|QUIET) (drawn: (in the sky|left free|inside|under)|space: (edge|whole|window))( \([a-z0-9 ,:_-]{0,80}\))?\Z")
FALLBACK = re.compile(r"(PAGE|QUIET) drawing fell back to photograph, reason: [a-z0-9_-]{1,40}\Z")
# the last line of make_first listen when it gives no piece
NO_MUSIC = re.compile(r"(quiet: [a-z0-9_ ]{1,80}|waiting: [a-z0-9_ ]{1,40}|error: \w{1,60})\Z")
# the credit on a page with a piece, as the builder writes it (src/sound/listen_page.py, _music_credit)
CREDIT = re.compile(r'<div class="music-credit">.*?<span class="nb">(?:played by )?(?P<maker>[^<]*)</span>.*?<a [^>]*href="(?P<url>[^"]*)">(?P<source>[^<]*)</a>', re.S)


def stand_in_answers(music: dict | None) -> dict:
    """What the local stand-in says for the track's page: the licence that the piece has. By itself it names one fixed licence."""
    return {music["url"]: {"body": f'<a rel="license" href="{music["licence_url"]}">licence</a>'}} if music else {}


def switch(name: str) -> bool:
    """A switch is a repository variable holding the word on; anything else, or none, is off."""
    return os.environ.get(name, "").strip().lower() == "on"


class Bucket:
    """The kept nights and their log in the private bucket, copied whole each way. Work folders and the lock (dot names) stay out."""

    def __init__(self, where: str, run=lambda words: run(*words).returncode):
        self.where, self.run = where.rstrip("/"), run

    def pull(self, kept: Path):
        kept.mkdir(parents=True, exist_ok=True)
        if self.run(["gcloud", "storage", "rsync", "--recursive", "--quiet", self.where, str(kept)]):
            raise Red("the kept nights could not be read from the bucket")

    def push(self, kept: Path):
        """The sites first, then the seals and the log that point at them, then what is to go: a push that breaks off anywhere leaves whole nights."""
        for words in ([r"--exclude=^\.|^(.*/)?SEAL\Z|^LOG\.jsonl\Z"], [r"--exclude=^\."], ["--delete-unmatched-destination-objects", r"--exclude=^\."]):
            if self.run(["gcloud", "storage", "rsync", "--recursive", "--quiet", *words, str(kept), self.where]):
                raise Red("the kept nights could not be written to the bucket")


class _Stay(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, *args, **kwargs):
        return None


_OPEN = urllib.request.build_opener(_Stay)


def ask(path: str, form: str) -> bytes | None:
    """One paced request. The body as a browser reads it, or None for anything but a 200 (a 404, a redirect, no answer)."""
    address = SITE + "/" + (path[: -len("index.html")] if path.endswith("index.html") else path)
    try:
        request = urllib.request.Request(address, headers={"User-Agent": AGENT, "Accept-Encoding": form})
        with _OPEN.open(request, timeout=30) as answer:
            body, packing = answer.read(20_000_000), answer.headers.get("Content-Encoding", "identity")
        if answer.status != 200:
            return None
        if packing == "gzip":
            return gzip.decompress(body)
        if packing == "br":
            if not BROTLI:
                raise Red("this runner has no brotli to read the host's brotli copy")
            return subprocess.run([BROTLI, "-d", "-c"], input=body, capture_output=True, check=True).stdout
        return body
    except Red:
        raise
    except Exception:
        return None
    finally:
        time.sleep(1)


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
        self.photograph, self.composed, self.fallback, self.music = None, None, None, None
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
        if not os.environ.get("HOSTINGER_API_TOKEN", "").strip():
            return False
        return run("hostinger", "auth", "status", "--no-input", env={"HOSTINGER_API_TOKEN": os.environ["HOSTINGER_API_TOKEN"]}, timeout=60).returncode == 0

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
        came of it, for a public log: never which piece."""
        if not switch("SITE_MUSIC"):
            self.music = "off"
            return []
        try:
            done = run(PY, LAUNCH / "make_first.py", "listen", day, "--out", folder, "--main", self.commit, "--repo", TREE, cwd=LAUNCH,
                       env={"JAMENDO_CLIENT_ID": os.environ.get("JAMENDO_CLIENT_ID", "")}, timeout=300)
            said = (done.stdout.strip().splitlines() or [""])[-1]
        except subprocess.TimeoutExpired:
            said = "error: timeout"
        if said.startswith("music: "):
            self.music = "yes"
            return ["--track", folder / "TRIAL.json", "--facts", folder / "FACTS.json"]
        self.music = said if NO_MUSIC.match(said) else "error: unknown"
        return []

    def build(self, day, half, out: Path, piece: list):
        """PAGE with the words of piece, QUIET without any."""
        name = "PAGE" if piece else "QUIET"
        hidden = os.environ.get("SITE_HIDDEN_PATH", "").strip()
        if not hidden:
            raise Red("no hidden path: SITE_HIDDEN_PATH is not set")
        words = [PY, LAUNCH / "make_first.py", "build", day, "--branch", self.commit, "--main", self.commit, "--repo", TREE,
                 "--half", half, "--out", out, *(piece or ["--no-music"]), "--hidden-path", hidden]
        if self.photograph:
            # make_first takes one photograph; the subject's boxes do not reach it from here
            words += ["--photograph", self.photograph]
        private = {"PRIVATE_WORDS_FILE": str(self.private_words()), "SITE_HIDDEN_PATH": hidden}
        doctor = run(PY, LAUNCH / "make_first.py", "doctor", "--public", cwd=LAUNCH, env=private, timeout=300)
        if doctor.returncode:
            raise Red(f"the builder's doctor says the public build cannot run: exit {doctor.returncode}")
        done = run(*words, cwd=LAUNCH, env=private, timeout=1800)
        text = done.stdout + done.stderr
        if done.returncode or said_no(text, "make_first"):
            raise Red(f"the build: exit {done.returncode}" if done.returncode else "the build refused or said NOT READY")
        said = next((l.split(":", 1)[1].strip() for l in text.splitlines() if l.startswith(f"composed: {name} ")), None)
        self.composed = said if said and COMPOSED.match(said) else ("not a known shape" if said else None)   # it is printed in a public log
        fell = next((l.split(":", 1)[1].strip() for l in text.splitlines() if l.startswith(f"fallback: {name} ")), None)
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
        try:
            done = run("hostinger", "up", folder, "--domain", DOMAIN, "--yes", "--no-input", "--format", "json", cwd=up,
                       env={"HOSTINGER_API_TOKEN": os.environ.get("HOSTINGER_API_TOKEN", "")}, timeout=900)
        finally:
            if not had_tool_folder:
                shutil.rmtree(folder / ".hostinger", ignore_errors=True)   # the tool may leave it in the folder; the checks refuse unknown files
        if done.returncode:
            raise Red(f"the upload ended with exit {done.returncode}")   # its words are not repeated: they could carry more than we want

    def verify(self, built: Built):
        done = run(PY, LAUNCH / "make_first.py", "verify", built.folder.parent, built.name, built.seal, cwd=LAUNCH)
        if done.returncode:
            raise Red("the front is not as its builder sealed it")

    def check_front(self, built: Built, front: Path):
        """check_live.py on the sealed folder, inside the whole site that went up: plain, gzip and brotli, three whole rounds. Exit 3 (could not
        read) is tried twice more."""
        for attempt in range(3):
            done = run(PY, LAUNCH / "check_live.py", built.folder.parent, built.name, "--in", front, cwd=LAUNCH, timeout=900)
            if done.returncode != 3:
                return done.returncode == 0
            time.sleep(120)
        return False

    def live_equals(self, folder: Path, paths, absent=(), rounds=ROUNDS):
        return live_equals(folder, paths, absent, rounds, ask=ask, clock=time.monotonic, nap=time.sleep)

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
