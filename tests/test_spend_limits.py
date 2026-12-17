"""SPEND_LIMITS: exactly three finite positive numbers, none above the code's maximum, else every paid call stops."""
from decimal import Decimal

import pytest

from src.spend.limits import LimitsError, Limits, read_limits

CODE_MAXIMUM = Limits(month=Decimal(30), day=Decimal(5), tests_month=Decimal(10))  # the largest SPEND_LIMITS may say

D = Decimal


def test_a_valid_value_is_read_exactly_and_raises_no_alert():
    assert read_limits('{"month":30,"day":5,"tests_month":10}') == (Limits(D(30), D(5), D(10)), ())
    assert read_limits(' {"tests_month": 2.5, "day": 1.25, "month": 12} ') == (Limits(D(12), D('1.25'), D('2.5')), ())


def test_decimals_never_pass_through_float():
    limits, _ = read_limits('{"month":29.99,"day":4.1,"tests_month":0.1}')
    assert limits.day == D('4.1') and limits.tests_month == D('0.1')


@pytest.mark.parametrize('raw', [
    None, '', '   ', 'null', '[]', '30', '"x"', '{', '{"month":30}', '{"month":30,"day":5}',
    '{"month":30,"day":5,"Tests_month":10}',
    '{"month":"30","day":5,"tests_month":10}', '{"month":true,"day":5,"tests_month":10}',
    '{"month":30,"day":null,"tests_month":10}', '{"month":[30],"day":5,"tests_month":10}',
    '{"month":NaN,"day":5,"tests_month":10}', '{"month":Infinity,"day":5,"tests_month":10}',
    '{"month":30,"day":0,"tests_month":10}',
    '{"month":30,"day":-1,"tests_month":10}', '{"month":0,"day":0,"tests_month":10}',
    '{"month":30,"day":5,"tests_month":-1}', '{"month":30,"day":5,"day":4,"tests_month":10}',
])
def test_a_missing_or_malformed_value_is_refused_with_a_reason(raw):
    with pytest.raises(LimitsError) as caught:
        read_limits(raw)
    assert str(caught.value)


def test_a_value_above_the_code_maximum_is_lowered_with_an_alert():
    limits, alerts = read_limits('{"month":100,"day":5.01,"tests_month":10.01}')
    assert limits == CODE_MAXIMUM
    assert len(alerts) == 3 and all('lowered' in alert for alert in alerts)
    limits, alerts = read_limits('{"month":30,"day":5.01,"tests_month":3}')
    assert (limits.day, limits.tests_month, len(alerts)) == (D(5), D(3), 1)


def test_a_huge_value_is_lowered_like_any_other():
    assert read_limits('{"month":1e999,"day":5,"tests_month":10}')[0] == CODE_MAXIMUM


def test_an_unknown_key_is_ignored_with_an_alert():
    limits, alerts = read_limits('{"month":30,"day":5,"tests_month":10,"extra":1}')
    assert limits == CODE_MAXIMUM and len(alerts) == 1 and 'extra' in alerts[0]


def test_a_day_limit_above_the_month_limit_is_lowered_to_it_with_an_alert():
    assert read_limits('{"month":3,"day":3,"tests_month":1}') == (Limits(D(3), D(3), D(1)), ())
    limits, alerts = read_limits('{"month":3,"day":3.1,"tests_month":1}')
    assert limits == Limits(D(3), D(3), D(1)) and len(alerts) == 1 and 'day' in alerts[0] and 'lowered' in alerts[0]


def test_tests_month_may_be_zero_meaning_no_tests_but_the_other_limits_may_not():
    assert read_limits('{"month":30,"day":5,"tests_month":0}') == (Limits(D(30), D(5), D(0)), ())
    for raw in ('{"month":0,"day":5,"tests_month":0}', '{"month":30,"day":0,"tests_month":0}'):
        with pytest.raises(LimitsError):
            read_limits(raw)


def test_non_text_input_is_refused():
    for raw in (30, {'month': 30}, b'{}'):
        with pytest.raises(LimitsError):
            read_limits(raw)
