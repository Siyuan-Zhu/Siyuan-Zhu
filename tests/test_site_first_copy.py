"""The first kept copy of the site, read from a live site that is a real build of ours. No network."""
import re

import pytest

from src.site_publish import first_copy, nightly
from src.site_publish.listening_page import SITE, Answer
from src.sound.listen_page import ASSETS, build_site
from tests.test_drawn_page import DATE as NIGHT, drawn
from tests.test_listen_page import night, plates  # noqa: F401

OTHER, NEVER = "2030-02-04", "2030-02-05"
HIDDEN = "0123456789abcdef0123456789abcdef"


@pytest.fixture
def live(tmp_path, plates):  # noqa: F811
    """A site with a drawn night and a photograph night, and what its host answers."""
    out = tmp_path / "live"
    build_site([night(), night("S1_FRAME", OTHER)], plates, out, templates={NIGHT: drawn(night())})
    assert "data-drawing" in (out / NIGHT / "index.html").read_text("utf-8")
    files = nightly.files(out)
    policy = re.search(r'Content-Security-Policy "([^"]+)"', files[".htaccess"].decode())[1]

    def fetch(address, headers, limit):
        path = address.removeprefix(SITE + "/")
        path = path + "index.html" if path.endswith("/") or not path else path
        if path in nightly.served(files):
            return Answer(200, {"content-security-policy": policy}, files[path])
        return Answer(302 if path.endswith("index.html") else 404, {}, b"")
    return files, fetch


def test_the_copy_is_the_whole_site_as_it_was_built(live, tmp_path):
    files, fetch = live
    assert first_copy.read(tmp_path / "copy", ASSETS, [NEVER, OTHER, NIGHT], HIDDEN, fetch) == ([NIGHT, OTHER], [NEVER])
    assert nightly.files(tmp_path / "copy") == files   # .htaccess too


def test_a_hidden_page_is_copied_and_never_named(live, tmp_path):
    files, fetch = live
    files[f"{HIDDEN}/index.html"] = b'<link href="/a/night.0123456789.css">'
    with pytest.raises(nightly.Red) as stop:
        first_copy.read(tmp_path / "copy", ASSETS, [NIGHT], HIDDEN, fetch)
    assert "/a/night.0123456789.css (404)" in str(stop.value) and HIDDEN not in str(stop.value)
    files["a/night.0123456789.css"] = b""
    files[f"{HIDDEN}/index.html"] += f'<audio src="/{HIDDEN}/tone.m4a">'.encode()
    files[f"{HIDDEN}/tone.m4a"] = b"a tone"
    first_copy.read(tmp_path / "copy", ASSETS, [NIGHT], HIDDEN, fetch)
    assert (tmp_path / "copy" / HIDDEN / "tone.m4a").read_bytes() == b"a tone"


@pytest.mark.parametrize("path", ["index.html", f"{NIGHT}/index.html", "LICENCES.txt"])
def test_an_unsure_answer_makes_no_copy(live, tmp_path, path):
    """A night that is there and did not answer would be gone from the site with the next upload."""
    _, fetch = live
    address = f"{SITE}/{path.removesuffix('index.html')}"
    busy = lambda asked, *rest: Answer(503, {}, b"") if asked == address else fetch(asked, *rest)
    with pytest.raises(nightly.Red, match="503"):
        first_copy.read(tmp_path / "copy", ASSETS, [NIGHT, OTHER], "", busy)
    assert not (tmp_path / "copy").exists()


def test_a_front_page_without_our_policy_is_not_copied(live, tmp_path):
    _, fetch = live
    bare = lambda *asked: Answer(fetch(*asked).status, {}, fetch(*asked).body)
    with pytest.raises(nightly.Red, match="policy"):
        first_copy.read(tmp_path / "copy", ASSETS, [NIGHT], "", bare)
