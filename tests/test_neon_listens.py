"""Neon listens: load on the owner's machine, run through the guard in the workflow, export. Synthetic sound only."""
from __future__ import annotations

import base64
import json
import os
import stat
from datetime import datetime, timedelta, timezone
from decimal import Decimal
from io import BytesIO
from types import SimpleNamespace

import pytest
from google.genai import types
from PIL import Image

from scripts import neon_listens as nl
from src.state_store import InMemoryStateStore
from src.zeitgeist.spend_guard import SpendBlocked
from tests.test_neon_audio_guard import frames_for, stream
from tests.test_neon_compatibility import NEON_VERSION, neon_guard

DAYTIME = datetime(2026, 12, 17, 17, 0, tzinfo=timezone.utc)   # 12:00 in New York


def photo(size=(64, 48), fmt='JPEG'):
    out = BytesIO()
    Image.new('RGB', size, (20, 40, 60)).save(out, format=fmt)
    return out.getvalue()


def folder(tmp_path, data=None, *, hearing=('piano-1', 'cello-1'), days=('day-1', 'day-2'), files=None):
    files = {'a.aac': stream(frames_for(2)), 'b.aac': stream(frames_for(3)), 'c.aac': stream(frames_for(1)),
             'p.jpg': photo(), **(files or {})}
    for name, content in files.items():
        (tmp_path / name).write_bytes(content)
    if data is None:
        data = {'hearing': [{'id': item, 'audio': 'c.aac'} for item in hearing],
                'days': [{'id': item, 'word': 'Kiln', 'phrase': 'An invented phrase', 'photo': 'p.jpg',
                          'clips': ['a.aac', 'b.aac']} for item in days]}
    (tmp_path / 'input.json').write_text(json.dumps(data))
    return tmp_path


def loaded(tmp_path, **kwargs):
    store = InMemoryStateStore()
    nl.load(store, folder(tmp_path, **kwargs))
    return store


# load


def test_load_stores_one_private_record_per_item_with_base64_media(tmp_path):
    store = loaded(tmp_path)
    records = store.load_run_records(kind=nl.INPUT_KIND, limit=100)
    assert len(records) == 4
    day = store.load_run_record('neon_listen_input:day:day-1')
    assert (day['word'], day['phrase']) == ('Kiln', 'An invented phrase')
    assert base64.b64decode(day['photo']) == photo() and day['photo_mime'] == 'image/jpeg'
    assert [base64.b64decode(c) for c in day['clips']] == [stream(frames_for(2)), stream(frames_for(3))]
    hearing = store.load_run_record('neon_listen_input:hearing:piano-1')
    assert base64.b64decode(hearing['audio']) == stream(frames_for(1))
    assert all(len(json.dumps(r).encode()) < 900_000 for r in records)


@pytest.mark.parametrize('data', [
    {'hearing': [], 'days': [], 'answers': {}},
    {'hearing': [{'id': 'x', 'audio': 'c.aac', 'instrument': 'piano'}], 'days': []},
    {'hearing': [], 'days': [{'id': 'd', 'word': 'w', 'phrase': 'p', 'photo': 'p.jpg', 'clips': ['a.aac', 'b.aac'],
                              'belongs': 1}]},
    {'hearing': [{'id': 'Bad_Id', 'audio': 'c.aac'}], 'days': []},
    {'hearing': [{'id': 'a' * 21, 'audio': 'c.aac'}], 'days': []},
    {'hearing': [{'id': 'x', 'audio': 'c.aac'}, {'id': 'x', 'audio': 'c.aac'}], 'days': []},
    {'hearing': [{'id': 'x', 'audio': 'p.jpg'}], 'days': []},
    {'hearing': [{'id': 'x', 'audio': '../c.aac'}], 'days': []},
    {'hearing': [], 'days': [{'id': 'd', 'word': 'w', 'phrase': 'p', 'photo': 'p.jpg', 'clips': ['a.aac']}]},
    {'hearing': [], 'days': [{'id': 'd', 'word': 'w', 'phrase': 'p', 'photo': 'big.jpg', 'clips': ['a.aac', 'b.aac']}]},
    {'hearing': [], 'days': [{'id': 'd', 'word': 'w', 'phrase': 'p', 'photo': 'p.jpg', 'clips': ['a.aac', 'id3.aac']}]},
    {'hearing': [], 'days': [{'id': 'd', 'word': 'w', 'phrase': 'p', 'photo': 'p.jpg', 'clips': ['a.aac', 'long.aac']}]},
    {'hearing': [], 'days': [{'id': 'd', 'word': '', 'phrase': 'p', 'photo': 'p.jpg', 'clips': ['a.aac', 'b.aac']}]},
    [],
], ids=['answer-key', 'hearing-answer', 'day-answer', 'id-case', 'id-long', 'id-twice', 'audio-not-aac',
        'path-outside', 'one-clip', 'photo-too-big', 'clip-unmeasurable', 'clips-too-long', 'empty-word', 'not-object'])
def test_load_refuses_anything_else_and_stores_nothing(tmp_path, data):
    files = {'big.jpg': photo((400, 300)), 'id3.aac': b'ID3' + stream(5), 'long.aac': stream(frames_for(80))}
    store = InMemoryStateStore()
    with pytest.raises(ValueError):
        nl.load(store, folder(tmp_path, data, files=files))
    assert store.load_run_records(kind=nl.INPUT_KIND, limit=100) == []


def test_a_record_must_stay_under_900000_bytes(tmp_path):
    store = InMemoryStateStore()
    # 1200 frames of 707 bytes at 44.1 kHz: 27.9 s, about 1.1 MB as base64.
    with pytest.raises(ValueError):
        nl.load(store, folder(tmp_path, {'hearing': [{'id': 'x', 'audio': 'big.aac'}], 'days': []},
                              files={'big.aac': stream(1200, payload=b'\x21' * 700)}))
    assert store.load_run_records(kind=nl.INPUT_KIND, limit=100) == []


