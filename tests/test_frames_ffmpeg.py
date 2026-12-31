"""Tests for PPM parsing and the lazy `ffmpeg` frame sampler."""

from __future__ import annotations

import pathlib
import typing as typ

import pytest
from hypothesis import given
from hypothesis import strategies as st

from beatcue.adapters.outbound.commands_cuprum import CuprumCommandRunner
from beatcue.adapters.outbound.frames_ffmpeg import FfmpegFrameSampler, parse_ppm
from beatcue.domain.command_errors import (
    CommandTimeoutError,
    CommandUnavailableError,
)
from beatcue.domain.errors import FrameSamplingError, InvalidDomainValueError
from beatcue.domain.media import PixelBuffer

if typ.TYPE_CHECKING:
    from cmd_mox import CmdMox
    from cmd_mox.ipc import Invocation

    from beatcue.domain.ports import (
        BytesCommandOutcome,
        CommandOutcome,
        CommandRequest,
        CommandRunner,
    )


def _encode_ppm(width: int, height: int, data: bytes) -> bytes:
    """Encode a well-formed P6 PPM independently of the parser."""
    return f"P6\n{width} {height}\n255\n".encode("ascii") + data


def _frame_bytes(colour: tuple[int, int, int]) -> bytes:
    """Return a small valid PPM payload of one solid-colour frame."""
    red, green, blue = colour
    return _encode_ppm(2, 1, bytes([red, green, blue]) * 2)


class _RaisingRunner:
    """A command runner whose single run raises a preconfigured error."""

    def __init__(self, error: Exception) -> None:
        """Store the error to raise."""
        self._error = error

    def run(self, request: CommandRequest) -> CommandOutcome:
        """Raise the configured command error."""
        raise self._error

    def run_bytes(self, request: CommandRequest) -> BytesCommandOutcome:
        """Fail: the sampler never uses byte mode."""
        msg = "bytes mode is not used by the frame sampler"
        raise AssertionError(msg)


@given(data=st.data())
def test_parse_ppm_round_trips_generated_images(data: st.DataObject) -> None:
    """A well-formed P6 PPM round trips dimensions and exact pixel bytes."""
    width = data.draw(st.integers(min_value=1, max_value=16))
    height = data.draw(st.integers(min_value=1, max_value=16))
    length = width * height * 3
    payload = data.draw(st.binary(min_size=length, max_size=length))

    parsed = parse_ppm(_encode_ppm(width, height, payload))

    assert parsed == PixelBuffer(width=width, height=height, data=payload)


def test_parse_ppm_accepts_comments_and_crlf_header() -> None:
    """Header comments and CRLF whitespace are accepted."""
    payload = bytes([1, 2, 3])

    parsed = parse_ppm(b"P6\n# generated\n1 1\r\n255\r\n" + payload)

    assert parsed.data == payload


def test_parse_ppm_keeps_lf_as_first_pixel_after_cr_separator() -> None:
    """CR alone is the separator, so a following LF byte belongs to the raster."""
    parsed = parse_ppm(b"P6\n1 1\n255\r\n\x00\x00")

    assert parsed.data == b"\n\x00\x00"


@pytest.mark.parametrize(
    "data",
    [
        b"P3\n1 1\n255\n\x00\x00\x00",
        b"P6\n1 1\n65535\n\x00\x00\x00",
        b"P6\n2 1\n255\n\x00\x00\x00",
        b"P6\n1 1\n255\n\x00\x00\x00\x00",
        b"P6\n1 1\n255\x00\x00\x00",
        b"P6\n1 1\n255",
        b"P6\nx 1\n255\n\x00\x00\x00",
        b"P6\n0 1\n255\n",
        b"",
        b"P6\n1 1\n",
        b"P6\n1 1\n255\n",
        b"P6\n" + b"9" * 5000 + b" 1\n255\n\x00\x00\x00",
    ],
    ids=[
        "wrong-magic",
        "wrong-maxval",
        "truncated-payload",
        "trailing-bytes",
        "missing-raster-whitespace",
        "missing-maxval-whitespace",
        "non-numeric-width",
        "zero-width",
        "empty",
        "missing-maxval",
        "missing-raster",
        "huge-number",
    ],
)
def test_parse_ppm_rejects_malformed_payloads(data: bytes) -> None:
    """Each malformed header or payload branch raises FrameSamplingError."""
    with pytest.raises(FrameSamplingError):
        parse_ppm(data)


