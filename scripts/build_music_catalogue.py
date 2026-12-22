#!/usr/bin/env python3
"""Build the music catalogue and store it, replacing the set before it.

Lists Jamendo's instrumental tracks year by year (about 170 requests, one a second), keeps the
ones without a voice that our pages can show and play, embeds their titles on this machine and writes the set to the private
Firestore collection. The client id is read from JAMENDO_CLIENT_ID and is never printed.
Needs the fastembed package, which only this script and the nightly chooser import. It reaches Firestore through
the state store, so the job needs the same sign-in as the edition.
"""

from __future__ import annotations

import argparse
from collections import Counter
import datetime
import hashlib
from http.client import HTTPException
import importlib.metadata
import json
import os
from pathlib import Path
import re
import sys
import time
import urllib.error

REPO_ROOT = Path(__file__).resolve().parents[1]
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

from src.sound import catalogue, checks, jamendo, withdrawn
from src.sound.parts import FirestoreStore
from src.zeitgeist import owner_alert
from src.zeitgeist.public_tariff_http import TRANSIENT_STATUSES

MODEL = "BAAI/bge-small-en-v1.5"
# fastembed's own source for that model, at the revision read on 18 December 2026 (MIT licence, 66,465,124 bytes).
MODEL_REPO = "Qdrant/bge-small-en-v1.5-onnx-Q"
MODEL_REVISION = "aa8f8b060edb00e03bfdd08813a2949946c8ba55"
MODEL_FILES = ("model_optimized.onnx", "config.json", "ort_config.json", "special_tokens_map.json", "tokenizer.json",
               "tokenizer_config.json", "vocab.txt")
# The two files that decide the result: the weights by sha256, the tokenizer by its git blob id.
MODEL_HASHES = {"model_optimized.onnx": "51f1bd0addd6e859e42c2c8021a5e5461385bb676a649f4b269aa445449f2431",
                "tokenizer.json": "688882a79f44442ddc1f60d70334a7ff5df0fb47"}
COLLECTION = "soundtrack_catalogue"
FIRST_YEAR = 2003
# 200 tracks a page: a year is far below this; the cap only stops a loop that would never end.
MAX_PAGES = 200
# The seconds before a busy service is asked again. The limit of the night's job (540 seconds) stands above them.
PAUSES = (2, 10, 30, 60)
# The list is renewed when it is older than 7 days and refused after 14. Older than this, three nights have failed and four are left.
TELL_AFTER_DAYS = 9
TOLD_KEY = "told"
# The name of one part of a list, as catalogue.save gives it: the day, the mark of the list, a number.
_PART = re.compile(r"(\d{4}-\d\d-\d\d)-[0-9a-f]{12}-\d{3}")


def _passing(error: Exception) -> bool:
    """Whether the same request may work a moment later: the service is busy, or the line broke."""
    if isinstance(error, jamendo.JamendoError):
        return error.passing
    if isinstance(error, urllib.error.HTTPError):
        return error.code in TRANSIENT_STATUSES
    return isinstance(error, (OSError, HTTPException))


class Patient:
    """Jamendo's client or the store, with each call tried again after a growing pause while the trouble may pass.

    Only for calls that may be made twice: a page is read, and a part is written whole under a name of its own."""

    def __init__(self, inner, sleep=None) -> None:
        self._inner, self._sleep = inner, sleep or time.sleep

    def __getattr__(self, name):
        call = getattr(self._inner, name)

        def tried(*given, **named):
            for pause in PAUSES:
                try:
                    return call(*given, **named)
                except Exception as error:
                    if not _passing(error):
                        raise
                self._sleep(pause)
            return call(*given, **named)

        return tried


def collect(client, years) -> list[dict]:
    """Every listed track of the given years."""
    tracks = []
    for year in years:
        for page in range(MAX_PAGES):
            found, more = client.list_page(year, page * jamendo.PAGE_SIZE)
            tracks += found
            if not more:
                break
    return tracks


