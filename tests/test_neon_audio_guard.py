"""Neon may hear short ADTS AAC audio, only when a caller asks for it in code; synthetic sound only."""
import copy
from decimal import Decimal
from fractions import Fraction
from types import SimpleNamespace

import pytest
from google.genai import types

from src.zeitgeist import owner_reasons
from src.zeitgeist import spend_guard
from src.zeitgeist.automatic_spend import digest
from src.zeitgeist.gemini_tariff import normalize_gemini_tariff
from src.zeitgeist.spend_guard import (
    HYDROGEN_OPERATION, NEON_MODEL, NEON_OPERATION, SpendBlocked, adts_seconds, guard_genai_client,
    refused_before_dispatch)
from tests import test_gemini38_contract as base
from tests import test_neon_guard as legacy
from tests.test_gemini_tariff_optional_sections import in_section, once, page
from tests.test_neon_compatibility import NEON_VERSION, listed, neon_guard, neon_successor, only_record
from tests.test_optional_operations import guard_for
from tests.test_successor_compatibility import refreshed

RAW_RATE = 'Only bounded inline raster images are priced'
MEASURE = 'Inline audio must be one measured ADTS AAC stream'
MODEL_ONLY = 'Inline audio tariff is verified only for Gemini 4 Neon'
PARTS = 'Inline audio part count exceeds verified policy'
SECONDS = 'Inline audio exceeds the allowed seconds'
ALLOWANCE = 'Audio allowance must be whole seconds from 1 to 90'
RATES = (96000, 88200, 64000, 48000, 44100, 32000, 24000, 22050, 16000, 12000, 11025, 8000, 7350)
# The first six frames of a 44.1 kHz mono sine tone made with macOS afconvert -f adts -d aac (synthetic).
REAL_FRAMES = bytes.fromhex(
    'fff9506001600000d04007fff95060102000014099dc3db3158a216f6f8f3d7c2e1b43ad03797ff5e05f0011ebc0a4221fd681407f'
    'ceed1908e4973751e9f897dd9d3079c4d357838c01ce26157eddd00739985514a538415ab36da6c602d4b6994828882ad534930100'
    '33b3b991fc9bee6ee1226f67f73965777134ea50c73d5ab50d7298d5ab5001500038fff95060108000012cd5acc45a0a188e83130'
    '25efbcade796bafdde6fa484d10c40b95331016888799c6295a52b4a56961b66885943dfdfdfdc4f4f62a79acaec2868dddd7750b'
    '13ce50e963999b792ec8c718dbda7b52f52c65c94bac702c42f69a323e51ad18097cea88cb171c289da76d3467e4ce275bdb867bb'
    '82c203f07e49b4d9cfff950600a2000011a15ace03210090e2906b3bdfbfa7fb75fcbab8e40954b94d02070090bd29b914dc8e7a5'
    '2075a46b34a9070fd4ffa9ef5ebd9debdf4c0accb56cef5ebcef0001000ac40173b000051cfff950600c8000012015ace03410110'
    'e6b04afdf3dfd3fdf5ff2e8379a736a42e5240c3e696a82cf495a9a63276da4cacd0ac28030303031b455fd370664dd02489925c7'
    'd5409e6acd995180064fdde7d77e616df500073e80dc11002002880aa636d4e0fff95060096000011c15ace044080d86431180c46'
    '0d3c7af9edff9ffa74b374a172a30c6047147d61d691ad235a4f5399887ca0039461525854520e2291728b9448445a80081324000'
    '1270')


def frame(rate=44100, channels=2, payload=b'\x21\x10', blocks=0, crc=False, length=None):
    """One ADTS frame: the 12-bit sync word, MPEG-4, layer 0, AAC LC, then the frame length and the block count."""
    size = 9 if crc else 7
    length = size + len(payload) if length is None else length
    header = bytes([0xFF, 0xF0 | (0 if crc else 1), (1 << 6) | (RATES.index(rate) << 2) | (channels >> 2),
                    ((channels & 3) << 6) | (length >> 11), (length >> 3) & 0xFF, ((length & 7) << 5) | 0x1F,
                    0xFC | blocks])
    return header + (b'\x00\x00' if crc else b'') + payload


