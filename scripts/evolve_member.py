#!/usr/bin/env python3
"""One member of the music-choice tournament: a method described by a genome, run on given practice evenings.

A genome is one setting of every gene in GENES; no member has code of its own. The stages:
1. Candidates: when every candidate gene equals M11's, the night's stored named titles (free). A retrieval gene that differs needs
   src/sound/retrieval.py (ranked); until it is there the run refuses with gene_not_built.
2. Echo filter: arm T's nearness, cut and set-aside (scripts/arm_title_filter.py), the cut taken once over the run's evenings at the
   gene's percentile and stored in the run record before any pick.
3. Votes: when voter, question and candidates equal M11's, the stored reader answers (free). Anything else needs fresh votes: refused
   with paid_gene without a cap, and with one it reaches fresh_votes(), the paid seam, which is not built (paid_gene_not_built).
4. Veto and selection: pure functions on the vote table (veto, select); M11's values give roles.decide exactly.

Nothing here asks any model. Records: one pick record per night (kind evo_pick) and one run record (kind evo_run), private, in the
store. The log carries numbers and fixed codes only. It runs in GitHub Actions only, or with --local-fake on an in-memory store with a
fake embedder, which refuses inside Actions.
"""
from __future__ import annotations

import argparse
import hashlib
import importlib
import json
import os
import re
import sys
from datetime import datetime, timezone
from decimal import Decimal, InvalidOperation
from pathlib import Path
from types import ModuleType
from typing import Any, Callable, Collection, Dict, List, Mapping, Optional, Sequence, Set, Tuple

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from scripts import arm_title_filter as atf
from scripts.arm_title_filter import Refused
from src.sound import roles
from src.sound.catalogue import title_key
from src.sound.measured import Reader
from src.zeitgeist import run_record

LINE = "[evolve_member] "
PICK_KIND = "evo_pick"
RUN_KIND = "evo_run"
ENV = {"member": "EVO_MEMBER", "genome": "EVO_GENOME", "dates": "EVO_DATES", "cap": "EVO_CAP"}

SOURCES = ("unsaid", "phrase", "feeling")
# Every gene and the values it may take; a value must also be of the same type (True is not 1, 2.0 is not 2).
GENES: Dict[str, Tuple[Any, ...]] = {
    "query_sources": SOURCES,
    "index_text": ("title", "title+tags"),
    "tags_fusion": (False, True),
    "mmr": ("off", 0.5, 0.7, 0.9),
    "merge": ("quota", "rrf"),
    "echo": ("off", "p90", "p75", "p50"),
    "veto": ("any_one", "majority_named_except_hurts"),
    "voter": ("flash3", "hydrogen"),
    "question": ("m11", "whole_evening", "m11_plus_adds_rank"),
    "selection": ("m11_standing", "adds_floor_then_standing", "direct_top3"),
    "listening": ("off",),
    "search_rounds": (2, 4),
}
# M11: the method as the engine runs it. Its search rounds are the engine's: measured_night asks roles.ROUNDS[0] and [1] for lines,
# then roles.ROUNDS[2] picks the ten titles.
M11: Dict[str, Any] = {
    "query_sources": ["unsaid", "phrase"], "index_text": "title", "tags_fusion": False, "mmr": "off", "merge": "quota", "echo": "off",
    "veto": "any_one", "voter": "flash3", "question": "m11", "selection": "m11_standing", "listening": "off",
    "search_rounds": len(roles.ROUNDS) - 1,
}
RETRIEVAL_GENES = ("query_sources", "index_text", "tags_fusion", "mmr", "merge")
ECHO = {"p90": 90, "p75": 75, "p50": 50}
# A title must have at least this many votes of "adds" under the adds floor.
ADDS_FLOOR = 1
# The stored votes hold no reader's direct choice, so this selection needs fresh votes.
NEEDS_DIRECT = ("direct_top3",)
CAP_MOST = Decimal("10")
MEMBER = re.compile(r"[A-Za-z0-9][A-Za-z0-9-]{0,23}", re.ASCII)
CAP = re.compile(r"\d{1,2}(\.\d{1,2})?", re.ASCII)
COMMIT = re.compile(r"[0-9a-f]{7,40}", re.ASCII)


# the genome


def _same(value: Any, allowed: Any) -> bool:
    return type(value) is type(allowed) and value == allowed


