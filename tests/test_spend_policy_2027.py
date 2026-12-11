"""The 2027 spend policy window, exact Gemini 3 model matching and refused cache controls.

Hydrogen and Neon publish rates with no end date, so the guard accepts them through the end of 2027 and keeps
re-checking the live price. An unknown gemini-3 model name never inherits the rules of a model that was reviewed,
and a request that names a cache is refused before any spend, because cache writes can bill on top of the
bounded per-call cap.
"""
import copy

import pytest

from src.zeitgeist import automatic_spend as auto, owner_reasons, spend_guard
from src.zeitgeist.spend_guard import SpendBlocked, sampling_controls_supported
from tests import test_gemini38_contract as flash_contract, test_hydrogen_guard as hydrogen, test_neon_guard as neon
from tests.test_install_december_successor import NOW as POLICY_NOW, installed, successor
from tests.test_spend_hardening import NOW as HARDENING_NOW, document, wrapper

END_OF_2027 = '2027-12-31T23:59:59Z'
class flash:  # the contract fixtures of 3.8 Flash, named for what the tests read
    guard = staticmethod(flash_contract.guard)
    OP = 'generate_content:gemini-3.8-flash'


GEMINI_4_TESTS = [pytest.param(hydrogen, id='hydrogen'), pytest.param(neon, id='neon')]


# ---- Hydrogen and Neon tariffs run through 2027 ------------------------------------------------------------

def test_the_gemini_4_tariffs_are_announced_through_the_end_of_2027():
    assert spend_guard.HYDROGEN_PRICING_ANNOUNCED_UNTIL == END_OF_2027
    assert spend_guard.NEON_PRICING_ANNOUNCED_UNTIL == END_OF_2027
    assert {terms.pricing_announced_until for terms in spend_guard.GEMINI_4.values()} == {END_OF_2027}
    assert auto.CASH_CEILING_USD == auto.money('30')


@pytest.mark.parametrize('module', GEMINI_4_TESTS)
def test_a_policy_valid_through_the_end_of_2027_is_admitted(module):
    budget = module.guard(mutate=lambda policy: policy.update(pricing_valid_until=END_OF_2027))
    bounded = budget.bounded_genai_request(module.OP, module.request())
    assert bounded['config']['max_output_tokens'] == module.guard().ledger.document['providers']['gemini'][
        'request_limits'][module.OP]['max_output_tokens']


@pytest.mark.parametrize('module', GEMINI_4_TESTS)
@pytest.mark.parametrize('until', ['2028-01-01T00:00:00Z', '2028-06-30T23:59:59Z'])
def test_a_policy_valid_past_the_announced_end_is_still_refused(module, until):
    budget = module.guard(mutate=lambda policy: policy.update(pricing_valid_until=until))
    with pytest.raises(SpendBlocked, match='pricing expires before bounded request completion'):
        budget.bounded_genai_request(module.OP, module.request())
    assert budget.snapshot()['reservation_count'] == 0


def test_the_whole_policy_validates_with_every_provider_valid_through_the_end_of_2027():
    _, old = installed()
    policy = successor(old)
    policy['valid_until'] = END_OF_2027
    policy['cash_ceiling_usd'] = '30.00'
    for name in ('apify', 'bfl', 'gemini'):
        policy['providers'][name]['price_valid_until'] = END_OF_2027
    limits = policy['providers']['gemini']['account']['request_limits']
    limits[hydrogen.OP] = dict(hydrogen.hydrogen_limits(), pricing_valid_until=END_OF_2027)
    limits[neon.OP] = dict(neon.neon_limits(), pricing_valid_until=END_OF_2027)
    assert auto.validate_policy(policy, auto.digest(policy), POLICY_NOW) == policy
    # The policy only validates the dates. The guard is what refused a Hydrogen or Neon tariff valid into 2027, so
    # each model is admitted here under the very date the validated policy carries.
    for module in (hydrogen, neon):
        until = limits[module.OP]['pricing_valid_until']
        budget = module.guard(mutate=lambda item: item.update(pricing_valid_until=until))
        assert budget.bounded_genai_request(module.OP, module.request())['model'] == module.MODEL


# ---- an unknown gemini-3 model name is not a reviewed model -------------------------------------------------

