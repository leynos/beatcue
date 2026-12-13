"""Composition root for the command-execution and media adapters.

This module is the only place that constructs concrete infrastructure and
binds it to domain ports. Application services receive the ports, never the
Cuprum runner, so swapping the runner for another implementation is a change
here and nowhere else.

Wiring the adapters here also makes them reachable from a real entry point,
which is what the dead-code gate needs in order to treat their public classes
as live.
"""

from __future__ import annotations

import typing as typ

from beatcue.adapters.outbound.commands_catalogue import build_catalogue
from beatcue.adapters.outbound.commands_cuprum import CuprumCommandRunner
from beatcue.adapters.outbound.media_ffmpeg_audio import FfmpegAudioExtractor
from beatcue.adapters.outbound.media_ffprobe import FfprobeMediaProbe

if typ.TYPE_CHECKING:
    from cuprum import ProgramCatalogue

    from beatcue.domain.ports import AudioExtractor, CommandRunner, MediaProbe


class MediaAdapters(typ.NamedTuple):
    """The media-side ports one analysis run needs.

    Grouping them keeps a caller's constructor surface small while leaving each
    port individually replaceable in a test.
    """

    command_runner: CommandRunner
    media_probe: MediaProbe
    audio_extractor: AudioExtractor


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
    runner = CuprumCommandRunner(
        catalogue if catalogue is not None else build_catalogue()
    )
    return MediaAdapters(
        command_runner=runner,
        media_probe=FfprobeMediaProbe(runner),
        audio_extractor=FfmpegAudioExtractor(runner),
    )
