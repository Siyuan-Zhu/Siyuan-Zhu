"""The Markdown page with HTML tables that Google began serving in December 2026.

The saved page is the live response from https://aistudio.google.com/docs/pricing
on 2026-12-14. These tests pin two things: the parser reads this representation
to the same approved rates, and every price check that guarded the older
representations still fails closed on it.
"""
from pathlib import Path
import pytest
from src.zeitgeist.gemini_tariff import normalize_gemini_tariff
from src.zeitgeist.spend_guard import SpendBlocked

PAGE = (Path(__file__).parent / 'fixtures' / 'gemini-pricing-20261214.md').read_text(encoding='utf-8')
MARKDOC = (Path(__file__).parent / 'fixtures' / 'gemini-pricing-markdoc.txt').read_text(encoding='utf-8')


def _in_section(page, anchor, change):
    head, sep, tail = page.partition(anchor)
    assert sep, anchor
    return head + sep + change(tail)


def _flash(change):
    return lambda page: _in_section(page, '## Gemini 3.8 Flash {#gemini-3.8-flash}', change)


def test_live_page_reads_the_same_rates_as_the_last_markdoc_page():
    ops = normalize_gemini_tariff(PAGE)['operations']
    assert ops['generate_content:gemini-3.8-flash'] == normalize_gemini_tariff(MARKDOC)['operations']['generate_content:gemini-3.8-flash']
    assert ops['generate_content:gemini-3.8-flash']['input_token_usd_per_million'] == '0.75'
    assert ops['generate_content:gemini-3.8-flash']['output_token_usd_per_million'] == '3.75'
    assert ops['generate_content:gemini-3.8-flash']['future_input_token_usd_per_million'] == '1.5'
    assert ops['embed_content:gemini-embedding-001']['input_token_usd_per_million'] == '0.15'
    rates = {op: (v['input_token_usd_per_million'], v.get('output_token_usd_per_million')) for op, v in ops.items()}
    assert rates['generate_content:gemini-4-hydrogen'] == ('1.5', '7.5')
    assert rates['generate_content:gemini-4-neon'] == ('3', '15')
    assert rates['embed_content:gemini-embedding-2'] == ('0.2', None)


def test_the_page_is_recognised_by_its_section_anchors_alone():
    page = PAGE[PAGE.index('## Gemini 4 Carbon'):]
    assert normalize_gemini_tariff(page)['operations'] == normalize_gemini_tariff(PAGE)['operations']


def _labels_as_captions(section):
    """Move each tier label below its table and end the intro with a short plain line."""
    for tier in ('Standard', 'Batch'):
        head, sep, tail = section.partition('\n' + tier + '\n')
        end = tail.index('</table>') + len('</table>')
        section = head + '\n' + tail[:end] + '\n\n' + tier + '\n' + tail[end:]
    return section.replace('text-only use cases.\n', 'text-only use cases.\n\nPricing\n', 1)


def _labels_as_captions_after_a_label(section):
    return _labels_as_captions(section).replace('\nPricing\n', '\nContributor\n', 1)


def test_other_tier_prices_stay_out_of_the_standard_rates():
    # Batch and Flex publish half the Standard rate on this page; none of it may leak in.
    rows = normalize_gemini_tariff(PAGE)['standard_conditions']['gemini-3.8-flash']['standard_rows']
    assert not any('0.375' in cell for row in rows for cell in row)


@pytest.mark.parametrize('anchor', ['{% id="gemini-3.8-flash" %}', '{#gemini-3.8-flash}', '{ #gemini-3.8-flash }'])
def test_heading_anchor_syntax_does_not_change_the_rates(anchor):
    page = PAGE.replace('## Gemini 3.8 Flash {#gemini-3.8-flash}', '## Gemini 3.8 Flash ' + anchor)
    assert normalize_gemini_tariff(page)['operations'] == normalize_gemini_tariff(PAGE)['operations']


def test_a_changed_rate_is_read_as_the_new_rate_never_the_old_one():
    page = _flash(lambda t: t.replace('\u00240.75 through December 31, 2026.', '\u00240.95 through December 31, 2026.', 1))(PAGE)
    assert normalize_gemini_tariff(page)['operations']['generate_content:gemini-3.8-flash']['input_token_usd_per_million'] == '0.95'


@pytest.mark.parametrize('change', [
    _flash(lambda t: t.replace('Paid Tier, per 1M tokens in USD', 'Paid Tier, per 1K characters in USD', 1)),
    _flash(lambda t: t.replace('Input price', 'Unexpected fee', 1)),
    _flash(lambda t: t.replace('Output price (including thinking tokens)', 'Output price', 1)),
    _flash(lambda t: t.replace('</table>', '', 1)),
    _flash(lambda t: t.replace('\nStandard\n', '\n', 1)),
    _flash(lambda t: t.replace('\nStandard\n', '\nStandard pricing applies only to prompts under 200k tokens\n', 1)),
    _flash(lambda t: t.replace('<table>', '<table><tr><td><table></table></td></tr>', 1)),
    _flash(lambda t: t.replace('Free of charge', 'Free of charge<sup>*</sup>', 1)),
    _flash(lambda t: t.replace('\nStandard\n', '\nStandard\n\n> Rates below apply only to prompts up to 200k tokens.\n', 1)),
    _flash(lambda t: t.replace('\nBatch\n', '\nStandard\n', 1)),
    lambda p: _in_section(p, '## Gemini Embedding {#gemini-embedding}', _labels_as_captions),
    lambda p: _in_section(p, '## Gemini Embedding {#gemini-embedding}', _labels_as_captions_after_a_label),
    lambda p: _in_section(p, '## Gemini Embedding {#gemini-embedding}', lambda t: t.replace('\u00240.15', 'Free', 1)),
    lambda p: p.replace('`gemini-embedding-001`', '`wrong-model`'),
    lambda p: p.replace('`gemini-3.8-flash`', '`gemini-3.8-flash` `gemini-3.8-flash-preview`', 1),
    lambda p: p + p,
])
def test_unknown_missing_or_malformed_standard_terms_block(change):
    with pytest.raises(SpendBlocked):
        normalize_gemini_tariff(change(PAGE))


@pytest.mark.parametrize('change', [
    lambda t: t.replace('</table>', '', 1),
    lambda t: t.replace('Input price', 'Unexpected fee', 1),
    lambda t: t.replace('\nStandard\n', '\n', 1),
])
def test_trouble_in_a_new_model_section_leaves_only_that_model_out(change):
    page = _in_section(PAGE, '## Gemini 4 Hydrogen {#gemini-4-hydrogen}', change)
    ops, reference = normalize_gemini_tariff(page)['operations'], normalize_gemini_tariff(PAGE)['operations']
    assert 'generate_content:gemini-4-hydrogen' not in ops
    for kept in ('generate_content:gemini-3.8-flash', 'embed_content:gemini-embedding-001'):
        assert ops[kept] == reference[kept]
