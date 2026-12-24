"""The public code says what holds and why. It doesn't say who asked for it, when, or in which words."""
from pathlib import Path
import re

import pytest

from src.editorial_typography import OPENING_NAME

ROOT = Path(__file__).resolve().parents[1]
FOLDERS = ("src/site_publish", "src/sound", "tests", "scripts", "tools", ".github")
KINDS = {".py", ".js", ".mjs", ".css", ".toml", ".yml", ".yaml", ".sh", ".md", ".html", ".txt", ""}
MONTH = r"(?:jan(?:uary)?|feb(?:ruary)?|mar(?:ch)?|apr(?:il)?|may|june?|july?|aug(?:ust)?|sept?(?:ember)?|oct(?:ober)?|nov(?:ember)?|dec(?:ember)?)"
WHEN = rf"(?:\b20\d\d\b|\b\d{{1,2}} {MONTH}\b|\b{MONTH} \d{{1,2}}\b)"
SAID = r"(?:said|asked|asks|wants|wanted|likes|liked|chose|chooses|decided|prefers|approved|turned down|hid)\b"
NAME = OPENING_NAME.split()[-1]     # as the profile's greeting has it
OWNER = r"""(?<!["'=-])\bowner(?:['’]s)?\b(?!["'=-])"""     # the person, not a field of that name
REMARK = re.compile(rf"{OWNER}[^\n]{{0,40}}{WHEN}|{WHEN}[^\n]{{0,40}}{OWNER}|\bowner {SAID}|\b(?:asked for|approved|chosen|decided) by the owner\b|\bdecision of the (?:owner|lead)\b|\bowner(?:'?s)? (?:own )?(?:pick|ruling|word|words|wish|taste|decisions?|spending decision)\b|\bowner: ?[\"“]|\bowner-ordered\b|\b{NAME}\b", re.I)


def remarks(text: str) -> list[int]:
    return [number for number, line in enumerate(text.splitlines(), 1) if REMARK.search(line)]


def test_no_public_file_repeats_a_remark_of_the_owner():
    found = []
    for folder in FOLDERS:
        for path in sorted((ROOT / folder).rglob("*")):
            if path.is_file() and path.suffix in KINDS and "__pycache__" not in path.parts and path != Path(__file__).resolve():
                found += [f"{path.relative_to(ROOT)}:{number}" for number in remarks(path.read_text("utf-8", "ignore"))]
    assert not found


@pytest.mark.parametrize("line, refused", [
    ("# The owner, 3 May 2030: the bar is wider.", True), ("/* wider (the owner, 3 May) */", True), ("# 2030-05-03, by the owner's word", True),
    ("# the size that the owner chose", True), ("# the owner's pick", True), ("# the owner's own pick", True), ("# an owner-ordered change", True), ("# the owner's request, 3 May 2030", True), ("# approved by the owner", True), ("# no fault (decision of the lead, 3 May)", True), (f"# wider ({NAME}, 3 May)", True), ('// owner: "wider"', True),
    ("# readable by the owner only", False), ("# a job in the owner's Google Cloud project", False), ("# until the owner has looked at it", False), ("# readable by the owner, mark 24", False), ("# on May 3 the bar was too narrow", False),
    ('claim(edition="2030-05-03", owner=owner)', False), ('undo("2030-05-03", by="the owner")', False)])
def test_what_counts_as_such_a_remark(line, refused):
    assert bool(remarks(line)) is refused