def parse_genome(raw: Any) -> Dict[str, Any]:
    """The genome, from a mapping or its JSON text, with every gene present and of a declared value, query_sources in the order of
    SOURCES. Raises Refused("genome")."""
    if isinstance(raw, str):
        try:
            raw = json.loads(raw)
        except ValueError:
            raise Refused("genome") from None
    if not isinstance(raw, Mapping) or set(raw) != set(GENES):
        raise Refused("genome")
    genome: Dict[str, Any] = {}
    for gene, allowed in GENES.items():
        value = raw[gene]
        if gene == "query_sources":
            if (not isinstance(value, list) or not value or not all(isinstance(one, str) and one in SOURCES for one in value)
                    or len(set(value)) != len(value)):
                raise Refused("genome")
            value = sorted(value, key=SOURCES.index)
        elif not any(_same(value, one) for one in allowed):
            raise Refused("genome")
        genome[gene] = value
    return genome


def genome_for(member: str, text: str) -> Dict[str, Any]:
    """The genome of a dispatch. The member m11 is a preset: an empty genome is M11's, and any other genome must equal it. Every other
    member needs its genome. Raises Refused("genome")."""
    preset = member.casefold() == "m11"
    if preset and not (text or "").strip():
        return parse_genome(M11)
    genome = parse_genome(text)
    if preset and genome != M11:
        raise Refused("genome")
    return genome


def member_name(name: Any) -> str:
    """A member's name: letters, digits and dashes, 24 at most, a letter or digit first. Raises Refused("member")."""
    if not isinstance(name, str) or not MEMBER.fullmatch(name):
        raise Refused("member")
    return name


def parse_cap(text: str) -> Optional[Decimal]:
    """The cap of a dispatch: empty for none, else an amount above 0 and at most 10, two decimals at most. Raises Refused("cap")."""
    text = (text or "").strip()
    if not text:
        return None
    if not CAP.fullmatch(text):
        raise Refused("cap")
    try:
        cap = Decimal(text)
    except InvalidOperation:
        raise Refused("cap") from None
    if not Decimal("0") < cap <= CAP_MOST:
        raise Refused("cap")
    return cap


def canonical(genome: Mapping[str, Any]) -> str:
    return json.dumps(genome, sort_keys=True, separators=(",", ":"))


def method_hash(genome: Mapping[str, Any], commit: str) -> str:
    """sha256 of the canonical genome JSON, a line break, and the commit."""
    return hashlib.sha256((canonical(genome) + "\n" + commit).encode("utf-8")).hexdigest()


# what each stage needs


def retrieval_module() -> Optional[ModuleType]:
    """src/sound/retrieval.py when it is there, else None. Imported only when a retrieval gene differs from M11's."""
    try:
        return importlib.import_module("src.sound.retrieval")
    except ImportError:
        return None


def fresh_votes(*_: Any, **__: Any) -> None:
    """The paid seam: new titles or a new voter or question need the voters asked again, through the real guard and within the cap.
    Not built."""
    raise Refused("paid_gene_not_built")


def plan(genome: Mapping[str, Any], cap: Optional[Decimal] = None) -> None:
    """Refuses, before anything is read or written, a genome that this run cannot serve from what is stored."""
    # M11 never queries by the feeling text (a paid reading), so a genome that does always has new titles and so fresh votes.
    new_titles = any(genome[gene] != M11[gene] for gene in RETRIEVAL_GENES)
    if new_titles:
        module = retrieval_module()
        if module is None or not callable(getattr(module, "ranked", None)):
            raise Refused("gene_not_built")
    fresh = (new_titles or genome["search_rounds"] != M11["search_rounds"] or genome["voter"] != M11["voter"]
             or genome["question"] != M11["question"] or genome["selection"] in NEEDS_DIRECT)
    if fresh:
        if cap is None:
            raise Refused("paid_gene")
        fresh_votes()


# the vote table


def refusal_table(record: Mapping[str, Any], count: int) -> Tuple[Dict[int, List[Tuple[str, bool]]], List[int]]:
    """From a stored night: for each place (from 0) that a reader refused, each refusal's reason and whether that reader's sheet
    counts; and for each title how many readers of its look count."""
    named, heard = atf.heard_of(record, count)
    answers = record.get("reader_answers") if isinstance(record.get("reader_answers"), dict) else {}
    refusals: Dict[int, List[Tuple[str, bool]]] = {}
    seen: Set[Tuple[str, int]] = set()  # a reader refuses a title once, its first reason, however many entries it left
    for role in (*roles.READERS, *roles.AGAIN_READERS):
        for entry in answers.get(role) or []:
            if isinstance(entry, dict) and entry.get("unfit") and isinstance(entry.get("title_number"), int):
                n = entry["title_number"] - 1
                if 0 <= n < count:
                    if (role, n) not in seen:
                        seen.add((role, n))
                        refusals.setdefault(n, []).append((str(entry["unfit"]), heard[role]))
    counted = [sum(heard[role] for role in (roles.READERS if n < named else roles.AGAIN_READERS)) for n in range(count)]
    return refusals, counted


