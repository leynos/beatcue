#!/usr/bin/env bash
# Generate the ten-minute reference clip the Cuprum benchmarks use.
#
# The clip is deterministic: a silent test-pattern video and a 440 Hz sine
# tone, both ten minutes long, muxed into MP4. It is deliberately small
# (a few MiB) so it can be regenerated in CI rather than committed, while still
# being long enough that piped delivery of the extracted PCM exceeds the
# default per-stream buffer and exercises backpressure.
#
# Usage: scripts/make_reference_clip.sh [output.mp4]
set -euo pipefail

output=${1:-/tmp/cuprum-reference-clip.mp4}
duration=600

ffmpeg -hide_banner -loglevel error -y \
    -f lavfi -i "nullsrc=s=256x144:r=30:d=${duration}" \
    -f lavfi -i "sine=frequency=440:sample_rate=44100:duration=${duration}" \
    -c:v mpeg4 -q:v 31 -g 300 \
    -c:a aac -b:a 24k \
    -shortest \
    "${output}"

printf 'wrote %s (%s bytes)\n' "${output}" "$(stat -c %s "${output}")"