def test_sample_invokes_once_per_frame_and_removes_temp_directory(
    cmd_mox: CmdMox, tmp_path: pathlib.Path
) -> None:
    """Sampling is lazy, stops at end of stream, and leaves no temporary files."""
    source = tmp_path / "clip.mp4"
    source.write_bytes(b"placeholder")
    colour = (10, 20, 30)
    invocations: list[Invocation] = []
    directories: list[pathlib.Path] = []

    def handler(invocation: Invocation) -> tuple[str, str, int]:
        """Write a frame for the first two calls and nothing on the third."""
        invocations.append(invocation)
        output = pathlib.Path(invocation.args[-1])
        directories.append(output.parent)
        if len(invocations) <= 2:
            output.write_bytes(_frame_bytes(colour))
        return ("", "", 0)

    cmd_mox.mock("ffmpeg").runs(handler).times(3)
    sampler = FfmpegFrameSampler(CuprumCommandRunner())
    frames = sampler.sample(source, sample_fps=2.0)

    first = next(frames)
    assert len(invocations) == 1
    assert not directories[0].exists()
    assert first.timestamp_seconds == pytest.approx(0.0)
    assert first.pixels == PixelBuffer(width=2, height=1, data=bytes(colour) * 2)

    second = next(frames)
    assert len(invocations) == 2
    assert not directories[1].exists()
    assert second.timestamp_seconds == pytest.approx(0.5)

    with pytest.raises(StopIteration):
        next(frames)
    assert len(invocations) == 3
    assert not directories[2].exists()
    assert all(path.name.startswith("beatcue-frame-") for path in directories)
    args = invocations[0].args
    assert list(args[:2]) == ["-nostdin", "-hide_banner"]
    assert args.index("-noautorotate") < args.index("-i")
    assert args[args.index("-i") + 1] == str(source.resolve())
    assert args[args.index("-map") + 1] == "0:V:0"
    assert args[args.index("-ss") + 1] == "0.000000"
    assert invocations[1].args[invocations[1].args.index("-ss") + 1] == "0.500000"
    assert args[-1].endswith("frame.ppm")


@pytest.mark.parametrize(
    ("writes_probe_frame", "expected_error"),
    [(False, StopIteration), (True, FrameSamplingError)],
    ids=["exact-cap-end-of-stream", "frame-after-cap"],
)
def test_sample_cap_probes_one_frame_beyond_max_samples(
    cmd_mox: CmdMox,
    tmp_path: pathlib.Path,
    *,
    writes_probe_frame: bool,
    expected_error: type[Exception],
) -> None:
    """An exact-cap stream ends cleanly; a cap-plus-one frame raises."""
    source = tmp_path / "clip.mp4"
    source.write_bytes(b"placeholder")
    invocations: list[Invocation] = []

    def handler(invocation: Invocation) -> tuple[str, str, int]:
        """Write the first frame and optionally a frame past the cap."""
        invocations.append(invocation)
        if len(invocations) == 1 or writes_probe_frame:
            pathlib.Path(invocation.args[-1]).write_bytes(_frame_bytes((1, 2, 3)))
        return ("", "", 0)

    cmd_mox.mock("ffmpeg").runs(handler).times(2)
    sampler = FfmpegFrameSampler(CuprumCommandRunner(), max_samples=1)
    frames = sampler.sample(source, sample_fps=1.0)

    assert next(frames).timestamp_seconds == pytest.approx(0.0)
    with pytest.raises(expected_error) as excinfo:
        next(frames)
    if writes_probe_frame:
        assert "cap of 1 frames" in str(excinfo.value)
    assert len(invocations) == 2


def test_sample_wraps_a_non_zero_exit_and_keeps_the_outcome(
    cmd_mox: CmdMox, tmp_path: pathlib.Path
) -> None:
    """A failed ffmpeg invocation raises FrameSamplingError with its outcome."""
    source = tmp_path / "clip.mp4"
    source.write_bytes(b"placeholder")
    cmd_mox.mock("ffmpeg").returns(stderr="decode error", exit_code=2)
    sampler = FfmpegFrameSampler(CuprumCommandRunner())

    with pytest.raises(FrameSamplingError) as excinfo:
        next(sampler.sample(source, sample_fps=1.0))

    assert excinfo.value.source == source
    assert excinfo.value.outcome is not None
    assert excinfo.value.outcome.exit_code == 2


@pytest.mark.parametrize("sample_fps", [0.0, -1.0, float("nan"), float("inf")])
def test_sample_rejects_invalid_sample_rate(
    sample_fps: float, tmp_path: pathlib.Path
) -> None:
    """The sampling rate must be finite and positive on every call."""
    sampler = FfmpegFrameSampler(CuprumCommandRunner())

    with pytest.raises(InvalidDomainValueError):
        sampler.sample(tmp_path / "clip.mp4", sample_fps=sample_fps)


def test_sample_propagates_a_missing_executable(tmp_path: pathlib.Path) -> None:
    """A missing ffmpeg stays a CommandUnavailableError for the caller."""
    runner = typ.cast(
        "CommandRunner", _RaisingRunner(CommandUnavailableError("ffmpeg"))
    )
    sampler = FfmpegFrameSampler(runner)

    with pytest.raises(CommandUnavailableError):
        next(sampler.sample(tmp_path / "clip.mp4", sample_fps=1.0))


def test_sample_wraps_a_command_timeout(tmp_path: pathlib.Path) -> None:
    """A command timeout becomes a FrameSamplingError with the cause kept."""
    timeout = CommandTimeoutError("ffmpeg", 1.0)
    runner = typ.cast("CommandRunner", _RaisingRunner(timeout))
    sampler = FfmpegFrameSampler(runner)

    with pytest.raises(FrameSamplingError) as excinfo:
        next(sampler.sample(tmp_path / "clip.mp4", sample_fps=1.0))

    assert excinfo.value.__cause__ is timeout
