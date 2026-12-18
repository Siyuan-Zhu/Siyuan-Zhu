"""Jamendo helpers and client, with a fake transport: no network."""
import json

import pytest

from src.sound import jamendo


def test_loudness_is_120_whole_numbers_from_the_mean_of_eight():
    peaks = [10] * 8 + [20, 30] * 4 + [100] * 944
    waveform = json.dumps({"peaks": peaks})
    values = jamendo.loudness(waveform)
    assert len(values) == 120
    assert values[:3] == [10, 25, 100]
    assert all(type(v) is int and 0 <= v <= 100 for v in values)


@pytest.mark.parametrize("bad", [None, "", "not json", "{}", '{"peaks": [1, 2]}', '{"peaks": ["a"] }', 5])
def test_loudness_refuses_a_waveform_that_is_not_960_peaks(bad):
    assert jamendo.loudness(bad) is None


def test_loudness_clamps_out_of_range_peaks():
    values = jamendo.loudness(json.dumps({"peaks": [500] * 960}))
    assert values == [100] * 120


def test_licence_address_turns_to_https():
    assert jamendo.https_licence("http://creativecommons.org/licenses/by/4.0/") == "https://creativecommons.org/licenses/by/4.0/"
    assert jamendo.https_licence(None) == ""


def test_title_is_unescaped_once():
    assert jamendo.plain_title("Rock \x26amp; Roll \x26quot;Two\x26quot;") == 'Rock \x26 Roll "Two"'
    assert jamendo.plain_title("  Dawn \x26#39;s Dusk ") == "Dawn 's Dusk"

def test_stream_address_holds_no_client_id_and_refuses_a_bad_id():
    assert jamendo.stream_url("123") == "https://prod-1.storage.jamendo.com/?trackid=123\x26format=mp32"
    with pytest.raises(ValueError):
        jamendo.stream_url("12/../3")
