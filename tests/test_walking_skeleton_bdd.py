"""Behavioural tests for the real-I/O walking skeleton."""

from __future__ import annotations

import dataclasses as dc
import json
import pathlib
import re
import typing as typ

import pytest
from cuprum import Program, ProgramCatalogue
from pytest_bdd import given, parsers, scenario, then, when

from beatcue.adapters.outbound.commands_cuprum import CuprumCommandRunner
from beatcue.application.walking_skeleton import (
    WalkingSkeletonOutcome,
    WalkingSkeletonRequest,
)
from beatcue.config.compose import build_walking_skeleton
from beatcue.domain.command_errors import CommandUnavailableError
from beatcue.domain.errors import BeatCueError
from beatcue.domain.media_errors import MediaProbeError
from beatcue.domain.ports import CommandRequest, OutputTarget

if typ.TYPE_CHECKING:
    from cmd_mox import CmdMox
    from cmd_mox.ipc import Invocation
    from syrupy.assertion import SnapshotAssertion

_PROJECT_ROOT = pathlib.Path(__file__).resolve().parents[1]
_FFPROBE_FIXTURE = (
    _PROJECT_ROOT / "tests" / "fixtures" / "ffprobe" / "solid-colour-mpeg4.json"
)
_RGB_PATTERN = re.compile(r"rgb\((\d+),(\d+),(\d+)\)")
_GENERATED_COLOUR = (51, 102, 204)
_SHIM_COLOUR = (49, 100, 201)


@dc.dataclass(slots=True)
class _RunState:
    """The target and outcome of one walking-skeleton invocation."""

    target: pathlib.Path
    outcome: WalkingSkeletonOutcome | None = None
    error: BeatCueError | None = None


def _parse_rgb(token: str) -> tuple[int, int, int]:
    """Parse one ``rgb(r,g,b)`` step token into a validated triple."""
    match = _RGB_PATTERN.fullmatch(token)
    assert match is not None, token
    red, green, blue = (int(value) for value in match.groups())
    assert all(0 <= value <= 255 for value in (red, green, blue))
    return (red, green, blue)


def _encode_ppm(width: int, height: int, rgb: tuple[int, int, int]) -> bytes:
    """Encode a solid-colour P6 PPM frame."""
    return f"P6\n{width} {height}\n255\n".encode("ascii") + bytes(rgb) * (
        width * height
    )


def _target_text(run_state: _RunState, filename: str) -> str:
    """Return the published target text, checking the requested name."""
    assert run_state.target.name == filename
    return run_state.target.read_text(encoding="utf-8")


def _single_payload(
    run_state: _RunState, filename: str = "cues.vtt"
) -> dict[str, object]:
    """Return the sole JSON payload line from the published output."""
    text = _target_text(run_state, filename)
    payloads = [
        typ.cast("dict[str, object]", json.loads(line))
        for line in text.splitlines()
        if line.startswith("{")
    ]
    assert len(payloads) == 1
    return payloads[0]


def _run_error(run_state: _RunState) -> BeatCueError:
    """Return the captured run failure, asserting one occurred."""
    assert run_state.error is not None
    assert run_state.outcome is None
    return run_state.error


@pytest.fixture(scope="session")
def generated_video(
    tmp_path_factory: pytest.TempPathFactory,
    require_media_tools: None,
) -> pathlib.Path:
    """Generate a one-second solid-colour video with the real ffmpeg."""
    directory = tmp_path_factory.mktemp("walking-skeleton")
    path = directory / "solid.mp4"
    catalogue = ProgramCatalogue.from_programs(Program("ffmpeg"), name="beatcue")
    runner = CuprumCommandRunner(catalogue)
    red, green, blue = _GENERATED_COLOUR
    colour_hex = f"0x{red:02x}{green:02x}{blue:02x}"
    outcome = runner.run(
        CommandRequest(
            program="ffmpeg",
            argv=(
                "-nostdin",
                "-hide_banner",
                "-loglevel",
                "error",
                "-f",
                "lavfi",
                "-i",
                f"color=c={colour_hex}:s=64x48:r=4:d=1",
                "-c:v",
                "mpeg4",
                "-q:v",
                "2",
                "-pix_fmt",
                "yuv420p",
                "-an",
                "-y",
                str(path),
            ),
            timeout_seconds=10.0,
        )
    )
    assert outcome.succeeded, outcome.stderr
    return path


@scenario(
    "features/walking_skeleton.feature",
    "Real tools turn a generated video into a one-cue WebVTT file",
)
def test_real_tools_build_a_one_cue_webvtt_file() -> None:
    """Real ffprobe and ffmpeg drive the complete skeleton pipeline."""


@scenario(
    "features/walking_skeleton.feature",
    "Shimmed tools exercise the same path without real binaries",
)
def test_shimmed_tools_exercise_the_walking_skeleton() -> None:
    """CmdMox shims exercise the same composition path without binaries."""


@scenario(
    "features/walking_skeleton.feature",
    "A missing ffprobe fails before any output is written",
)
def test_missing_ffprobe_fails_before_writing() -> None:
    """A missing probe binary surfaces a command-unavailable error."""


@scenario(
    "features/walking_skeleton.feature",
    "A non-media file is rejected by the real probe",
)
def test_non_media_file_is_rejected_by_the_real_probe() -> None:
    """The real probe reports a failed command for non-media input."""


@given(
    parsers.parse("a generated solid-colour video of {rgb}"),
    target_fixture="video_path",
)
def generated_solid_colour_video(
    rgb: str, generated_video: pathlib.Path
) -> pathlib.Path:
    """Verify the generated fixture matches the requested colour."""
    assert _parse_rgb(rgb) == _GENERATED_COLOUR
    return generated_video


