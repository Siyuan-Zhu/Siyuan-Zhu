#!/usr/bin/env python3
"""Owner-run change of one month of the spend ledger between its two stored forms (src/spend/ledger_fold.py).

Without --apply it only reads: it says how much room each form takes and prints the hash of the plan. With --apply and that hash it
keeps a whole copy of the month in the collection spend_archive, reads the copy back, and then changes the form in one write that
fails if anybody has written to the month since the plan. No paid call may run meanwhile, because each one writes to the month.
It never writes a second time by itself: with no answer it reads once more and says which form stands. If that read fails too, it
says "not_known"; the plan may then be run again, because it only reads. The write is refused when the month's ledger is no longer
the one in the plan; a write that left the ledger as it was does not stop it.

A form is only taken when the month keeps room for about 100 more holds, in bytes and in index entries. Before --apply, every code
that runs paid calls (main, and any branch a workflow runs from) must already read the folded form: older code refuses a folded
month, so its paid calls stop. The plan, the copy and the write all use the database of TARGET; another FIRESTORE_DATABASE_ID stops.

  python scripts/fold_spend_ledger.py 2026-12                              plan to fold
  python scripts/fold_spend_ledger.py 2026-12 --apply --plan <hash>        fold
  python scripts/fold_spend_ledger.py 2026-12 --unfold                     plan to go back; with --apply --plan <hash>, go back

Going back works only while the plain form fits into one document. Nothing private is printed.
"""
import argparse
import hashlib
import json
from pathlib import Path
import re
import sys
import zlib

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import os

from src.spend import ledger_fold
from src.state_store import _FirestoreRestClient
from src.zeitgeist.automatic_spend import TARGET, digest
from src.zeitgeist.spend_guard import FirestoreLedger, SpendBlocked

ARCHIVE = "spend_archive"
REASONS = {"no_such_month", "copy_differs", "plan_differs", "database_differs"}


def _read(client, month):
    """The month as it is stored, its plain form and when it was last written."""
    snapshot = client.get_document(TARGET["collection"], month)
    if not snapshot.exists:
        raise RuntimeError("no_such_month")
    stored = snapshot.to_dict()
    return stored, ledger_fold.unfold(stored), snapshot.update_time


def _archived(client, month, plain):
    """Keep the whole month once, and return only when the copy reads back as the same ledger."""
    text = json.dumps(plain, sort_keys=True, separators=(",", ":"), allow_nan=False).encode()
    name = month + "-" + digest(plain)[:16]
    try:
        client.create_document(ARCHIVE, name, {"schema_version": 1, "month": month, "ledger_sha256": digest(plain),
                                               "sha256": hashlib.sha256(text).hexdigest(), "zlib_json": zlib.compress(text, 9)})
    except FileExistsError:
        pass  # the same month was kept before
    if json.loads(zlib.decompress(client.get_document(ARCHIVE, name).to_dict()["zlib_json"])) != plain:
        raise RuntimeError("copy_differs")


def change(client, ledger, month, *, folded, plan=None):
    """Plan, or with the hash of a plan carry it out. Returns what may be printed."""
    stored, plain, last_write = _read(client, month)
    after = ledger_fold.fold(plain) if folded else plain
    (bytes_now, entries_now), (bytes_then, entries_then) = (ledger_fold.measure(month, form, ledger_fold.EXEMPT) for form in (stored, after))
    told = {"month": month, "to": "folded" if folded else "plain", "holds": len(plain["reservations"]), "open": len(after["reservations"]) if folded else None,
            "bytes": [bytes_now, bytes_then], "index_entries": [entries_now, entries_then], "last_write": last_write,
            "plan": digest({"month": month, "folded": folded, "ledger": digest(plain)})}
    if ledger_fold.is_folded(stored) is folded:
        return {"mode": "nothing_to_do", **told}
    if (bytes_then > ledger_fold.DOCUMENT_LIMIT - ledger_fold.ROOM_BYTES
            or entries_then > ledger_fold.ENTRY_LIMIT - ledger_fold.ROOM_ENTRIES):
        return {"mode": "does_not_fit", **told}
    if plan is None:
        return {"mode": "plan", **told}
    if plan != told["plan"]:
        raise RuntimeError("plan_differs")
    _archived(client, month, plain)

    def unchanged(document):
        if document != plain:
            raise SpendBlocked("The month has changed since the plan")
    try:
        ledger.mutate(unchanged, folded=folded)
        mode = "applied"
    except SpendBlocked:
        mode = "not_confirmed"
    try:
        stands, same, _ = _read(client, month)
    except Exception:  # the write may have been made
        return {"mode": "not_known", **told}
    now_folded = ledger_fold.is_folded(stands)
    return {"mode": mode, **told, "stands": "folded" if now_folded else "plain", "same_ledger": same == plain}


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("month")
    parser.add_argument("--unfold", action="store_true", help="back to the plain form")
    parser.add_argument("--apply", action="store_true")
    parser.add_argument("--plan", help="the hash that the plan printed")
    options = parser.parse_args(argv)
    if not re.fullmatch(r"\d{4}-\d{2}", options.month) or options.apply != bool(options.plan):
        parser.error("a month YYYY-MM, and --apply together with --plan <hash>")
    try:
        if os.environ.get("FIRESTORE_DATABASE_ID", "(default)") != TARGET["database_id"]:
            raise RuntimeError("database_differs")
        report = change(_FirestoreRestClient(TARGET["project_id"], TARGET["database_id"]), FirestoreLedger(TARGET["project_id"], options.month),
                        options.month, folded=not options.unfold, plan=options.plan)
    except Exception as error:  # what the store says may be private
        report = {"mode": "stopped", "reason": str(error) if type(error) is RuntimeError and str(error) in REASONS else type(error).__name__}
    print(json.dumps(report))
    return 0 if report["mode"] in ("plan", "nothing_to_do", "applied") and report.get("same_ledger", True) else 1


if __name__ == "__main__":
    raise SystemExit(main())
