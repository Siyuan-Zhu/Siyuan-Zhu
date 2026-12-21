"""Cut the listening page's fonts once to the characters our pages can show.

The whole font is <name>-all.woff2 and the cut is <name>.woff2. page.css loads the cut, and the whole font only for a rare character.
Marcellus is not cut: its licence reserves the name, and a cut copy may not keep it.

Run it on a machine that has fonttools and brotli (CI does; see .github/workflows/ci.yml):
    python tools/fonts/cut.py [OUT_DIR]
    python tools/fonts/cut.py --check OUT_DIR
Without OUT_DIR the cut files are written beside the whole ones. CI writes them to a folder, then --check compares that folder with the committed files.
"""
import sys
from pathlib import Path

FONTS = Path(__file__).resolve().parent.parent.parent / "src" / "sound" / "assets" / "fonts"
NAMES = ("corm", "corm-italic", "darker", "instr", "instr-italic", "caslon", "gloock")
# One fixed set, the same file every night: Basic Latin, Latin-1 Supplement (it holds the middle dot), Latin Extended-A, General Punctuation
# (quotes, dashes, primes, spaces, ellipsis, bullet). page.css loads the cut for these and the whole font for any other character:
# change its unicode-range rules with this list (tests/test_listen_fonts.py checks both).
KEPT = [(0x20, 0x7E), (0xA0, 0x17F), (0x2000, 0x206F)]
# These fonts draw some Extended-A letters, such as the C with a circumflex, from the letter and a combining mark, so their cut keeps the marks.
MARKED = {"darker", "instr", "instr-italic", "gloock"}
MARKS = (0x300, 0x36F)


def kept(name: str) -> list[tuple[int, int]]:
    return sorted([*KEPT, MARKS] if name in MARKED else KEPT)


def cut(source: Path, target: Path, ranges: list[tuple[int, int]]) -> None:
    from fontTools import subset

    options = subset.Options()
    options.layout_features = ["*"]
    options.hinting = True  # Windows draws with the TrueType hints
    options.flavor = "woff2"
    options.name_IDs = ["*"]
    options.notdef_outline = True
    options.recalc_timestamp = False
    font = subset.load_font(str(source), options)
    subsetter = subset.Subsetter(options)
    subsetter.populate(unicodes=[c for low, high in ranges for c in range(low, high + 1)])
    subsetter.subset(font)
    subset.save_font(font, str(target), options)


def main(out: Path | None = None) -> None:
    for name in NAMES:
        whole = FONTS / f"{name}-all.woff2"
        if not whole.is_file():
            sys.exit(f"whole font missing: {whole.name}")
        target = (out or FONTS) / f"{name}.woff2"
        target.parent.mkdir(parents=True, exist_ok=True)
        cut(whole, target, kept(name))
        print(f"{name}: {whole.stat().st_size} -> {target.stat().st_size}")


def check(out: Path) -> int:
    def same(name: str) -> bool:
        fresh, kept = out / f"{name}.woff2", FONTS / f"{name}.woff2"
        return fresh.is_file() and kept.is_file() and fresh.read_bytes() == kept.read_bytes()

    wrong = [name for name in NAMES if not same(name)]
    for name in wrong:
        print(f"{name}.woff2 is missing, here or in the fresh cut, or differs from it")
    if wrong:
        print("To fix it: download the fonts-cut artifact of this run and copy its files over src/sound/assets/fonts.")
    return 1 if wrong else 0


if __name__ == "__main__":
    if sys.argv[1:2] == ["--check"]:
        if len(sys.argv) != 3:
            print("usage: python tools/fonts/cut.py --check OUT_DIR", file=sys.stderr)
            sys.exit(2)
        sys.exit(check(Path(sys.argv[2])))
    main(Path(sys.argv[1]) if len(sys.argv) > 1 else None)