def test_loading_the_same_input_again_changes_nothing_and_a_changed_item_is_refused(tmp_path):
    store = loaded(tmp_path)
    nl.load(store, tmp_path)
    assert len(store.load_run_records(kind=nl.INPUT_KIND, limit=100)) == 4
    (tmp_path / 'c.aac').write_bytes(stream(frames_for(2)))
    with pytest.raises(ValueError):
        nl.load(store, tmp_path)


def test_load_export_and_forget_are_refused_in_actions(tmp_path, monkeypatch, capsys):
    monkeypatch.setenv('GITHUB_ACTIONS', 'true')
    assert nl.main(['load', str(tmp_path)]) == 2
    assert nl.main(['export', str(tmp_path / 'out.json')]) == 2
    assert nl.main(['forget']) == 2
    assert capsys.readouterr().out == (nl.REFUSED_LINE % nl.REFUSE_ACTIONS + '\n') * 3


# run


class Reply:
    def __init__(self, text='{"belongs": 1, "why": "An invented reason."}', usage=None):
        self.text = text
        self.usage_metadata = usage


class Guard:
    """What guard_genai_client uses of a guard, with the audio allowance; a settled hold under every call."""

    automatic_accounting_enabled = False

    def __init__(self, cost='0.06', block_after=None, settled=True, actual='0.05'):
        self.cost, self.block_after, self.settled, self.actual = cost, block_after, settled, actual
        self.dispatched = 0
        self.allowances = []
        self.ledger = SimpleNamespace(mutate=self._mutate)
        self.digests = []

    def bounded_genai_request(self, operation, kwargs, **_):
        return kwargs

    def counted_genai_admission(self, operation, bounded, count_tokens, **kwargs):
        self.allowances.append(kwargs.get('max_input_audio_seconds'))
        return {'maximum': self.cost, 'reference': 'ref',
                'input_token_usd_per_million': '3', 'output_token_usd_per_million': '15'}

    def call(self, provider, operation, maximum, fn, *, expected_reference=None):
        if self.block_after is not None and self.dispatched >= self.block_after:
            raise SpendBlocked('invented refusal')
        self.dispatched += 1
        return fn()

    def _mutate(self, read):
        from src.zeitgeist.automatic_guard import request_digest
        records = {str(n): {'request_sha256': d, 'status': 'settled' if self.settled else 'reserved',
                            'max_gross_usd': self.cost, **({'actual_gross_usd': self.actual} if self.settled else {})}
                   for n, d in enumerate(self.digests)}
        return read({'reservations': records})


class Client:
    def __init__(self, answer=lambda kwargs, n: Reply(), guard=None):
        self.calls = []
        self.guard = guard
        outer = self

        def generate_content(**kwargs):
            outer.calls.append(kwargs)
            if guard is not None:
                from src.zeitgeist.automatic_guard import request_digest
                guard.digests.append(request_digest({'operation': 'generate_content:' + kwargs['model'],
                                                     'request': kwargs}))
            result = answer(kwargs, len(outer.calls))
            if isinstance(result, BaseException):
                raise result
            return result
        self.models = SimpleNamespace(generate_content=generate_content, count_tokens=None)


def run(store, client=None, guard=None, max_usd='2', now=lambda: DAYTIME):
    guard = guard or Guard()
    client = client or Client(guard=guard)
    return nl.run_listening(store, client, guard, max_usd=Decimal(max_usd), now=now), client, guard


def parts(contents):
    return [part if isinstance(part, str) else (part.inline_data.mime_type, part.inline_data.data) for part in contents]


def test_the_order_is_hearing_then_days_as_stored_then_days_swapped(tmp_path):
    store = loaded(tmp_path)
    counts, client, guard = run(store)
    assert counts == {'hearing': 2, 'days': 4, 'calls': 6, 'stopped': 0}
    a, b, c = stream(frames_for(2)), stream(frames_for(3)), stream(frames_for(1))
    hearing = [nl.HEARING_PROMPT, ('audio/aac', c)]
    day = lambda first, second: [nl.DAY_PROMPT, 'Word: Kiln', 'Phrase: An invented phrase', ('image/jpeg', photo()),
                                 'The first piece:', ('audio/aac', first), 'The second piece:', ('audio/aac', second)]
    assert [parts(call['contents']) for call in client.calls] == [hearing, hearing, day(a, b), day(a, b),
                                                                    day(b, a), day(b, a)]
    assert {call['model'] for call in client.calls} == {'gemini-4-neon'}
    assert all(call['config'] == {'response_mime_type': 'application/json', 'max_output_tokens': 6000}
               for call in client.calls)
    assert guard.allowances == [81] * 6


def test_the_prompts_are_exactly_as_specified():
    assert nl.HEARING_PROMPT == ('Listen to this recording. Which one of these instruments plays the main part: piano, '
                                 'guitar, cello, violin or organ? Answer as JSON: {"instrument": "..."}')
    assert nl.DAY_PROMPT == (
        'One day is shown here as a word, a phrase and a photograph. Then come two pieces of music, the first and the '
        'second. One of them was chosen for this day and the other was chosen for a different day. Listen to both. '
        'Which one belongs to this day? If neither seems to fit, choose the closer one. Answer as JSON: '
        '{"belongs": 1 or 2, "why": "one short sentence"}')


def test_each_reply_is_stored_privately_with_answer_order_ledger_cost_and_model(tmp_path):
    store = loaded(tmp_path)
    run(store)
    records = {r['question']: r for r in store.load_run_records(kind=nl.KIND, limit=100)}
    assert sorted(records) == ['day:day-1:stored', 'day:day-1:swapped', 'day:day-2:stored', 'day:day-2:swapped',
                               'hearing:cello-1', 'hearing:piano-1']
    swapped = records['day:day-1:swapped']
    assert swapped['answer'] == '{"belongs": 1, "why": "An invented reason."}'
    assert swapped['clip_order'] == [1, 0] and records['day:day-1:stored']['clip_order'] == [0, 1]
    assert records['hearing:piano-1']['clip_order'] == [0]
    # Booked at the ledger's settled figure, not the 0.06 held.
    assert swapped['model'] == 'gemini-4-neon' and swapped['cost_usd'] == '0.05'
    assert {r['kind'] for r in store.load_run_records(limit=100)} == {nl.KIND, nl.INPUT_KIND}


