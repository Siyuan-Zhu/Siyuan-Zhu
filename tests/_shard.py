"""Split the test files into balanced CI shards: SHARD_INDEX of SHARD_TOTAL, packed by seconds per file.

shard_weights.json holds the seconds each test file took in its shard (run 50706601083, read from its log).
A file missing from it counts UNKNOWN_SECONDS. Refresh the table when one shard runs much longer than the rest.
"""

from __future__ import annotations

import json
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
WEIGHTS = json.loads(Path(__file__).with_name("shard_weights.json").read_text(encoding="utf-8"))
UNKNOWN_SECONDS = 1.0


def pack(files, total, weights=WEIGHTS):
    """Heaviest file first, each to the lightest shard (lowest index on a tie): the same split on every runner."""
    shards, loads = [[] for _ in range(total)], [0.0] * total
    for name in sorted(set(files), key=lambda name: (-weights.get(name, UNKNOWN_SECONDS), name)):
        lightest = loads.index(min(loads))
        shards[lightest].append(name)
        loads[lightest] += weights.get(name, UNKNOWN_SECONDS)
    return shards


def this_shard(environ):
    """(index, total) from the environment, or None for an ordinary run that keeps every test."""
    index, total = environ.get("SHARD_INDEX"), environ.get("SHARD_TOTAL")
    if index is None and total is None:
        return None
    if index is None or total is None or not 0 <= int(index) < int(total):
        raise pytest.UsageError(f"SHARD_INDEX={index} SHARD_TOTAL={total}: give both, with 0 <= index < total")
    return int(index), int(total)


def split(items, environ):
    """(kept, dropped) collected items: a shard keeps the items of its own files."""
    shard = this_shard(environ)
    if shard is None:
        return list(items), []
    file_of = lambda item: Path(item.path).resolve().relative_to(ROOT).as_posix()
    index, total = shard
    mine = set(pack({file_of(item) for item in items}, total)[index])
    return [item for item in items if file_of(item) in mine], [item for item in items if file_of(item) not in mine]
