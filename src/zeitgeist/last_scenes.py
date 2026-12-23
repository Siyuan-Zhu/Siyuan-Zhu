"""The Director hears which scenes the last seven nights asked for, so that tonight's photograph is another one.

It has always heard the words of the last thirty days and never the scenes, so it could not know that it asked for
the same picture again. The scenes come from the private run records, and only with the switch on.
"""

from __future__ import annotations

import json
from datetime import date, timedelta
from typing import Any, Dict, List, Mapping, Sequence, Tuple

from . import own_group, run_record

SWITCH = "ZEITGEIST_LAST_SCENES"
NIGHTS = 7
MAX_CHARS = 200
READ_SECONDS = 10.0
KEYS = "\nReturn JSON with keys: "
INTRO = "These scenes were asked for on the last nights, newest first:\n"
ASK = (
    "For visual_anchor, unsplash_queries and imagen_commission_prompt find another place, another source of light "
    "and another thing, unless tonight's word can't be shown without one of them.\n"
)


def tell(prompt: str, scenes: Sequence[str]) -> str:
    """The request with the scenes before its line of keys. Without scenes or without that line it stays as it is."""
    before, keys, after = prompt.rpartition(KEYS)
    if not scenes or not keys:
        return prompt
    told = "".join(f"- {json.dumps(scene, ensure_ascii=False)}\n" for scene in scenes)
    return f"{before}\n{INTRO}{told}{ASK}{KEYS[1:]}{after}"


def told(request: str) -> List[str]:
    """The scenes an archived request names, or none."""
    _, intro, rest = request.rpartition("\n" + INTRO)
    lines, ask, _ = rest.partition(ASK)
    return [json.loads(line[2:]) for line in lines.split("\n")[:-1]] if intro and ask else []


def read(store: Any, date_iso: str) -> List[str]:
    """The scene of each of the last seven nights, newest first. Of several runs on a night only the last counts."""
    night = date.fromisoformat(date_iso[:10])
    days = [(night - timedelta(days=back)).isoformat() for back in range(1, NIGHTS + 1)]
    last: Dict[str, Any] = {}
    for record in store.load_run_records(kind="daily_run", limit=run_record.PRUNE_LOAD_LIMIT):  # newest first
        if isinstance(record, Mapping) and isinstance(record.get("date"), str):
            last.setdefault(record["date"], record.get("visual_anchor"))
    scenes = [" ".join(last[day].split())[:MAX_CHARS] for day in days if isinstance(last.get(day), str)]
    return [scene for scene in scenes if scene]


def tonight(store: Any, date_iso: str, seconds: float = READ_SECONDS) -> Tuple[List[str], str]:
    """The scenes to tell tonight, and the public log's line, which holds none. Never raises: a failed read tells nothing."""
    box: Dict[str, Any] = {"error": TimeoutError()}

    def look() -> None:
        try:
            box.update(scenes=read(store, date_iso), error=None)
        except Exception as exc:
            box["error"] = exc

    own_group.run_with_budget(look, seconds, name="last-scenes-read")
    found = dict(box)  # a read that ends after its time changes nothing any more
    if found["error"] is not None:
        return [], f"last_scenes=failed error_class={type(found['error']).__name__}"
    return found["scenes"], f"last_scenes told={len(found['scenes'])}"
