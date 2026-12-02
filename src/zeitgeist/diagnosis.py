"""Public diagnosis of one failed daily attempt, built only from the sanitized receipt.

It names the stage, the public code, the run, the commit and the edition visitors still see, plus a
ready-to-use handoff for a fix session. Every value is an allow-listed enum, a bounded identifier or fixed
reason text, so the bundle can sit in a public run log and artifact. It never reads credentials, providers
or private stores, and it grants no authority to retry.
"""
import re

from .owner_reasons import resolve

HEALTHY = frozenset({'published', 'already_current', 'held_for_review'})
STARTING_POINTS = {
    'freshness': ['scripts/refresh_daily_digest.py', 'src/zeitgeist/edition_execution.py',
                  'src/zeitgeist/publication.py', 'tests/test_daily_digest_freshness.py'],
    'spend_maintenance': ['scripts/maintain_spend_control.py', 'src/zeitgeist/automatic_spend_runtime.py',
                          'src/zeitgeist/automatic_spend.py', 'tests/test_automatic_spend_runtime.py',
                          'tests/test_github_routine_recovery.py'],
    'generation': ['scripts/run_zeitgeist.py', 'src/zeitgeist/adk_pipeline.py', 'src/zeitgeist/collectors.py',
                   'src/zeitgeist/visual_router.py'],
    'readme_build': ['scripts/build_readme.py'],
    'publication': ['scripts/publish_readme.py', 'src/state_store.py', 'src/zeitgeist/edition_approval.py'],
}
DEFAULT_STARTING_POINTS = ['.github/workflows/daily_zeitgeist.yml', 'scripts/check_runtime_configuration.py',
                           'scripts/refresh_daily_digest.py']
_STAGES = frozenset(STARTING_POINTS) | {'startup', 'unknown'}


def _match(value, pattern):
    return value if isinstance(value, str) and re.fullmatch(pattern, value) else None


def build(outcome, env):
    """The diagnosis dict, or None when the night needs none."""
    if not isinstance(outcome, dict):
        outcome = {}
    status = outcome.get('status') if isinstance(outcome.get('status'), str) else 'unknown'
    if status in HEALTHY:
        return None
    stage = outcome.get('stage') if outcome.get('stage') in _STAGES else 'unknown'
    category = _match(outcome.get('failure_category'), r'[a-z_]{1,40}')
    code = _match(outcome.get('failure_code'), r'[a-z0-9-]{1,120}')
    error_type = _match(outcome.get('failure_error_type'), r'[A-Za-z]{1,40}')
    resolved, reason = resolve(stage=stage, code=code, failure_category=category, error_type=error_type)
    repository = _match(env.get('GITHUB_REPOSITORY'), r'[A-Za-z0-9_.-]{1,100}/[A-Za-z0-9_.-]{1,100}')
    run_id = _match(outcome.get('run_id'), r'[0-9]{1,24}') or _match(env.get('GITHUB_RUN_ID'), r'[0-9]{1,24}')
    attempt = (_match(outcome.get('run_attempt'), r'[0-9]{1,6}')
               or _match(env.get('GITHUB_RUN_ATTEMPT'), r'[0-9]{1,6}'))
    push_uncertain = stage == 'publication' and outcome.get('git_publication') in {'failed', 'unknown'}
    retryable = code == 'transient-anonymous-price-read'
    return {
        'schema_version': 1,
        'repository': repository,
        'run_id': run_id,
        'run_attempt': attempt,
        'run_url': (f'https://github.com/{repository}/actions/runs/{run_id}' + (f'/attempts/{attempt}' if attempt else '')
                    if repository and run_id else None),
        'artifact_name': _match(outcome.get('artifact_name'), r'publication-recovery-[0-9]{1,24}-[0-9]{1,6}'),
        'source_revision': (_match(outcome.get('source_revision'), r'[a-f0-9]{40}')
                            or _match(env.get('GITHUB_SHA'), r'[a-f0-9]{40}')),
        'edition_date': _match(outcome.get('edition_date'), r'[0-9]{4}-[0-9]{2}-[0-9]{2}'),
        'trigger': outcome.get('trigger') if outcome.get('trigger') in {'schedule', 'workflow_dispatch'} else 'local',
        'stage': stage,
        'status': status if re.fullmatch(r'[a-z_]{1,40}', status) else 'unknown',
        'failure_category': category,
        'public_code': code or resolved,
        'error_type': error_type,
        'reason': {'class': reason.cls, 'headline': reason.headline, 'fix': reason.fix},
        'canonical_commit': _match(outcome.get('canonical_commit'), r'[a-z_]{1,40}'),
        'recovery_action': _match(outcome.get('recovery_action'), r'[a-z_]{1,60}'),
        'retry': {'retryable': retryable,
                  'retry_not_before': _match(outcome.get('retry_not_before'), r'[0-9T:.+-]{1,40}') if retryable else None},
        'public_edition': {'state': 'unknown' if push_uncertain else 'last_good_kept',
                           'date': _match(outcome.get('previous_edition_date'), r'[0-9]{4}-[0-9]{2}-[0-9]{2}'),
                           'publication_id': _match(outcome.get('previous_publication_id'), r'[a-f0-9]{20}')},
        'starting_points': STARTING_POINTS.get(stage, DEFAULT_STARTING_POINTS),
    }


