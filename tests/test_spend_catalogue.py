"""The catalogue holds the limits and per-call caps the live spend policy holds today.

The live values are rebuilt from the code that pins them (spend_guard, spend_successor, automatic_spend) and from
the fixtures that mirror the installed policy. Where the live policy differs from a fixture (Hydrogen's output cap
and image floor, the embeddings' byte limit), the test states the live value.
"""
import dataclasses
from decimal import Decimal

import pytest

from src.spend.catalogue import CATALOGUE
from src.zeitgeist import automatic_spend as auto
from src.zeitgeist import spend_guard as guard
from src.zeitgeist.collectors import MAX_APIFY_BATCH_HANDLES
from src.zeitgeist.spend_successor import (
    APIFY_APPROVED_PRICING_TERMS, EMBEDDING_001_OPERATION, FLASH_OPERATION, embedding2_operation, flash_cap_usd,
    hydrogen_operation, neon_operation)
from tests import test_automatic_spend, test_gemini38_contract
from tests.test_spend_successor import installed

D = Decimal


def live_gemini():
    """(operation, cap, limits) of every Gemini operation, as the installed policy would hold it."""
    flash = dict(test_gemini38_contract.limits(), input_token_usd_per_million='1.50',
                 output_token_usd_per_million='7.50')
    flash_cap = flash_cap_usd(flash, guard.GEMINI_38_2027_TARIFF)
    embedding_001 = dict(installed()[1]['providers']['gemini']['account']['request_limits'][EMBEDDING_001_OPERATION],
                         max_input_bytes=4194304)
    hydrogen = hydrogen_operation(flash, model_version='x', tokens_per_image=1091, max_output_tokens=6000,
                                  thinking_level='high')
    neon = neon_operation(flash, model_version='x', tokens_per_image=1091, max_output_tokens=6000,
                          thinking_level='medium')
    return [(FLASH_OPERATION, flash_cap, flash), (EMBEDDING_001_OPERATION, '0.03072', embedding_001), hydrogen, neon,
            embedding2_operation(embedding_001)]


@pytest.mark.parametrize('name, cap, limits', live_gemini(), ids=lambda value: value if isinstance(value, str) else '')
def test_each_gemini_operation_equals_the_live_policy(name, cap, limits):
    entry = CATALOGUE.operation(name)
    assert entry.provider == 'gemini'
    assert entry.max_cost == D(cap)
    assert entry.input_rate('text') == D(limits['input_token_usd_per_million'])
    assert entry.output_rate == D(limits['output_token_usd_per_million'])
    assert entry.max_input_tokens == limits['max_input_tokens']
    assert entry.max_input_bytes == limits['max_input_bytes']
    assert entry.max_output_tokens == limits.get('max_output_tokens', 0)
    assert entry.max_input_images == limits.get('max_input_images', 0)
    assert entry.image_tokens_per_image == limits.get('image_tokens_per_image', 0)


def test_flash_is_booked_at_its_2027_rate():
    entry = CATALOGUE.operation(FLASH_OPERATION)
    assert (entry.input_rate('text'), entry.output_rate) == guard.GEMINI_38_2027_TARIFF
    assert entry.max_cost == D('0.109554')


def test_thinking_levels_equal_the_reviewed_lists():
    assert CATALOGUE.operation(FLASH_OPERATION).thinking_levels == guard.GEMINI_3_THINKING_LEVELS['gemini-3.8-flash']
    for model, terms in guard.GEMINI_4.items():
        assert CATALOGUE.operation('generate_content:' + model).thinking_levels == terms.thinking_levels


def test_the_gemini_4_output_allowances_stay_inside_the_reviewed_ladder():
    for model in guard.GEMINI_4:
        assert CATALOGUE.operation('generate_content:' + model).max_output_tokens in guard.HYDROGEN_OUTPUT_TOKENS


def test_no_live_operation_has_an_audio_rate():
    assert all(entry.input_rate('audio') is None for entry in CATALOGUE.operations)


def test_bfl_costs_the_approved_price_of_one_image():
    entry = CATALOGUE.operation(auto.BFL_OPERATION)
    assert entry.provider == 'bfl'
    assert entry.unit_rate == entry.max_cost == D(test_automatic_spend.bfl_contract()['unit_price_usd'])


def test_apify_is_capped_at_the_collectors_largest_batch():
    entry = CATALOGUE.operation(auto.APIFY_OPERATION)
    posts = MAX_APIFY_BATCH_HANDLES * 5
    free_post = D(APIFY_APPROVED_PRICING_TERMS['event_prices_usd']['post']['FREE'])
    floor = D(APIFY_APPROVED_PRICING_TERMS['minimum_run_charge_cap_usd']) * D('1.30')
    assert entry.provider == 'apify'
    assert entry.max_cost == auto.apify_run_limit(posts, free_post, floor) == D('0.2')


def test_the_table_has_exactly_the_live_operations():
    assert {entry.name for entry in CATALOGUE.operations} == {
        FLASH_OPERATION, EMBEDDING_001_OPERATION, guard.HYDROGEN_OPERATION, guard.NEON_OPERATION,
        guard.EMBEDDING_2_OPERATION, auto.BFL_OPERATION, auto.APIFY_OPERATION}


def test_every_token_operation_cap_is_its_full_input_window_plus_its_output_allowance():
    for entry in CATALOGUE.operations:
        if entry.input_rates:
            rate = max(rate for _, rate in entry.input_rates)
            full = (entry.max_input_tokens * rate + entry.max_output_tokens * entry.output_rate) / 10**6
            assert entry.max_cost == full, entry.name


def test_money_is_decimal_everywhere():
    for entry in CATALOGUE.operations:
        assert isinstance(entry.max_cost, Decimal) and isinstance(entry.output_rate, Decimal)
        assert all(isinstance(rate, Decimal) for _, rate in entry.input_rates)


def test_the_table_cannot_be_changed_in_place():
    entry = CATALOGUE.operation(guard.NEON_OPERATION)
    with pytest.raises(dataclasses.FrozenInstanceError):
        entry.max_cost = D(0)
    with pytest.raises(dataclasses.FrozenInstanceError):
        CATALOGUE.operations = ()
    with pytest.raises(KeyError):
        CATALOGUE.operation('generate_content:gemini-9-unlisted')
