#!/usr/bin/env python3
"""Build the music catalogue and store it, replacing the set before it.

Lists Jamendo's instrumental tracks year by year (about 170 requests, one a second), keeps the
ones we may offer, embeds their titles on this machine and writes the set to the private
Firestore collection. The client id is read from JAMENDO_CLIENT_ID and is never printed.
Needs the fastembed package, which only this script and the nightly chooser import. It reaches Firestore through
the state store, so the job needs the same sign-in as the edition.
"""

from __future__ import annotations

import argparse
import datetime
import hashlib
import importlib.metadata
import os
from pathlib import Path
import sys

REPO_ROOT = Path(__file__).resolve().parents[1]
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

from src.sound import catalogue, jamendo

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


def run(client, embed, store, years, today: datetime.date, *, model: str, revision: str, accept_smaller: bool = False) -> dict:
    """List, filter, embed and store. Nothing is written unless the whole listing succeeded.

    accept_smaller also takes a list under half the size of the old one.
    """
    tracks = collect(client, years)
    if not tracks:
        raise jamendo.JamendoError("no tracks were listed")
    made = catalogue.build(tracks, embed, model=model, revision=revision)
    before = catalogue.stored_count(store)
    if before and len(made.rows) * 2 < before and not (accept_smaller and made.rows):
        # A listing in which most years came back empty is not a new list: the old one stays.
        raise jamendo.JamendoError(f"the new list holds {len(made.rows)} titles and the old one {before}; "
                                   "--accept-smaller takes it all the same")
    catalogue.save(store, made, today)
    return {"tracks": len(tracks), "titles": len(made.rows)}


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


class FirestoreStore:
    """The store of src.sound.catalogue on one collection of the edition's own Firestore store.

    It uses that store's client, project, database and collection prefix, so it signs in the way the edition does
    (workload identity in a job) and opens no client of its own. Any other store is refused.
    """

    def __init__(self, state_store, collection: str):
        from src.state_store import FirestoreStateStore

        if not isinstance(state_store, FirestoreStateStore):
            raise TypeError("the catalogue is kept only in the Firestore state store")
        self._state = state_store
        self._name = collection

    def _collection(self):
        return self._state._get_client().collection(self._state._col(self._name))

    def put(self, key: str, data: bytes) -> None:
        self._collection().document(key).set({"data": data})

    def get(self, key: str) -> bytes | None:
        snapshot = self._collection().document(key).get()
        return snapshot.to_dict()["data"] if snapshot.exists else None

    def delete(self, key: str) -> None:
        self._collection().document(key).delete()

    def keys(self) -> list[str]:
        return [snapshot.id for snapshot in self._collection().stream()]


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
        if state.load_run_record("withdrawn:all-jamendo") is not None:
            return "source_withdrawn"
        store = FirestoreStore(state, COLLECTION)
        age = catalogue.header_age_days(store, today)
        if age is not None and age <= after_days and _usable(store, today, revision or revision_label()):
            return "fresh"
        build(state, today)
    except ModelFilesError:
        return "model_files"
    except Exception:
        return "failed"
    return "rebuilt"


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--collection", default=COLLECTION)
    parser.add_argument("--first-year", type=int, default=FIRST_YEAR)
    parser.add_argument("--accept-smaller", action="store_true",
                        help="store the new list even when it holds under half the titles of the old one")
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
    if state.load_run_record("withdrawn:all-jamendo") is not None:
        # The record is written by the take-down tool; nothing is asked of Jamendo while it stands.
        print("catalogue not built: source_withdrawn", file=sys.stderr)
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
    print(f"catalogue built: {summary['titles']} titles from {summary['tracks']} tracks")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
