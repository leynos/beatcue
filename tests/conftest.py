"""Shared fixtures and helpers for BeatCue tests."""

from __future__ import annotations

import os
import shutil
import subprocess  # ruff: ignore[suspicious-subprocess-import] - fixed argv only, no shell
import tomllib
import typing as typ
from functools import lru_cache
from pathlib import Path

import pytest
from media_tools import MediaToolsDecision, media_tools_status

if typ.TYPE_CHECKING:
    import collections.abc as cabc

PROJECT_ROOT = Path(__file__).resolve().parents[1]

pytest_plugins = ("cmd_mox.pytest_plugin",)

FFPROBE = shutil.which("ffprobe")
FFMPEG = shutil.which("ffmpeg")
REAL_TOOLS_AVAILABLE = FFPROBE is not None and FFMPEG is not None
# Keep fixture synthesis and real-process tests well inside pytest's 30 s
# timeout so a stalled child is terminated and reported before pytest kills
# the test process.
MEDIA_PROCESS_TIMEOUT_SECONDS = 10.0
# Run the tier decision through a fixture rather than a collection-time skip:
# an invalid BEATCUE_REQUIRE_MEDIA_TOOLS value must still be reported when a
# tool is absent, and a skipif mark would run before the fixture could check it.
requires_real_media_tools = pytest.mark.usefixtures("require_media_tools")


@pytest.fixture(scope="session")
def require_media_tools() -> None:
    """Enforce the media-tools tier decision for a real-tools test.

    Raises
    ------
    pytest.skip.Exception
        When the default permissive tier is selected and a tool is absent.
    pytest.fail.Exception
        When strict mode is requested and a tool is absent, or the switch value
        is invalid.
    """
    status = media_tools_status(os.environ, shutil.which)
    if status.decision is MediaToolsDecision.RUN:
        return
    if status.decision is MediaToolsDecision.SKIP:
        pytest.skip(status.reason)
    pytest.fail(status.reason)


def _is_strict_media_tools_item(item: pytest.Item) -> bool:
    """Return whether a skipped report must be converted to a failure."""
    if os.environ.get("BEATCUE_REQUIRE_MEDIA_TOOLS") != "1":
        return False
    return item.get_closest_marker("media_tools") is not None


@pytest.hookimpl(hookwrapper=True)
def pytest_runtest_makereport(
    item: pytest.Item,
) -> cabc.Generator[None, typ.Any]:
    """Turn a skipped media-tools test into a failure in strict mode.

    The fixture alone cannot catch a skip raised by a test body or another
    skip decorator, so strict mode also inspects the reported outcome.
    """
    outcome = yield
    report = outcome.get_result()
    if report.skipped and _is_strict_media_tools_item(item):
        report.outcome = "failed"
        report.longrepr = (
            "media_tools test was skipped in strict mode "
            f"(BEATCUE_REQUIRE_MEDIA_TOOLS=1): {report.longrepr}"
        )


PRODUCTION_BOUNDARY_GROUPS: tuple[tuple[str, str], ...] = (
    ("beatcue.domain", "domain"),
    ("beatcue.application", "application"),
    ("beatcue.adapters", "adapter"),
    ("beatcue.adapters.inbound", "inbound_adapter"),
    ("beatcue.adapters.outbound", "outbound_adapter"),
    ("beatcue.config", "composition_root"),
)


class HecateGroup(typ.TypedDict):
    """One group entry from the [[tool.hecate.groups]] TOML array."""

    name: str
    prefixes: list[str]
    allowed: list[str]


class HecatePolicy(typ.TypedDict):
    """The [tool.hecate] section of pyproject.toml."""

    root_packages: list[str]
    include_external_packages: bool
    default_rule_id: str
    groups: list[HecateGroup]


