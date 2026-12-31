"""Temporary-file cleanup semantics for the WebVTT writer."""

from __future__ import annotations

import pathlib
import warnings

import pytest

from beatcue.adapters.outbound import writers_webvtt
from beatcue.adapters.outbound.writers_webvtt import (
    WebVttCueWriter,
    render_webvtt,
)
from beatcue.domain.cues import AnalysisResult, Cue, CueKind, TimeRange
from beatcue.domain.errors import OutputError
from beatcue.domain.media import MediaMetadata
from beatcue.domain.ports import OutputTarget


def _result() -> AnalysisResult:
    """Return one valid cue for writer cleanup tests."""
    media = MediaMetadata(
        source_path="clip.mp4",
        duration_seconds=1.0,
        fps=4.0,
        width=64,
        height=48,
        has_audio=False,
    )
    cue = Cue(
        id="cue_000001",
        kind=CueKind.KEYFRAME,
        time=TimeRange(start_seconds=0.0, end_seconds=0.25),
        label="Sampled frame",
        confidence=1.0,
        features=(("mean_r", 51.0),),
    )
    return AnalysisResult(media=media, cues=(cue,))


def _fail_temporary_unlink(monkeypatch: pytest.MonkeyPatch) -> None:
    """Make unlinking a writer temporary file fail with an I/O error."""
    original_unlink = pathlib.Path.unlink

    def fail_unlink(path: pathlib.Path, *, missing_ok: bool = False) -> None:
        """Refuse removal of temporary files and delegate other paths."""
        if path.suffix == ".tmp":
            msg = "temporary cleanup failed"
            raise OSError(5, msg)  # EIO on POSIX
        original_unlink(path, missing_ok=missing_ok)

    monkeypatch.setattr(pathlib.Path, "unlink", fail_unlink)


def test_writer_warns_when_cleanup_fails_after_publication(
    tmp_path: pathlib.Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A committed publication warns instead of failing cleanup."""
    target = tmp_path / "cues.vtt"
    result = _result()
    _fail_temporary_unlink(monkeypatch)

    with pytest.warns(RuntimeWarning, match="could not remove temporary file"):
        written = WebVttCueWriter().write(result, OutputTarget(path=target))

    assert written.path == target
    assert target.read_text(encoding="utf-8") == render_webvtt(result)
    leftovers = [path for path in tmp_path.iterdir() if path.suffix == ".tmp"]
    assert len(leftovers) == 1


def test_writer_cleanup_warning_remains_non_fatal_under_error_filter(
    tmp_path: pathlib.Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A warning-as-error filter must not turn committed publication into failure."""
    target = tmp_path / "cues.vtt"
    _fail_temporary_unlink(monkeypatch)

    with warnings.catch_warnings():
        warnings.simplefilter("error", RuntimeWarning)
        written = WebVttCueWriter().write(_result(), OutputTarget(path=target))

    assert written.path == target
    assert target.exists()
    leftovers = [path for path in tmp_path.iterdir() if path.suffix == ".tmp"]
    assert len(leftovers) == 1


def test_writer_preserves_publication_error_when_cleanup_also_fails(
    tmp_path: pathlib.Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A cleanup failure does not replace the publication error."""
    target = tmp_path / "cues.vtt"
    _fail_temporary_unlink(monkeypatch)

    def fail_link(_source: object, _destination: object) -> None:
        """Simulate a full filesystem during hard linking."""
        msg = "no space left on device"
        raise OSError(28, msg)  # ENOSPC on POSIX

    monkeypatch.setattr(writers_webvtt.os, "link", fail_link)

    with pytest.raises(OutputError, match="no space left on device") as excinfo:
        WebVttCueWriter().write(_result(), OutputTarget(path=target))

    assert not target.exists()
    notes = getattr(excinfo.value, "__notes__", [])
    assert any("temporary cleanup failed" in note for note in notes)


def test_writer_removes_temporary_file_when_writing_fails(
    tmp_path: pathlib.Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A failed temporary write removes its partial file before raising."""
    target = tmp_path / "cues.vtt"

    def fail_fsync(_descriptor: int) -> None:
        """Fail while syncing the temporary file."""
        msg = "sync failed"
        raise OSError(5, msg)  # EIO on POSIX

    monkeypatch.setattr(writers_webvtt.os, "fsync", fail_fsync)

    with pytest.raises(OSError, match="sync failed"):
        WebVttCueWriter().write(_result(), OutputTarget(path=target))

    assert not target.exists()
    assert not list(tmp_path.iterdir())
