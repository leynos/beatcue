"""Run deliberate defects against the baseline and upgraded suites.

Each mutant changes one line in a scratch copy of a worktree and runs one
focused test. A non-zero exit status records that CmdMox (or the test's own
assertions) detected the defect. The script emits one JSON line per case.

Usage::

    python docs/validation/2026-12-30-cmd-mox-v0-3-0-beta1-adoption/mutation_checks.py \
        <baseline-worktree> <candidate-worktree>
"""

from __future__ import annotations

import dataclasses as dc
import json
import os
import pathlib
import shutil
import subprocess  # ruff: ignore[suspicious-subprocess-import] - fixed argv only, no shell
import sys
import tempfile
from itertools import starmap


@dc.dataclass(frozen=True, slots=True)
class Mutant:
    """One deliberate defect and the focused test that should notice it."""

    name: str
    path: str
    old: str
    new: str
    test: str


CASES = [
    (
        "argv_dropped",
        "beatcue/adapters/outbound/commands_cuprum.py",
        "request.argv",
        'request.argv[:0] + ("--bogus",) + request.argv[1:]',
        "tests/test_commands_cuprum.py::test_run_verifies_the_exact_argument_vector",
    ),
    (
        "environment_overlay_dropped",
        "beatcue/adapters/outbound/commands_cuprum.py",
        "env=dict(request.environment or {}),",
        "env={},",
        "tests/test_commands_cuprum.py::test_run_records_environment_keys_without_values",
    ),
    (
        "stdin_dropped",
        "beatcue/adapters/outbound/commands_cuprum.py",
        'stdin=StdinInput(text=request.stdin_text or ""),',
        'stdin=StdinInput(text=""),',
        "tests/test_commands_cuprum.py::test_run_passes_standard_input_to_the_child",
    ),
    (
        "exit_code_forced_zero",
        "beatcue/adapters/outbound/commands_cuprum.py",
        "exit_code=result.exit_code,",
        "exit_code=0,",
        "tests/test_commands_cuprum.py::test_run_reports_a_non_zero_exit_as_an_outcome",
    ),
    (
        "ffprobe_vector_changed",
        "beatcue/adapters/outbound/media_ffprobe.py",
        '"-print_format",\n            "json",',
        '"-print_format",\n            "default",',
        "tests/test_media_ffprobe.py::test_probe_parses_json_from_stdout",
    ),
    (
        "ffprobe_parses_stderr",
        "beatcue/adapters/outbound/media_ffprobe.py",
        "json.loads(outcome.stdout)",
        "json.loads(outcome.stdout + outcome.stderr)",
        "tests/test_media_ffprobe.py::test_probe_ignores_stderr_text",
    ),
    (
        "ffmpeg_vector_changed",
        "beatcue/adapters/outbound/media_ffmpeg_audio.py",
        '"-f", "wav", temporary_path',
        '"-f", "s16le", temporary_path',
        "tests/test_media_ffmpeg_audio.py::test_extract_to_file_writes_atomically_to_a_temporary_path",
    ),
    (
        "expectation_vector_changed",
        "tests/test_commands_cuprum.py",
        '"-show_format", "clip.mp4"',
        '"-show_streams", "clip.mp4"',
        "tests/test_commands_cuprum.py::test_run_verifies_the_exact_argument_vector",
    ),
    (
        "double_name_changed",
        "tests/test_media_ffprobe.py",
        'cmd_mox.mock("ffprobe").returns(',
        'cmd_mox.mock("ffprobe-other").returns(',
        "tests/test_media_ffprobe.py::test_probe_ignores_stderr_text",
    ),
]


def _run_case(src: pathlib.Path, label: str, mutant: Mutant) -> dict[str, object]:
    """Apply one mutant to a scratch copy and run one test."""
    rsync = shutil.which("rsync")
    if rsync is None:
        msg = "rsync is required"
        raise SystemExit(msg)
    with tempfile.TemporaryDirectory(prefix="beatcue-mut-") as scratch:
        dst = pathlib.Path(scratch)
        subprocess.run(  # ruff: ignore[subprocess-without-shell-equals-true] - fixed argv
            [
                rsync,
                "-a",
                "--exclude",
                ".venv",
                "--exclude",
                ".git",
                "--exclude",
                ".pytest_cache",
                "--exclude",
                ".ruff_cache",
                f"{src}/",
                f"{dst}/",
            ],
            check=True,
        )
        target = dst / mutant.path
        content = target.read_text()
        if mutant.old not in content:
            msg = f"mutant {mutant.name} does not apply to {mutant.path}"
            raise SystemExit(msg)
        target.write_text(content.replace(mutant.old, mutant.new, 1))
        env = os.environ.copy()
        env["PATH"] = f"{src / '.venv' / 'bin'}{os.pathsep}{env.get('PATH', '')}"
        done = subprocess.run(  # ruff: ignore[subprocess-without-shell-equals-true] - fixed argv
            [str(src / ".venv" / "bin" / "python"), "-m", "pytest", "-q", mutant.test],
            cwd=dst,
            capture_output=True,
            text=True,
            env=env,
            timeout=300,
            check=False,
        )
        output = (done.stdout + done.stderr).splitlines()
        return {
            "label": label,
            "mutant": mutant.name,
            "test": mutant.test,
            "returncode": done.returncode,
            "detected": done.returncode != 0,
            "tail": "\n".join(output[-8:]),
        }


def main(argv: list[str]) -> None:
    """Run every mutant against both worktrees."""
    baseline = pathlib.Path(argv[1]).resolve()
    candidate = pathlib.Path(argv[2]).resolve()
    cases = list(starmap(Mutant, CASES))
    for label, root in (("0.2", baseline), ("0.3", candidate)):
        for case in cases:
            record = _run_case(root, label, case)
            print(json.dumps(record))


if __name__ == "__main__":
    main(sys.argv)
