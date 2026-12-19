"""Tests for the walking-skeleton application use case and pure helpers."""

from __future__ import annotations

import dataclasses as dc
import math
import pathlib
import statistics
import typing as typ

import pytest
from hypothesis import assume, given
from hypothesis import strategies as st

from beatcue.application.walking_skeleton import (
    ChannelMeans,
    RunWalkingSkeleton,
    WalkingSkeletonRequest,
    build_sampled_frame_cue,
    channel_means,
)
from beatcue.domain.cues import AnalysisResult, CueKind
from beatcue.domain.errors import (
    EmptyFrameStreamError,
    FrameSamplingError,
    OutputExistsError,
)
from beatcue.domain.media import (
    FrameSample,
    MediaMetadata,
    MediaStreamKind,
    PixelBuffer,
    ProbedMedia,
    ProbedStream,
)
from beatcue.domain.media_errors import (
    FailureDetail,
    MediaFailure,
    MediaProbeError,
)
from beatcue.domain.ports import OutputTarget, WriteResult

if typ.TYPE_CHECKING:
    import collections.abc as cabc

_SOURCE = pathlib.Path("clip.mp4")


def _media(duration: float = 1.0, fps: float = 4.0) -> MediaMetadata:
    """Return valid metadata for application tests."""
    return MediaMetadata(
        source_path=str(_SOURCE),
        duration_seconds=duration,
        fps=fps,
        width=2,
        height=1,
        has_audio=False,
    )


def _pixels(colour: tuple[int, int, int]) -> PixelBuffer:
    """Return a small packed RGB buffer of one solid colour."""
    red, green, blue = colour
    return PixelBuffer(width=2, height=1, data=bytes([red, green, blue]) * 2)


def _frame(
    timestamp: float = 0.0, colour: tuple[int, int, int] = (51, 102, 204)
) -> FrameSample:
    """Return one valid sampled frame."""
    return FrameSample(timestamp_seconds=timestamp, pixels=_pixels(colour))


def test_channel_means_solid_colour_example() -> None:
    """A solid-colour buffer returns exactly its channel values."""
    means = channel_means(_pixels((51, 102, 204)))

    assert means == ChannelMeans(red=51.0, green=102.0, blue=204.0)


@given(st.data())
def test_channel_means_matches_an_independent_oracle(
    data: st.DataObject,
) -> None:
    """Channel means equal statistics.fmean over the packed pixels."""
    width = data.draw(st.integers(min_value=1, max_value=16))
    height = data.draw(st.integers(min_value=1, max_value=16))
    length = width * height * 3
    payload = data.draw(st.binary(min_size=length, max_size=length))
    pixels = PixelBuffer(width=width, height=height, data=payload)
    rows = [tuple(payload[offset : offset + 3]) for offset in range(0, len(payload), 3)]

    means = channel_means(pixels)

    assert means.red == pytest.approx(
        statistics.fmean(row[0] for row in rows), abs=1e-9
    )
    assert means.green == pytest.approx(
        statistics.fmean(row[1] for row in rows), abs=1e-9
    )
    assert means.blue == pytest.approx(
        statistics.fmean(row[2] for row in rows), abs=1e-9
    )
    assert all(0.0 <= value <= 255.0 for value in (means.red, means.green, means.blue))


def test_build_sampled_frame_cue_fields() -> None:
    """The synthetic cue records rounded means and provenance."""
    cue = build_sampled_frame_cue(_media(), _frame(0.0, (51, 102, 204)))

    assert cue.id == "cue_000001"
    assert cue.kind is CueKind.KEYFRAME
    assert cue.confidence == pytest.approx(1.0)
    assert dict(cue.features) == {
        "mean_b": 204.0,
        "mean_g": 102.0,
        "mean_r": 51.0,
    }
    assert dict(cue.provenance) == {
        "stage": "walking_skeleton",
        "synthetic": True,
        "timestamp_source": "requested_seek",
    }
    assert cue.time.start_seconds == pytest.approx(0.0)
    assert cue.time.end_seconds == pytest.approx(0.25)


def test_build_sampled_frame_cue_rounds_means_to_three_places() -> None:
    """The features carry values rounded to three decimal places."""
    pixels = PixelBuffer(width=3, height=1, data=bytes([1, 2, 3, 2, 2, 2, 2, 3, 4]))
    cue = build_sampled_frame_cue(
        _media(), FrameSample(timestamp_seconds=0.0, pixels=pixels)
    )

    assert dict(cue.features) == {
        "mean_b": 3.0,
        "mean_g": 2.333,
        "mean_r": 1.667,
    }


