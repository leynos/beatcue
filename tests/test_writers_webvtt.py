"""Tests for WebVTT rendering, rounding, escaping, and atomic publication."""

from __future__ import annotations

import dataclasses as dc
import errno
import json
import re
import typing as typ
from decimal import ROUND_HALF_UP, Decimal

import pytest
from hypothesis import example, given
from hypothesis import strategies as st

from beatcue.adapters.outbound import writers_webvtt
from beatcue.adapters.outbound.writers_webvtt import (
    WebVttCueWriter,
    format_timestamp,
    render_payload,
    render_webvtt,
    to_milliseconds,
)
from beatcue.domain.cues import AnalysisResult, Cue, CueKind, TimeRange
from beatcue.domain.errors import (
    InvalidDomainValueError,
    OutputError,
    OutputExistsError,
)
from beatcue.domain.media import MediaMetadata
from beatcue.domain.ports import OutputTarget

if typ.TYPE_CHECKING:
    import collections.abc as cabc
    import pathlib

    from syrupy.assertion import SnapshotAssertion

_TIMESTAMP = re.compile(r"^(\d{2,}):([0-5]\d):([0-5]\d)\.(\d{3})$")
_TIMING_LINE = re.compile(r"^(\S+) --> (\S+)$")
_FEATURES = st.dictionaries(
    st.text(min_size=1, max_size=8),
    st.floats(min_value=-1e6, max_value=1e6, allow_nan=False, allow_infinity=False),
    max_size=4,
)
_CONFIDENCE = st.floats(
    min_value=0.0, max_value=1.0, allow_nan=False, allow_infinity=False
)


def _parse_timestamp(text: str) -> int:
    """Parse ``HH:MM:SS.mmm`` independently of the formatter."""
    match = _TIMESTAMP.match(text)
    assert match is not None, text
    hours, minutes, seconds, millis = (int(part) for part in match.groups())
    return ((hours * 60 + minutes) * 60 + seconds) * 1000 + millis


def _media(duration: float = 1.0) -> MediaMetadata:
    """Return valid media metadata for writer tests."""
    return MediaMetadata(
        source_path="clip.mp4",
        duration_seconds=duration,
        fps=4.0,
        width=64,
        height=48,
        has_audio=False,
    )


@dc.dataclass(frozen=True, slots=True)
class _CueFields:
    """Overridable cue fields used by the writer tests."""

    cue_id: str = "cue_000001"
    kind: CueKind = CueKind.CUT
    label: str = "Hard cut"
    confidence: float = 0.5
    start: float = 0.0
    end: float = 0.25
    features: tuple[tuple[str, float], ...] = ()


def _cue(fields: _CueFields | None = None) -> Cue:
    """Build one cue from optional field overrides."""
    spec = fields or _CueFields()
    return Cue(
        id=spec.cue_id,
        kind=spec.kind,
        time=TimeRange(start_seconds=spec.start, end_seconds=spec.end),
        label=spec.label,
        confidence=spec.confidence,
        features=spec.features,
    )


def _fields(**overrides: object) -> _CueFields:
    """Build cue fields from keyword overrides, normalising features."""
    if "features" in overrides:
        raw = typ.cast("cabc.Mapping[str, float]", overrides["features"])
        overrides["features"] = tuple(raw.items())
    return _CueFields(**typ.cast("typ.Any", overrides))


def _result(*cues: Cue, duration: float = 1.0) -> AnalysisResult:
    """Build an analysis result with the given cues."""
    return AnalysisResult(media=_media(duration), cues=cues)


def test_format_timestamp_matches_the_expected_width() -> None:
    """Hours keep at least two digits and fractions have three."""
    assert format_timestamp(0) == "00:00:00.000"
    assert format_timestamp(250) == "00:00:00.250"
    assert format_timestamp(3_600_000 * 100 + 1) == "100:00:00.001"
    with pytest.raises(InvalidDomainValueError):
        format_timestamp(-1)


@given(st.integers(min_value=0, max_value=999_999_999))
def test_format_timestamp_round_trips(milliseconds: int) -> None:
    """An independent parser recovers every formatted millisecond."""
    text = format_timestamp(milliseconds)

    assert _parse_timestamp(text) == milliseconds


def test_to_milliseconds_pins_the_tie_rule() -> None:
    """Half a millisecond rounds away from zero."""
    assert to_milliseconds(0.0005) == 1
    assert to_milliseconds(0.2505) == 251
    assert to_milliseconds(-0.0005) == -1


