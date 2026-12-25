"""Whether the night's music starts by itself: the word in one file on main. GitHub's jobs ask it, and so do Google's.

It also says whether a page looks for a piece: with the word off a page that is built, or built again, is quiet unless that night's choice says music: true.
What a night and a month may cost is in limits.py and with the owner's amount, and a choice can still be started by hand.
As a program it tells the workflow, with the machine's own Python and no package.
"""
import os
from pathlib import Path

FILE = "config/music_by_itself.txt"


def starts(tree: Path) -> bool:
    """Only when the file holds the one word on. Anything else is off, and so is a file that is missing or can't be read."""
    try:
        return (tree / FILE).read_bytes().strip() == b"on"
    except OSError:
        return False


if __name__ == "__main__":
    with open(os.environ["GITHUB_OUTPUT"], "a", encoding="utf-8") as out:
        out.write(f"starts={'on' * starts(Path(__file__).resolve().parents[2])}\n")
