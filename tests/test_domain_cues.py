"""Tests for domain cue values and analysis-result invariants."""

from __future__ import annotations

import math
import pickle  # ruff: ignore[suspicious-pickle-import] - only self-generated cue objects are loaded
import typing as typ

import pytest
from hypothesis import event, given, note
from hypothesis import strategies as st

from beatcue.domain.cues import (
    AnalysisResult,
    Cue,
    CueKind,
    ProvenanceValue,
    TimeRange,
)
from beatcue.domain.errors import InvalidDomainValueError
from beatcue.domain.media import MediaMetadata

_FEATURES = st.dictionaries(
    st.text(min_size=1, max_size=8),
    st.floats(allow_nan=True, allow_infinity=True),
)
_CONFIDENCES = st.floats(allow_nan=True, allow_infinity=True)


def _media(duration: float = 10.0) -> MediaMetadata:
    """Return valid metadata for cue-range tests."""
    return MediaMetadata(
        source_path="clip.mp4",
        duration_seconds=duration,
        fps=4.0,
        width=64,
        height=48,
        has_audio=False,
    )


def _cue(
    *,
    start: float = 0.0,
    end: float = 1.0,
    confidence: float = 0.5,
    features: tuple[tuple[str, float], ...] = (),
) -> Cue:
    """Build one valid cue with overridable fields."""
    return Cue(
        id="cue_000001",
        kind=CueKind.CUT,
        time=TimeRange(start_seconds=start, end_seconds=end),
        label="Cut",
        confidence=confidence,
        features=features,
    )


def _cue_with_provenance(
    provenance: tuple[tuple[str, ProvenanceValue], ...],
) -> Cue:
    """Build one valid cue carrying a provenance pair tuple."""
    return Cue(
        id="cue_000001",
        kind=CueKind.CUT,
        time=TimeRange(start_seconds=0.0, end_seconds=1.0),
        label="Cut",
        confidence=0.5,
        features=(("a", 1.5),),
        provenance=provenance,
    )


def _is_valid_confidence(confidence: float) -> bool:
    """Return whether confidence is finite and within the unit interval."""
    return math.isfinite(confidence) and 0.0 <= confidence <= 1.0


def _is_valid_range(start: float, end: float) -> bool:
    """Return whether bounds satisfy TimeRange's invariants."""
    if not math.isfinite(start) or not math.isfinite(end):
        return False
    return 0.0 <= start <= end


@pytest.mark.parametrize(
    ("start", "end"),
    [
        (0.0, 0.0),
        (0.0, 1.0),
        (1.5, 1.5),
        (-0.1, 1.0),
        (2.0, 1.0),
        (math.nan, 1.0),
        (0.0, math.inf),
    ],
)
def test_time_range_rejects_invalid_bounds(start: float, end: float) -> None:
    """TimeRange accepts only finite, non-negative, ordered ranges."""
    if _is_valid_range(start, end):
        assert TimeRange(start_seconds=start, end_seconds=end).end_seconds == end
    else:
        with pytest.raises(InvalidDomainValueError):
            TimeRange(start_seconds=start, end_seconds=end)


@given(_FEATURES, _CONFIDENCES)
def test_cue_invariant_over_generated_values(
    features: dict[str, float], confidence: float
) -> None:
    """Only finite confidence and finite feature values are accepted."""
    valid_confidence = _is_valid_confidence(confidence)
    valid_features = all(math.isfinite(value) for value in features.values())
    note(f"valid_confidence={valid_confidence} valid_features={valid_features}")
    pairs = tuple(features.items())
    should_accept = valid_confidence and valid_features and all(pairs)
    event("accept" if should_accept else "reject")
    if should_accept:
        cue = _cue(confidence=confidence, features=pairs)
        assert dict(cue.features) == features
    else:
        with pytest.raises(InvalidDomainValueError):
            _cue(confidence=confidence, features=pairs)