def _value(value):
    return value if value else 'not recorded'


def handoff_markdown(d):
    """Job-summary text and a prompt a cloud Claude session can act on. Fixed wording around public values."""
    edition = d['public_edition']
    if edition['state'] == 'last_good_kept':
        live = (f"The last good edition {_value(edition['date'])} (publication {_value(edition['publication_id'])}) "
                'stays live; nothing new reached the profile.')
    else:
        live = 'The push outcome is uncertain: inspect the profile before assuming which edition is live.'
    code = d['public_code'] + (f" ({d['error_type']})" if d['error_type'] else '')
    if d['retry']['retryable']:
        next_step = 'No code fix is expected: the next configured catch-up may retry this zero-write read.'
    else:
        next_step = d['reason']['fix']
    files = ', '.join(f'`{path}`' for path in d['starting_points'])
    prompt = (
        f"Repository {_value(d['repository'])}. The Daily Zeitgeist run {_value(d['run_url'])} at commit "
        f"{_value(d['source_revision'])} failed for edition {_value(d['edition_date'])} at stage {d['stage']} "
        f"with public code {code}. {live} Diagnose from the public run log and the artifact "
        f"{_value(d['artifact_name'])} only. Start at: {', '.join(d['starting_points'])}. Reproduce the failure "
        'offline with a failing test first, fix it on a feature branch, run the full suite, and open one draft PR '
        'against main. Do not dispatch the daily workflow or any paid run. Do not merge, enable auto-merge or mark '
        'the PR ready. Do not edit the spend policy, ledger or spend rules, SPEND_POLICY_SHA256 or the policy pin. '
        'Do not touch secrets. Do not clear or rewrite editorial_executions. Do not read production Cloud Logging '
        'or Firestore. If the cause is a spend, price, policy, credential or ledger decision rather than a code '
        'bug, stop and report it instead of changing code.')
    return '\n'.join([
        f"## Daily Zeitgeist did not publish {_value(d['edition_date'])}",
        '',
        f"- **Live edition:** {live}",
        f"- **Stage:** `{d['stage']}`, status `{d['status']}`",
        f"- **Public code:** `{code}`: {d['reason']['headline']} (`{d['reason']['class']}`)",
        f"- **Run:** {_value(d['run_url'])}, commit `{_value(d['source_revision'])}`",
        f"- **Next step:** {next_step}",
        f"- **Start reading at:** {files}",
        '',
        '### Fix handoff for a cloud Claude session',
        '',
        '```text',
        prompt,
        '```',
        '',
    ])