@given(
    st.floats(
        min_value=0.0,
        max_value=1_000_000.0,
        allow_nan=False,
        allow_infinity=False,
    )
)
def test_to_milliseconds_matches_decimal_half_up(seconds: float) -> None:
    """The Decimal oracle agrees with the Fraction implementation."""
    expected = int(
        (Decimal(seconds) * 1000).quantize(Decimal(1), rounding=ROUND_HALF_UP)
    )

    assert to_milliseconds(seconds) == expected


def test_to_milliseconds_rejects_non_finite_values() -> None:
    """Non-finite seconds are rejected."""
    for value in (float("nan"), float("inf")):
        with pytest.raises(InvalidDomainValueError):
            to_milliseconds(value)


def test_render_payload_escapes_arrow_and_non_ascii() -> None:
    """Payloads are ASCII and never contain the WebVTT arrow token."""
    cue = _cue(_fields(label="a --> b\né", features={"b": 2.0, "a": 1.0}))

    payload = render_payload(cue)

    assert payload.isascii()
    assert "-->" not in payload
    assert "--\\u003e" in payload
    assert "\n" not in payload
    assert "\r" not in payload
    assert json.loads(payload) == {
        "id": cue.id,
        "kind": cue.kind.value,
        "label": "a --> b\né",
        "confidence": cue.confidence,
        "features": {"a": 1.0, "b": 2.0},
    }


_CUE_FIELDS = st.builds(
    _CueFields,
    cue_id=st.text(min_size=1, max_size=12).filter(lambda value: value.strip()),
    kind=st.sampled_from(list(CueKind)),
    label=st.text(min_size=1, max_size=12),
    confidence=_CONFIDENCE,
    features=_FEATURES.map(lambda items: tuple(items.items())),
)


@given(fields=_CUE_FIELDS)
def test_payload_round_trips_generated_cues(fields: _CueFields) -> None:
    """Generated labels and features survive the ASCII JSON payload."""
    cue = _cue(fields)

    payload = render_payload(cue)

    assert payload.isascii()
    assert "-->" not in payload
    assert "\n" not in payload
    assert "\r" not in payload
    decoded = json.loads(payload)
    assert decoded["id"] == fields.cue_id
    assert decoded["kind"] == fields.kind.value
    assert decoded["label"] == fields.label
    assert decoded["confidence"] == fields.confidence
    assert decoded["features"] == dict(fields.features)


@given(label=st.text(min_size=1, max_size=30))
@example(label="a --> b")
@example(label="é\n")
def test_payload_never_contains_a_raw_arrow_or_newline(label: str) -> None:
    """The pinned examples exercise both escaping branches on every run."""
    payload = render_payload(_cue(_fields(label=label)))

    assert "-->" not in payload
    assert payload.isascii()
    assert "\n" not in payload
    assert json.loads(payload)["label"] == label


def test_ordinary_document_layout() -> None:
    """The rendered document follows the documented WebVTT layout."""
    cue = _cue(_fields(start=0.0, end=0.25, features={"mean_r": 0.5}))

    rendered = render_webvtt(_result(cue))

    assert rendered.startswith("WEBVTT\n\nNOTE Generated by BeatCue\n\n")
    assert rendered.endswith("\n")
    assert "\n\n00:00:00.000 --> 00:00:00.250\n" in rendered


@given(data=st.data())
def test_rendered_cues_stay_strictly_ordered_and_in_bounds(
    data: st.DataObject,
) -> None:
    """Every rendered cue has start < end, both within the media duration."""
    duration = data.draw(
        st.floats(
            min_value=1.0,
            max_value=10_000.0,
            allow_nan=False,
            allow_infinity=False,
        )
    )
    start = data.draw(st.floats(min_value=0.0, max_value=duration, allow_nan=False))
    end = data.draw(st.floats(min_value=start, max_value=duration, allow_nan=False))
    rendered = render_webvtt(
        _result(_cue(_fields(start=start, end=end)), duration=duration)
    )
    duration_ms = to_milliseconds(duration)

    timings = [
        line for line in rendered.splitlines() if _TIMING_LINE.match(line) is not None
    ]
    assert len(timings) == 1
    start_text, end_text = timings[0].split(" --> ")
    start_ms, end_ms = _parse_timestamp(start_text), _parse_timestamp(end_text)
    assert 0 <= start_ms < end_ms <= duration_ms


