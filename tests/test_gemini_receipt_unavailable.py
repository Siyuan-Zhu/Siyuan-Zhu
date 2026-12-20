"""A Gemini reply whose usage cannot become a receipt: through the real guard, synthetic data only.

Gemini's UsageMetadata documents totalTokenCount as prompt + tool-use prompt + thoughts + response candidates
(https://ai.google.dev/api/generate-content#Resource:GenerateContentResponse). A reply that spent its whole output on
thinking can leave candidatesTokenCount out; when the total is exactly prompt + thoughts, the candidates are 0 by that sum.
"""
from decimal import Decimal

import pytest
from google.genai import types

from src.spend import ledger_fold
from tests.test_automatic_guard import budget, client, generate


def reply(*, prompt=10, thoughts=7, total=17, candidates=None, finish='MAX_TOKENS', rid='synthetic-server-response'):
    usage = {'prompt_token_count': prompt, 'thoughts_token_count': thoughts, 'total_token_count': total}
    if candidates is not None:
        usage['candidates_token_count'] = candidates
    return types.GenerateContentResponse(response_id=rid, model_version='gemini-3.8-flash',
        usage_metadata=usage, candidates=[{'finish_reason': finish}])


def only(guard):
    return next(iter(guard.ledger.document['reservations'].values()))


def test_a_reply_that_spent_its_output_on_thinking_and_omits_candidates_settles_at_prompt_plus_thoughts():
    guard = budget(); api, calls = client(guard, result=reply())
    generate(api)
    record = only(guard)
    assert record['status'] == 'settled' and 'receipt_unavailable' not in record
    assert Decimal(record['actual_gross_usd']) == (Decimal(10) * Decimal('.75') + Decimal(7) * Decimal('3.75')) / 1000000
    assert len(calls) == 1


@pytest.mark.parametrize('usage', [dict(total=20), dict(total=10), dict(candidates=-1, total=16), dict(candidates=-1, total=17)])
def test_usage_that_does_not_add_up_is_marked_logged_and_keeps_the_full_hold(capsys, usage):
    guard = budget(); api, calls = client(guard, result=reply(**usage))
    assert generate(api).response_id == 'synthetic-server-response'   # the caller still gets its answer
    record = only(guard)
    assert record['status'] == 'reserved' and 'actual_gross_usd' not in record and 'usage_receipt' not in record
    mark = record['receipt_unavailable']
    assert isinstance(mark['reason'], str) and mark['reason'] and mark['finish_reasons'] == ['MAX_TOKENS']
    assert mark['usage_fields'] == sorted(mark['usage_fields']) and 'totalTokenCount' in mark['usage_fields']
    assert Decimal(guard.snapshot()['cash_exposure_usd']) == Decimal(record['max_gross_usd'])   # nothing under-counts
    assert 'reconciliation_required' not in guard.ledger.document and 'reconciliation_required' not in record
    line = [l for l in capsys.readouterr().err.splitlines() if 'receipt unavailable' in l]
    assert len(line) == 1 and mark['reason'] in line[0] and 'generate_content:gemini-3.8-flash' in line[0]
    assert 'synthetic-server-response' not in line[0]


def test_a_marked_hold_never_stops_the_next_call():
    guard = budget(); api, calls = client(guard, result=reply(total=20))
    generate(api)
    api, more = client(guard, result=reply(rid='synthetic-second-response'))
    generate(api)
    states = sorted(r['status'] for r in guard.ledger.document['reservations'].values())
    assert states == ['reserved', 'settled'] and len(more) == 1


def test_a_marked_hold_folds_and_unfolds_to_the_same_ledger():
    guard = budget(); api, _ = client(guard, result=reply(total=20))
    generate(api)
    document = guard.ledger.document
    assert ledger_fold.unfold(ledger_fold.fold(document)) == document


def test_usage_that_cannot_be_read_at_all_is_marked_logged_and_keeps_the_full_hold(capsys):
    unreadable = {'responseId': 'synthetic-server-response', 'modelVersion': 'gemini-3.8-flash', 'usageMetadata': [1, 2]}
    guard = budget(); api, _ = client(guard, result=unreadable)
    assert generate(api) == unreadable
    record = only(guard)
    assert record['status'] == 'reserved' and 'usage_receipt' not in record
    assert record['receipt_unavailable']['reason'].startswith('unusable usage response')
    assert Decimal(guard.snapshot()['cash_exposure_usd']) == Decimal(record['max_gross_usd'])
    assert 'reconciliation_required' not in guard.ledger.document
    assert len([l for l in capsys.readouterr().err.splitlines() if 'receipt unavailable' in l]) == 1


@pytest.mark.parametrize('odd', [
    {'usageMetadata': {'promptTokenCount': 10, 'thoughtsTokenCount': 7, 'totalTokenCount': float('nan')}},
    {'usageMetadata': {'promptTokenCount': 10, 'thoughtsTokenCount': 7, 'totalTokenCount': 20, 'x': object()}},
    {'usageMetadata': {'promptTokenCount': 10, 'thoughtsTokenCount': 7, 'totalTokenCount': 20}, 'candidates': {'a': 1}},
])
def test_an_odd_reply_shape_still_returns_the_answer_with_a_reason_on_the_hold(capsys, odd):
    reply_dict = {'responseId': 'synthetic-server-response', 'modelVersion': 'gemini-3.8-flash', **odd}
    guard = budget(); api, _ = client(guard, result=reply_dict)
    assert generate(api) is reply_dict   # never raises to the caller
    record = only(guard)
    assert record['status'] == 'reserved' and isinstance(record['receipt_unavailable']['reason'], str)
    if 'x' in odd['usageMetadata'] or odd['usageMetadata']['totalTokenCount'] != odd['usageMetadata']['totalTokenCount']:
        assert 'evidence_unreadable' in record['receipt_unavailable']   # NaN and an unencodable value
    assert Decimal(guard.snapshot()['cash_exposure_usd']) == Decimal(record['max_gross_usd'])
    assert len([l for l in capsys.readouterr().err.splitlines() if 'receipt unavailable' in l]) == 1


def test_a_marker_that_cannot_be_written_is_logged_and_never_raises(capsys):
    guard = budget(); api, _ = client(guard, result=reply(total=20))
    real = guard.ledger.mutate
    def mutate(change):
        if getattr(change, '__name__', '') == 'mark':
            raise RuntimeError('synthetic store fault')
        return real(change)
    guard.ledger.mutate = mutate
    assert generate(api).response_id == 'synthetic-server-response'
    assert 'receipt_unavailable' not in only(guard) and only(guard)['status'] == 'reserved'
    assert 'marker not written' in capsys.readouterr().err