def test_each_record_keeps_how_the_reply_ended(tmp_path):
    store = loaded(tmp_path)
    nl.run_listening(store, real_client(lambda n: neon_reply(500)), neon_guard(), max_usd=Decimal('2'),
                     now=lambda: DAYTIME)
    record = store.load_run_record('neon_listen:hearing:piano-1')
    assert (record['finish_reason'], record['thinking_tokens'], record['output_tokens']) == ('STOP', 300, 320)
    assert record['model_version'] == NEON_VERSION and record['answer'] == '{"belongs": 2}'


def test_hearing_alone_first_then_a_later_load_adds_the_days_and_the_next_run_asks_only_those(tmp_path):
    store = InMemoryStateStore()
    nl.load(store, folder(tmp_path, days=()))
    counts, _, _ = run(store)
    assert counts == {'hearing': 2, 'days': 0, 'calls': 2, 'stopped': 0}
    nl.load(store, folder(tmp_path))
    counts, client, _ = run(store)
    assert counts == {'hearing': 0, 'days': 4, 'calls': 4, 'stopped': 0}
    assert all(call['contents'][0] == nl.DAY_PROMPT for call in client.calls)


def test_a_stored_question_is_never_asked_again(tmp_path):
    store = loaded(tmp_path)
    run(store)
    counts, client, _ = run(store)
    assert client.calls == [] and counts == {'hearing': 0, 'days': 0, 'calls': 0, 'stopped': 0}


def test_the_record_is_stored_before_the_call(tmp_path):
    store = loaded(tmp_path)
    seen = []

    def answer(kwargs, n):
        seen.append(store.load_run_record('neon_listen:hearing:piano-1'))
        return RuntimeError('lost reply')
    counts, client, _ = run(store, Client(answer))
    assert seen[0]['answer'] is None and seen[0]['reason'] == 'no_reply:interrupted'
    assert store.load_run_record('neon_listen:hearing:piano-1')['reason'] == 'no_reply:RuntimeError'


def test_a_refusal_before_dispatch_deletes_the_saved_record_and_stops(tmp_path):
    store = loaded(tmp_path)
    counts, client, _ = run(store, guard=Guard(block_after=0))
    assert counts['stopped'] == nl.STOP_BLOCKED and client.calls == []
    assert store.load_run_records(kind=nl.KIND, limit=100) == []


def test_the_total_across_starts_never_passes_two_dollars(tmp_path):
    store = loaded(tmp_path)
    counts, _, _ = run(store, guard=Guard(cost='0.70', actual='0.70'), max_usd='2')
    assert counts['calls'] == 2 and counts['stopped'] == nl.STOP_CAP
    counts, client, _ = run(store, guard=Guard(cost='0.70', actual='0.70'), max_usd='2')
    assert client.calls == [] and counts['stopped'] == nl.STOP_CAP
    spent = sum(Decimal(r['cost_usd']) for r in store.load_run_records(kind=nl.KIND, limit=100))
    assert spent <= 2


@pytest.mark.parametrize('cap', ['0', '-1', '2.01', '3', 'nan', 'inf', 'x'])
def test_a_cap_outside_0_to_2_is_refused(cap, capsys):
    assert nl.main(['run', '--max-usd', cap]) == 2
    assert capsys.readouterr().out == nl.REFUSED_LINE % nl.REFUSE_CAP + '\n'


def test_the_two_dollars_count_the_settled_figures_from_the_ledger(tmp_path):
    store = loaded(tmp_path)
    # Held at 0.70, settled at 0.05: all six fit in 2 dollars because each is booked at what it settled at.
    counts, _, _ = run(store, guard=Guard(cost='0.70', actual='0.05'), max_usd='2')
    assert counts == {'hearing': 2, 'days': 4, 'calls': 6, 'stopped': 0}
    assert {r['cost_usd'] for r in store.load_run_records(kind=nl.KIND, limit=100)} == {'0.05'}


# After every call


def test_an_unsettled_hold_is_booked_at_the_held_figure(tmp_path):
    store = loaded(tmp_path)
    guard = Guard(settled=False)
    run(store, Client(guard=guard), guard)
    assert [r['cost_usd'] for r in store.load_run_records(kind=nl.KIND, limit=100)] == ['0.06']


def test_a_later_hold_that_is_not_settled_stops_the_run(tmp_path):
    store = loaded(tmp_path)
    guard = Guard()

    def answer(kwargs, n):
        guard.settled = n < 3
        return Reply()
    counts, client, _ = run(store, Client(answer, guard=guard), guard)
    assert len(client.calls) == 3 and counts['stopped'] == nl.STOP_HOLD


def test_a_first_hold_that_is_not_settled_stops_the_run(tmp_path):
    store = loaded(tmp_path)
    guard = Guard(settled=False)
    counts, client, _ = run(store, Client(guard=guard), guard)
    assert len(client.calls) == 1 and counts['stopped'] == nl.STOP_HOLD


def test_a_first_hold_settled_above_its_hold_stops_the_run(tmp_path):
    store = loaded(tmp_path)
    guard = Guard(cost='0.04')
    counts, client, _ = run(store, Client(guard=guard), guard)
    assert len(client.calls) == 1 and counts['stopped'] == nl.STOP_HOLD


def test_a_first_hold_that_cannot_be_found_stops_the_run(tmp_path):
    store = loaded(tmp_path)
    counts, client, _ = run(store, Client(), Guard())
    assert len(client.calls) == 1 and counts['stopped'] == nl.STOP_HOLD


REPLIES = iter(range(10 ** 6))