def test_zero_length_range_is_widened_within_duration() -> None:
    """A rounded-empty range widens its end when room remains."""
    rendered = render_webvtt(
        _result(_cue(_fields(start=1.0, end=1.0004)), duration=10.0)
    )

    assert "00:00:01.000 --> 00:00:01.001" in rendered


def test_zero_length_range_at_end_moves_start_back() -> None:
    """A rounded-empty range at the media end moves its start back."""
    rendered = render_webvtt(_result(_cue(_fields(start=1.0, end=1.0)), duration=1.0))

    assert "00:00:00.999 --> 00:00:01.000" in rendered


def test_zero_millisecond_media_duration_cannot_hold_a_cue() -> None:
    """A duration that rounds to zero fails before any output is written."""
    with pytest.raises(OutputError):
        render_webvtt(_result(_cue(_fields(start=0.0, end=0.0004)), duration=0.0004))


def test_snapshot_ordinary_cue(snapshot: SnapshotAssertion) -> None:
    """Pin the canonical single-cue document layout."""
    rendered = render_webvtt(
        _result(
            _cue(
                _fields(
                    start=0.0,
                    end=0.25,
                    label="Hard cut",
                    confidence=0.75,
                    features={"mean_b": 204.0, "mean_g": 102.0, "mean_r": 51.0},
                )
            )
        )
    )

    assert snapshot == rendered


def test_snapshot_widened_cues(snapshot: SnapshotAssertion) -> None:
    """Pin both widening branches at the start and end of the document."""
    rendered = render_webvtt(
        _result(
            _cue(_fields(cue_id="cue_000001", start=0.5, end=0.5004)),
            _cue(_fields(cue_id="cue_000002", start=1.0, end=1.0)),
            duration=1.0,
        )
    )

    assert snapshot == rendered


def test_writer_publishes_a_new_target(tmp_path: pathlib.Path) -> None:
    """A fresh target is published atomically and reported."""
    target = tmp_path / "cues.vtt"
    cue = _cue(_fields(features={"mean_r": 51.0}))
    result = _result(cue)

    written = WebVttCueWriter().write(result, OutputTarget(path=target))

    assert written.path == target
    assert written.cue_count == 1
    assert target.read_text(encoding="utf-8") == render_webvtt(result)


def test_writer_refuses_an_existing_target_without_overwrite(
    tmp_path: pathlib.Path,
) -> None:
    """Refusal preserves the existing file and leaves no temporary behind."""
    target = tmp_path / "cues.vtt"
    target.write_text("original", encoding="utf-8")

    with pytest.raises(OutputExistsError):
        WebVttCueWriter().write(_result(_cue()), OutputTarget(path=target))

    assert target.read_text(encoding="utf-8") == "original"
    assert [path.name for path in tmp_path.iterdir()] == ["cues.vtt"]


def test_writer_replaces_an_existing_target_with_overwrite(
    tmp_path: pathlib.Path,
) -> None:
    """Overwrite permission replaces the previous document."""
    target = tmp_path / "cues.vtt"
    target.write_text("original", encoding="utf-8")
    result = _result(_cue())

    WebVttCueWriter().write(result, OutputTarget(path=target, overwrite=True))

    assert target.read_text(encoding="utf-8") == render_webvtt(result)
    assert [path.name for path in tmp_path.iterdir()] == ["cues.vtt"]


def test_writer_cleanup_after_a_publication_failure(
    tmp_path: pathlib.Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """An ENOSPC failure leaves no target or temporary file behind."""
    target = tmp_path / "cues.vtt"

    def fail_link(source: object, destination: object) -> None:
        """Simulate a full filesystem during hard linking."""
        message = "no space left on device"
        raise OSError(errno.ENOSPC, message)

    monkeypatch.setattr(writers_webvtt.os, "link", fail_link)

    with pytest.raises(OutputError):
        WebVttCueWriter().write(_result(_cue()), OutputTarget(path=target))

    assert not target.exists()
    assert not list(tmp_path.iterdir())


def test_writer_maps_a_link_race_to_output_exists(
    tmp_path: pathlib.Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A target created during publication is refused, not overwritten."""
    target = tmp_path / "cues.vtt"

    def racing_link(source: object, destination: object) -> None:
        """Simulate another writer winning the race."""
        raise FileExistsError(errno.EEXIST, "exists")

    monkeypatch.setattr(writers_webvtt.os, "link", racing_link)

    with pytest.raises(OutputExistsError):
        WebVttCueWriter().write(_result(_cue()), OutputTarget(path=target))

    assert not list(tmp_path.iterdir())