# Tags and titles that tell of a voice, as makers write them: malevocals, voixfemme, throatsinging, raphiphop; not trap, singing bowl, therapy.
_VOICE_TAG = re.compile(r"vo[ck]al|voice|voix|^voz\Z|singer|singing(?!bowl)|choir|choral|^chor(us)?\Z|^chants?\Z|spoken|speech|lyrics"
                        r"|capp?ella|^opera\Z|operatic|^songs?\Z|(?<![bcst])(?<!te)(?<!the)rap(?!id|h(?!iphop))|coastrap", re.I)
_VOICE_TITLE = re.compile(r"\b(vocals?|lyrics?|a ?capp?ella)\b", re.I)


def may_be_sung(track) -> bool:
    """Any sign of a voice in what the source says of a track."""
    return bool(checks.SUNG_TAGS & {tag.casefold() for tag in track["tags"]} or any(map(_VOICE_TAG.search, track["tags"]))
                or _VOICE_TITLE.search(track["title"]) or track["lang"] or track["gender"] or track["lyrics"]
                or track["vocalinstrumental"] != "instrumental")


# What a maker writes beside the name of a piece: its number on a record, a kind of take, a guest, an offer. Only by its form: at the
# start, in brackets, after a dash or a bar at the end, or as a fixed saying. The title stands in public as its maker wrote it, so a
# track with such a note is not offered.
_KIND = (r"(?:demo|sketch|draft|wip|unfinished|preview|excerpt|version|ver|mix|remix|rmx|edit|remaster(?:ed)?|instrumental|full track"
         r"|extended|bonus|cover|take ?\d+)")
_ALONE = r"(?:live|original|short|long|full|piano|acoustic)"
_MAKERS_NOTE = re.compile(
    r"\A\d{1,2}(?:\s*[-–—]|\.)\s+\D"
    rf"|[(\[][^)\]]*\b(?:{_KIND}\b|(?:feat|ft|prod)\b|live (?:at|in|from|on|session)\b|royalty.free)"
    rf"|[(\[]\s*(?:recorded )?{_ALONE}\s*(?:[)\]]|\Z)"
    rf"|(?:\s[-–—]+|[/|])\s*(?:(?:[^-–—/|]*\s)?{_KIND}|{_ALONE})\W*\Z"
    r"|//\s*\w+(?: \w+)?\W*\Z"
    r"|\bfirst release\b|\bmy (?:first|second|new|latest|last) (?:track|song|piece|upload|single)\b"
    r"|\broyalty.free\b|\bno copyright\b|\bfree download\b|\b(?:stock|background) music\b|\bwww\.|https?:", re.I)


def has_a_makers_note(track) -> bool:
    """Whether the title holds more than the name of the piece: a note of its maker, or the maker's own name beside it."""
    title, maker = track["title"], re.escape(track["maker"].strip())
    return bool(_MAKERS_NOTE.search(title) or maker and re.search(
        rf"\bby\s+{maker}\W*\Z|\A{maker}\s*[-–—:|]+\s*\w|\w\s+[-–—|]+\s*{maker}\W*\Z", title, re.I))


def refusal(track) -> str | None:
    """Why the list leaves a track out, or None. Asked once, here: a night trusts the list and asks Jamendo's API nothing."""
    if catalogue.shown_title(track) is None:
        return "title_length_or_licence"
    if may_be_sung(track):
        return "may_be_sung"
    if has_a_makers_note(track):
        return "makers_note"
    if not track["stream_url"]:
        return "no_stream"
    if not track["loudness"]:
        return "no_loudness"
    if catalogue.DOLLAR in track["maker"]:
        return "not_public"
    try:
        checks.public_files("2000-01-01", "Word", track)  # the date and the word are stand-ins
    except ValueError:
        return "not_public"
    return None


def clean(store, today: datetime.date) -> None:
    """After a good build: delete the parts that a build which died left behind, and the mark of the owner's notice.

    Only a part that the stored header does not name and that is two days old: another build may still be writing its own. Trouble
    here takes nothing from the new list, so it is said and not raised; the next build cleans."""
    yesterday = str(today - datetime.timedelta(1))
    try:
        named = set(json.loads(store.get(catalogue.HEADER_KEY))["parts"])
        for key in store.keys():
            part = _PART.fullmatch(key)
            if key == TOLD_KEY or part and part[1] < yesterday and key not in named:
                store.delete(key)
    except Exception as error:
        print(f"the parts of broken builds were not deleted: {type(error).__name__}", file=sys.stderr)