def veto(rule: str, votes: Sequence[Sequence[roles.Vote]], refusals: Mapping[int, Sequence[Tuple[str, bool]]],
         counted: Sequence[int]) -> Tuple[List[List[roles.Vote]], Set[int]]:
    """The votes and the places that are refused, under the veto rule.

    any_one (M11): any one reader's refusal, counted or not, refuses; the votes stay as they are.
    majority_named_except_hurts: a refusal stands when more than half of the title's counted readers, and at least two, refused it
    with a named fault (roles.UNFIT); one reader's "hurts", counted or not, still refuses. A refusal that does not stand is taken out
    of the votes, so that decide() does not count it."""
    if rule == "any_one":
        return [list(row) for row in votes], set(refusals)
    if rule != "majority_named_except_hurts":
        raise ValueError("unknown veto")
    gone = {n for n, said in refusals.items()
            if any(reason == "hurts" for reason, _ in said)
            or (counted[n] >= 2 and 2 * sum(1 for reason, counts in said if counts and reason in roles.UNFIT) > counted[n])}
    kept = [[vote if vote.unfit is None or n in gone else roles.Vote(adds=vote.adds, belongs=vote.belongs) for n, vote in enumerate(row)]
            for row in votes]
    return kept, gone


def select(rule: str, votes: Sequence[Sequence[roles.Vote]], count: int, repeats: Collection[int] = (), vetoed: Collection[int] = (),
           direct: Optional[Sequence[Optional[int]]] = None) -> Tuple[List[int], List[int], List[Dict[str, int]]]:
    """decide()'s triple under the selection rule: the places that may be taken, best first; the refused places; the counts.

    m11_standing: decide() itself. adds_floor_then_standing: only the titles with at least ADDS_FLOOR votes of "adds", in decide()'s
    order; with none, nothing may be taken. direct_top3: the first three of decide()'s order by how many readers chose each directly
    (direct: one place or None per reader), ties in decide()'s order, then the rest."""
    order, refused, counts = roles.decide(votes, count, repeats, vetoed)
    if rule == "m11_standing":
        return order, refused, counts
    if rule == "adds_floor_then_standing":
        return [n for n in order if counts[n].get("votes_adds", 0) >= ADDS_FLOOR], refused, counts
    if rule == "direct_top3":
        if direct is None:
            raise ValueError("direct_top3 needs each reader's direct choice")
        top = order[:roles.FINALISTS]
        chosen = {n: sum(1 for one in direct if one == n) for n in top}
        return sorted(top, key=lambda n: (-chosen[n], top.index(n))) + order[len(top):], refused, counts
    raise ValueError("unknown selection")


# the run


def run(store: Any, made: Any, reader: Reader, days: Sequence[str], *, member: str, genome: Any, commit: str,
        cap: Optional[Decimal] = None, plays: Optional[Callable[[str], bool]] = None, run_key: Optional[str] = None) -> List[str]:
    """The member on these stored nights. Returns the lines for the log; raises Refused before any write when the genome cannot run."""
    member, genome = member_name(member), parse_genome(genome)
    plan(genome, cap)
    key = run_key or atf.make_run_key()
    found = atf.gather(store, made, reader, days)
    atf.faithful(found.cases)
    cut: Optional[float] = None
    if genome["echo"] != "off":
        every, _ = atf.measure(found, reader)
        cut = atf.cut_of(every, ECHO[genome["echo"]])
    hashed = method_hash(genome, commit)
    head = {"record_schema": 1, "member": member, "genes": genome, "method_hash": hashed, "commit": commit, "run": key}
    run_id = f"{RUN_KIND}:{member}:{key}"
    now = datetime.now(timezone.utc)
    whole = {**head, "kind": RUN_KIND, "date": now.date().isoformat(), "evenings": list(days), "cost_usd": 0, "status": "running",
             "cut": cut, "model": found.made.model, "revision": found.made.revision, "written_at": now.isoformat()}
    made_run = run_record.create_run_record(store, run_id, whole)
    if made_run is False:
        raise Refused("exists")
    if not made_run:
        raise Refused("unstored")

    def rule(votes: Sequence[Sequence[roles.Vote]], count: int, repeats: Collection[int], vetoed: Collection[int]) -> Any:
        return select(genome["selection"], votes, count, repeats, vetoed)

    def mark_failed() -> None:
        """The run record says failed; when even that cannot be written, a refusal that names the run, to be cleaned by hand."""
        whole.update(status="failed", written_at=datetime.now(timezone.utc).isoformat())
        if not run_record.write_run_record(store, run_id, whole):
            raise _left_running(run_id, key)

    try:
        counts = _pick_all(store, found, genome, head, member, key, cut, plays, rule)
    except BaseException as error:
        mark_failed()
        raise error
    aside_total, changed, fell_back, no_pick = counts
    whole.update(status="picked", written_at=datetime.now(timezone.utc).isoformat())
    if not run_record.write_run_record(store, run_id, dict(whole)):
        mark_failed()
        raise Refused("unstored")
    return [f"{LINE}faithful=ok nights={len(found.cases) - no_pick} no_pick={no_pick} again_ignored={found.again}",
            f"{LINE}method={hashed[:12]} echo={genome['echo']} cut=" + ("none" if cut is None else f"{cut:.6f}"),
            f"{LINE}set_aside={aside_total} changed={changed} fell_back={fell_back}",
            f"{LINE}cost_usd=0 status=picked"]


