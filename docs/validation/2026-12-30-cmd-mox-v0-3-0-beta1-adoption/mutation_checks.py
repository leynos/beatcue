"""Run deliberate defects against the baseline and upgraded suites.

Each worktree first runs every selected test unmodified as a control. Each
mutant then changes one line in a scratch copy of the worktree and runs the
same focused test. A test that fails during execution or verification while
the control passed records `detected: true`; a collection or setup error, or a
control failure, is recorded as `inconclusive`. The script emits one JSON line
per control and per case.

Usage::

    python docs/validation/2026-12-30-cmd-mox-v0-3-0-beta1-adoption/mutation_checks.py \
        <baseline-worktree> <candidate-worktree>
"""

from __future__ import annotations

import dataclasses as dc
import json
import os
import pathlib
import re
import shutil
import subprocess  # ruff: ignore[suspicious-subprocess-import] - fixed argv only, no shell
import sys
import tempfile
from itertools import starmap

ANSI_PATTERN = re.compile(r"\x1b\[[0-9;]*m")
SUMMARY_PATTERN = re.compile(
    r"(\d+) (passed|failed|error|errors|skipped|xfailed|xpassed)"
)
EXPECTED_TEST_OUTCOME_KEYS = ("failed", "error")
CONTROL_TEST_COUNT = 1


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


def _parse_summary(output: str) -> dict[str, int]:
    """Return counts from pytest's final summary line."""
    plain = ANSI_PATTERN.sub("", output)
    summary_lines = [
        line
        for line in plain.splitlines()
        if SUMMARY_PATTERN.search(line) and " in " in line
    ]
    if not summary_lines:
        return {}
    counts: dict[str, int] = {}
    for count, kind in SUMMARY_PATTERN.findall(summary_lines[-1]):
        key = "error" if kind == "errors" else kind
        counts[key] = counts.get(key, 0) + int(count)
    return counts


def _run_pytest(
    src: pathlib.Path, workdir: pathlib.Path, test: str
) -> dict[str, object]:
    """Run one test in *workdir* with the worktree's virtualenv."""
    env = os.environ.copy()
    env["PATH"] = f"{src / '.venv' / 'bin'}{os.pathsep}{env.get('PATH', '')}"
    done = subprocess.run(  # ruff: ignore[subprocess-without-shell-equals-true] - fixed argv
        [str(src / ".venv" / "bin" / "python"), "-m", "pytest", "-q", test],
        cwd=workdir,
        capture_output=True,
        text=True,
        env=env,
        timeout=300,
        check=False,
    )
    output = done.stdout + done.stderr
    return {
        "returncode": done.returncode,
        "summary": _parse_summary(output),
        "tail": "\n".join(output.splitlines()[-8:]),
    }


def _copy_worktree(src: pathlib.Path, dst: pathlib.Path) -> None:
    """Copy *src* to *dst* without virtualenv or cache directories."""
    rsync = shutil.which("rsync")
    if rsync is None:
        msg = "rsync is required"
        raise SystemExit(msg)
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


def _control_passes(result: dict[str, object]) -> bool:
    """Return whether an unmodified run passed exactly one test."""
    summary = result["summary"]
    return (
        result["returncode"] == 0
        and isinstance(summary, dict)
        and summary.get("passed") == CONTROL_TEST_COUNT
    )


def _run_case(
    src: pathlib.Path, label: str, mutant: Mutant, control: dict[str, object]
) -> dict[str, object]:
    """Apply one mutant to a scratch copy and run its focused test."""
    with tempfile.TemporaryDirectory(prefix="beatcue-mut-") as scratch:
        dst = pathlib.Path(scratch)
        _copy_worktree(src, dst)
        target = dst / mutant.path
        content = target.read_text()
        if mutant.old not in content:
            msg = f"mutant {mutant.name} does not apply to {mutant.path}"
            raise SystemExit(msg)
        target.write_text(content.replace(mutant.old, mutant.new, 1))
        result = _run_pytest(src, dst, mutant.test)
    summary = result["summary"]
    detected = (
        result["returncode"] != 0
        and isinstance(summary, dict)
        and any(summary.get(key, 0) > 0 for key in EXPECTED_TEST_OUTCOME_KEYS)
    )
    outcome = (
        "inconclusive"
        if not control["passed"]
        else ("detected" if detected else "not_detected")
    )
    return {
        "label": label,
        "mutant": mutant.name,
        "test": mutant.test,
        "returncode": result["returncode"],
        "summary": summary,
        "control_passed": control["passed"],
        "detected": outcome == "detected",
        "outcome": outcome,
        "tail": result["tail"],
    }


def main(argv: list[str]) -> None:
    """Run the unmodified controls, then every mutant against both worktrees."""
    baseline = pathlib.Path(argv[1]).resolve()
    candidate = pathlib.Path(argv[2]).resolve()
    cases = list(starmap(Mutant, CASES))
    for label, root in (("0.2", baseline), ("0.3", candidate)):
        controls: dict[str, dict[str, object]] = {}
        for test in dict.fromkeys(case.test for case in cases):
            result = _run_pytest(root, root, test)
            passed = _control_passes(result)
            controls[test] = {"passed": passed}
            print(
                json.dumps({
                    "label": label,
                    "control": True,
                    "test": test,
                    "returncode": result["returncode"],
                    "summary": result["summary"],
                    "passed": passed,
                })
            )
        for case in cases:
            record = _run_case(root, label, case, controls[case.test])
            print(json.dumps(record))


if __name__ == "__main__":
    main(sys.argv)
