"""The time that one drawing takes, printed in the log of the run. Nothing here asserts a speed: the numbers are read from the log, on the runner
and on a machine at hand, to set engrave.SECONDS from what they say. The pictures are the generated ones of the other drawing tests."""
import os
import platform
import time

from src.sound import engrave
from tests.test_drawn import PAPER, SCREEN, SKY
from tests.test_engrave import encoded

REPEATS = 3


def times_of_drawings(repeats: int = REPEATS) -> list[tuple[str, float, str]]:
    """(picture, seconds, outcome) for every drawing of each picture, made as production makes it: in a child process."""
    rows = []
    for name, image in (("screen", SCREEN), ("paper", PAPER), ("sky", SKY)):
        photograph = encoded(image)
        for _ in range(repeats):
            start = time.perf_counter()
            try:
                engrave.draw_photograph(photograph)
                outcome = "drawn"
            except engrave.NoDrawing as refused:
                outcome = refused.reason
            rows.append((name, time.perf_counter() - start, outcome))
    return rows


def summary(rows: list[tuple[str, float, str]]) -> dict[str, float]:
    """The median, the 95th place (by the nearest rank) and the longest of the seconds."""
    seconds = sorted(each[1] for each in rows)
    return {"p50": seconds[(len(seconds) - 1) // 2], "p95": seconds[min(len(seconds) - 1, int(0.95 * len(seconds)))], "max": seconds[-1]}


def test_the_summary_reads_the_places_of_the_seconds():
    rows = [("a", float(each), "drawn") for each in range(1, 21)]
    assert summary(rows) == {"p50": 10.0, "p95": 20.0, "max": 20.0}


def test_the_times_of_the_drawings_are_printed_for_the_log(capsys):
    rows = times_of_drawings()
    said = summary(rows)
    lines = [f"timing: {name} {seconds:.2f} s ({outcome})" for name, seconds, outcome in rows]
    lines.append(f"timing: {len(rows)} drawings, p50 {said['p50']:.2f} s, p95 {said['p95']:.2f} s, max {said['max']:.2f} s ({platform.system()}, {os.cpu_count()} cpus)")
    with capsys.disabled():
        print("\n" + "\n".join(lines), flush=True)
    if summary_file := os.environ.get("GITHUB_STEP_SUMMARY"):
        with open(summary_file, "a", encoding="utf-8") as stream:
            stream.write("\n".join(lines[-1:]) + "\n")
    assert len(rows) == 3 * REPEATS
