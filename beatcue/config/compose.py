"""Composition root for the command-execution and media adapters.

This module is the only place that constructs concrete infrastructure and
binds it to domain ports. Application services receive the ports, never the
Cuprum runner, so swapping the runner for another implementation is a change
here and nowhere else.

Cuprum-backed modules are imported lazily so a missing ``core`` extra becomes
a :class:`DependencyUnavailableError`, rather than an import-time crash.
"""

from __future__ import annotations

import importlib
import typing as typ

from beatcue.adapters.outbound.frames_ffmpeg import FfmpegFrameSampler
from beatcue.adapters.outbound.media_ffmpeg_audio import FfmpegAudioExtractor
from beatcue.adapters.outbound.media_ffprobe import FfprobeMediaProbe
from beatcue.adapters.outbound.writers_webvtt import WebVttCueWriter
from beatcue.application.walking_skeleton import RunWalkingSkeleton
from beatcue.domain.errors import DependencyUnavailableError

if typ.TYPE_CHECKING:
    from cuprum import ProgramCatalogue

    from beatcue.domain.ports import AudioExtractor, CommandRunner, MediaProbe


__all__ = [
    "MediaAdapters",
    "build_walking_skeleton",
    "compose_media_adapters",
]


class MediaAdapters(typ.NamedTuple):
    """The media-side ports one analysis run needs.

    Grouping them keeps a caller's constructor surface small while leaving each
    port individually replaceable in a test.
    """

    command_runner: CommandRunner
    media_probe: MediaProbe
    audio_extractor: AudioExtractor


def _load_cuprum_bindings() -> tuple[type[typ.Any], typ.Any]:
    """Import the Cuprum runner and catalogue lazily.

    Returns
    -------
    tuple[type[typ.Any], typ.Any]
        The runner class and the catalogue builder.

    Raises
    ------
    DependencyUnavailableError
        If Cuprum or its adapter modules cannot be imported.
    """
    try:
        importlib.import_module("cuprum")
        catalogue_module = importlib.import_module(
            "beatcue.adapters.outbound.commands_catalogue"
        )
        runner_module = importlib.import_module(
            "beatcue.adapters.outbound.commands_cuprum"
        )
    except ImportError as exc:
        msg = (
            "Cuprum is unavailable; install the 'core' extra "
            "(beatcue[core]) to run external media tools"
        )
        raise DependencyUnavailableError(msg) from exc
    return runner_module.CuprumCommandRunner, catalogue_module.build_catalogue


def _build_runner(catalogue: ProgramCatalogue | None = None) -> CommandRunner:
    """Construct the Cuprum-backed runner over a catalogue."""
    runner_class, build_catalogue = _load_cuprum_bindings()
    approved = catalogue if catalogue is not None else build_catalogue()
    return typ.cast("CommandRunner", runner_class(approved))


def compose_media_adapters(
    catalogue: ProgramCatalogue | None = None,
) -> MediaAdapters:
    """Build the production command runner and media adapters.

    Parameters
    ----------
    catalogue:
        The approved programs. Defaults to BeatCue's own catalogue.

    Returns
    -------
    MediaAdapters
        A command runner and the probe and extractor that depend on it.

    Examples
    --------
    >>> adapters = compose_media_adapters()
    >>> "ffmpeg" in adapters.command_runner.catalogue.allowlist
    True
    """
    runner = _build_runner(catalogue)
    return MediaAdapters(
        command_runner=runner,
        media_probe=FfprobeMediaProbe(runner),
        audio_extractor=FfmpegAudioExtractor(runner),
    )


def build_walking_skeleton(
    *, command_timeout_seconds: float = 30.0
) -> RunWalkingSkeleton:
    """Build the real-I/O walking-skeleton use case.

    Parameters
    ----------
    command_timeout_seconds:
        Explicit deadline passed to the probe and frame-sampler adapters.

    Returns
    -------
    RunWalkingSkeleton
        The application service wired to shared production adapters.

    Raises
    ------
    DependencyUnavailableError
        If the ``core`` extra providing Cuprum is unavailable.
    """
    runner = _build_runner()
    return RunWalkingSkeleton(
        media_probe=FfprobeMediaProbe(runner, timeout_seconds=command_timeout_seconds),
        frame_sampler=FfmpegFrameSampler(
            runner, timeout_seconds=command_timeout_seconds
        ),
        cue_writer=WebVttCueWriter(),
    )
