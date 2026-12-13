"""The approved program catalogue BeatCue builds commands from.

A catalogue is the allowlist: Cuprum refuses to build a command for any
program it does not list, which turns a typo or an unexpected helper into a
build-time failure rather than a surprising process launch.

The catalogue is deliberately small. `ffprobe` and `ffmpeg` are the only
production programs BeatCue runs today; `nixie` is a documented documentation
helper and is not part of the runtime catalogue.
"""

from __future__ import annotations

import typing as typ

from cuprum import Program, ProgramCatalogue, ProjectSettings

if typ.TYPE_CHECKING:
    import collections.abc as cabc

PROJECT = "beatcue"

FFPROBE = Program("ffprobe")
FFMPEG = Program("ffmpeg")
APPROVED_PROGRAMS: tuple[Program, ...] = (FFPROBE, FFMPEG)

_PROJECT_SETTINGS = ProjectSettings(
    name=PROJECT,
    programs=APPROVED_PROGRAMS,
    documentation_locations=("docs/cuprum-users-guide.md",),
    noise_rules=(r"^\s*$",),
)


def build_catalogue(
    extra_programs: cabc.Iterable[Program] = (),
) -> ProgramCatalogue:
    """Return BeatCue's approved program catalogue.

    Parameters
    ----------
    extra_programs:
        Additional programs a caller has explicitly approved. They are added to
        the same project, so their executions carry BeatCue's project metadata.

    Returns
    -------
    ProgramCatalogue
        A catalogue listing `ffprobe`, `ffmpeg`, and any extra programs.

    Examples
    --------
    >>> catalogue = build_catalogue()
    >>> FFPROBE in catalogue.allowlist
    True
    """
    programs = (*APPROVED_PROGRAMS, *extra_programs)
    if len(set(programs)) == len(APPROVED_PROGRAMS):
        return ProgramCatalogue.from_project(_PROJECT_SETTINGS)
    return ProgramCatalogue.from_programs(*programs, name=PROJECT)
