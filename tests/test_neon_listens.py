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


def test_load_and_export_are_refused_in_actions(tmp_path, monkeypatch, capsys):
    monkeypatch.setenv('GITHUB_ACTIONS', 'true')
    assert nl.main(['load', str(tmp_path)]) == 2
    assert nl.main(['export', str(tmp_path / 'out.json')]) == 2
    assert capsys.readouterr().out == (nl.REFUSED_LINE % nl.REFUSE_ACTIONS + '\n') * 2


# run


class Reply:
    def __init__(self, text='{"belongs": 1, "why": "An invented reason."}', usage=None):
        self.text = text
        self.usage_metadata = usage


class Guard:
    """What guard_genai_client uses of a guard, with the audio allowance; a settled hold under every call."""

    automatic_accounting_enabled = False

    def __init__(self, cost='0.06', block_after=None, settled=True):
        self.cost, self.block_after, self.settled = cost, block_after, settled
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
                            'max_gross_usd': self.cost, **({'actual_gross_usd': '0.05'} if self.settled else {})}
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
    assert all(call['config'] == {'response_mime_type': 'application/json', 'max_output_tokens': 3000}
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


def test_each_reply_is_stored_privately_with_answer_order_cost_and_model(tmp_path):
    store = loaded(tmp_path)
    run(store)
    records = {r['question']: r for r in store.load_run_records(kind=nl.KIND, limit=100)}
    assert sorted(records) == ['day:day-1:stored', 'day:day-1:swapped', 'day:day-2:stored', 'day:day-2:swapped',
                               'hearing:cello-1', 'hearing:piano-1']
    swapped = records['day:day-1:swapped']
    assert swapped['answer'] == '{"belongs": 1, "why": "An invented reason."}'
    assert swapped['clip_order'] == [1, 0] and records['day:day-1:stored']['clip_order'] == [0, 1]
    assert records['hearing:piano-1']['clip_order'] == [0]
    assert swapped['model'] == 'gemini-4-neon' and swapped['cost_usd'] == '0.06'
    assert {r['kind'] for r in store.load_run_records(limit=100)} == {nl.KIND, nl.INPUT_KIND}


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
    counts, _, _ = run(store, guard=Guard(cost='0.70'), max_usd='2')
    assert counts['calls'] == 2 and counts['stopped'] == nl.STOP_CAP
    counts, client, _ = run(store, guard=Guard(cost='0.70'), max_usd='2')
    assert client.calls == [] and counts['stopped'] == nl.STOP_CAP
    spent = sum(Decimal(r['cost_usd']) for r in store.load_run_records(kind=nl.KIND, limit=100))
    assert spent <= 2


@pytest.mark.parametrize('cap', ['0', '-1', '2.01', '3', 'nan', 'inf', 'x'])
def test_a_cap_outside_0_to_2_is_refused(cap, capsys):
    assert nl.main(['run', '--max-usd', cap]) == 2
    assert capsys.readouterr().out == nl.REFUSED_LINE % nl.REFUSE_CAP + '\n'


# After the first call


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
        candidates=[types.Candidate(content=types.Content(role='model', parts=[types.Part(text='{"belongs": 2}')]))],
        usage_metadata={'prompt_token_count': prompt_tokens, 'candidates_token_count': 20,
                        'thoughts_token_count': 300, 'total_token_count': prompt_tokens + 320,
                        'candidates_tokens_details': [{'modality': 'TEXT', 'token_count': 20}]} if usage else None)


def real_client(reply):
    counts = []

    def count_tokens(**kwargs):
        counts.append(1)
        return SimpleNamespace(total_tokens=600 if len(counts) % 2 else 300)
    return SimpleNamespace(models=SimpleNamespace(generate_content=lambda **kwargs: reply(kwargs),
                                                  count_tokens=count_tokens))


def test_through_the_automatic_guard_every_call_settles_and_the_run_goes_on(tmp_path):
    store = loaded(tmp_path)
    guard = neon_guard()
    counts = nl.run_listening(store, real_client(lambda kwargs: neon_reply(500)), guard, max_usd=Decimal('2'),
                              now=lambda: DAYTIME)
    assert counts == {'hearing': 2, 'days': 4, 'calls': 6, 'stopped': 0}
    holds = list(guard.ledger.document['reservations'].values())
    assert len(holds) == 6 and all(h['status'] == 'settled' for h in holds)


def test_through_the_automatic_guard_a_reply_without_usage_stops_after_the_first_call(tmp_path):
    store = loaded(tmp_path)
    guard = neon_guard()
    counts = nl.run_listening(store, real_client(lambda kwargs: neon_reply(500, usage=False)), guard,
                              max_usd=Decimal('2'), now=lambda: DAYTIME)
    assert counts['calls'] == 1 and counts['stopped'] == nl.STOP_HOLD


def test_a_two_clip_call_with_40_second_clips_is_held_at_this_figure(tmp_path):
    files = {'a.aac': stream(frames_for(40)), 'b.aac': stream(frames_for(40))}
    store = InMemoryStateStore()
    nl.load(store, folder(tmp_path, hearing=(), days=('day-1',), files=files))
    guard = neon_guard()
    nl.run_listening(store, real_client(lambda kwargs: neon_reply(500)), guard, max_usd=Decimal('2'),
                     now=lambda: DAYTIME)
    holds = [h for h in guard.ledger.document['reservations'].values()]
    # Text 300 counted, the photo's 1091, two clips of 40.009 s at 41 x 32 each, the 256 allowance.
    assert {h['request_context']['admitted_input_tokens'] for h in holds} == {300 + 1091 + 2 * 41 * 32 + 256}
    assert {Decimal(h['max_gross_usd']) for h in holds} == {Decimal('0.057813')}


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


def test_export_writes_the_answers_to_a_private_file_outside_a_checkout(tmp_path, monkeypatch, capsys):
    monkeypatch.delenv('GITHUB_ACTIONS', raising=False)
    (tmp_path / 'in').mkdir()
    store = loaded(tmp_path / 'in')
    run(store)
    monkeypatch.setattr(nl, '_store', lambda: store)
    out = tmp_path / 'answers.json'
    assert nl.main(['export', str(out)]) == 0
    answers = json.loads(out.read_text())
    assert len(answers) == 6 and answers[0]['question'] == 'day:day-1:stored'
    assert 'clips' not in json.dumps(answers) and stat.S_IMODE(os.stat(out).st_mode) == 0o600
    assert capsys.readouterr().out == '[neon_listens] answers=6\n'
    assert nl.main(['export', str(out)]) == 2
    inside = nl.ROOT / 'neon-answers.json'
    assert nl.main(['export', str(inside)]) == 2 and not inside.exists()