def unknown_model_guard(model):
    doc = document()
    account = doc['providers']['gemini']
    operation = 'generate_content:' + model
    account['operation_caps_usd'][operation] = '.1'
    account['request_limits'][operation] = copy.deepcopy(
        account['request_limits']['generate_content:gemini-3-flash-preview'])
    client, budget, _ = wrapper(doc)
    return budget, operation


@pytest.mark.parametrize('model', ['gemini-3.9-foo', 'gemini-3.8-flash-lite', 'gemini-3', 'gemini-3-pro-preview',
                                   'gemini-3.8-flash-002'])
def test_an_unknown_gemini_3_model_is_refused_before_spend(model):
    budget, operation = unknown_model_guard(model)
    with pytest.raises(SpendBlocked, match='Unverified Gemini 3 model policy') as caught:
        budget.bounded_genai_request(operation, {'model': model, 'contents': 'hi'})
    assert caught.value.public_diagnostics['code'] == 'unverified-gemini3-policy'
    assert budget.snapshot()['reservation_count'] == 0


def test_an_unknown_gemini_3_model_does_not_take_the_flash_thinking_levels():
    budget, operation = unknown_model_guard('gemini-3.9-foo')
    limits = budget.ledger.document['providers']['gemini']['request_limits'][operation]
    for level in ('low', 'medium', 'high', 'minimal'):
        limits['thinking_level'] = level
        with pytest.raises(SpendBlocked, match='Unverified Gemini 3 model policy'):
            budget.bounded_genai_request(operation, {'model': 'gemini-3.9-foo', 'contents': 'hi'})


@pytest.mark.parametrize('level', ['minimal', 'low', 'medium', 'high'])
def test_gemini_3_flash_preview_accepts_each_of_its_thinking_levels(level):
    doc = document()
    doc['providers']['gemini']['request_limits']['generate_content:gemini-3-flash-preview']['thinking_level'] = level
    _, budget, _ = wrapper(doc)
    bounded = budget.bounded_genai_request('generate_content:gemini-3-flash-preview',
                                           {'model': 'gemini-3-flash-preview', 'contents': 'hi'})
    assert bounded['config']['thinking_config'] == {'thinking_level': level}


@pytest.mark.parametrize('level', ['xhigh', 'none', '', None])
def test_gemini_3_flash_preview_refuses_a_level_it_does_not_have(level):
    doc = document()
    doc['providers']['gemini']['request_limits']['generate_content:gemini-3-flash-preview']['thinking_level'] = level
    _, budget, _ = wrapper(doc)
    with pytest.raises(SpendBlocked, match='Verified model-specific thinking level required'):
        budget.bounded_genai_request('generate_content:gemini-3-flash-preview',
                                     {'model': 'gemini-3-flash-preview', 'contents': 'hi'})


@pytest.mark.parametrize('level', ['low', 'medium', 'high'])
def test_gemini_3_8_flash_accepts_its_three_thinking_levels(level):
    budget = flash.guard()
    budget.ledger.document['providers']['gemini']['request_limits'][flash.OP]['thinking_level'] = level
    bounded = budget.bounded_genai_request(flash.OP, {'model': 'gemini-3.8-flash', 'contents': 'hi'})
    assert bounded['config']['thinking_config'] == {'thinking_level': level}


@pytest.mark.parametrize('level', ['minimal', 'xhigh'])
def test_gemini_3_8_flash_refuses_a_level_it_does_not_have(level):
    budget = flash.guard()
    budget.ledger.document['providers']['gemini']['request_limits'][flash.OP]['thinking_level'] = level
    with pytest.raises(SpendBlocked):
        budget.bounded_genai_request(flash.OP, {'model': 'gemini-3.8-flash', 'contents': 'hi'})


def test_sampling_controls_stay_unsupported_for_the_reviewed_models():
    for model in ('gemini-3.8-flash', 'gemini-3-flash-preview', 'gemini-4-hydrogen', 'gemini-4-neon'):
        assert sampling_controls_supported(model) is False
    assert sampling_controls_supported('gemini-2.5-flash') is True


# ---- explicit cache controls are refused before spend ----------------------------------------------------------

CACHE_REASON = 'Explicit Gemini cache controls are not permitted'


