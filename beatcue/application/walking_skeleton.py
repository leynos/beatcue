"""Application use case proving the real-I/O walking skeleton.

The use case probes one source, takes only the first sampled frame, creates one
synthetic cue from the frame's mean colour, and writes one WebVTT result. It is
proof-only and is deleted when roadmap 3.3.2's full analysis use case lands.
"""

from __future__ import annotations

import dataclasses as dc
import math
import typing as typ

from beatcue.domain.cues import AnalysisResult, Cue, CueKind, TimeRange
from beatcue.domain.errors import EmptyFrameStreamError
from beatcue.domain.media import FrameSample, MediaMetadata, PixelBuffer, ProbedMedia

if typ.TYPE_CHECKING:
    import collections.abc as cabc
    import pathlib

    from beatcue.domain.ports import (
        CueWriter,
        FrameSampler,
        MediaProbe,
        OutputTarget,
        WriteResult,
    )


__all__ = [
    "ChannelMeans",
    "RunWalkingSkeleton",
    "WalkingSkeletonOutcome",
    "WalkingSkeletonRequest",
    "build_sampled_frame_cue",
    "channel_means",
]


@dc.dataclass(frozen=True, slots=True, kw_only=True)
class WalkingSkeletonRequest:
    """Inputs for one walking-skeleton run."""

    source: pathlib.Path
    target: OutputTarget
    sample_fps: float = 4.0


@dc.dataclass(frozen=True, slots=True, kw_only=True)
class WalkingSkeletonOutcome:
    """The produced analysis result and the published output record."""

    result: AnalysisResult
    written: WriteResult


@dc.dataclass(frozen=True, slots=True, kw_only=True)
class ChannelMeans:
    """The arithmetic mean of each packed RGB channel."""

    red: float
    green: float
    blue: float


def channel_means(pixels: PixelBuffer) -> ChannelMeans:
    """Return the per-channel arithmetic means of a packed RGB buffer.

    Parameters
    ----------
    pixels:
        The validated packed RGB pixel buffer.

    Returns
    -------
    ChannelMeans
        The mean red, green, and blue values in ``[0, 255]``.

    Examples
    --------
    >>> buffer = PixelBuffer(width=1, height=1, data=bytes([51, 102, 204]))
    >>> means = channel_means(buffer)
    >>> (means.red, means.green, means.blue)
    (51.0, 102.0, 204.0)
    """
    count = pixels.width * pixels.height
    return ChannelMeans(
        red=sum(pixels.data[0::3]) / count,
        green=sum(pixels.data[1::3]) / count,
        blue=sum(pixels.data[2::3]) / count,
    )


def build_sampled_frame_cue(media: MediaMetadata, frame: FrameSample) -> Cue:
    """Build the skeleton's single synthetic cue from one sampled frame.

    Parameters
    ----------
    media:
        The validated media metadata bounding the cue.
    frame:
        The first sampled frame.

    Returns
    -------
    Cue
        One ``keyframe`` cue covering one frame period or the media remainder.

    Raises
    ------
    InvalidDomainValueError
        If the frame timestamp falls outside the media duration.
    """
    start = frame.timestamp_seconds
    end = min(start + 1.0 / media.fps, media.duration_seconds)
    if end <= start < media.duration_seconds:
        # A sub-ulp frame period can round back to ``start``; widen to the
        # next representable time, which is still within the media duration.
        end = math.nextafter(start, math.inf)
    means = channel_means(frame.pixels)
    return Cue(
        id="cue_000001",
        kind=CueKind.KEYFRAME,
        time=TimeRange(start_seconds=start, end_seconds=end),
        label="Sampled frame",
        confidence=1.0,
        features=(
            ("mean_b", round(means.blue, 3)),
            ("mean_g", round(means.green, 3)),
            ("mean_r", round(means.red, 3)),
        ),
        provenance=(
            ("stage", "walking_skeleton"),
            ("synthetic", True),
            ("timestamp_source", "requested_seek"),
        ),
    )


@dc.dataclass(frozen=True, slots=True, kw_only=True)
class RunWalkingSkeleton:
    """Orchestrate one probe-sample-cue-write walking-skeleton run."""

    media_probe: MediaProbe
    frame_sampler: FrameSampler
    cue_writer: CueWriter

    def run(self, request: WalkingSkeletonRequest) -> WalkingSkeletonOutcome:
        """Execute one walking-skeleton run.

        Parameters
        ----------
        request:
            The source path, output target, and sampling rate.

        Returns
        -------
        WalkingSkeletonOutcome
            The canonical analysis result and the writer's published record.

        Raises
        ------
        EmptyFrameStreamError
            If the sampler yields no frames.
        OutputExistsError
            If the writer refuses an existing target.
        """
        media = _media_metadata(self.media_probe.probe(request.source))
        frame = _first_frame(
            self.frame_sampler.sample(request.source, sample_fps=request.sample_fps),
            request.source,
        )
        cue = build_sampled_frame_cue(media, frame)
        result = AnalysisResult(
            media=media,
            cues=(cue,),
            provenance=(("stage", "walking_skeleton"),),
        )
        written = self.cue_writer.write(result, request.target)
        return WalkingSkeletonOutcome(result=result, written=written)


def _media_metadata(probed: ProbedMedia | MediaMetadata) -> MediaMetadata:
    """Normalize a probe result to validated media metadata."""
    if isinstance(probed, MediaMetadata):
        return probed
    return MediaMetadata.from_probed(probed)


def _first_frame(
    frames: cabc.Iterable[FrameSample], source: pathlib.Path
) -> FrameSample:
    """Consume only the first frame, closing a generator when possible."""
    iterator = iter(frames)
    try:
        frame = next(iterator, None)
    finally:
        close = getattr(iterator, "close", None)
        if callable(close):
            close()
    if frame is None:
        raise EmptyFrameStreamError(source)
    return frame