def neon_reply(prompt_tokens, *, usage=True):
    return types.GenerateContentResponse(
        response_id='synthetic-listen-%d' % next(REPLIES), model_version=NEON_VERSION,
        candidates=[types.Candidate(content=types.Content(role='model', parts=[types.Part(text='{"belongs": 2}')]),
                                    finish_reason='STOP')],
        usage_metadata={'prompt_token_count': prompt_tokens, 'candidates_token_count': 20,
                        'thoughts_token_count': 300, 'total_token_count': prompt_tokens + 320,
                        'candidates_tokens_details': [{'modality': 'TEXT', 'token_count': 20}]} if usage else None)


def real_client(reply):
    counts, calls = [], []

    def count_tokens(**kwargs):
        counts.append(1)
        return SimpleNamespace(total_tokens=600 if len(counts) % 2 else 300)

    def generate_content(**kwargs):
        calls.append(kwargs)
        result = reply(len(calls))
        if isinstance(result, BaseException):
            raise result
        return result
    return SimpleNamespace(models=SimpleNamespace(generate_content=generate_content, count_tokens=count_tokens))


# A hearing call: the full count 600, the text 300 plus 64 for a 1.02 s clip, plus the 256 allowance.
HEARING_ADMITTED = 600 + 256


def listen(tmp_path, reply):
    store = loaded(tmp_path)
    guard = neon_guard()
    counts = nl.run_listening(store, real_client(reply), guard, max_usd=Decimal('2'), now=lambda: DAYTIME)
    return counts, store, guard


def test_a_prompt_billed_above_the_admitted_count_settles_but_stops_the_run(tmp_path):
    counts, store, guard = listen(tmp_path, lambda n: neon_reply(HEARING_ADMITTED + 50))
    hold = next(iter(guard.ledger.document['reservations'].values()))
    assert hold['status'] == 'settled' and hold['usage_receipt']['prompt_tokens_over_admitted'] == 50
    assert counts['calls'] == 1 and counts['stopped'] == nl.STOP_HOLD
    assert store.load_run_record('neon_listen:hearing:piano-1')['cost_usd'] == hold['actual_gross_usd']


def test_a_reply_that_freezes_the_ledger_stops_the_run(tmp_path, monkeypatch, capsys):
    over = types.GenerateContentResponse(
        response_id='synthetic-frozen', model_version=NEON_VERSION,
        candidates=[types.Candidate(finish_reason='MAX_TOKENS')],
        usage_metadata={'prompt_token_count': HEARING_ADMITTED + 1, 'candidates_token_count': 1,
                        'thoughts_token_count': 6000, 'total_token_count': HEARING_ADMITTED + 6002,
                        'candidates_tokens_details': [{'modality': 'TEXT', 'token_count': 1}]})
    counts, store, guard = listen(tmp_path, lambda n: neon_reply(500) if n == 1 else over)
    assert guard.ledger.document['reconciliation_required'] is True
    assert counts['calls'] == 2 and counts['stopped'] == nl.STOP_BLOCKED
    record = store.load_run_record('neon_listen:hearing:cello-1')
    assert record['reason'] == 'no_reply:SpendBlocked' and Decimal(record['cost_usd']) > Decimal('0.09')


def blocked_for_safety(n):
    return types.GenerateContentResponse(
        response_id='synthetic-blocked-%d' % n, model_version=NEON_VERSION,
        prompt_feedback={'block_reason': 'SAFETY'},
        usage_metadata={'prompt_token_count': 500, 'total_token_count': 500})


def cut_off_without_a_candidate_count(n):
    return types.GenerateContentResponse(
        response_id='synthetic-cut-%d' % n, model_version=NEON_VERSION,
        candidates=[types.Candidate(finish_reason='MAX_TOKENS')],
        usage_metadata={'prompt_token_count': 500, 'thoughts_token_count': 6000, 'total_token_count': 6500})


@pytest.mark.parametrize('reply, billed', [(blocked_for_safety, 500 * Decimal('3') / 1000000),
                                           (cut_off_without_a_candidate_count, (500 * Decimal('3') + 6000 * Decimal('15')) / 1000000)],
                         ids=['safety-block-without-candidates', 'cut-off-without-candidate-count'])
def test_a_reply_without_a_candidate_count_whose_total_adds_up_settles_as_billed(tmp_path, reply, billed):
    # The documented total is prompt + tool-use prompt + thoughts + candidates: with total == prompt + thoughts the candidates are 0.
    counts, store, guard = listen(tmp_path, lambda n: neon_reply(500) if n == 1 else reply(n))
    holds = list(guard.ledger.document['reservations'].values())
    assert holds[1]['status'] == 'settled' and 'receipt_unavailable' not in holds[1]
    assert billed <= Decimal(holds[1]['actual_gross_usd']) <= Decimal(holds[1]['max_gross_usd'])
    assert counts['stopped'] != nl.STOP_HOLD


@pytest.mark.parametrize('reply', [lambda n: TimeoutError()], ids=['timeout'])
def test_a_call_whose_hold_stays_reserved_stops_the_run_and_exits_3(tmp_path, monkeypatch, capsys, reply):
    second = lambda n: neon_reply(500) if n == 1 else reply(n)
    counts, store, guard = listen(tmp_path, second)
    first, hold = guard.ledger.document['reservations'].values()
    assert first['status'] == 'settled' and hold['status'] == 'reserved'
    assert counts['calls'] == 2 and counts['stopped'] == nl.STOP_HOLD
    assert store.load_run_record('neon_listen:hearing:cello-1')['cost_usd'] == hold['max_gross_usd']
    store2 = InMemoryStateStore()
    for record in store.load_run_records(kind=nl.INPUT_KIND, limit=100):
        store2.save_run_record(record['run_id'], record)
    monkeypatch.setattr(nl, '_now', lambda: DAYTIME)
    monkeypatch.setattr(nl, '_store', lambda: store2)
    monkeypatch.setattr(nl, '_client_and_guard', lambda: (real_client(second), neon_guard()))
    assert nl.main(['run', '--max-usd', '2']) == 3
    assert capsys.readouterr().out == '[neon_listens] hearing=2 days=0 calls=2 stopped=%d\n' % nl.STOP_HOLD


