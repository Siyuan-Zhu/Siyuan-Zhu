import re
from pathlib import Path

from src.sound import listen_page

ASSETS = Path(listen_page.__file__).parent / "assets"


def _code(text):
    return [line for line in text.splitlines() if not re.match(r"\s*//", line)]


def test_the_scripts_go_out_without_their_comment_lines_and_with_every_other_line(tmp_path):
    files = listen_page._publish_assets(tmp_path, ASSETS, drawn=True)
    for name in ("bar.js", "drawn.js", "engraving.js", "picture.js"):
        shipped = (tmp_path / files[name][1:]).read_text("utf-8")
        assert not any(re.match(r"\s*//", line) for line in shipped.splitlines()), name
        assert shipped.splitlines() == _code((ASSETS / name).read_text("utf-8")), name


def test_the_scripts_go_out_at_least_2_kB_lighter_than_their_source(tmp_path):
    files = listen_page._publish_assets(tmp_path, ASSETS, drawn=True)
    shipped = sum((tmp_path / files[name][1:]).stat().st_size for name in ("bar.js", "drawn.js", "engraving.js", "picture.js"))
    source = sum((ASSETS / name).stat().st_size for name in ("bar.js", "drawn.js", "engraving.js", "picture.js"))
    assert source - shipped >= 2000
