"""The record that an edition's page is live: written only when the public site itself shows this edition."""
import hashlib
import json

import pytest

from src.sound import live
from src.sound.listen_page import SITE, Answer, build_site
from src.zeitgeist import soundtrack
from tests.listen_records import PUBLICATION, night
from tests.test_listen_page import served

DAY, BEFORE = "2030-02-03", "2030-02-02"


def put(path, content):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(soundtrack.public_json(content))


@pytest.fixture
def world(tmp_path):
    """The edition of DAY in a checkout, and the built site with that night and the one before."""
    records, plates = [], tmp_path / "plates"
    plates.mkdir()
    for day in (DAY, BEFORE):
        record = night(date=day)
        for name, ending in (("light", ""), ("dark", "-dark")):
            raw = f"{day} {name}".encode()
            (plates / f"{day}{ending}.webp").write_bytes(raw)
            record["plates"][name] = hashlib.sha256(raw).hexdigest()
        records.append(record)
    build_site(records, plates, tmp_path / "site")
    root = tmp_path / "checkout"
    put(root / "assets/pulse_manifest.json", {"date": DAY, "publication_id": PUBLICATION})
    put(root / f"data/listen/{DAY}.json", records[0])
    return root, tmp_path / "site", records[0]


def run(world, capsys, **answers):
    root, site, _ = world
    code = live.main(["--repo-root", str(root)], fetch=served(site, **answers))
    return code, capsys.readouterr()


def test_the_record_names_the_edition_that_the_site_shows_and_the_readme_then_has_an_address(world, capsys):
    root = world[0]
    assert soundtrack.live_page(root, DAY, PUBLICATION) is None
    assert run(world, capsys)[0] == 0
    assert json.loads((root / soundtrack.LIVE_PATH).read_text()) == soundtrack.live_record(DAY, PUBLICATION)
    assert soundtrack.live_page(root, DAY, PUBLICATION) == SITE + "/"


def test_one_lost_request_refuses_nothing(world, capsys):
    root, site, _ = world
    real, lost = served(site), []

    def fetch(method, address, headers):
        if address not in lost:
            lost.append(address)
            return Answer(0)
        return real(method, address, headers)

    assert live.main(["--repo-root", str(root)], fetch=fetch) == 0
    assert lost == [f"{SITE}/{DAY}/", f"{SITE}/", f"{SITE}/{DAY}/plate-dark.webp", f"{SITE}/{DAY}/plate.webp"]


def front_of_yesterday(world):
    return {SITE + "/": Answer(200, {}, (world[1] / BEFORE / "index.html").read_bytes())}


def redirect(world):
    return {f"{SITE}/{DAY}/": Answer(302, {"location": "/"})}


def redirect_of_the_front(world):
    return {SITE + "/": Answer(301, {"location": "https://example.com/"})}


def no_answer(world):
    return {SITE + "/": Answer(0)}


def another_word(world):
    page = (world[1] / "index.html").read_bytes().replace(b"Lantern", b"Harbour")
    return {SITE + "/": Answer(200, {}, page)}


def another_plate(world):
    return {f"{SITE}/{DAY}/plate.webp": Answer(200, {}, b"the plate before it was drawn again")}


def an_older_front_of_the_day(world):
    page = (world[1] / "index.html").read_bytes().replace(b"whoever comes late", b"whoever came early")
    return {SITE + "/": Answer(200, {}, page)}


@pytest.mark.parametrize("answers, said", [
    (front_of_yesterday, "/: the page is not the one of this edition"),
    (redirect, f"/{DAY}/: the page answers 302"),
    (redirect_of_the_front, "/: the page answers 301"),
    (no_answer, "/: the page answers 0"),
    (another_word, "/: the page is not the one of this edition"),
    (another_plate, f"/{DAY}/plate.webp: the plate is not the one of this edition"),
    (an_older_front_of_the_day, "/: the page is not the one of this edition"),
], ids=lambda value: getattr(value, "__name__", ""))
def test_nothing_is_written_when_the_site_does_not_show_this_edition(world, capsys, answers, said):
    root = world[0]
    code, out = run(world, capsys, **answers(world))
    assert code == 1 and f"not live: {said}\n" in out.err and not (root / soundtrack.LIVE_PATH).exists()


def test_an_edition_without_its_own_record_is_refused_before_any_request(world, capsys):
    root, _, record = world

    def never(*_):
        raise AssertionError("asked the site")

    put(root / f"data/listen/{DAY}.json", {**record, "publication_id": "f" * 20})
    assert live.main(["--repo-root", str(root)], fetch=never) == 1
    (root / f"data/listen/{DAY}.json").unlink()
    assert live.main(["--repo-root", str(root)], fetch=never) == 1
    assert capsys.readouterr().err.count("not live: this checkout has no listening record of this edition\n") == 2
    assert not (root / soundtrack.LIVE_PATH).exists()
