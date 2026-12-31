"""Pure decision logic for the optional real-media-tools test tier.

The decision is kept free of pytest so every environment and ``PATH``
combination can be exercised directly, without spawning interpreters or
touching the host's installed tools.
"""

from __future__ import annotations

import dataclasses as dc
import enum
import typing as typ

if typ.TYPE_CHECKING:
    import collections.abc as cabc

ENV_VAR = "BEATCUE_REQUIRE_MEDIA_TOOLS"
REQUIRED_TOOLS: tuple[str, str] = ("ffprobe", "ffmpeg")
ACCEPTED_VALUES: tuple[str | None, ...] = (None, "", "0", "1")


class MediaToolsDecision(enum.StrEnum):
    """What a media-tools test should do in the current environment."""

    RUN = "run"
    SKIP = "skip"
    FAIL = "fail"


@dc.dataclass(frozen=True, slots=True)
class MediaToolsStatus:
    """The tier decision plus the message explaining it."""

    decision: MediaToolsDecision
    reason: str


def _missing_tools(which: cabc.Callable[[str], str | None]) -> list[str]:
    """Return the required media tools that the lookup cannot find."""
    return [tool for tool in REQUIRED_TOOLS if which(tool) is None]


def _missing_reason(missing: list[str]) -> str:
    """Describe the missing tools in a stable, readable sentence."""
    joined = " and ".join(missing)
    verb = "is" if len(missing) == 1 else "are"
    return f"{joined} {verb} not on PATH; set {ENV_VAR}=1 to fail instead"


def media_tools_status(
    environ: cabc.Mapping[str, str],
    which: cabc.Callable[[str], str | None],
) -> MediaToolsStatus:
    """Decide whether the real-media-tools test tier can run.

    Parameters
    ----------
    environ:
        The process environment mapping.
    which:
        A lookup such as :func:`shutil.which` returning the executable path or
        ``None``.

    Returns
    -------
    MediaToolsStatus
        ``run`` when both tools exist, ``skip`` when they are absent by default,
        and ``fail`` when absence is strict or the switch value is invalid.

    Examples
    --------
    >>> status = media_tools_status({}, lambda name: "/usr/bin/" + name)
    >>> status.decision.value
    'run'
    """
    raw_value = environ.get(ENV_VAR)
    if raw_value not in ACCEPTED_VALUES:
        return MediaToolsStatus(
            MediaToolsDecision.FAIL,
            f"{ENV_VAR} must be unset, empty, '0', or '1'; got {raw_value!r}",
        )
    missing = _missing_tools(which)
    if not missing:
        return MediaToolsStatus(
            MediaToolsDecision.RUN, "ffprobe and ffmpeg are on PATH"
        )
    reason = _missing_reason(missing)
    if raw_value == "1":
        return MediaToolsStatus(
            MediaToolsDecision.FAIL,
            f"{reason}; {ENV_VAR}=1 requires both tools",
        )
    return MediaToolsStatus(MediaToolsDecision.SKIP, reason)