def test_through_the_automatic_guard_every_call_settles_and_the_run_goes_on(tmp_path):
    store = loaded(tmp_path)
    guard = neon_guard()
    counts = nl.run_listening(store, real_client(lambda n: neon_reply(500)), guard, max_usd=Decimal('2'),
                              now=lambda: DAYTIME)
    assert counts == {'hearing': 2, 'days': 4, 'calls': 6, 'stopped': 0}
    holds = list(guard.ledger.document['reservations'].values())
    assert len(holds) == 6 and all(h['status'] == 'settled' for h in holds)


def test_through_the_automatic_guard_a_reply_without_usage_stops_after_the_first_call(tmp_path):
    store = loaded(tmp_path)
    guard = neon_guard()
    counts = nl.run_listening(store, real_client(lambda n: neon_reply(500, usage=False)), guard,
                              max_usd=Decimal('2'), now=lambda: DAYTIME)
    assert counts['calls'] == 1 and counts['stopped'] == nl.STOP_HOLD


def test_a_two_clip_call_with_40_second_clips_is_held_at_this_figure(tmp_path):
    files = {'a.aac': stream(frames_for(40)), 'b.aac': stream(frames_for(40))}
    store = InMemoryStateStore()
    nl.load(store, folder(tmp_path, hearing=(), days=('day-1',), files=files))
    guard = neon_guard()
    nl.run_listening(store, real_client(lambda n: neon_reply(500)), guard, max_usd=Decimal('2'),
                     now=lambda: DAYTIME)
    holds = [h for h in guard.ledger.document['reservations'].values()]
    # Text 300 counted, the photo's 1091, two clips of 40.009 s at 41 x 32 each, the 256 allowance; 6000 output.
    assert {h['request_context']['admitted_input_tokens'] for h in holds} == {300 + 1091 + 2 * 41 * 32 + 256}
    assert {Decimal(h['max_gross_usd']) for h in holds} == {Decimal('0.102813')}
    # Settled at 500 prompt tokens billed below the admitted 4271, and 320 output: the admitted figure stands.
    assert {Decimal(h['actual_gross_usd']) for h in holds} == {(Decimal(4271) * 3 + Decimal(320) * 15) / 1000000}


# Quiet hours


@pytest.mark.parametrize('hour, minute, quiet', [(7, 59, False), (8, 0, True), (9, 59, True), (10, 0, False)])
def test_the_run_stops_before_a_call_between_3_and_5_in_new_york(tmp_path, hour, minute, quiet):
    store = loaded(tmp_path)
    now = datetime(2026, 12, 17, hour, minute, tzinfo=timezone.utc)
    counts, client, _ = run(store, now=lambda: now)
    assert (counts['stopped'] == nl.STOP_HOURS) is quiet
    assert (client.calls == []) is quiet


def test_summer_time_moves_the_quiet_hours_with_new_york(tmp_path):
    store = loaded(tmp_path)
    counts, _, _ = run(store, now=lambda: datetime(2027, 7, 1, 7, 30, tzinfo=timezone.utc))
    assert counts['stopped'] == nl.STOP_HOURS


def test_a_run_that_reaches_3_am_stops_before_its_next_call(tmp_path):
    store = loaded(tmp_path)
    times = iter([datetime(2026, 12, 17, 7, 59, tzinfo=timezone.utc)] + [datetime(2026, 12, 17, 8, 1, tzinfo=timezone.utc)] * 20)
    guard = Guard()
    counts, client, _ = run(store, Client(guard=guard), guard, now=lambda: next(times))
    assert len(client.calls) == 1 and counts['stopped'] == nl.STOP_HOURS


def test_the_run_refuses_to_start_in_the_quiet_hours(monkeypatch, capsys):
    monkeypatch.setattr(nl, '_now', lambda: datetime(2026, 12, 17, 8, 30, tzinfo=timezone.utc))
    assert nl.main(['run', '--max-usd', '1']) == 2
    assert capsys.readouterr().out == nl.REFUSED_LINE % nl.REFUSE_HOURS + '\n'


# Output


def test_the_run_prints_one_line_of_numbers_only(tmp_path, monkeypatch, capsys):
    store = loaded(tmp_path)
    guard = Guard()
    monkeypatch.setattr(nl, '_now', lambda: DAYTIME)
    monkeypatch.setattr(nl, '_store', lambda: store)
    monkeypatch.setattr(nl, '_client_and_guard', lambda: (Client(guard=guard), guard))
    assert nl.main(['run', '--max-usd', '2']) == 0
    assert capsys.readouterr().out == '[neon_listens] hearing=2 days=4 calls=6 stopped=0\n'


def test_a_stop_by_the_hold_check_exits_3(tmp_path, monkeypatch, capsys):
    store = loaded(tmp_path)
    monkeypatch.setattr(nl, '_now', lambda: DAYTIME)
    monkeypatch.setattr(nl, '_store', lambda: store)
    monkeypatch.setattr(nl, '_client_and_guard', lambda: (Client(), Guard()))
    assert nl.main(['run', '--max-usd', '2']) == 3
    assert capsys.readouterr().out == '[neon_listens] hearing=1 days=0 calls=1 stopped=%d\n' % nl.STOP_HOLD


