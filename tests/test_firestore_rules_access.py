"""No record in the database may be read without the pipeline's own credentials."""
from pathlib import Path
import re

import pytest

RULES = Path(__file__).resolve().parents[1] / "firestore.rules"


def open_reads(text):
    """The reads that somebody without the pipeline's claim could make; every rule counts, however it is spaced."""
    rules = re.sub(r"\s+", "", re.sub(r"//.*", "", text))
    reads = [(kinds, condition) for kinds, condition in re.findall(r"allow([a-z,]+)(?::if([^;]*))?;", rules)
             if {"read", "get", "list"} & set(kinds.split(","))]
    assert len(reads) >= 6
    return [kinds for kinds, condition in reads if condition != "false"
            and (not condition.startswith("isPipelineAdmin()") or condition[17:19] not in ("", "&&") or "||" in condition)]


def body(text, name):
    return re.sub(r"\s+", "", re.search(rf"function {name}\(\) \{{(.*?)\n    \}}", text, re.S)[1])


def test_every_read_needs_the_pipeline():
    assert open_reads(RULES.read_text()) == []


def test_the_pipeline_is_known_by_its_signed_claim():
    text = RULES.read_text()
    assert body(text, "isAuthenticated") == "returnrequest.auth!=null;"
    assert body(text, "isPipelineAdmin") == "returnisAdmin();"
    assert body(text, "isAdmin").startswith("returnisAuthenticated()&&(request.auth.token.get('admin',false)==true||")
    assert "true;" not in body(text, "isAdmin").replace("==true", "")


@pytest.mark.parametrize("opened", ["allow read: if(true);", "allow\tread: if true;", "allow get;",
                                    "allow list: if isPipelineAdmin() || true;", "allow read, write: if request.auth != null;"])
def test_a_reopened_read_is_seen(opened):
    text = RULES.read_text()
    assert open_reads(text.replace("allow read: if isPipelineAdmin();", opened, 1)) != []
