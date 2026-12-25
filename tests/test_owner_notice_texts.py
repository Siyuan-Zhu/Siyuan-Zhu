"""The fixed owner notices must not promise what today's rules refuse, or name tools that do not exist."""
import pytest

from src.zeitgeist import owner_reasons as R

MANIFEST_REFUSAL = 'Current pulse date does not match publication manifest'
BANNED = ('reviewed tool', 'reviewed replay', 'reviewed recovery', 'reviewed reconcile')


def words(reason):
    return ' '.join((reason.headline, reason.tonight, reason.fix))


@pytest.mark.parametrize('key', sorted(key for key in R.REASONS if key.startswith('cat_')))
def test_a_failure_after_the_claim_does_not_promise_a_run_today(key):
    text = words(R.REASONS[key])
    assert 'can still publish today' not in text
    assert 'usually succeeds' not in text
    assert 'retry' not in text and 'run again' not in text


@pytest.mark.parametrize('key', sorted(R.REASONS))
def test_no_text_names_a_tool_that_does_not_exist(key):
    text = words(R.REASONS[key])
    assert not [phrase for phrase in BANNED if phrase in text]


def test_a_failure_after_the_claim_is_never_said_to_fix_itself():
    """Every later run that night is refused, so no such failure heals before tomorrow."""
    assert not [key for key, reason in R.REASONS.items() if key.startswith('cat_') and reason.cls == 'self-heal']


def test_part_way_through_paid_work_is_not_stated_as_fact():
    assert 'part way through paid work' not in words(R.REASONS['fresh_reconcile'])


@pytest.mark.parametrize('message, name', [(MANIFEST_REFUSAL, 'saved-edition-not-public'),
                                           ('Current pulse provenance mismatch', 'saved-photograph-not-public')])
def test_the_refusal_after_a_failed_push_is_in_the_table(message, name):
    """The second one comes first when the edition or the one before it shows a photograph."""
    code, reason = R.resolve(stage='freshness', message=message)
    assert code == name and reason.cls == 'owner-approve'
    assert 'will not generate another' in reason.tonight
    # Any date mismatch raises this refusal, so a failed push may only be named as the likely cause.
    assert 'did not reach the public page' not in words(reason) and 'likely' in words(reason)
