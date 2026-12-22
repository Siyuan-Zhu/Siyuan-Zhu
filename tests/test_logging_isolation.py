"""Test order decides nothing: a test that leaves logging switched off does not pass that on to the next test.

scripts/choose_music.py run_night keeps logging off after a timeout until its program ends, on purpose (its worker may
still be running). In one pytest process that left caplog empty for whichever test came next in the shard.
"""

import logging


def test_a_test_may_switch_logging_off_as_a_night_that_ends_as_timeout_does():
    logging.disable(logging.CRITICAL)
    assert logging.root.manager.disable == logging.CRITICAL


def test_the_next_test_finds_logging_on_again():
    assert logging.root.manager.disable == logging.NOTSET
