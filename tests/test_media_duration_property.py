"""Property tests for the probed-duration invariant.

The media probe accepts a duration only when it is finite and strictly
positive, because every later cue range is bounded by it. These tests state
that invariant over the whole input space rather than a table of examples, so a
future change to the guard cannot pass on a handful of hand-picked values.
"""

from __future__ import annotations

import math

import pytest
from hypothesis import given
from hypothesis import strategies as st

from beatcue.adapters.outbound.media_ffprobe import parse_duration

_FINITE_POSITIVE = st.floats(
    min_value=5e-324, max_value=1.7976931348623157e308, allow_infinity=False
)
_NON_POSITIVE_OR_NON_FINITE = st.one_of(
    st.floats(max_value=0.0, allow_nan=False, allow_infinity=False),
    st.just(float("inf")),
    st.just(float("-inf")),
    st.just(float("nan")),
)


@given(_FINITE_POSITIVE)
def test_a_finite_positive_duration_is_returned_unchanged(value: float) -> None:
    """Every finite, strictly positive duration is accepted as-is."""
    assert parse_duration(value) == value


@given(_NON_POSITIVE_OR_NON_FINITE)
def test_a_non_positive_or_non_finite_duration_is_rejected(value: float) -> None:
    """No zero, negative, infinite or NaN duration is ever accepted."""
    with pytest.raises(ValueError, match="duration"):
        parse_duration(value)


def test_a_missing_duration_is_rejected() -> None:
    """An absent duration is not silently defaulted."""
    with pytest.raises(ValueError, match="duration"):
        parse_duration(None)


@given(st.text(alphabet="0123456789.eE+-", max_size=12))
def test_a_garbage_string_is_either_parsed_or_rejected(text: str) -> None:
    """A string is accepted only when it parses to a finite positive number."""
    try:
        parsed = float(text)
    except ValueError:
        with pytest.raises(ValueError, match="duration"):
            parse_duration(text)
        return
    if math.isfinite(parsed) and parsed > 0:
        assert parse_duration(text) == parsed
    else:
        with pytest.raises(ValueError, match="duration"):
            parse_duration(text)