@given("a placeholder video file", target_fixture="video_path")
def placeholder_video(tmp_path: pathlib.Path) -> pathlib.Path:
    """Create a placeholder input path for shimmed or failure scenarios."""
    path = tmp_path / "placeholder.mp4"
    path.write_bytes(b"placeholder")
    return path


@given("ffprobe is shimmed with the captured solid-colour document")
def shim_ffprobe(cmd_mox: CmdMox) -> None:
    """Return the captured ffprobe document for every probe call."""
    cmd_mox.mock("ffprobe").returns(stdout=_FFPROBE_FIXTURE.read_text(encoding="utf-8"))


@given(
    parsers.parse("ffmpeg is shimmed to write a {width:d} by {height:d} frame of {rgb}")
)
def shim_ffmpeg(width: int, height: int, rgb: str, cmd_mox: CmdMox) -> None:
    """Write a solid-colour PPM frame whenever ffmpeg is invoked."""
    colour = _parse_rgb(rgb)
    assert colour == _SHIM_COLOUR

    def handler(invocation: Invocation) -> tuple[str, str, int]:
        """Write the frame to the output path named in the invocation."""
        pathlib.Path(invocation.args[-1]).write_bytes(
            _encode_ppm(width, height, colour)
        )
        return ("", "", 0)

    cmd_mox.mock("ffmpeg").runs(handler)


@given(
    parsers.parse('a text file disguised as "{filename}"'),
    target_fixture="video_path",
)
def text_file_disguised_as_media(
    filename: str, tmp_path: pathlib.Path, require_media_tools: None
) -> pathlib.Path:
    """Create a non-media file with a media extension."""
    path = tmp_path / filename
    path.write_text("this is not a media file\n", encoding="utf-8")
    return path


@given("no ffprobe executable is on the PATH")
def empty_path(monkeypatch: pytest.MonkeyPatch, tmp_path: pathlib.Path) -> None:
    """Replace PATH with an empty directory for the run."""
    empty = tmp_path / "empty-bin"
    empty.mkdir()
    monkeypatch.setenv("PATH", str(empty))


@when(
    parsers.parse('the walking skeleton writes cues to "{filename}"'),
    target_fixture="run_state",
)
def run_walking_skeleton(
    filename: str, video_path: pathlib.Path, tmp_path: pathlib.Path
) -> _RunState:
    """Run the composed walking skeleton and capture its outcome or error."""
    target = tmp_path / filename
    state = _RunState(target=target)
    service = build_walking_skeleton(command_timeout_seconds=10.0)
    try:
        state.outcome = service.run(
            WalkingSkeletonRequest(
                source=video_path,
                target=OutputTarget(path=target),
            )
        )
    except BeatCueError as exc:
        state.error = exc
    return state


@then(parsers.parse('"{filename}" starts with the WebVTT signature'))
def target_starts_with_webvtt(run_state: _RunState, filename: str) -> None:
    """Verify the header has the WebVTT signature and required blank line."""
    assert _target_text(run_state, filename).startswith(
        "WEBVTT\n\nNOTE Generated by BeatCue\n\n"
    )


@then(parsers.parse('"{filename}" contains exactly one cue from "{start}" to "{end}"'))
def target_has_one_cue(
    run_state: _RunState, filename: str, start: str, end: str
) -> None:
    """Verify the output contains exactly the expected timing line."""
    lines = _target_text(run_state, filename).splitlines()
    timings = [line for line in lines if " --> " in line]
    assert timings == [f"{start} --> {end}"]


@then(parsers.parse('the cue payload has kind "{kind}" and id "{cue_id}"'))
def payload_has_kind_and_id(run_state: _RunState, kind: str, cue_id: str) -> None:
    """Verify the payload identifies the provisional keyframe cue."""
    payload = _single_payload(run_state)
    assert payload["kind"] == kind
    assert payload["id"] == cue_id


@then(parsers.parse("the cue payload mean colour is within {tolerance:d} of {rgb}"))
def payload_mean_colour_within(run_state: _RunState, tolerance: int, rgb: str) -> None:
    """Every mean channel lies within the stated tolerance."""
    expected = _parse_rgb(rgb)
    payload = _single_payload(run_state)
    raw_features = payload["features"]
    assert isinstance(raw_features, dict)
    features = typ.cast("dict[str, float]", raw_features)
    keys = ("mean_r", "mean_g", "mean_b")
    for key, target_value in zip(keys, expected, strict=True):
        assert abs(features[key] - target_value) <= tolerance


@then('"cues.vtt" matches the walking-skeleton snapshot')
def target_matches_snapshot(run_state: _RunState, snapshot: SnapshotAssertion) -> None:
    """Verify the shimmed output matches the pinned snapshot."""
    assert snapshot == _target_text(run_state, "cues.vtt")


@then(
    parsers.parse('the run fails with a command-unavailable error naming "{program}"')
)
def failed_with_command_unavailable(run_state: _RunState, program: str) -> None:
    """Verify the run failed because the approved program is missing."""
    error = _run_error(run_state)
    assert isinstance(error, CommandUnavailableError)
    assert error.program == program


@then("the run fails with a media-probe error that reports exit status 1")
def failed_with_media_probe(run_state: _RunState) -> None:
    """Verify the real probe reported a failed command with exit status one."""
    error = _run_error(run_state)
    assert isinstance(error, MediaProbeError)
    assert error.outcome is not None
    assert error.outcome.exit_code == 1


@then(parsers.parse('"{filename}" does not exist'))
def target_does_not_exist(run_state: _RunState, filename: str) -> None:
    """No output file was published after the failure."""
    assert run_state.target.name == filename
    assert not run_state.target.exists()
