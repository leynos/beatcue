# CmdMox adoption validation evidence, 30 December 2026

These files are the raw benchmark, suite-timing, and mutation-check records for
BeatCue's adoption of CmdMox v0.3.0-beta1 (issue
[#156](https://github.com/leynos/beatcue/issues/156)). Analysis, methodology,
and limitations are in the
[adoption postmortem](../../postmortems/cmd-mox-v0-3-0-beta1-adoption.md).
Provenance, usage inventory, and migration assessment are in the
[CmdMox adoption record](../../cmd-mox-adoption.md).

## Status of this evidence

These are local measurement records, not continuous integration results. No
gate regenerates them. They were captured on a shared host with variable
background load, alternating baseline and candidate runs. The exact sample
order is encoded by the `round` and `label` fields. Samples are stored as
produced, without discarding outliers.

## Environment

- Baseline worktree: `/home/leynos/.cache/beatcue-baseline-156` at
  `794194ecbf267de828a202a772baaa1467f22ebc`, `.venv` with `cmd-mox 0.2.0`.
- Candidate worktree: the issue #156 branch, `.venv` with `cmd-mox 0.3.0b1`.
- Python: uv-managed `3.15.2` free-threaded build for both worktrees (symlinked
  to the same interpreter); `cuprum 0.2.0b3`, `pytest 9.2.0`,
  `pytest-xdist 3.8.0`.
- Host: Rocky Linux 10.2, kernel `6.12.0-211.62.1.el10_2.x86_64`, 24 logical
  CPUs; shared host with other work running concurrently.
- Every command put the worktree's `.venv/bin` first on `PATH`, as
  `scripts/uv_gate.py` does during `make test`, so the shim shebang resolves
  the worktree interpreter rather than the system Python 3.12 (upstream issue
  #425).
- Child processes were launched through Cuprum `0.2.0b3`
  (`sh.make(...).run_sync` with captured output and an explicit empty
  `StdinInput`), so the harness follows the repository scripting standards and
  each timing includes Cuprum's launch cost equally for both versions.

## Contents

| File                    | Workload and fields                                                                                                                                                                                                                                                                                                                                                                                                                 |
| ----------------------- | ----------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------- |
| `bench_cmdmox.py`       | The harness. Launches every child through Cuprum (`cuprum==0.2.0b3`). `microbenchmarks.jsonl` and `suite.jsonl` were produced by running it with each worktree's `.venv/bin/python`, five microbenchmark rounds per version and three suite rounds per version.                                                                                                                                                                     |
| `microbenchmarks.jsonl` | Five alternating rounds of per-version samples: 20 controller lifecycle samples (`lifecycle_ms`), 10 successful stub shim invocations (`shim_ms`), 10 error-path stub invocations (`error_shim_ms`), and 10 full controller cycles including one invocation (`cycle_ms`). Each record carries `round`, `label`, `workload` and raw `samples_ms`.                                                                                    |
| `suite.jsonl`           | Three alternating rounds of pytest wall-clock time (`wall_s`) for the three CmdMox test modules (`target_serial`, `target_xdist`) and the full suite (`full_serial`, `full_xdist`), with `returncode`, `peak_child_rss_kib`, `command`, `tail`, `label`, `round` and `workload`.                                                                                                                                                    |
| `mutation_checks.py`    | Runs each focused test unmodified as a control, then applies nine deliberate defects to scratch copies of each worktree and runs the same test. Launches `rsync` and the worktree interpreter through Cuprum (`cuprum==0.2.0b3`).                                                                                                                                                                                                   |
| `mutation-checks.jsonl` | Control records (`control: true`, `passed`, `summary`) for every unmodified focused test, then one record per version and mutant: `label`, `mutant`, `test`, `returncode`, `summary`, `control_passed`, `detected`, `outcome` and the last output lines in `tail`. `outcome` is `detected`, `not_detected` or `inconclusive`; the baseline record for `environment_overlay_dropped` is the only `not_detected`; see the postmortem. |

## Reproducing

Run these commands from this validation directory; the harness switches to each
worktree root for the benchmark and suite runs.

```sh
here="$PWD"
for round in 1 2 3 4 5; do
  for label in 0.2 0.3; do
    if [ "$label" = 0.2 ]; then dir=/path/to/baseline; else dir=/path/to/candidate; fi
    (cd "$dir" && PATH="$dir/.venv/bin:$PATH" .venv/bin/python \
      "$here/bench_cmdmox.py" "$label" 5 "$round") >> microbenchmarks.jsonl
  done
done
PATH=/path/to/candidate/.venv/bin:$PATH /path/to/candidate/.venv/bin/python \
  "$here/mutation_checks.py" /path/to/baseline /path/to/candidate > mutation-checks.jsonl
```

`bench_cmdmox.py` accepts optional label, round-count and single-round
positional arguments, and `--suite` for suite timing. Run it with the relevant
worktree's interpreter and working directory.

## Conventions

The raw files use JSON Lines. Field names are self-describing, and versions are
labelled `0.2` and `0.3` for baseline and candidate. Timings are in seconds for
pytest runs (`wall_s`) and milliseconds for microbenchmark samples where the
field name says `_ms`.

`peak_child_rss_kib` in `suite.jsonl` comes from
`resource.getrusage(resource.RUSAGE_CHILDREN).ru_maxrss`. It is a cumulative
high-water mark across all child processes in the benchmark process, not a
per-run peak memory, and depends on sample order; do not compare those values
as per-version memory.

`SHA256SUMS` records the digest of every file in this directory, with the
README digest first and the remaining paths in `LC_ALL=C` order.