@lru_cache(maxsize=1)
def hecate_policy() -> HecatePolicy:
    """Read the production Hecate policy from pyproject.toml (cached).

    Raises
    ------
    FileNotFoundError
        If pyproject.toml is absent from the project root.
    KeyError
        If the [tool.hecate] section is missing from pyproject.toml.
    """
    pyproject = tomllib.loads((PROJECT_ROOT / "pyproject.toml").read_text())
    return typ.cast("HecatePolicy", pyproject["tool"]["hecate"])


def hecate_group_for(module_name: str) -> HecateGroup | None:
    """Return the configured Hecate group that best matches a module name."""

    def matched_prefix_length(group: HecateGroup) -> int:
        """Length of the longest prefix of ``group`` that matches the module."""
        return max(
            (
                len(prefix)
                for prefix in group["prefixes"]
                if module_name == prefix or module_name.startswith(f"{prefix}.")
            ),
            default=0,
        )

    matching_groups = [
        group for group in hecate_policy()["groups"] if matched_prefix_length(group) > 0
    ]
    if not matching_groups:
        return None
    return max(matching_groups, key=matched_prefix_length)


def _generate(path: Path, *arguments: str) -> None:
    """Run ffmpeg to synthesize a deterministic media fixture."""
    executable = typ.cast("str", FFMPEG)
    subprocess.run(  # ruff: ignore[subprocess-without-shell-equals-true] - fixed argv, no shell, trusted fixture data
        [executable, "-hide_banner", "-loglevel", "error", "-y", *arguments, str(path)],
        check=True,
        capture_output=True,
        timeout=MEDIA_PROCESS_TIMEOUT_SECONDS,
    )


@pytest.fixture
def clip_with_audio(tmp_path: Path) -> Path:
    """Return a short MP4 with one video stream and one audio stream."""
    path = tmp_path / "with-audio.mp4"
    _generate(
        path,
        "-f",
        "lavfi",
        "-i",
        "testsrc2=size=160x120:rate=5:duration=2",
        "-f",
        "lavfi",
        "-i",
        "sine=frequency=440:sample_rate=48000:duration=2",
        "-c:v",
        "mpeg4",
        "-q:v",
        "8",
        "-c:a",
        "aac",
        "-shortest",
    )
    return path


@pytest.fixture
def clip_without_audio(tmp_path: Path) -> Path:
    """Return a short MP4 with a video stream and no audio stream."""
    path = tmp_path / "video-only.mp4"
    _generate(
        path,
        "-f",
        "lavfi",
        "-i",
        "testsrc2=size=160x120:rate=5:duration=2",
        "-c:v",
        "mpeg4",
        "-q:v",
        "8",
    )
    return path


@pytest.fixture
def clip_with_two_video_streams(tmp_path: Path) -> Path:
    """Return an MP4 whose first video stream is smaller than its second."""
    path = tmp_path / "two-video-streams.mp4"
    _generate(
        path,
        "-f",
        "lavfi",
        "-i",
        "color=c=0xff0000:s=16x16:r=2:d=1",
        "-f",
        "lavfi",
        "-i",
        "color=c=0x0000ff:s=64x48:r=4:d=1",
        "-map",
        "0:v",
        "-map",
        "1:v",
        "-c:v",
        "mpeg4",
        "-q:v",
        "2",
    )
    return path


@pytest.fixture
def clip_with_rotation(tmp_path: Path) -> Path:
    """Return a 64x48 MP4 whose video stream has 90-degree display rotation."""
    source = tmp_path / "rotation-source.mp4"
    _generate(
        source,
        "-f",
        "lavfi",
        "-i",
        "color=c=0xff0000:s=64x48:r=2:d=1",
        "-c:v",
        "mpeg4",
        "-q:v",
        "2",
    )
    rotated = tmp_path / "rotated.mp4"
    _generate(
        rotated,
        "-display_rotation",
        "90",
        "-i",
        str(source),
        "-c",
        "copy",
    )
    return rotated


@pytest.fixture
def corrupt_media(tmp_path: Path) -> Path:
    """Return a file whose bytes are not a media container."""
    path = tmp_path / "not-media.mp4"
    path.write_bytes(b"this is not a media file\n")
    return path