@pytest.mark.parametrize(
    ("confidence", "valid"),
    [(1.0, True), (0.0, True), (1.0000001, False), (-0.0001, False), (math.nan, False)],
)
def test_cue_confidence_boundary_examples(confidence: float, *, valid: bool) -> None:
    """Explicit examples pin the confidence interval boundaries."""
    if valid:
        assert _cue(confidence=confidence).confidence == confidence
    else:
        with pytest.raises(InvalidDomainValueError):
            _cue(confidence=confidence)


def test_cue_rejects_empty_id_or_label() -> None:
    """Cue ids and labels must be non-empty."""
    with pytest.raises(InvalidDomainValueError, match="id"):
        Cue(
            id="",
            kind=CueKind.CUT,
            time=TimeRange(start_seconds=0.0, end_seconds=1.0),
            label="Cut",
            confidence=0.5,
        )
    with pytest.raises(InvalidDomainValueError, match="label"):
        Cue(
            id="cue_000001",
            kind=CueKind.CUT,
            time=TimeRange(start_seconds=0.0, end_seconds=1.0),
            label="",
            confidence=0.5,
        )


def test_cue_normalises_and_validates_pairs() -> None:
    """Feature and provenance pairs are key-sorted and unique."""
    cue = Cue(
        id="cue_000001",
        kind=CueKind.CUT,
        time=TimeRange(start_seconds=0.0, end_seconds=1.0),
        label="Cut",
        confidence=0.5,
        features=(("z", 1.0), ("a", 2.0)),
        provenance=(("stage", "test"), ("synthetic", True)),
    )

    assert [name for name, _ in cue.features] == ["a", "z"]
    assert [name for name, _ in cue.provenance] == ["stage", "synthetic"]
    with pytest.raises(InvalidDomainValueError, match="repeated"):
        _cue(features=(("a", 1.0), ("a", 2.0)))
    with pytest.raises(InvalidDomainValueError, match="feature"):
        _cue(features=(("a", math.nan),))
    with pytest.raises(InvalidDomainValueError, match="non-empty"):
        _cue(features=(("", 1.0),))


def test_cue_rejects_boolean_and_non_numeric_feature_values() -> None:
    """Feature values must be finite numbers, excluding booleans and strings."""
    boolean_value = True
    with pytest.raises(InvalidDomainValueError, match="feature"):
        _cue(features=(("a", typ.cast("float", boolean_value)),))
    with pytest.raises(InvalidDomainValueError, match="feature"):
        _cue(features=(("a", typ.cast("float", "1.0")),))


def test_cue_rejects_non_finite_features_and_bad_provenance() -> None:
    """Non-finite features and unsupported provenance values are rejected."""
    with pytest.raises(InvalidDomainValueError):
        _cue(features=(("a", math.inf),))
    bad = typ.cast("tuple[tuple[str, ProvenanceValue], ...]", (("a", object()),))
    with pytest.raises(InvalidDomainValueError):
        _cue_with_provenance(bad)


def test_cue_survives_pickle_and_hashing() -> None:
    """Frozen pair-based cues hash consistently and survive a pickle round trip."""
    cue = _cue_with_provenance((("synthetic", True),))

    restored = pickle.loads(pickle.dumps(cue))  # ruff: ignore[suspicious-pickle-usage] - self-generated data

    assert restored == cue
    assert hash(restored) == hash(cue)


def test_analysis_result_rejects_cue_past_media_duration() -> None:
    """A cue ending after the media duration is rejected."""
    cue = _cue(start=9.0, end=11.0)
    with pytest.raises(InvalidDomainValueError, match="after media duration"):
        AnalysisResult(media=_media(10.0), cues=(cue,))


def test_analysis_result_accepts_cue_at_media_duration() -> None:
    """A cue ending exactly at the media duration is accepted."""
    cue = _cue(start=9.0, end=10.0)
    result = AnalysisResult(
        media=_media(10.0),
        cues=(cue,),
        provenance=(("stage", "test"),),
    )

    assert result.cues == (cue,)
    assert result.provenance == (("stage", "test"),)


def test_cue_kind_includes_provisional_keyframe() -> None:
    """The skeleton's provisional keyframe kind is available."""
    assert CueKind.KEYFRAME.value == "keyframe"