@given(st.data())
def test_synthetic_cue_stays_within_media_duration(data: st.DataObject) -> None:
    """The synthetic cue satisfies 0 <= start < end <= duration."""
    duration = data.draw(
        st.floats(
            min_value=1e-4,
            max_value=600.0,
            allow_nan=False,
            allow_infinity=False,
        )
    )
    fps = data.draw(
        st.floats(
            min_value=1e-4,
            max_value=120.0,
            allow_nan=False,
            allow_infinity=False,
        )
    )
    timestamp = data.draw(
        st.floats(
            min_value=0.0,
            max_value=duration,
            allow_nan=False,
            allow_infinity=False,
        )
    )
    assume(timestamp < duration)
    media = _media(duration=duration, fps=fps)

    cue = build_sampled_frame_cue(media, _frame(timestamp))

    assert 0.0 <= cue.time.start_seconds < cue.time.end_seconds <= duration


def test_synthetic_cue_clamps_end_at_media_duration() -> None:
    """A frame period extending past the end is clamped to duration."""
    cue = build_sampled_frame_cue(_media(duration=1.0, fps=4.0), _frame(0.95))

    assert cue.time.start_seconds == pytest.approx(0.95)
    assert cue.time.end_seconds == pytest.approx(1.0)


def test_synthetic_cue_keeps_a_positive_span_when_period_rounds_away() -> None:
    """A sub-ulp frame period cannot collapse a cue inside the media."""
    cue = build_sampled_frame_cue(_media(duration=2.0, fps=1e20), _frame(1.0))

    assert cue.time.start_seconds == pytest.approx(1.0)
    assert cue.time.end_seconds == math.nextafter(1.0, math.inf)
    assert cue.time.start_seconds < cue.time.end_seconds <= 2.0


@dc.dataclass
class _Recorder:
    """Record fake-port call order and arguments."""

    log: list[str] = dc.field(default_factory=list)
    sample_rates: list[float] = dc.field(default_factory=list)


class _FakeProbe:
    """A probe returning a canned value or raising."""

    def __init__(
        self,
        recorder: _Recorder,
        value: ProbedMedia | MediaMetadata | Exception,
    ) -> None:
        """Store the recorder and the canned probe value or error."""
        self._recorder = recorder
        self._value = value

    def probe(self, source: pathlib.Path) -> ProbedMedia | MediaMetadata:
        """Record the probe call and return the canned value or raise."""
        self._recorder.log.append("probe")
        if isinstance(self._value, Exception):
            raise self._value
        return self._value


class _FakeSampler:
    """A lazy sampler that records calls and generator closure."""

    def __init__(
        self,
        recorder: _Recorder,
        frames: tuple[FrameSample, ...] | Exception,
    ) -> None:
        """Store the recorder, canned frames, and observation counters."""
        self._recorder = recorder
        self._frames = frames
        self.yielded = 0
        self.closed = False

    def sample(
        self, source: pathlib.Path, *, sample_fps: float
    ) -> cabc.Iterable[FrameSample]:
        """Record the sample call and return the lazy frame iterator."""
        self._recorder.log.append("sample")
        self._recorder.sample_rates.append(sample_fps)
        if isinstance(self._frames, Exception):
            error = self._frames

            def failing() -> cabc.Generator[FrameSample]:
                """Raise the canned sampling failure on the first next() call."""
                self._recorder.log.append("sample-yield")
                raise error
                yield  # pragma: no cover

            return failing()
        return self._generate(self._frames)

    def _generate(self, frames: tuple[FrameSample, ...]) -> cabc.Generator[FrameSample]:
        """Yield the canned frames and record when the generator closes."""
        try:
            for frame in frames:
                self.yielded += 1
                self._recorder.log.append("sample-yield")
                yield frame
        finally:
            self.closed = True


class _FakeWriter:
    """A writer that records the result and returns a canned record."""

    def __init__(self, recorder: _Recorder, *, error: Exception | None = None) -> None:
        """Store the recorder and any error the writer should raise."""
        self._recorder = recorder
        self._error = error
        self.results: list[AnalysisResult] = []
        self.targets: list[OutputTarget] = []

    def write(self, result: AnalysisResult, target: OutputTarget) -> WriteResult:
        """Record the written result and target, then return a record."""
        self._recorder.log.append("write")
        self.results.append(result)
        self.targets.append(target)
        if self._error is not None:
            raise self._error
        return WriteResult(path=target.path, cue_count=len(result.cues))


