"""The edition says in its log whether its runner shapes text (raqm), so the site's half can be compared with it."""
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]


def test_the_edition_logs_shaping_after_the_install_and_before_drawing():
    text = (ROOT / ".github/workflows/daily_zeitgeist.yml").read_text("utf-8")
    install = text.index("- name: Install Zeitgeist pipeline dependencies")
    digest = text.index("- name: Run Daily Zeitgeist Pipeline")
    between = text[install:digest]
    step = between[between.index("- name: Say whether this runner shapes text"):]
    assert "shaping_available()" in step
    assert "print('raqm available on this runner:'" in step   # the words the site's log is compared with
    assert "env:" not in step and "secrets." not in step and "if:" not in step   # a log line only
    assert step.rstrip().endswith("|| echo 'raqm available on this runner: unknown'")   # it can never fail the night
