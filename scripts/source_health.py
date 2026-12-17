#!/usr/bin/env python3
"""List every feed and chosen account that is not healthy, and for how many nights.

Run on the owner's machine only: it prints account names. It reads the private log and never writes.
"""
from __future__ import annotations

import os
import sys
from pathlib import Path
from typing import Any, List, Mapping

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from src.state_store import get_state_store
from src.zeitgeist.intake import LOG_DOCUMENT
from src.zeitgeist.source_health import nights_failing


def lines(nights: Mapping[str, Mapping[str, Any]]) -> List[str]:
    if not nights:
        return ["No night is in the private log."]
    date = max(nights)
    night = nights[date]
    if "feeds" not in night:
        return [f"{date}: the feeds were not checked. Is ZEITGEIST_SOURCE_HEALTH on?"]
    out = [f"{date}: {len(night['feeds'])} feeds are not healthy"]
    for name, why in sorted(night["feeds"].items()):
        count = nights_failing(nights, "feeds", name)
        out.append(f"  {name}: {why}" + (f", {count} nights in a row" if count else ""))
    accounts = night.get("accounts") or {}
    failing = {name: nights_failing(nights, "accounts", name) for name in accounts}
    failing = {name: count for name, count in failing.items() if count}
    out.append(f"{len(failing)} of {len(accounts)} chosen accounts are failing, "
               f"{len(night.get('silent') or ())} have posted nothing for a long time")
    out += [f"  {name}: failed on the last {count} nights it was read" for name, count in sorted(failing.items())]
    out += [f"  {name}: silent" for name in night.get("silent") or ()]
    return out


def main() -> int:
    if os.environ.get("GITHUB_ACTIONS"):
        print("Refused: the job log is public")
        return 2
    store = get_state_store(repo_root=ROOT, backend="firestore")
    print("\n".join(lines((store.load_calibration(LOG_DOCUMENT) or {}).get("nights") or {})))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