def _service(
    recorder: _Recorder,
    probe_value: ProbedMedia | MediaMetadata | Exception,
    sampler_value: tuple[FrameSample, ...] | Exception,
    writer_error: Exception | None = None,
) -> tuple[RunWalkingSkeleton, _FakeProbe, _FakeSampler, _FakeWriter]:
    """Assemble the use case over recording fakes."""
    probe = _FakeProbe(recorder, probe_value)
    sampler = _FakeSampler(recorder, sampler_value)
    writer = _FakeWriter(recorder, error=writer_error)
    service = RunWalkingSkeleton(
        media_probe=probe,
        frame_sampler=sampler,
        cue_writer=writer,
    )
    return service, probe, sampler, writer


def _request(
    target_path: pathlib.Path = pathlib.Path("cues.vtt"),
) -> WalkingSkeletonRequest:
    """Build a request for the fake service."""
    return WalkingSkeletonRequest(
        source=_SOURCE,
        target=OutputTarget(path=target_path),
        sample_fps=2.0,
    )


def test_run_calls_probe_then_sample_then_write() -> None:
    """The pipeline order is probe, sample, write, and only one frame is read."""
    recorder = _Recorder()
    service, _, sampler, writer = _service(
        recorder,
        _media(),
        (_frame(0.0), _frame(0.5), _frame(1.0)),
    )

    outcome = service.run(_request())

    assert recorder.log[:1] == ["probe"]
    assert recorder.log[1] == "sample"
    assert recorder.log[2] == "sample-yield"
    assert recorder.log[3] == "write"
    assert recorder.sample_rates == [2.0]
    assert sampler.yielded == 1
    assert sampler.closed
    assert len(writer.results) == 1
    assert outcome.result.cues[0].kind is CueKind.KEYFRAME
    assert outcome.written.cue_count == 1
    assert writer.targets[0].path == pathlib.Path("cues.vtt")


def test_run_accepts_probed_media_from_the_probe() -> None:
    """A ProbedMedia result is converted to validated metadata."""
    stream = ProbedStream(0, MediaStreamKind.VIDEO, "mpeg4", 1.0, 2, 1, None, 4.0)
    probed = ProbedMedia(_SOURCE, 1.0, (stream,), "mov")
    service, _, _, _ = _service(_Recorder(), probed, (_frame(0.0),))

    outcome = service.run(_request())

    assert outcome.result.media.fps == pytest.approx(4.0)
    assert (outcome.result.media.width, outcome.result.media.height) == (2, 1)


def test_run_does_not_write_when_probing_fails() -> None:
    """A probe failure propagates and never starts sampling or writing."""
    recorder = _Recorder()
    error = MediaProbeError(
        MediaFailure.EXIT_NON_ZERO, FailureDetail("ffprobe", source=_SOURCE)
    )
    service, _, sampler, writer = _service(recorder, error, (_frame(0.0),))

    with pytest.raises(MediaProbeError):
        service.run(_request())

    assert recorder.log == ["probe"]
    assert sampler.yielded == 0
    assert not writer.results


def test_run_does_not_write_when_sampling_fails() -> None:
    """A sampling failure propagates and never writes output."""
    recorder = _Recorder()
    error = FrameSamplingError(_SOURCE, "decode error")
    service, _, _, writer = _service(recorder, _media(), error)

    with pytest.raises(FrameSamplingError):
        service.run(_request())

    assert recorder.log == ["probe", "sample", "sample-yield"]
    assert not writer.results


def test_run_raises_when_the_sampler_yields_nothing() -> None:
    """An empty frame stream is a structured error and no write happens."""
    recorder = _Recorder()
    service, _, _, writer = _service(recorder, _media(), ())

    with pytest.raises(EmptyFrameStreamError) as excinfo:
        service.run(_request())

    assert excinfo.value.source == _SOURCE
    assert not writer.results


def test_run_propagates_output_exists_unchanged() -> None:
    """The writer's OutputExistsError escapes with its original identity."""
    error = OutputExistsError(pathlib.Path("cues.vtt"))
    service, _, _, _ = _service(_Recorder(), _media(), (_frame(0.0),), error)

    with pytest.raises(OutputExistsError) as excinfo:
        service.run(_request())

    assert excinfo.value is error
