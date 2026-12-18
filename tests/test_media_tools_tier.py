"""Tests for the media-tools test-tier decision table."""

from __future__ import annotations

import pathlib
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


def test_media_tools_feature_scenarios_are_marked() -> None:
    """Both real-tool scenarios carry the media_tools marker."""
    feature = (
        pathlib.Path(__file__).parent / "features" / "walking_skeleton.feature"
    ).read_text(encoding="utf-8")
    lines = feature.splitlines()
    marked_scenarios: list[str] = []
    scenario: str | None = None
    tags: list[str] = []
    for line in lines:
        stripped = line.strip()
        if stripped.startswith("@"):
            tags.append(stripped)
        elif stripped.startswith("Scenario:"):
            scenario = stripped
            if any(tag == "@media_tools" for tag in tags):
                marked_scenarios.append(scenario)
            tags = []
        elif stripped and not stripped.startswith("#"):
            tags = []

    assert len(marked_scenarios) == 2
    assert any("Real tools" in name for name in marked_scenarios)
    assert any("non-media file" in name for name in marked_scenarios)