def _left_running(run_id: str, key: str) -> Refused:
    """unstored, naming the run whose record may still say running."""
    error = Refused("unstored")
    error.run = key
    error.args = (f"unstored: the run record {run_id} could not be marked failed and may still say running; clean it by hand",)
    return error


def _pick_all(store: Any, found: Any, genome: Mapping[str, Any], head: Mapping[str, Any], member: str, key: str, cut: Optional[float],
              plays: Optional[Callable[[str], bool]], rule: Callable[..., Any]) -> Tuple[int, int, int, int]:
    """One pick record per night; returns how many titles were set aside, picks changed, nights fell back, nights had no pick."""
    aside_total = changed = fell_back = no_pick = 0
    for case in found.cases:
        title: Optional[str] = None
        track: Optional[str] = None
        aside: List[int] = []
        kept = False
        if case["pick"] is None:
            no_pick += 1
        else:
            aside = atf.set_aside(case["near"], cut) if cut is not None else []
            refusals, counted = refusal_table(case["record"], len(case["named"]))
            votes, vetoed = veto(genome["veto"], case["votes"], refusals, counted)
            title, track, kept = atf.pick_night(case, found, aside, plays, votes=votes, vetoed=vetoed, rule=rule)
            aside_total += len(aside)
            fell_back += kept
            changed += title_key(title) != title_key(case["pick"])
        record = {**head, "kind": PICK_KIND, "day": case["day"], "date": case["day"], "title": title, "track_id": track,
                  "set_aside": len(aside), "fell_back": kept, "cut": cut, "written_at": datetime.now(timezone.utc).isoformat()}
        if not run_record.write_run_record(store, f"{PICK_KIND}:{member}:{key}:{case['day']}", record):
            raise Refused("unstored")
    return aside_total, changed, fell_back, no_pick


# the command


def main(argv: Optional[List[str]] = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--local-fake", action="store_true", help="an in-memory store and a fake embedder; refused inside GitHub Actions")
    args = parser.parse_args(argv)
    actions = os.environ.get("GITHUB_ACTIONS") == "true"
    try:
        if args.local_fake and actions:
            raise Refused("local")
        if not args.local_fake and not actions:
            raise Refused("actions")
        member = member_name(os.environ.get(ENV["member"], ""))
        genome = genome_for(member, os.environ.get(ENV["genome"], ""))
        days = atf.parse_dates(os.environ.get(ENV["dates"], ""))
        cap = parse_cap(os.environ.get(ENV["cap"], ""))
        plan(genome, cap)
        if args.local_fake:
            world = atf.fake_world()
            store, made, reader, plays, commit = world.store, world.made, world.reader, (lambda address: True), "local"
        else:
            commit = os.environ.get("GITHUB_SHA", "")
            if not COMMIT.fullmatch(commit):
                raise Refused("commit")
            store, made, reader, plays = atf._real_world()
        lines = run(store, made, reader, days, member=member, genome=genome, commit=commit, cap=cap, plays=plays)
    except Refused as refused:
        print(LINE + f"refused={refused.code}" + (f" count={refused.count}" if refused.count is not None else "")
              + (f" days={','.join(refused.days)}" if refused.days else "")
              + (f" run={refused.run}" if getattr(refused, "run", None) else ""))
        return 2
    except Exception as error:  # nothing of the error but its class goes to the log
        print(LINE + f"refused=error type={type(error).__name__}")
        return 2
    print("\n".join(lines))
    return 0


if __name__ == "__main__":
    sys.exit(main())