def stream(frames, **kwargs):
    return b''.join(frame(**kwargs) for _ in range(frames))


def clip(frames=100, **kwargs):
    return types.Part.from_bytes(data=stream(frames, **kwargs), mime_type='audio/aac')


def frames_for(seconds, rate=44100):
    return -(-seconds * rate // 1024)


def contents(*parts):
    return ['A synthetic listening question', *parts]


def admit(contents_, allowance=None, budget=None, count=None, operation=NEON_OPERATION):
    budget = budget or legacy.guard()
    request = dict(legacy.request(contents_), model=operation.split(':', 1)[1])
    bounded = budget.bounded_genai_request(operation, request)
    extra = {} if allowance is None else {'max_input_audio_seconds': allowance}
    return budget.counted_genai_admission(operation, bounded, count or legacy.counter(40, 30), **extra)


def refused(reason, *args, **kwargs):
    with pytest.raises(SpendBlocked) as caught:
        admit(*args, **kwargs)
    assert str(caught.value) == reason
    return caught.value


# The length walk


def test_a_real_encoder_stream_is_walked_to_its_last_byte():
    assert adts_seconds(REAL_FRAMES) == Fraction(6 * 1024, 44100)


def test_the_length_is_frames_times_1024_over_the_header_rate():
    assert adts_seconds(stream(100)) == Fraction(102400, 44100)
    assert adts_seconds(stream(100, rate=22050)) == 2 * adts_seconds(stream(100))
    assert adts_seconds(stream(7, rate=8000, channels=1)) == Fraction(7 * 1024, 8000)
    assert adts_seconds(stream(3, crc=True)) == Fraction(3 * 1024, 44100)


def test_a_stream_whose_rate_changes_is_refused():
    for changed in (stream(5) + stream(5, rate=22050), stream(5, rate=22050) + stream(5)):
        with pytest.raises(SpendBlocked, match=MEASURE):
            adts_seconds(changed)


def test_a_stream_whose_channel_setting_changes_is_refused():
    with pytest.raises(SpendBlocked, match=MEASURE):
        adts_seconds(stream(5) + stream(5, channels=1))


@pytest.mark.parametrize('blocks', [1, 2, 3])
def test_a_frame_with_more_than_one_raw_data_block_is_refused(blocks):
    for data in (frame(blocks=blocks), stream(3) + frame(blocks=blocks) + stream(3)):
        with pytest.raises(SpendBlocked, match=MEASURE):
            adts_seconds(data)


ID3 = b'ID3\x04\x00\x00\x00\x00\x00\x0a' + b'\x00' * 10


@pytest.mark.parametrize('data', [
    b'', b'\x00', ID3 + stream(5), stream(5) + b'TAG' + b'\x00' * 125, b'\x00' + stream(5), stream(5) + b'\x00',
    stream(5)[:-1], stream(5) + frame()[:6], frame()[:6], stream(5) + frame(length=40),
    frame(length=7) + stream(2), frame(length=6) + stream(2),
    bytes([0xFF, 0xF3]) + stream(1)[2:],  # layer 1
    bytes([0xFE, 0xF1]) + stream(1)[2:],  # sync word broken
    bytes([0xFF, 0xF1, 0x40 | (13 << 2)]) + stream(1)[3:],  # reserved rate
    b'RIFF' + b'\x00' * 40,
], ids=['empty', 'one-byte', 'id3-start', 'id3v1-end', 'byte-before', 'byte-after', 'truncated-end',
        'half-header-end', 'header-only', 'length-past-end', 'no-payload', 'length-inside-header', 'layer',
        'sync', 'reserved-rate', 'wav'])
def test_leftover_truncated_or_damaged_bytes_are_refused(data):
    with pytest.raises(SpendBlocked, match=MEASURE):
        adts_seconds(data)


def test_audio_that_is_not_bytes_is_refused():
    with pytest.raises(SpendBlocked, match=MEASURE):
        adts_seconds(bytearray(stream(3)))


# Off by default


@pytest.mark.parametrize('mime', ['audio/aac', 'audio/wav', 'audio/mp3'])
def test_without_an_allowance_audio_is_refused_exactly_as_before(mime):
    part = types.Part.from_bytes(data=stream(10), mime_type=mime)
    error = refused(RAW_RATE, contents(part))
    assert error.public_diagnostics['code'] == 'only-bounded-inline-raster-images-are-priced'


def test_guard_genai_client_without_an_allowance_calls_the_three_argument_admission():
    seen = []

    class Guard:
        automatic_accounting_enabled = False

        def bounded_genai_request(self, operation, kwargs, **_):
            return kwargs

        def counted_genai_admission(self, operation, bounded, count_tokens):
            seen.append(operation)
            return {'maximum': '0.01', 'reference': 'ref'}

        def call(self, provider, operation, maximum, fn, *, expected_reference=None):
            return fn()

    raw = SimpleNamespace(models=SimpleNamespace(generate_content=lambda **kw: 'reply', count_tokens=None))
    assert guard_genai_client(raw, Guard()).models.generate_content(model=NEON_MODEL, contents='x') == 'reply'
    assert seen == [NEON_OPERATION]


@pytest.mark.parametrize('allowance', [0, 91, -1, True, 1.5, '40', Decimal('40')])
def test_an_allowance_must_be_whole_seconds_from_1_to_90(allowance):
    error = refused(ALLOWANCE, contents(clip()), allowance=allowance)
    assert error.public_diagnostics['code'] == 'invalid-audio-allowance'


# With an allowance


def test_neon_admits_measured_audio_at_32_tokens_a_second_above_the_text_count():
    budget = legacy.guard()
    counted = admit(contents(clip(frames_for(2))), allowance=5, budget=budget, count=legacy.counter(40, 30))
    # 2.0 s exactly rounds up to 3 s only when the stream runs past it: 87 frames are 2.02 s.
    assert counted['admitted_input_tokens'] == 30 + 3 * 32 + 256
    assert Decimal(counted['maximum']) == (Decimal(30 + 96 + 256) * Decimal('3.00') + Decimal(6000) * Decimal('15.00')) / 1000000
    assert budget.snapshot()['reservation_count'] == 0


def test_a_full_count_above_the_floor_is_used():
    counted = admit(contents(clip(frames_for(2))), allowance=5, count=legacy.counter(900, 30))
    assert counted['admitted_input_tokens'] == 900 + 256


def test_each_part_is_rounded_up_on_its_own_and_images_keep_their_floor():
    first, second = clip(frames_for(40)), clip(frames_for(40, 22050), rate=22050)
    counted = admit(contents(base.thumbnail(), first, second), allowance=81, count=legacy.counter(500, 300))
    assert counted['admitted_input_tokens'] == 300 + 1091 + 41 * 32 + 41 * 32 + 256


def test_a_two_clip_call_with_40_second_clips_is_held_at_this_figure():
    budget = legacy.guard()
    request = legacy.request(['A synthetic day', base.thumbnail(), 'The first piece:', clip(frames_for(40)),
                              'The second piece:', clip(frames_for(40))],
                             config={'response_mime_type': 'application/json', 'max_output_tokens': 6000})
    bounded = budget.bounded_genai_request(NEON_OPERATION, request)
    counted = budget.counted_genai_admission(NEON_OPERATION, bounded, legacy.counter(300, 300),
                                             max_input_audio_seconds=81)
    assert counted['admitted_input_tokens'] == 300 + 1091 + 2 * 41 * 32 + 256 == 4271
    assert Decimal(counted['maximum']) == Decimal('0.102813')


def test_the_total_may_reach_the_allowance_and_not_pass_it():
    two = frames_for(2, 8000)   # 16 frames at 8 kHz: 2.048 s
    assert admit(contents(clip(two, rate=8000), clip(two, rate=8000)), allowance=5)['admitted_input_tokens']
    refused(SECONDS, contents(clip(two, rate=8000), clip(two, rate=8000)), allowance=4)
    # The sum is exact: two 40.009 s clips fit in 81 although each rounds up to 41 for the price.
    admit(contents(clip(frames_for(40)), clip(frames_for(40))), allowance=81)
    refused(SECONDS, contents(clip(frames_for(40)), clip(frames_for(40))), allowance=80)


def test_more_than_two_audio_parts_are_refused():
    error = refused(PARTS, contents(clip(5), clip(5), clip(5)), allowance=90)
    assert error.public_diagnostics['code'] == 'inline-audio-part-count-exceeds-verified-policy'


@pytest.mark.parametrize('operation', [HYDROGEN_OPERATION, 'generate_content:gemini-3.8-flash'])
def test_audio_on_any_other_model_is_refused(operation):
    budget = legacy.guard()
    hydrogen = copy.deepcopy(budget.ledger.document['providers']['gemini']['request_limits'][NEON_OPERATION])
    hydrogen.update(input_token_usd_per_million='1.50', output_token_usd_per_million='7.50', thinking_level='high')
    budget.ledger.document['providers']['gemini']['request_limits'][HYDROGEN_OPERATION] = hydrogen
    budget.ledger.document['providers']['gemini']['operation_caps_usd'][HYDROGEN_OPERATION] = '0.143304'
    error = refused(MODEL_ONLY, contents(clip()), allowance=10, budget=budget, operation=operation)
    assert error.public_diagnostics['code'] == 'inline-audio-tariff-is-not-verified-for-this-model'


@pytest.mark.parametrize('mime', ['audio/wav', 'audio/mp3', 'audio/mpeg', 'audio/x-aac', 'audio/ogg'])
def test_other_audio_types_are_refused_with_an_allowance(mime):
    refused(RAW_RATE, contents(types.Part.from_bytes(data=stream(10), mime_type=mime)), allowance=10)


def test_unmeasurable_aac_is_refused_with_an_allowance():
    error = refused(MEASURE, contents(types.Part.from_bytes(data=ID3 + stream(10), mime_type='audio/aac')),
                    allowance=10)
    assert error.public_diagnostics['code'] == 'inline-audio-must-be-measured-adts-aac'


def test_the_new_reasons_are_public_and_resolve():
    reasons = spend_guard.SpendBlocked._PUBLIC_REASONS
    expected = {MEASURE: 'inline-audio-must-be-measured-adts-aac',
                MODEL_ONLY: 'inline-audio-tariff-is-not-verified-for-this-model',
                PARTS: 'inline-audio-part-count-exceeds-verified-policy',
                SECONDS: 'inline-audio-exceeds-the-allowed-seconds',
                ALLOWANCE: 'invalid-audio-allowance'}
    for message, code in expected.items():
        assert reasons[message] == code
        out, reason = owner_reasons.resolve(stage='spend_maintenance', code=code)
        # Classed with their image counterparts: a safety rule, not a price, policy or money problem.
        assert out == code and reason.cls == 'owner-approve'


# Through the automatic guard


def audio_reply(prompt_tokens, candidates=40, thoughts=300, version=NEON_VERSION):
    return types.GenerateContentResponse(
        response_id='synthetic-audio-response', model_version=version,
        candidates=[types.Candidate(content=types.Content(role='model', parts=[types.Part(text='{"belongs": 1}')]))],
        usage_metadata={
            'prompt_token_count': prompt_tokens, 'candidates_token_count': candidates,
            'thoughts_token_count': thoughts, 'total_token_count': prompt_tokens + candidates + thoughts,
            'prompt_tokens_details': [{'modality': 'TEXT', 'token_count': 300},
                                      {'modality': 'IMAGE', 'token_count': 1091},
                                      {'modality': 'AUDIO', 'token_count': prompt_tokens - 1391}],
            'candidates_tokens_details': [{'modality': 'TEXT', 'token_count': candidates}]})


def listening_client(guard, prompt_tokens, allowance=81, count=None):
    calls = []

    def generate(**kwargs):
        calls.append(kwargs)
        return audio_reply(prompt_tokens)
    raw = SimpleNamespace(models=SimpleNamespace(generate_content=generate,
                                                 count_tokens=count or legacy.counter(2900, 300)))
    extra = {} if allowance is None else {'max_input_audio_seconds': allowance}
    return guard_genai_client(raw, guard, **extra), calls


def ask(api):
    return api.models.generate_content(
        model=NEON_MODEL, contents=['A synthetic day', base.thumbnail(), clip(frames_for(40)), clip(frames_for(40))],
        config={'response_mime_type': 'application/json', 'max_output_tokens': 3000})


ADMITTED = 300 + 1091 + 2 * 41 * 32 + 256


def test_the_allowance_reaches_the_automatic_admission_and_a_normal_reply_settles():
    guard = neon_guard()
    api, calls = listening_client(guard, ADMITTED - 400)
    assert ask(api).response_id == 'synthetic-audio-response' and len(calls) == 1
    record = only_record(guard)
    assert record['request_context']['admitted_input_tokens'] == ADMITTED
    assert Decimal(record['max_gross_usd']) == (Decimal(ADMITTED) * 3 + Decimal(3000) * 15) / 1000000
    assert record['status'] == 'settled'
    assert Decimal(record['actual_gross_usd']) == (Decimal(ADMITTED) * 3 + Decimal(340) * 15) / 1000000
    assert guard.ledger.document.get('reconciliation_required') is not True


def test_without_the_allowance_the_automatic_guard_refuses_audio_before_dispatch():
    guard = neon_guard()
    api, calls = listening_client(guard, ADMITTED, allowance=None)
    with pytest.raises(SpendBlocked) as caught:
        ask(api)
    assert str(caught.value) == RAW_RATE and refused_before_dispatch(caught.value) and calls == []
    assert guard.ledger.document.get('reservations', {}) == {}


def test_a_prompt_bill_above_the_admitted_figure_inside_the_hold_settles_at_the_bill_as_for_text():
    guard = neon_guard()
    api, _ = listening_client(guard, ADMITTED + 50)
    ask(api)
    record = only_record(guard)
    assert record['status'] == 'settled'
    assert record['usage_receipt']['prompt_tokens_over_admitted'] == 50
    assert Decimal(record['actual_gross_usd']) == (Decimal(ADMITTED + 50) * 3 + Decimal(340) * 15) / 1000000


def test_a_prompt_bill_above_the_hold_freezes_the_month_as_for_text():
    guard = neon_guard()
    api, calls = listening_client(guard, ADMITTED + 20000)
    with pytest.raises(SpendBlocked) as caught:
        ask(api)
    assert refused_before_dispatch(caught.value) is False and len(calls) == 1
    assert guard.ledger.document['reconciliation_required'] is True
    assert only_record(guard)['status'] == 'reserved'


# The published tariff


NEON_HEADING = '## Gemini 4 Neon  '
USD = chr(36)


@pytest.mark.parametrize('edit', [
    once('* ' + USD + '3.00\n', '* ' + USD + '3.00 (text / image / video)   \n  ' + USD + '6.00 (audio)\n'),
    once('* ' + USD + '3.00\n', '* ' + USD + '3.00 (text / image / video / audio)\n'),
    once('* Output price', '* Audio input price\n  * Not available\n  * ' + USD + '6.00\n\n  ---\n\n  * Output price'),
], ids=['audio-own-price-in-the-row', 'modalities-named-in-the-row', 'audio-row'])
def test_a_page_that_prices_neon_audio_apart_makes_neon_unavailable(edit):
    contract = normalize_gemini_tariff(in_section(NEON_HEADING, edit))
    assert NEON_OPERATION not in contract['operations']
    assert HYDROGEN_OPERATION in contract['operations']
    ledger, policy = neon_successor()

    def observed(policy, obs):
        obs['price_snapshots']['gemini'] = dict(obs['price_snapshots']['gemini'], contract=contract,
                                                sha256=digest(contract))
        return obs
    guard = guard_for(refreshed(ledger, policy, observed(policy, listed(policy))), policy)
    assert guard.ledger.document['providers']['gemini']['disabled_operations'] == [NEON_OPERATION]
    api, calls = listening_client(guard, ADMITTED)
    with pytest.raises(SpendBlocked) as caught:
        ask(api)
    assert refused_before_dispatch(caught.value) and calls == []