def test_export_has_one_row_per_question_and_forget_keeps_the_answers(tmp_path, monkeypatch, capsys):
    monkeypatch.delenv('GITHUB_ACTIONS', raising=False)
    (tmp_path / 'in').mkdir()
    store = loaded(tmp_path / 'in')
    run(store, guard=Guard(cost='0.70', actual='0.70'), max_usd='2')   # two answers, four questions not asked
    monkeypatch.setattr(nl, '_store', lambda: store)
    out = tmp_path / 'answers.json'
    assert nl.main(['export', str(out)]) == 0
    rows = json.loads(out.read_text())
    assert [row['question'] for row in rows] == ['hearing:cello-1', 'hearing:piano-1', 'day:day-1:stored',
                                                 'day:day-2:stored', 'day:day-1:swapped', 'day:day-2:swapped']
    assert [row['reason'] for row in rows] == ['answered'] * 2 + ['not_asked'] * 4
    assert rows[0]['answer'] == '{"belongs": 1, "why": "An invented reason."}' and rows[0]['cost_usd'] == '0.70'
    assert 'clips' not in out.read_text() and stat.S_IMODE(os.stat(out).st_mode) == 0o600
    assert nl.main(['export', str(out)]) == 2
    inside = nl.ROOT / 'neon-answers.json'
    assert nl.main(['export', str(inside)]) == 2 and not inside.exists()
    other = {'run_id': 'other:x', 'kind': nl.INPUT_KIND, 'item': 'other', 'id': 'x'}   # never deleted: not an input's id
    deleted = []
    with monkeypatch.context() as patch:
        patch.setattr(store, 'load_run_records', lambda **_: [other])
        patch.setattr(store, 'delete_run_record', deleted.append)
        assert nl.forget(store) == 0 and deleted == []
    assert nl.main(['forget']) == 0
    assert store.load_run_records(kind=nl.INPUT_KIND, limit=100) == []
    assert len(store.load_run_records(kind=nl.KIND, limit=100)) == 2
    after = tmp_path / 'after.json'
    assert nl.main(['export', str(after)]) == 0
    assert [row['question'] for row in json.loads(after.read_text())] == ['hearing:cello-1', 'hearing:piano-1']
    assert capsys.readouterr().out.splitlines() == [
        '[neon_listens] answers=6', nl.REFUSED_LINE % nl.REFUSE_EXISTS, nl.REFUSED_LINE % nl.REFUSE_CHECKOUT,
        '[neon_listens] forgotten=4', '[neon_listens] answers=2']

# Voices: is a human voice in each of two recordings?


def voices_folder(tmp_path, ids=('v01', 'v02'), *, data=None, files=None):
    data = data or {'hearing': [], 'days': [], 'voices': [{'id': item, 'clips': ['a.aac', 'b.aac']} for item in ids]}
    return folder(tmp_path, data, files=files)


def voices_loaded(tmp_path, ids=('v01', 'v02')):
    store = InMemoryStateStore()
    nl.load(store, voices_folder(tmp_path, ids))
    return store


def heard(text='{"first": "none", "second": "heard"}', finish='STOP'):
    return SimpleNamespace(text=text, usage_metadata=None, model_version=NEON_VERSION,
                           candidates=[SimpleNamespace(finish_reason=finish)])


def test_load_stores_a_voices_item_with_its_two_clips_and_its_place(tmp_path):
    store = InMemoryStateStore()
    assert nl.load(store, voices_folder(tmp_path, ('v02', 'v01'))) == {'hearing': 0, 'days': 0, 'voices': 2}
    record = store.load_run_record('neon_listen_input:voices:v01')
    assert (record['item'], record['id'], record['position']) == ('voices', 'v01', 1)
    assert [base64.b64decode(c) for c in record['clips']] == [stream(frames_for(2)), stream(frames_for(3))]
    assert set(record) == {'record_schema', 'kind', 'item', 'id', 'position', 'clips', 'written_at', 'run_id'}


@pytest.mark.parametrize('item', [
    {'id': 'v01', 'clips': ['a.aac', 'b.aac'], 'truth': 'voice'},
    {'id': 'v01', 'clips': ['a.aac', 'b.aac'], 'title': 'An invented title'},
    {'id': 'v01', 'clips': ['a.aac']},
    {'id': 'v01', 'clips': ['a.aac', 'b.aac', 'c.aac']},
    {'id': 'v01', 'clips': ['a.aac', 'long.aac']},
    {'id': 'v01', 'clips': ['a.aac', '../b.aac']},
    {'id': 'V01', 'clips': ['a.aac', 'b.aac']},
], ids=['answer', 'title', 'one-clip', 'three-clips', 'too-long', 'path-outside', 'id-case'])
def test_load_refuses_any_other_voices_item_and_stores_nothing(tmp_path, item):
    store = InMemoryStateStore()
    with pytest.raises(ValueError):
        nl.load(store, voices_folder(tmp_path, data={'hearing': [], 'days': [], 'voices': [item]},
                                     files={'long.aac': stream(frames_for(80))}))
    assert store.load_run_records(kind=nl.INPUT_KIND, limit=100) == []


def test_the_load_line_stays_and_voices_get_a_line_of_their_own(tmp_path, monkeypatch, capsys):
    monkeypatch.delenv('GITHUB_ACTIONS', raising=False)
    monkeypatch.setattr(nl, '_store', InMemoryStateStore)
    assert nl.main(['load', str(voices_folder(tmp_path))]) == 0
    assert capsys.readouterr().out == '[neon_listens] hearing=0 days=0\n[neon_listens] voices=2\n'


def test_each_voices_item_is_asked_once_in_the_stored_order_with_1500_tokens(tmp_path):
    store = voices_loaded(tmp_path, ('v02', 'v01'))
    guard = Guard()
    counts, client, _ = run(store, Client(lambda kwargs, n: heard(), guard=guard), guard)
    assert counts == {'hearing': 0, 'days': 0, 'voices': 2, 'calls': 2, 'stopped': 0}
    a, b = stream(frames_for(2)), stream(frames_for(3))
    assert [parts(call['contents']) for call in client.calls] == [
        [nl.VOICES_PROMPT, 'The first recording:', ('audio/aac', a), 'The second recording:', ('audio/aac', b)]] * 2
    assert all(call['model'] == 'gemini-4-neon' and call['config'] == {
        'response_mime_type': 'application/json', 'max_output_tokens': 1500} for call in client.calls)
    records = sorted(store.load_run_records(kind=nl.KIND, limit=100), key=lambda r: r['question'])
    assert [(r['question'], r['item'], r['id'], r['clip_order']) for r in records] == [
        ('voices:v01', 'voices', 'v01', [0, 1]), ('voices:v02', 'voices', 'v02', [0, 1])]
    again, client, _ = run(store, Client(lambda kwargs, n: heard(), guard=guard), guard)
    assert client.calls == [] and again['calls'] == 0


