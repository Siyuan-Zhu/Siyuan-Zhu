"""No record in the database may be read without the pipeline's own credentials."""
from pathlib import Path
import re

RULES = Path(__file__).resolve().parents[1] / "firestore.rules"


def test_every_read_needs_the_pipeline():
    rules = re.sub(r"//.*", "", RULES.read_text())
    reads = re.findall(r"allow ([\w, ]*\b(?:read|get|list)\b[\w, ]*)(:\s*if\s+([^;]*))?;", rules)
    assert len(reads) >= 6
    for kinds, _, condition in reads:
        allowed = condition.strip() == "false" or re.match(r"isPipelineAdmin\(\)(\s*&&|$)", condition.strip())
        assert allowed and "||" not in condition, f"allow {kinds}: if {condition}"
