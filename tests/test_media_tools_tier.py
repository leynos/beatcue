"""Tests for the media-tools test-tier decision table."""

from __future__ import annotations

import os
import pathlib
import re
import subprocess  # ruff: ignore[suspicious-subprocess-import] - fixed argv only, no shell
import sys
import typing as typ

import pytest
from media_tools import (
    ACCEPTED_VALUES,
    ENV_VAR,
    REQUIRED_TOOLS,
    MediaToolsDecision,
    MediaToolsStatus,
    media_tools_status,
)

if typ.TYPE_CHECKING:
    import collections.abc as cabc

_PRESENCE = (
    (True, True),
    (True, False),
    (False, True),
    (False, False),
)
_ENV_VALUES = ("unset", "", "0", "1", "yes")


def _which_for(presence: tuple[bool, bool]) -> cabc.Callable[[str], str | None]:
    """Build a ``which`` lookup for a pair of tool-presence flags."""

    def which(name: str) -> str | None:
        """Return a fake path when the named tool is considered present."""
        index = REQUIRED_TOOLS.index(name)
        return f"/usr/bin/{name}" if presence[index] else None

    return which


def _expected_decision(
    raw_value: str | None, present: tuple[bool, bool]
) -> MediaToolsDecision:
    """Return the contract decision for one table row."""
    if raw_value not in ACCEPTED_VALUES:
        return MediaToolsDecision.FAIL
    if all(present):
        return MediaToolsDecision.RUN
    if raw_value == "1":
        return MediaToolsDecision.FAIL
    return MediaToolsDecision.SKIP


def _status_for(raw_value: str, presence: tuple[bool, bool]) -> MediaToolsStatus:
    """Return the pure decision for a named environment value and presence."""
    environ = {} if raw_value == "unset" else {ENV_VAR: raw_value}
    return media_tools_status(environ, _which_for(presence))


@pytest.mark.parametrize("raw_value", _ENV_VALUES)
@pytest.mark.parametrize("presence", _PRESENCE)
def test_tier_decision_table(
    raw_value: str,
    presence: tuple[bool, bool],
) -> None:
    """Every switch value and tool-presence combination follows D4."""
    status = _status_for(raw_value, presence)
    expected = _expected_decision(None if raw_value == "unset" else raw_value, presence)

    assert status.decision is expected
    if status.decision is MediaToolsDecision.RUN:
        assert "on PATH" in status.reason
    else:
        assert status.reason


def test_required_mode_fails_when_both_tools_are_absent() -> None:
    """Strict mode must fail, not skip, when both binaries are missing."""
    status = media_tools_status({ENV_VAR: "1"}, lambda _name: None)

    assert status.decision is MediaToolsDecision.FAIL
    assert "ffprobe and ffmpeg are not on PATH" in status.reason


def test_invalid_switch_value_names_accepted_values() -> None:
    """An unknown switch value is rejected with a usage message."""
    status = media_tools_status({ENV_VAR: "yes"}, lambda _name: "/bin/true")

    assert status.decision is MediaToolsDecision.FAIL
    assert "0" in status.reason
    assert "1" in status.reason


def test_default_skip_reason_is_actionable() -> None:
    """The default skip message tells the reader how to make absence strict."""
    status = media_tools_status({}, lambda _name: None)

    assert status.decision is MediaToolsDecision.SKIP
    assert status.reason == (
        "ffprobe and ffmpeg are not on PATH; "
        "set BEATCUE_REQUIRE_MEDIA_TOOLS=1 to fail instead"
    )


_SCENARIO = re.compile(
    r"(?P<tags>(?:^[ \t]*@\S+[^\n]*\n)+)^[ \t]*Scenario:[ \t]*(?P<name>[^\n]+)$",
    re.MULTILINE,
)


def _marked_scenarios(feature: str) -> list[str]:
    """Return scenario names whose preceding tags include ``@media_tools``."""
    return [
        match.group("name").strip()
        for match in _SCENARIO.finditer(feature)
        if "@media_tools" in match.group("tags").split()
    ]


def test_media_tools_feature_scenarios_are_marked() -> None:
    """Both real-tool scenarios carry the media_tools marker."""
    feature = (
        pathlib.Path(__file__).parent / "features" / "walking_skeleton.feature"
    ).read_text(encoding="utf-8")

    marked_scenarios = _marked_scenarios(feature)

    assert len(marked_scenarios) == 2
    assert any("Real tools" in name for name in marked_scenarios)
    assert any("non-media file" in name for name in marked_scenarios)


@pytest.mark.timeout(60)
def test_invalid_switch_is_reported_when_a_tool_is_missing(
    tmp_path: pathlib.Path,
) -> None:
    """An invalid switch fails instead of being hidden by a tool skip."""
    project_root = pathlib.Path(__file__).resolve().parents[1]
    empty_bin = tmp_path / "empty-bin"
    empty_bin.mkdir()
    env = os.environ.copy()
    env[ENV_VAR] = "yes"
    env["PATH"] = str(empty_bin)
    command = [
        sys.executable,
        "-m",
        "pytest",
        "-q",
        "-p",
        "no:cacheprovider",
        ("tests/test_media_real_process.py::test_real_media_tools_are_available_in_ci"),
    ]

    completed = subprocess.run(  # ruff: ignore[subprocess-without-shell-equals-true] - fixed argv, no shell
        command,
        cwd=project_root,
        env=env,
        capture_output=True,
        text=True,
        check=False,
        timeout=45,
    )

    output = completed.stdout + completed.stderr
    assert completed.returncode != 0, output
    assert "must be unset, empty, '0', or '1'" in output
    assert "skipped" not in output.lower(), output