def run(client, embed, store, years, today: datetime.date, *, model: str, revision: str, accept_smaller: bool = False,
        sleep=None) -> dict:
    """List, filter, embed and store. Nothing is written unless the whole listing succeeded.

    accept_smaller also takes a list that lost more than a quarter of the old one's titles.
    """
    plain, client, store = store, Patient(client, sleep), Patient(store, sleep)
    tracks = collect(client, years)
    if not tracks:
        raise jamendo.JamendoError("no tracks were listed")
    refused = Counter()
    kept = []
    for track in tracks:
        why = refusal(track)
        if why:
            refused[why] += 1
        else:
            kept.append(track)
    if not kept:
        raise jamendo.JamendoError("every track was left out")
    made = catalogue.build(kept, embed, model=model, revision=revision)
    before = catalogue.stored_count(store)
    if before and len(made.rows) * 4 < before * 3 and not (accept_smaller and made.rows):
        # A listing in which years came back empty is not a new list: the old one stays.
        raise jamendo.JamendoError(f"the new list holds {len(made.rows)} titles and the old one {before}; "
                                   "--accept-smaller takes it all the same")
    catalogue.save(store, made, today)
    clean(plain, today)
    return {"tracks": len(tracks), "titles": len(made.rows), "refused": dict(sorted(refused.items()))}


class ModelFilesError(Exception):
    """The title model's files are not the ones pinned here. reason is the code for the night's record."""

    reason = "model_files"


def _blob_id(path: Path) -> str:
    data = path.read_bytes()
    return hashlib.sha1(b"blob %d\0" % len(data) + data).hexdigest()


def _sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(1 << 20), b""):
            digest.update(chunk)
    return digest.hexdigest()


def model_folder() -> Path:
    """The pinned revision of the title model's repository, downloaded here and checked file by file.

    fastembed itself takes the newest revision of a repository; this takes one fixed revision, so the vectors stored in
    the catalogue and a night's vectors always come from the same files. No token and no telemetry.
    """
    os.environ["HF_HUB_DISABLE_TELEMETRY"] = "1"
    try:
        from huggingface_hub import snapshot_download

        folder = Path(snapshot_download(MODEL_REPO, revision=MODEL_REVISION, allow_patterns=list(MODEL_FILES), token=False))
        if any(not (folder / name).is_file() for name in MODEL_FILES):
            raise ModelFilesError()
        if _sha256(folder / "model_optimized.onnx") != MODEL_HASHES["model_optimized.onnx"]:
            raise ModelFilesError()
        if _blob_id(folder / "tokenizer.json") != MODEL_HASHES["tokenizer.json"]:
            raise ModelFilesError()
    except ModelFilesError:
        raise
    except Exception:
        raise ModelFilesError() from None
    return folder


def revision_label() -> str:
    """The label that a list made with the installed package and the pinned model files carries as its revision."""
    return f"fastembed-{importlib.metadata.version('fastembed')}+{MODEL_REVISION[:12]}"


def fastembed_function():
    """The embedding function and the label of the model: the package version and the first 12 of the revision.

    Raises ModelFilesError when a file is missing or not the pinned one. fastembed gets the folder, so it downloads nothing.
    """
    folder = model_folder()
    from fastembed import TextEmbedding

    model = TextEmbedding(MODEL, specific_model_path=str(folder))
    return (lambda texts: list(model.embed(texts, batch_size=256))), revision_label()


def _build_all(state, today: datetime.date) -> None:
    embed, revision = fastembed_function()
    run(jamendo.client_from_environment(), embed, FirestoreStore(state, COLLECTION), range(FIRST_YEAR, today.year + 1),
        today, model=MODEL, revision=revision)


def _usable(store, today: datetime.date, revision: str) -> bool:
    """Whether the night's chooser would take the stored list: whole, made with this model and revision, not too old."""
    try:
        catalogue.load(store, today=today, model=MODEL, revision=revision)
    except catalogue.CatalogueError:
        return False
    return True


