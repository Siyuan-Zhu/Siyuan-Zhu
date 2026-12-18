#!/usr/bin/env python3
"""Build the music catalogue and store it, replacing the set before it.

Lists Jamendo's instrumental tracks year by year (about 170 requests, one a second), keeps the
ones we may offer, embeds their titles on this machine and writes the set to the private
Firestore collection. The client id is read from JAMENDO_CLIENT_ID and is never printed.
Needs the fastembed package, which only this script imports.
"""

from __future__ import annotations

import argparse
import datetime
import importlib.metadata
from pathlib import Path
import sys

REPO_ROOT = Path(__file__).resolve().parents[1]
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

from src.sound import catalogue, jamendo

MODEL = "BAAI/bge-small-en-v1.5"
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


def run(client, embed, store, years, today: datetime.date, *, model: str, revision: str) -> dict:
    """List, filter, embed and store. Nothing is written unless the whole listing succeeded."""
    tracks = collect(client, years)
    if not tracks:
        raise jamendo.JamendoError("no tracks were listed")
    made = catalogue.build(tracks, embed, model=model, revision=revision)
    catalogue.save(store, made, today)
    return {"tracks": len(tracks), "titles": len(made.rows)}


def fastembed_function():
    """The embedding function and the revision label of the installed package."""
    from fastembed import TextEmbedding

    model = TextEmbedding(MODEL)
    return (lambda texts: list(model.embed(texts, batch_size=256))), f"fastembed-{importlib.metadata.version('fastembed')}"


class FirestoreStore:
    """The store of src.sound.catalogue on one Firestore collection."""

    def __init__(self, collection: str):
        from google.cloud import firestore

        self._collection = firestore.Client().collection(collection)

    def put(self, key: str, data: bytes) -> None:
        self._collection.document(key).set({"data": data})

    def get(self, key: str) -> bytes | None:
        snapshot = self._collection.document(key).get()
        return snapshot.to_dict()["data"] if snapshot.exists else None

    def delete(self, key: str) -> None:
        self._collection.document(key).delete()


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--collection", default=COLLECTION)
    parser.add_argument("--first-year", type=int, default=FIRST_YEAR)
    args = parser.parse_args(argv)
    try:
        client = jamendo.client_from_environment()
    except jamendo.JamendoError as error:
        print(error, file=sys.stderr)
        return 2
    today = datetime.date.today()
    embed, revision = fastembed_function()
    try:
        summary = run(
            client, embed, FirestoreStore(args.collection), range(args.first_year, today.year + 1), today,
            model=MODEL, revision=revision,
        )
    except jamendo.JamendoError as error:
        print(f"catalogue not built: {error}", file=sys.stderr)
        return 1
    print(f"catalogue built: {summary['titles']} titles from {summary['tracks']} tracks")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
