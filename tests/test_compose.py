"""Tests for the walking-skeleton composition root."""

from __future__ import annotations

import sys

import pytest

from beatcue.adapters.outbound.commands_cuprum import CuprumCommandRunner
from beatcue.adapters.outbound.frames_ffmpeg import FfmpegFrameSampler
from beatcue.adapters.outbound.media_ffmpeg_audio import FfmpegAudioExtractor
from beatcue.adapters.outbound.media_ffprobe import FfprobeMediaProbe
from beatcue.adapters.outbound.writers_webvtt import WebVttCueWriter
from beatcue.application.walking_skeleton import RunWalkingSkeleton
from beatcue.config.compose import build_walking_skeleton, compose_media_adapters
from beatcue.domain.errors import DependencyUnavailableError


def test_build_walking_skeleton_wires_production_adapters() -> None:
    """The built service uses the concrete production adapters."""
    service = build_walking_skeleton()

    assert isinstance(service, RunWalkingSkeleton)
    assert isinstance(service.media_probe, FfprobeMediaProbe)
    assert isinstance(service.frame_sampler, FfmpegFrameSampler)
    assert isinstance(service.cue_writer, WebVttCueWriter)


def test_build_walking_skeleton_shares_one_allowlisted_runner() -> None:
    """Probe and sampler share one runner allowed only ffprobe and ffmpeg."""
    service = build_walking_skeleton()
    assert isinstance(service.media_probe, FfprobeMediaProbe)
    assert isinstance(service.frame_sampler, FfmpegFrameSampler)
    probe_runner = service.media_probe._runner
    sampler_runner = service.frame_sampler._runner

    assert probe_runner is sampler_runner
    assert isinstance(probe_runner, CuprumCommandRunner)
    assert probe_runner.catalogue.allowlist == frozenset({"ffprobe", "ffmpeg"})


def test_build_walking_skeleton_passes_the_command_timeout() -> None:
    """The explicit deadline reaches both command-running adapters."""
    service = build_walking_skeleton(command_timeout_seconds=12.5)
    assert isinstance(service.media_probe, FfprobeMediaProbe)
    assert isinstance(service.frame_sampler, FfmpegFrameSampler)

    assert service.media_probe._timeout == pytest.approx(12.5)
    assert service.frame_sampler._timeout == pytest.approx(12.5)


def test_compose_media_adapters_shares_one_runner() -> None:
    """The existing media composition still shares one runner across adapters."""
    adapters = compose_media_adapters()

    assert isinstance(adapters.command_runner, CuprumCommandRunner)
    assert adapters.command_runner.catalogue.allowlist == frozenset({
        "ffprobe",
        "ffmpeg",
    })
    assert isinstance(adapters.media_probe, FfprobeMediaProbe)
    assert isinstance(adapters.audio_extractor, FfmpegAudioExtractor)
    assert adapters.media_probe._runner is adapters.command_runner
    assert adapters.audio_extractor._runner is adapters.command_runner


def test_build_walking_skeleton_reports_a_missing_cuprum_capability(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """A missing core extra becomes DependencyUnavailableError."""
    monkeypatch.setitem(sys.modules, "cuprum", None)
    monkeypatch.delitem(
        sys.modules, "beatcue.adapters.outbound.commands_cuprum", raising=False
    )

    with pytest.raises(DependencyUnavailableError, match="core"):
        build_walking_skeleton()


def test_compose_media_adapters_reports_a_missing_cuprum_capability(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """The older composition reports the same capability error."""
    monkeypatch.setitem(sys.modules, "cuprum", None)
    monkeypatch.delitem(
        sys.modules, "beatcue.adapters.outbound.commands_catalogue", raising=False
    )

    with pytest.raises(DependencyUnavailableError, match="beatcue\\[core\\]"):
        compose_media_adapters()