def rebuild_if_old(state, today: datetime.date, *, after_days: int = 7, build=_build_all,
                   revision: str | None = None) -> str:
    """Build the list again when its header is older than after_days, or when the chooser would refuse it (a missing part,
    another model or revision). Returns one word, never raises.

    The words are fresh, source_withdrawn, rebuilt, model_files and failed. A build that fails leaves the old list.
    """
    try:
        if "jamendo" in withdrawn.checked(Patient(state), count_needed=False).sources:
            return "source_withdrawn"
        store = Patient(FirestoreStore(state, COLLECTION))
        age = catalogue.header_age_days(store, today)
        if age is not None and age <= after_days and _usable(store, today, revision or revision_label()):
            return "fresh"
        build(state, today)
    except ModelFilesError:
        return "model_files"
    except Exception:
        return "failed"
    return "rebuilt"


def tell_owner(state, today: datetime.date, notify=owner_alert.notify, *, revision: str | None = None) -> bool:
    """After a rebuild that failed: one private notice when the list has been too old for three nights, or is one that the chooser
    refuses. One for each old list; the next night tries again when it did not go out. Never raises.

    None while Jamendo is taken down, or while that is not sure: then nobody should make a new list."""
    try:
        if "jamendo" in withdrawn.checked(state, count_needed=False).sources:
            return False
        store = FirestoreStore(state, COLLECTION)
        age = catalogue.header_age_days(store, today)
        if age is not None and age <= TELL_AFTER_DAYS and _usable(store, today, revision or revision_label()):
            return False
        of = b"no list" if age is None else str(today - datetime.timedelta(age)).encode()
        said = store.get(TOLD_KEY)
        if said == of:
            return False
        # The mark goes first, so that one which cannot be kept never means a notice every night. A night that was cut between the two
        # leaves "trying", and the next one sends once more: a notice may come twice, and is not lost.
        trying = b"trying " + of
        store.put(TOLD_KEY, of if said == trying else trying)
        sent = notify(stage="music", code="title-list-old")
        store.put(TOLD_KEY, of if sent else trying)
        return sent
    except Exception:  # the night's line has said already that the rebuild failed
        return False


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--collection", default=COLLECTION)
    parser.add_argument("--first-year", type=int, default=FIRST_YEAR)
    parser.add_argument("--accept-smaller", action="store_true",
                        help="store the new list even when it lost more than a quarter of the old one's titles")
    args = parser.parse_args(argv)
    try:
        client = jamendo.client_from_environment()
    except jamendo.JamendoError as error:
        print(error, file=sys.stderr)
        return 2
    from src.state_store import FirestoreStateStore, get_state_store

    state = get_state_store(repo_root=REPO_ROOT)
    if not isinstance(state, FirestoreStateStore):
        print("catalogue not built: the Firestore state store is needed", file=sys.stderr)
        return 2
    try:
        stop = "source_withdrawn" if "jamendo" in withdrawn.checked(Patient(state), count_needed=False).sources else ""
    except withdrawn.Unsure as error:
        stop = error.reason
    if stop:  # nothing is asked of Jamendo while it is taken down, or while that is not sure
        print(f"catalogue not built: {stop}", file=sys.stderr)
        return 1
    today = datetime.date.today()
    try:
        embed, revision = fastembed_function()
    except ModelFilesError:
        print("catalogue not built: the model files are not the pinned ones", file=sys.stderr)
        return 1
    try:
        summary = run(
            client, embed, FirestoreStore(state, args.collection), range(args.first_year, today.year + 1), today,
            model=MODEL, revision=revision, accept_smaller=args.accept_smaller,
        )
    except jamendo.JamendoError as error:
        print(f"catalogue not built: {error}", file=sys.stderr)
        return 1
    except (OSError, HTTPException) as error:
        print(f"catalogue not built: the store did not answer ({getattr(error, 'code', type(error).__name__)})", file=sys.stderr)
        return 1
    refused = " ".join(f"{why}={count}" for why, count in summary["refused"].items())
    print(f"catalogue built: {summary['titles']} titles from {summary['tracks']} tracks; left out: {refused or 'none'}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
