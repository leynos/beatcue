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
        if not math.isfinite(self.start_seconds) or not math.isfinite(self.end_seconds):
            msg = "time range bounds must be finite"
            raise InvalidDomainValueError(msg)
        if self.start_seconds < 0 or self.end_seconds < 0:
            msg = "time range bounds must be non-negative"
            raise InvalidDomainValueError(msg)
        if self.start_seconds > self.end_seconds:
            msg = "time range start must not exceed end"
            raise InvalidDomainValueError(msg)


def _normalise_names(
    pairs: tuple[tuple[str, typ.Any], ...],
    *,
    field_name: str,
    value_validator: cabc.Callable[[typ.Any], bool] | None = None,
) -> tuple[tuple[str, typ.Any], ...]:
    """Validate and key-sort mapping-style pairs.

    Raises
    ------
    InvalidDomainValueError
        If a name is empty or repeated, or a value is invalid.
    """
    seen: set[str] = set()
    normalised: list[tuple[str, typ.Any]] = []
    for name, value in pairs:
        if not isinstance(name, str) or not name:
            msg = f"{field_name} names must be non-empty strings"
            raise InvalidDomainValueError(msg)
        if name in seen:
            msg = f"{field_name} name {name!r} is repeated"
            raise InvalidDomainValueError(msg)
        if value_validator is not None and not value_validator(value):
            msg = f"{field_name} value for {name!r} is invalid"
            raise InvalidDomainValueError(msg)
        seen.add(name)
        normalised.append((name, value))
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
        if not isinstance(self.id, str) or not self.id.strip():
            msg = "cue id must be a non-empty string"
            raise InvalidDomainValueError(msg)
        if not isinstance(self.label, str) or not self.label:
            msg = "cue label must be a non-empty string"
            raise InvalidDomainValueError(msg)
        if not _is_finite_number(self.confidence):
            msg = "cue confidence must be finite"
            raise InvalidDomainValueError(msg)
        if not 0.0 <= float(self.confidence) <= 1.0:
            msg = "cue confidence must be within [0.0, 1.0]"
            raise InvalidDomainValueError(msg)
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