def test_voices_are_asked_after_the_old_kinds_which_keep_their_6000_tokens(tmp_path):
    store = loaded(tmp_path)
    nl.load(store, voices_folder(tmp_path, ('v01',)))
    guard = Guard()
    counts, client, _ = run(store, Client(lambda kwargs, n: heard(), guard=guard), guard)
    assert counts == {'hearing': 2, 'days': 4, 'voices': 1, 'calls': 7, 'stopped': 0}
    assert [call['config']['max_output_tokens'] for call in client.calls] == [6000] * 6 + [1500]


def test_the_voices_prompt_asks_only_for_a_voice():
    assert nl.VOICES_PROMPT == (
        'Here are two recordings, the first and the second. Listen to each one by itself, from its start to its end. '
        'Is there a human voice anywhere in it? A human voice is any sound made by a person\'s voice: sung words, '
        'singing without words, humming, a choir, speech, or a sampled shout. For each recording answer "none" if '
        'there is no human voice in it, "heard" if there is one, or "unsure" if you cannot tell. Answer as JSON: '
        '{"first": "none" or "heard" or "unsure", "second": "none" or "heard" or "unsure"}')


def test_a_voices_question_is_exported_like_the_others(tmp_path):
    store = voices_loaded(tmp_path)
    guard = Guard()
    run(store, Client(lambda kwargs, n: heard(), guard=guard), guard, max_usd='0.1')
    rows = nl.export_rows(store)
    assert [(r['question'], r['reason']) for r in rows] == [('voices:v01', 'answered'), ('voices:v02', 'not_asked')]
    assert rows[0]['answer'] == '{"first": "none", "second": "heard"}' and rows[0]['finish_reason'] == 'STOP'


# Voices: the stops


def old_spending(store, usd='0.62'):
    """A record of the first listening test, which counts against the two dollars of this script."""
    store.save_run_record('neon_listen:hearing:old', {'run_id': 'neon_listen:hearing:old', 'kind': nl.KIND, 'item': 'hearing',
                                                      'question': 'hearing:old', 'cost_usd': usd, 'reason': 'answered'})


def ids(count):
    return tuple('v%02d' % n for n in range(1, count + 1))


def test_voices_stop_at_72_cents_of_their_own_over_all_starts(tmp_path):
    store = voices_loaded(tmp_path, ids(24))
    old_spending(store)
    for calls in (22, 0):   # 22 calls of 0.0324 are 0.7128; one more would pass 0.72
        guard = Guard(cost='0.0324', actual='0.0324')
        counts, client, _ = run(store, Client(lambda kwargs, n: heard(), guard=guard), guard)
        assert len(client.calls) == calls and counts['stopped'] == nl.STOP_CAP


def test_the_given_limit_counts_the_old_spending_too(tmp_path):
    store = voices_loaded(tmp_path, ids(4))
    old_spending(store)
    guard = Guard(cost='0.0324', actual='0.0324')
    counts, client, _ = run(store, Client(lambda kwargs, n: heard(), guard=guard), guard, max_usd='0.72')
    assert len(client.calls) == 3 and counts['stopped'] == nl.STOP_CAP


def test_twenty_voices_calls_fit_at_the_highest_price_after_the_old_spending(tmp_path):
    store = voices_loaded(tmp_path, ids(20))
    old_spending(store)
    guard = Guard(cost='0.03564', actual='0.03564')   # 0.0324 and the ten per cent that the guard may accept
    counts, client, _ = run(store, Client(lambda kwargs, n: heard(), guard=guard), guard, max_usd='1.35')
    assert len(client.calls) == 20 and counts['stopped'] == 0


def test_a_voices_call_with_two_40_second_clips_is_held_at_this_figure(tmp_path):
    store = InMemoryStateStore()
    nl.load(store, voices_folder(tmp_path, ('v01',), files={'a.aac': stream(frames_for(40)), 'b.aac': stream(frames_for(40))}))
    guard = neon_guard()
    nl.run_listening(store, real_client(lambda n: neon_reply(500)), guard, max_usd=Decimal('2'), now=lambda: DAYTIME)
    hold, = guard.ledger.document['reservations'].values()
    # Text 300 counted, two clips of 40.009 s at 41 x 32 each, the 256 allowance; 1500 output.
    assert hold['request_context']['admitted_input_tokens'] == 300 + 2 * 41 * 32 + 256
    assert Decimal(hold['max_gross_usd']) == Decimal('0.03204')


@pytest.mark.parametrize('lost', [heard('{"first": "none"'), heard(finish='MAX_TOKENS'), heard(None), heard('["none", "heard"]'),
                                  heard('{"first": "none", "second": "perhaps"}')],
                         ids=['half', 'cut', 'empty', 'list', 'other-word'])
def test_the_third_unreadable_reply_stops_voices_for_good(tmp_path, lost):
    store = voices_loaded(tmp_path, ids(6))
    guard = Guard()
    counts, client, _ = run(store, Client(lambda kwargs, n: heard() if n == 2 else lost, guard=guard), guard)
    assert len(client.calls) == 4 and counts['stopped'] == nl.STOP_UNREADABLE
    again, client, _ = run(store, Client(lambda kwargs, n: heard(), guard=guard), guard)
    assert client.calls == [] and again['stopped'] == nl.STOP_UNREADABLE


def test_unsure_is_an_answer_and_unreadable_replies_of_the_old_kinds_do_not_count(tmp_path):
    store = loaded(tmp_path)
    nl.load(store, voices_folder(tmp_path, ids(4)))
    guard = Guard()
    counts, _, _ = run(store, Client(lambda kwargs, n: heard('{"first": "unsure", "second": "unsure"}'), guard=guard), guard)
    assert counts == {'hearing': 2, 'days': 4, 'voices': 4, 'calls': 10, 'stopped': 0}


@pytest.mark.parametrize('answer, read', [
    ('{"first": "none", "second": "heard"}', ['none', 'heard']), ('{"first": " None", "second": "UNSURE"}', ['none', 'unsure']),
    ('{"first": "none", "second": null}', None), ('3', None), (None, None)])
