"""The catalogue holds the limits and per-call caps the live spend policy holds today, written out here as literals."""
from decimal import Decimal

import pytest

from src.spend.catalogue import CATALOGUE

D = Decimal
FLASH_LEVELS = ('low', 'medium', 'high')
GEMINI_4_LEVELS = ('low', 'medium', 'high', 'xhigh')
# name: (text rate, output rate, cap, input tokens, bytes, images, output tokens, tokens per image, thinking levels)
GEMINI = {
    'generate_content:gemini-3.8-flash': ('1.50', '7.50', '0.109554', 65536, 2000000, 9, 1500, 1120, FLASH_LEVELS),
    'generate_content:gemini-4-hydrogen': ('1.50', '7.50', '0.143304', 65536, 2000000, 9, 6000, 1091, GEMINI_4_LEVELS),
    'generate_content:gemini-4-neon': ('3.00', '15.00', '0.286608', 65536, 2000000, 9, 6000, 1091, GEMINI_4_LEVELS),
    'embed_content:gemini-embedding-001': ('0.15', '0', '0.03072', 204800, 4194304, 0, 0, 0, ()),
    'embed_content:gemini-embedding-2': ('0.20', '0', '0.04096', 204800, 4194304, 0, 0, 0, ()),
}


@pytest.mark.parametrize('name', GEMINI)
def test_each_gemini_operation_equals_the_live_policy(name):
    text, output, cap, tokens, size, images, output_tokens, per_image, levels = GEMINI[name]
    entry = CATALOGUE.operation(name)
    assert entry.provider == 'gemini'
    assert entry.max_cost == D(cap)
    assert entry.input_rate('text') == entry.input_rate('image') == D(text)  # images are billed at the text rate
    assert entry.output_rate == D(output)
    assert (entry.max_input_tokens, entry.max_input_bytes, entry.max_input_images) == (tokens, size, images)
    assert (entry.max_output_tokens, entry.image_tokens_per_image, entry.thinking_levels) == (
        output_tokens, per_image, levels)


def test_bfl_costs_the_approved_price_of_one_image():
    entry = CATALOGUE.operation('generate_image:flux-3-image')
    assert entry.provider == 'bfl'
    assert entry.unit_rate == entry.max_cost == D('0.07')


def test_apify_is_capped_at_twenty_handles_of_five_posts_at_the_post_price():
    entry = CATALOGUE.operation('instagram-post-scraper')
    assert entry.provider == 'apify'
    assert entry.max_cost == 20 * 5 * D('0.002') == D('0.20')


def test_the_table_has_exactly_the_live_operations():
    assert {entry.name for entry in CATALOGUE.operations} == set(GEMINI) | {
        'generate_image:flux-3-image', 'instagram-post-scraper'}


def test_no_live_operation_has_an_audio_rate():
    assert all(entry.input_rate('audio') is None for entry in CATALOGUE.operations)


def test_every_token_operation_cap_is_its_full_input_window_plus_its_output_allowance():
    for entry in CATALOGUE.operations:
        if entry.input_rates:
            rate = max(rate for _, rate in entry.input_rates)
            full = (entry.max_input_tokens * rate + entry.max_output_tokens * entry.output_rate) / 10**6
            assert entry.max_cost == full, entry.name


def test_an_operation_that_is_not_in_the_table_is_not_found():
    with pytest.raises(KeyError):
        CATALOGUE.operation('generate_content:gemini-9-unlisted')
