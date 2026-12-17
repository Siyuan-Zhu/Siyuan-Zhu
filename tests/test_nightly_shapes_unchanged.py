"""The nightly request shapes are bounded and admitted exactly as before, with or without an audio allowance."""
from decimal import Decimal
from types import SimpleNamespace

import pytest
from google.genai import types

from src.zeitgeist.spend_guard import guard_genai_client
from tests import test_gemini38_contract as base
from tests.test_neon_compatibility import NEON_VERSION, neon_guard, only_record
from tests.test_successor_compatibility import HYDROGEN_VERSION

VERSIONS = {'gemini-3.8-flash': 'gemini-3.8-flash', 'gemini-4-hydrogen': HYDROGEN_VERSION,
            'gemini-4-neon': NEON_VERSION}


def config(output, level):
    return {'automatic_continuation': False, 'http_options': {'retry_options': {'attempts': 1}, 'timeout': 300000},
            'max_output_tokens': output, 'media_resolution': 'MEDIA_RESOLUTION_HIGH',
            'response_mime_type': 'application/json', 'thinking_config': {'thinking_level': level}}


# (model, images): countTokens calls, admitted input tokens, hold in USD, dispatched config. The full count is 900
# and the text count 200, so three images take each model's image floor.
EXPECTED = {
    ('gemini-3.8-flash', 0): (1, 900, '0.0063', config(1500, 'low')),
    ('gemini-3.8-flash', 3): (2, 200 + 3 * 1120, '0.008295', config(1500, 'low')),
    ('gemini-4-hydrogen', 0): (1, 900 + 256, '0.046734', config(6000, 'high')),
    ('gemini-4-hydrogen', 3): (2, 200 + 3 * 1091 + 256, '0.0505935', config(6000, 'high')),
    ('gemini-4-neon', 0): (1, 900 + 256, '0.093468', config(6000, 'medium')),
    ('gemini-4-neon', 3): (2, 200 + 3 * 1091 + 256, '0.101187', config(6000, 'medium')),
}


def generate(model, images, allowance):
    guard, calls, counts = neon_guard(), [], []

    def generate_content(**kwargs):
        calls.append(kwargs)
        return types.GenerateContentResponse(response_id='synthetic-response', model_version=VERSIONS[model],
            usage_metadata={'prompt_token_count': 10, 'candidates_token_count': 5, 'thoughts_token_count': 2,
                            'total_token_count': 17})

    def count_tokens(**kwargs):
        counts.append(kwargs['contents'])
        return SimpleNamespace(total_tokens=900 if len(counts) == 1 else 200)
    raw = SimpleNamespace(models=SimpleNamespace(generate_content=generate_content, count_tokens=count_tokens))
    extra = {} if allowance is None else {'max_input_audio_seconds': allowance}
    contents = ('A synthetic editorial commission' if not images
                else ['A synthetic photo judgement'] + [base.thumbnail() for _ in range(images)])
    guard_genai_client(raw, guard, **extra).models.generate_content(
        model=model, contents=contents, config={'response_mime_type': 'application/json'})
    assert len(calls) == 1 and calls[0]['contents'] == contents and calls[0]['model'] == model
    return calls[0], len(counts), only_record(guard)


@pytest.mark.parametrize('allowance', [None, 81])
@pytest.mark.parametrize('shape', sorted(EXPECTED))
def test_nightly_shapes_keep_their_bounded_request_and_admission(shape, allowance):
    counts, tokens, hold, expected_config = EXPECTED[shape]
    call, counted, record = generate(*shape, allowance)
    assert call['config'] == expected_config
    assert counted == counts
    assert record['request_context']['admitted_input_tokens'] == tokens
    assert Decimal(record['max_gross_usd']) == Decimal(hold)
    assert record['status'] == 'settled'


EMBEDDINGS = {'gemini-embedding-001': ['task: clustering | query: a synthetic headline'],
              'gemini-embedding-2': [types.Content(parts=[types.Part(text='task: clustering | query: a synthetic headline')])]}

# 12 counted tokens at 0.15 and 0.20 USD per million.
EMBEDDING_HOLDS = {'gemini-embedding-001': '0.0000018', 'gemini-embedding-2': '0.0000024'}


@pytest.mark.parametrize('allowance', [None, 81])
@pytest.mark.parametrize('model', sorted(EMBEDDINGS))
def test_nightly_embeddings_keep_their_admission(model, allowance):
    guard, calls = neon_guard(), []

    def embed_content(**kwargs):
        calls.append(kwargs)
        return types.EmbedContentResponse(embeddings=[types.ContentEmbedding(values=[0.5] * 768)])
    raw = SimpleNamespace(models=SimpleNamespace(embed_content=embed_content,
                                                 count_tokens=lambda **kwargs: SimpleNamespace(total_tokens=12)))
    extra = {} if allowance is None else {'max_input_audio_seconds': allowance}
    guard_genai_client(raw, guard, **extra).models.embed_content(model=model, contents=EMBEDDINGS[model],
                                                                 config={'output_dimensionality': 768})
    record = only_record(guard)
    assert len(calls) == 1
    assert calls[0]['config'] == {'output_dimensionality': 768,
                                  'http_options': {'timeout': 300000, 'retry_options': {'attempts': 1}}}
    assert calls[0]['contents'] == EMBEDDINGS[model]
    assert record['request_context']['admitted_input_tokens'] == 12
    assert Decimal(record['max_gross_usd']) == Decimal(EMBEDDING_HOLDS[model])
