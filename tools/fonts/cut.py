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
# Change this list, KEPT in tests/test_listen_fonts.py and the unicode-range rules of src/sound/assets/page.css together.
# Basic Latin, Latin-1 Supplement (it holds the middle dot), then quotes, dashes, ellipsis, primes, thin and narrow spaces, bullet.
KEPT = [(0x20, 0x7E), (0xA0, 0xFF)] + [(c, c) for c in (0x2018, 0x2019, 0x201C, 0x201D, 0x2013, 0x2014, 0x2026, 0x2032, 0x2033, 0x2009, 0x202F, 0x2022)]


def cut(source: Path, target: Path) -> None:
    from fontTools import subset

    options = subset.Options()
    options.layout_features = ["*"]
    options.hinting = False
    options.flavor = "woff2"
    options.name_IDs = ["*"]
    options.notdef_outline = True
    options.recalc_timestamp = False
    font = subset.load_font(str(source), options)
    subsetter = subset.Subsetter(options)
    subsetter.populate(unicodes=[c for low, high in KEPT for c in range(low, high + 1)])
    subsetter.subset(font)
    subset.save_font(font, str(target), options)


def main(out: Path | None = None) -> None:
    for name in NAMES:
        whole = FONTS / f"{name}-all.woff2"
        if not whole.is_file():
            sys.exit(f"whole font missing: {whole.name}")
        target = (out or FONTS) / f"{name}.woff2"
        target.parent.mkdir(parents=True, exist_ok=True)
        cut(whole, target)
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
