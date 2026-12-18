"""Domain values for timing cues and canonical analysis results.

The skeleton subset keeps only the fields needed to prove the walking path.
The remaining design fields and cue sorting are owned by later roadmap items;
keyword-only construction lets those fields be added without changing existing
call sites.
"""

from __future__ import annotations

import dataclasses as dc
import enum
import math
import operator
import typing as typ

from beatcue.domain.errors import InvalidDomainValueError

if typ.TYPE_CHECKING:
    import collections.abc as cabc

    from beatcue.domain.media import MediaMetadata

type ProvenanceValue = str | int | float | bool | None


__all__ = [
    "AnalysisResult",
    "Cue",
    "CueKind",
    "ProvenanceValue",
    "TimeRange",
]


class CueKind(enum.StrEnum):
    """The kinds of cue BeatCue can emit."""

    CUT = "cut"
    TRANSITION = "transition"
    BEAT = "beat"
    EASE_IN = "ease_in"
    EASE_OUT = "ease_out"
    RISING_ACTION = "rising_action"
    FALLING_ACTION = "falling_action"
    ACTION_PEAK = "action_peak"
    ENTRY = "entry"
    EXIT = "exit"
    CAPTION = "caption"
    # Provisional member approved for the walking skeleton; roadmap 2.2.1 must
    # adopt or remove it before the BeatCue JSON schema freezes.
    KEYFRAME = "keyframe"


@dc.dataclass(frozen=True, slots=True, kw_only=True)
class TimeRange:
    """A non-negative, finite, ordered interval in seconds."""

    start_seconds: float
    end_seconds: float

    def __post_init__(self) -> None:
        """Reject non-finite, negative, or reversed ranges.

        Raises
        ------
        InvalidDomainValueError
            If either bound is not finite or the range is negative or reversed.
        """
        _validate_time_bounds(self.start_seconds, self.end_seconds)


def _bounds_are_finite(start: float, end: float) -> bool:
    """Return whether both range bounds are finite."""
    return math.isfinite(start) and math.isfinite(end)


def _bounds_are_non_negative(start: float, end: float) -> bool:
    """Return whether both range bounds are non-negative."""
    return start >= 0 and end >= 0


def _validate_time_bounds(start: float, end: float) -> None:
    """Validate finite, non-negative, ordered range bounds."""
    if not _bounds_are_finite(start, end):
        msg = "time range bounds must be finite"
        raise InvalidDomainValueError(msg)
    if not _bounds_are_non_negative(start, end):
        msg = "time range bounds must be non-negative"
        raise InvalidDomainValueError(msg)
    if start > end:
        msg = "time range start must not exceed end"
        raise InvalidDomainValueError(msg)


def _validated_pair_name(name: object, field_name: str, seen: set[str]) -> str:
    """Return a validated pair name, rejecting blanks and duplicates."""
    if not isinstance(name, str) or not name:
        msg = f"{field_name} names must be non-empty strings"
        raise InvalidDomainValueError(msg)
    if name in seen:
        msg = f"{field_name} name {name!r} is repeated"
        raise InvalidDomainValueError(msg)
    return name


def _validate_pair_value[ValueT](
    name: str,
    value: ValueT,
    field_name: str,
    value_validator: cabc.Callable[[ValueT], bool] | None,
) -> None:
    """Validate one pair value when a validator was supplied."""
    if value_validator is not None and not value_validator(value):
        msg = f"{field_name} value for {name!r} is invalid"
        raise InvalidDomainValueError(msg)


def _normalise_names[ValueT](
    pairs: tuple[tuple[str, ValueT], ...],
    *,
    field_name: str,
    value_validator: cabc.Callable[[ValueT], bool] | None = None,
) -> tuple[tuple[str, ValueT], ...]:
    """Validate and key-sort mapping-style pairs.

    Raises
    ------
    InvalidDomainValueError
        If a name is empty or repeated, or a value is invalid.
    """
    seen: set[str] = set()
    normalised: list[tuple[str, ValueT]] = []
    for name, value in pairs:
        validated_name = _validated_pair_name(name, field_name, seen)
        _validate_pair_value(validated_name, value, field_name, value_validator)
        seen.add(validated_name)
        normalised.append((validated_name, value))
    normalised.sort(key=operator.itemgetter(0))
    return tuple(normalised)


def _is_finite_number(value: object) -> bool:
    """Return whether a value is a finite real number."""
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return False
    return math.isfinite(float(value))


def _is_provenance_value(value: object) -> bool:
    """Return whether a value is an allowed provenance scalar."""
    if value is None or isinstance(value, (str, bool, int)):
        return True
    return isinstance(value, float) and math.isfinite(value)


@dc.dataclass(frozen=True, slots=True, kw_only=True)
class Cue:
    """One time-bounded cue with validated features and provenance."""

    id: str
    kind: CueKind
    time: TimeRange
    label: str
    confidence: float
    features: tuple[tuple[str, float], ...] = ()
    provenance: tuple[tuple[str, ProvenanceValue], ...] = ()

    def __post_init__(self) -> None:
        """Validate and normalise the cue's fields.

        Raises
        ------
        InvalidDomainValueError
            If an invariant such as a non-empty id, finite confidence in
            ``[0, 1]``, or unique key-sorted pairs is violated.
        """
        _validate_cue_identity(self.id, self.label)
        _validate_confidence(self.confidence)
        normalised_features = _normalise_names(
            self.features,
            field_name="cue feature",
            value_validator=_is_finite_number,
        )
        normalised_provenance = _normalise_names(
            self.provenance,
            field_name="cue provenance",
            value_validator=_is_provenance_value,
        )
        object.__setattr__(self, "features", normalised_features)
        object.__setattr__(self, "provenance", normalised_provenance)


def _validate_cue_identity(cue_id: object, label: object) -> None:
    """Validate the cue's non-empty id and label."""
    if not isinstance(cue_id, str) or not cue_id.strip():
        msg = "cue id must be a non-empty string"
        raise InvalidDomainValueError(msg)
    if not isinstance(label, str) or not label:
        msg = "cue label must be a non-empty string"
        raise InvalidDomainValueError(msg)


def _validate_confidence(confidence: object) -> None:
    """Validate a finite confidence within the unit interval."""
    if not _is_finite_number(confidence):
        msg = "cue confidence must be finite"
        raise InvalidDomainValueError(msg)
    if not 0.0 <= float(typ.cast("float", confidence)) <= 1.0:
        msg = "cue confidence must be within [0.0, 1.0]"
        raise InvalidDomainValueError(msg)


@dc.dataclass(frozen=True, slots=True, kw_only=True)
class AnalysisResult:
    """The canonical result consumed by cue writers."""

    media: MediaMetadata
    cues: tuple[Cue, ...]
    provenance: tuple[tuple[str, ProvenanceValue], ...] = ()

    def __post_init__(self) -> None:
        """Check that every cue range lies within the media duration.

        Raises
        ------
        InvalidDomainValueError
            If a cue ends after the media duration or provenance is malformed.
        """
        duration = self.media.duration_seconds
        for cue in self.cues:
            if cue.time.end_seconds > duration:
                msg = (
                    f"cue {cue.id!r} ends at {cue.time.end_seconds}s, "
                    f"after media duration {duration}s"
                )
                raise InvalidDomainValueError(msg)
        normalised = _normalise_names(
            self.provenance,
            field_name="result provenance",
            value_validator=_is_provenance_value,
        )
        object.__setattr__(self, "provenance", normalised)
