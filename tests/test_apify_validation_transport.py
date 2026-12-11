"""Apify's input validation call is judged like every other Apify read.

No answer (the network failed, the request timed out, the peer broke the protocol) is an outage and the night
retries. Any other failure of that call is not an outage and stays a refusal. The call is made for the pinned
build, for the latest build standing in for a deleted pin, and for the newest build next to the pin.
"""
import json

import httpx
import pytest

from scripts.provider_preflight import run_preflight
from tests.test_apify_build_fallback import ENV, LATEST, deleted_pin, cli_exit
from tests.test_provider_preflight import NOW, _with_newest, provider_client

PIN_ENV = {'APIFY_TOKEN': 'DO_NOT_DISCLOSE', 'APIFY_INSTAGRAM_BUILD': '0.0.648'}

PATHS = {
    'pinned': (lambda: provider_client()[0], '0.0.648', PIN_ENV),
    'fallback': (lambda: deleted_pin()[0], LATEST, ENV),
    'newest': (lambda: _with_newest()[0], '0.0.700', PIN_ENV),
}
FIELDS = {'legacy': 'usernames', 'correct': 'username'}

NO_ANSWER = [httpx.ConnectError, httpx.ReadTimeout, httpx.RemoteProtocolError]
NOT_AN_OUTAGE = [httpx.LocalProtocolError, httpx.UnsupportedProtocol, httpx.ProxyError, ValueError]


def failing_validation(path, field, effect):
    """The client for one path, with the validate-input POST of one field and build answering with effect."""
    make, build, env = PATHS[path]
    inner = make()._transport

    def handler(request):
        if (request.method == 'POST' and request.url.params.get('build') == build
                and FIELDS[field] in json.loads(request.content)):
            if isinstance(effect, Exception):
                raise effect
            return effect
        return inner.handle_request(request)

    return httpx.Client(transport=httpx.MockTransport(handler)), env


def apify(path, field, effect):
    client, env = failing_validation(path, field, effect)
    return run_preflight(client, dict(env), now=NOW)['apify']


@pytest.mark.parametrize('path', PATHS)
@pytest.mark.parametrize('field', FIELDS)
@pytest.mark.parametrize('error', NO_ANSWER)
def test_no_answer_from_validation_is_an_outage_that_retries(monkeypatch, tmp_path, capsys, path, field, error):
    report = apify(path, field, error('no answer'))
    assert report['status'] == 'unavailable' and report['transport_error'] is True
    assert cli_exit(monkeypatch, tmp_path, capsys, report)[0] == 75


@pytest.mark.parametrize('path', ['pinned', 'fallback'])
@pytest.mark.parametrize('field', FIELDS)
@pytest.mark.parametrize('error', NOT_AN_OUTAGE)
def test_any_other_validation_failure_is_a_refusal(monkeypatch, tmp_path, capsys, path, field, error):
    report = apify(path, field, error('not an outage'))
    assert report['status'] == 'unavailable' and 'transport_error' not in report
    assert cli_exit(monkeypatch, tmp_path, capsys, report)[0] == 2


@pytest.mark.parametrize('field', FIELDS)
@pytest.mark.parametrize('error', NOT_AN_OUTAGE)
def test_any_other_validation_failure_on_the_newest_build_leaves_the_pin_to_carry_the_night(field, error):
    # The same outcome as a 401 from validation at the newest build: the pin stays verified, the newest build is
    # reported as unavailable, and nothing is retried.
    report = apify('newest', field, error('not an outage'))
    assert report['status'] == 'metadata_verified' and 'transport_error' not in report
    assert report['newest_build'] == {'unavailable': True}


@pytest.mark.parametrize('path', PATHS)
def test_an_unreadable_answer_is_a_failed_validation_not_an_outage(path):
    report = apify(path, 'correct', httpx.Response(200, text='<html>not json</html>'))
    assert 'transport_error' not in report
    if path == 'newest':
        assert report['status'] == 'metadata_verified' and report['newest_build']['validation_ok'] is False
    else:
        assert report['status'] == 'apify_build_missing'


@pytest.mark.parametrize('path', PATHS)
@pytest.mark.parametrize('field', FIELDS)
@pytest.mark.parametrize('status,code', [(429, 75), (500, 75), (502, 75), (503, 75), (504, 75),
                                         (401, 2), (403, 2), (404, 2), (422, 2)])
def test_http_answers_keep_their_exit_codes(monkeypatch, tmp_path, capsys, path, field, status, code):
    response = httpx.Response(status, json={'error': {'type': 'x'}})
    report = apify(path, field, response)
    if path == 'newest' and code == 2:
        assert report['newest_build'] == {'unavailable': True} and 'transport_error' not in report
        return
    assert report['status'] == 'unavailable'
    assert cli_exit(monkeypatch, tmp_path, capsys, report)[0] == code
