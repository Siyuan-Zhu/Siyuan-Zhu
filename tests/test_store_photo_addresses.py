"""The addresses of past photographs: fakes only, no network and no store."""
import base64

import pytest

from scripts import store_photo_addresses as script

MARK = base64.urlsafe_b64encode(b"3|1|0|1|photo||||||0|").decode().rstrip("=")
RAW = f"https://images.unsplash.com/photo-1500000000000-0123456789ab?ixid={MARK}&ixlib=rb-4.1.0"
FEED = {"entries": [{"date": "2030-02-03", "image_url": "https://unsplash.com/photos/abcDEF12345"},
                    {"date": "2030-02-04", "image_url": "https://unsplash.com/photos/ghiJKL67890"},
                    {"date": "2030-02-05", "image_url": "assets/pulse/drawn.webp"}]}


class Store:
    def __init__(self):
        self.records = {}

    def load_run_record(self, name):
        return self.records.get(name)

    def save_run_record(self, name, document):
        self.records[name] = document


def answer(number, raw=RAW):
    return {"id": number, "urls": {"raw": raw}}


def test_every_address_is_asked_once_and_kept():
    store, asked, slept = Store(), [], []

    def ask(number):
        asked.append(number)
        return answer(number)

    days = ["2030-02-04", "2030-02-03"]
    assert script.run(store, FEED, days, ask, sleep=slept.append) == {"asked": 2, "stored": 2, "kept": 0, "failed": 0}
    assert asked == ["abcDEF12345", "ghiJKL67890"] and slept == [1]
    assert store.records["photo_address:2030-02-03"]["src"] == RAW
    assert script.run(store, FEED, days, ask, sleep=slept.append)["kept"] == 2 and len(asked) == 2


@pytest.mark.parametrize("detail", [
    None, [], {"id": "another", "urls": {"raw": RAW}}, {"id": "abcDEF12345"}, answer("abcDEF12345", "https://example.com/photo-1"),
    answer("abcDEF12345", RAW.split("?")[0]), answer("abcDEF12345", RAW + "&note=words")])
def test_an_answer_that_the_page_would_not_take_is_not_stored(detail):
    store = Store()
    assert script.run(store, FEED, ["2030-02-03"], lambda number: detail)["failed"] == 1
    assert store.records == {}


def test_one_failure_does_not_stop_the_others_and_a_day_without_a_photograph_is_not_asked():
    store = Store()

    def ask(number):
        if number == "abcDEF12345":
            raise OSError("no line")
        return answer(number)

    counts = script.run(store, FEED, ["2030-02-03", "2030-02-04", "2030-02-05"], ask, sleep=lambda seconds: None)
    assert counts == {"asked": 2, "stored": 1, "kept": 0, "failed": 2} and list(store.records) == ["photo_address:2030-02-04"]


def test_another_photograph_for_the_day_is_asked_again():
    store = Store()
    store.records["photo_address:2030-02-03"] = {"number": "older", "src": RAW}
    assert script.run(store, FEED, ["2030-02-03"], answer)["stored"] == 1


@pytest.mark.parametrize("given", [[], ["2030-02-30"], ["20300203"], ["2030-02-03"] * 15])
def test_wrong_dates_are_refused_before_anything_is_asked(given, monkeypatch, capsys):
    monkeypatch.delenv("SOUND_REPLAY_DATES", raising=False)
    monkeypatch.setenv("UNSPLASH_ACCESS_KEY", "never-shown")
    assert script.main(given) == 2 and "never-shown" not in capsys.readouterr().out


def test_an_error_names_only_its_kind(monkeypatch, capsys):
    import src.state_store

    def broken(**_):
        raise RuntimeError("never-shown")

    monkeypatch.setattr(src.state_store, "get_state_store", broken)
    monkeypatch.setenv("UNSPLASH_ACCESS_KEY", "never-shown")
    assert script.main(["2030-02-03"]) == 1
    assert capsys.readouterr().out == "failed: RuntimeError\n"