@pytest.mark.parametrize('config', [
    {'cached_content': 'cachedContents/abc'},
    {'cachedContent': 'cachedContents/abc'},
    {'cache_control': {'type': 'ephemeral'}},
    {'cacheControl': {'type': 'ephemeral'}},
])
def test_a_cache_option_in_the_config_is_refused_before_spend(config):
    client, budget, wrapped = wrapper()
    with pytest.raises(SpendBlocked, match=CACHE_REASON) as caught:
        wrapped.models.generate_content(model='gemini-2.5-flash', contents='hi', config=config)
    assert caught.value.public_diagnostics['code'] == 'unpriced-cache-control'
    client.models.generate_content.assert_not_called()
    assert budget.snapshot()['reservation_count'] == 0


@pytest.mark.parametrize('option', ['cached_content', 'cache_control'])
def test_a_cache_option_on_the_request_is_refused_before_spend(option):
    client, budget, wrapped = wrapper()
    with pytest.raises(SpendBlocked, match=CACHE_REASON):
        wrapped.models.generate_content(model='gemini-2.5-flash', contents='hi', **{option: 'x'})
    client.models.generate_content.assert_not_called()


@pytest.mark.parametrize('key', ['cache_control', 'cached_content', 'cachedContent', 'cacheControl'])
def test_a_cache_option_inside_a_content_part_is_refused_before_spend(key):
    client, budget, wrapped = wrapper()
    contents = [{'role': 'user', 'parts': [{'text': 'hi', key: {'type': 'ephemeral'}}]}]
    with pytest.raises(SpendBlocked, match=CACHE_REASON):
        wrapped.models.generate_content(model='gemini-2.5-flash', contents=contents)
    client.models.generate_content.assert_not_called()
    assert budget.snapshot()['reservation_count'] == 0


@pytest.mark.parametrize('module', GEMINI_4_TESTS)
def test_a_cache_option_is_refused_for_the_gemini_4_models_too(module):
    budget = module.guard()
    with pytest.raises(SpendBlocked, match=CACHE_REASON):
        budget.bounded_genai_request(module.OP, module.request(config={'cached_content': 'cachedContents/abc'}))
    assert budget.snapshot()['reservation_count'] == 0


def test_a_request_without_cache_options_is_unchanged():
    client, budget, wrapped = wrapper()
    wrapped.models.generate_content(model='gemini-2.5-flash', contents='hi')
    client.models.generate_content.assert_called_once()


def test_the_new_refusals_have_public_codes_the_owner_page_resolves():
    reasons = spend_guard.SpendBlocked._PUBLIC_REASONS
    assert reasons['Unverified Gemini 3 model policy'] == 'unverified-gemini3-policy'
    assert reasons[CACHE_REASON] == 'unpriced-cache-control'
    for code in ('unverified-gemini3-policy', 'unpriced-cache-control'):
        assert owner_reasons.resolve(stage='spend_maintenance', code=code)[0] == code


# ---- review fixes ---------------------------------------------------------------------------------------------

def guard_for(operation):
    """A guard whose policy carries the operation with loose limits, so only the model-name rule can refuse it."""
    doc = document()
    account = doc['providers']['gemini']
    account['operation_caps_usd'][operation] = '.1'
    account['request_limits'][operation] = copy.deepcopy(
        account['request_limits']['generate_content:gemini-3-flash-preview'])
    _, budget, _ = wrapper(doc)
    return budget


IMAGE = {'response_modalities': ['IMAGE']}
UNREVIEWED_REQUESTS = [
    pytest.param('generate_content', 'gemini-3.9-flash', IMAGE, id='image-output-3.9-flash'),
    pytest.param('generate_content', 'gemini-3-pro-image', IMAGE, id='image-output-3-pro-image'),
    pytest.param('generate_content', 'gemini-3.1-flash-image', IMAGE, id='image-output-3.1-flash-image'),
    pytest.param('embed_content', 'gemini-3-embedding', {}, id='embedding'),
    pytest.param('generate_images', 'gemini-3-imagen', {}, id='images'),
    pytest.param('generate_content', 'models/gemini-3-pro-preview', {}, id='models-prefix'),
    pytest.param('generate_content', 'Gemini-3.9-flash', {}, id='mixed-case'),
    pytest.param('generate_content', 'GEMINI-3-PRO-PREVIEW', {}, id='upper-case'),
    pytest.param('generate_content', ' gemini-3.9-flash', {}, id='leading-space'),
    pytest.param('generate_content', 'gemini-3.9-flash ', {}, id='trailing-space'),
    pytest.param('generate_content', 'publishers/google/models/gemini-3.9-flash', {}, id='publisher-path'),
    pytest.param('generate_content', 'tunedModels/gemini-3-pro-x', {}, id='tuned-model'),
    pytest.param('generate_content', 'tunedModels/gemini-3.8-flash', {}, id='tuned-reviewed-model'),
    pytest.param('embed_content', 'models/gemini-3-embedding', {}, id='embedding-with-prefix'),
]