def test_a_voices_answer_is_read_like_this(answer, read):
    assert nl.voices_heard({'reason': 'answered', 'finish_reason': 'STOP', 'answer': answer}) == read
    assert nl.voices_heard({'reason': 'no_reply:TimeoutError', 'finish_reason': 'STOP', 'answer': answer}) is None


# Voices: the run deletes the clips itself


def start(monkeypatch, store, answer, guard=None, max_usd='2'):
    guard = guard or Guard()
    monkeypatch.setattr(nl, '_now', lambda: DAYTIME)
    monkeypatch.setattr(nl, '_store', lambda: store)
    monkeypatch.setattr(nl, '_client_and_guard', lambda: (Client(answer, guard=guard), guard))
    return nl.main(['run', '--max-usd', max_usd])


def stored(store, kind):
    return sorted(r['run_id'] for r in store.load_run_records(kind=kind, limit=100))


def test_the_run_deletes_the_clips_and_says_so(tmp_path, monkeypatch, capsys):
    store = voices_loaded(tmp_path)
    assert start(monkeypatch, store, lambda kwargs, n: heard()) == 0
    assert capsys.readouterr().out == ('[neon_listens] hearing=0 days=0 calls=2 stopped=0\n[neon_listens] voices=2\n'
                                       '[neon_listens] clips_before=4 clips_after=0\n')
    assert stored(store, nl.INPUT_KIND) == []
    assert stored(store, nl.KIND) == ['neon_listen:voices:v01', 'neon_listen:voices:v02']


def test_a_fault_in_the_middle_still_deletes_every_clip_and_keeps_the_answers(tmp_path, monkeypatch, capsys):
    store = voices_loaded(tmp_path, ids(3))
    assert start(monkeypatch, store, lambda kwargs, n: KeyboardInterrupt() if n == 2 else heard()) == 3
    assert capsys.readouterr().out == '[neon_listens] clips_before=6 clips_after=0\n[neon_listens] failed=1\n'
    assert stored(store, nl.INPUT_KIND) == []
    assert store.load_run_record('neon_listen:voices:v01')['answer'] == '{"first": "none", "second": "heard"}'
    assert store.load_run_record('neon_listen:voices:v02')['reason'] == 'no_reply:interrupted'
    assert store.load_run_record('neon_listen:voices:v03') is None


def test_a_call_that_is_lost_stops_the_run_and_every_clip_is_deleted(tmp_path, monkeypatch, capsys):
    store = voices_loaded(tmp_path, ids(3))
    assert start(monkeypatch, store, lambda kwargs, n: TimeoutError(), guard=Guard(settled=False)) == 3
    assert capsys.readouterr().out == ('[neon_listens] hearing=0 days=0 calls=1 stopped=%d\n[neon_listens] voices=1\n'
                                       '[neon_listens] clips_before=6 clips_after=0\n' % nl.STOP_HOLD)
    assert stored(store, nl.INPUT_KIND) == []


def test_the_third_unreadable_reply_exits_3_and_every_clip_is_deleted(tmp_path, monkeypatch, capsys):
    store = voices_loaded(tmp_path, ids(5))
    assert start(monkeypatch, store, lambda kwargs, n: heard(None)) == 3
    assert capsys.readouterr().out == ('[neon_listens] hearing=0 days=0 calls=3 stopped=%d\n[neon_listens] voices=3\n'
                                       '[neon_listens] clips_before=10 clips_after=0\n' % nl.STOP_UNREADABLE)


def test_a_run_without_a_client_deletes_the_clips_too(tmp_path, monkeypatch, capsys):
    store = voices_loaded(tmp_path)
    monkeypatch.setattr(nl, '_now', lambda: DAYTIME)
    monkeypatch.setattr(nl, '_store', lambda: store)
    monkeypatch.setattr(nl, '_client_and_guard', lambda: (None, None))
    assert nl.main(['run', '--max-usd', '1']) == 2
    assert capsys.readouterr().out == nl.REFUSED_LINE % nl.REFUSE_CLIENT + '\n[neon_listens] clips_before=4 clips_after=0\n'


def test_the_run_deletes_the_clips_of_this_kind_only(tmp_path, monkeypatch, capsys):
    store = loaded(tmp_path)
    before = stored(store, nl.INPUT_KIND)
    nl.load(store, voices_folder(tmp_path, ('v01',)))
    assert start(monkeypatch, store, lambda kwargs, n: heard()) == 0
    assert stored(store, nl.INPUT_KIND) == before and len(before) == 4
    assert capsys.readouterr().out.endswith('[neon_listens] clips_before=2 clips_after=0\n')


def test_a_clip_that_cannot_be_deleted_is_counted_and_the_others_still_go(tmp_path, monkeypatch, capsys):
    store = voices_loaded(tmp_path, ids(3))
    delete = store.delete_run_record

    def stuck(key):
        if key.endswith(':v01'):
            raise OSError('an invented fault')
        delete(key)
    monkeypatch.setattr(store, 'delete_run_record', stuck)
    assert start(monkeypatch, store, lambda kwargs, n: heard()) == 3
    assert capsys.readouterr().out.endswith('[neon_listens] clips_before=6 clips_after=2\n')
    assert stored(store, nl.INPUT_KIND) == ['neon_listen_input:voices:v01']


def test_a_start_refused_in_the_quiet_hours_leaves_the_clips_and_forget_deletes_them(tmp_path, monkeypatch, capsys):
    monkeypatch.delenv('GITHUB_ACTIONS', raising=False)
    store = voices_loaded(tmp_path)
    monkeypatch.setattr(nl, '_store', lambda: store)
    monkeypatch.setattr(nl, '_now', lambda: datetime(2026, 12, 19, 8, 30, tzinfo=timezone.utc))
    assert nl.main(['run', '--max-usd', '1']) == 2
    assert len(stored(store, nl.INPUT_KIND)) == 2
    assert nl.main(['forget']) == 0
    assert capsys.readouterr().out == nl.REFUSED_LINE % nl.REFUSE_HOURS + '\n[neon_listens] forgotten=2\n'
