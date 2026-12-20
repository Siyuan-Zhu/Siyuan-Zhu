"""Every reason that engrave.py can give for a photograph that gets no drawing is in exactly one of the two classes of compose.py, so that a
new reason without a class fails here and not in the night's build."""
import ast
from pathlib import Path

from src.sound import compose, engrave

# NoDrawing is also made from these two names: breaks_marks gives a reason (its returns are read below), and a child's answer is checked against REASONS.
FROM_ELSEWHERE = {"reason", "header['reason']"}


def read_reasons():
    """The reasons that engrave.py's source can raise: the first argument of each NoDrawing(...) that is a string, the strings that breaks_marks
    returns, and the arguments that are not strings (each must be one of FROM_ELSEWHERE)."""
    tree = ast.parse(Path(engrave.__file__).read_text("utf-8"))
    given, unread = set(), []
    for node in ast.walk(tree):
        if isinstance(node, ast.Call) and ast.unparse(node.func).split(".")[-1] == "NoDrawing":
            first = node.args[0] if node.args else None
            if isinstance(first, ast.Constant) and isinstance(first.value, str):
                given.add(first.value)
            elif first is None or ast.unparse(first) not in FROM_ELSEWHERE:
                unread.append(ast.unparse(node))  # a keyword reason, a starred one, or one that is read from somewhere else
        if isinstance(node, ast.FunctionDef) and node.name == "breaks_marks":
            for each in ast.walk(node):
                if isinstance(each, ast.Return) and not (isinstance(each.value, ast.Constant) and each.value.value is None):
                    if isinstance(each.value, ast.Constant) and isinstance(each.value.value, str):
                        given.add(each.value.value)
                    else:
                        unread.append(ast.unparse(each))
    return given, unread


def test_the_scan_cannot_be_walked_round():
    """A reason that the scan cannot read is an unread one, which fails the scan, and never a reason that is silently left out."""
    tree = ast.parse("def breaks_marks(d, s):\n    return 'a' if s else None\nraise NoDrawing(reason='b')\nraise engrave.NoDrawing(name)\n")
    unread = []
    for node in ast.walk(tree):
        if isinstance(node, ast.Call):
            unread.append(ast.unparse(node.func).split(".")[-1])
    assert unread == ["NoDrawing", "NoDrawing"]


def test_the_scan_finds_the_reasons_that_it_should():
    given, unread = read_reasons()
    assert {"damaged", "not_a_picture", "too_slow", "child_died", "too_much_memory", "ink_too_dark"} <= given
    assert unread == [], "a NoDrawing is made with a reason that this scan cannot read"


def test_every_reason_that_engrave_can_give_is_in_exactly_one_class():
    given, _ = read_reasons()
    for reason in sorted(given | set(engrave.REASONS)):
        assert (reason in compose.DRAWING_FAILED) + (reason in compose.PHOTOGRAPH_BROKEN) == 1, f"{reason} is in no class or in both"


def test_the_classes_name_no_reason_that_engrave_cannot_give():
    given, _ = read_reasons()
    assert compose.DRAWING_FAILED | compose.PHOTOGRAPH_BROKEN == given | set(engrave.REASONS)
    assert not compose.DRAWING_FAILED & compose.PHOTOGRAPH_BROKEN


def test_engrave_lists_every_reason_that_it_raises():
    given, _ = read_reasons()
    assert given <= set(engrave.REASONS)


def test_the_photograph_that_is_broken_is_the_file_and_not_the_drawing():
    assert compose.PHOTOGRAPH_BROKEN == {"damaged", "not_a_picture"}
    assert {"too_slow", "too_much_memory", "child_died", "too_large", "file_too_big", "drawing_too_big"} <= compose.DRAWING_FAILED


def test_the_old_name_still_names_the_drawing_failures():
    assert compose.PICTURE_SAYS_NO == compose.DRAWING_FAILED