@pytest.mark.parametrize('method,model,config', UNREVIEWED_REQUESTS)
def test_an_unreviewed_gemini_3_name_is_refused_for_every_method_modality_and_spelling(method, model, config):
    operation = method + ':' + model
    budget = guard_for(operation)
    with pytest.raises(SpendBlocked, match='Unverified Gemini 3 model policy') as caught:
        budget.bounded_genai_request(operation, {'model': model, 'contents': 'hi', 'config': dict(config)})
    assert caught.value.public_diagnostics['code'] == 'unverified-gemini3-policy'
    assert budget.snapshot()['reservation_count'] == 0


@pytest.mark.parametrize('method,model,config', UNREVIEWED_REQUESTS)
def test_the_wrapped_client_refuses_an_unreviewed_gemini_3_name_before_the_provider(method, model, config):
    client, budget, wrapped = wrapper()
    with pytest.raises(SpendBlocked, match='Unverified Gemini 3 model policy') as caught:
        getattr(wrapped.models, method)(model=model, contents='hi', config=dict(config))
    assert caught.value.refused_before_dispatch is True
    getattr(client.models, method).assert_not_called()


@pytest.mark.parametrize('spelling', ['models/gemini-3.8-flash', 'Gemini-3.8-Flash', ' gemini-3.8-flash',
                                      'publishers/google/models/gemini-3.8-flash'])
def test_a_variant_spelling_of_3_8_flash_still_meets_the_3_8_policy(spelling):
    operation = 'generate_content:' + spelling
    doc = document()
    account = doc['providers']['gemini']
    account['operation_caps_usd'][operation] = '.1'
    account['request_limits'][operation] = dict(
        copy.deepcopy(account['request_limits']['generate_content:gemini-3-flash-preview']),
        input_token_usd_per_million='9.00', output_token_usd_per_million='9.00')  # a tariff nobody approved
    _, budget, _ = wrapper(doc)
    with pytest.raises(SpendBlocked, match='Unverified Gemini 3.8 pricing or model policy'):
        budget.bounded_genai_request(operation, {'model': spelling, 'contents': 'hi'})


def test_a_variant_spelling_of_a_reviewed_gemini_3_model_takes_that_models_rules():
    operation = 'generate_content:models/gemini-3-flash-preview'
    budget = guard_for(operation)
    bounded = budget.bounded_genai_request(operation, {'model': 'models/gemini-3-flash-preview', 'contents': 'hi'})
    assert bounded['config']['thinking_config'] == {'thinking_level': 'minimal'}


@pytest.mark.parametrize('model', ['gemini-3.1-flash-image', 'gemini-3.9-foo', 'models/gemini-3-pro-preview',
                                   'Gemini-3.9-flash', ' gemini-3.8-flash', 'tunedModels/gemini-3-pro-x'])
def test_no_gemini_3_name_gets_sampling_controls(model):
    assert sampling_controls_supported(model) is False


@pytest.mark.parametrize('config', [{}, {'temperature': .2}, {'candidate_count': 1}, {**IMAGE}, {**IMAGE, 'temperature': .2}])
def test_the_image_model_gets_no_injected_candidate_count_and_no_temperature(config):
    operation = 'generate_content:gemini-3.1-flash-image'
    budget = guard_for(operation)
    with pytest.raises(SpendBlocked, match='Unverified Gemini 3 model policy'):
        budget.bounded_genai_request(operation, {'model': 'gemini-3.1-flash-image', 'contents': 'hi',
                                                 'config': dict(config)})


def test_the_owner_page_calls_an_unverified_gemini_3_model_a_safety_rule_not_a_policy_install():
    for code in ('unverified-gemini3-policy', 'unverified-gemini38-policy', 'unpriced-cache-control'):
        _, reason = owner_reasons.resolve(stage='spend_maintenance', code=code)
        assert reason.cls == 'owner-approve', code
        assert reason is owner_reasons.REASONS['spend_other'], code
        assert 'successor policy' not in reason.fix
