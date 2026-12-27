#!/usr/bin/env bash
# Replay the stored measurements. No synthesized timing or fixed winner.
# Run from the repository root with LDC, librsvg, FFmpeg and the cover fonts.
set -euo pipefail

input=bench/race.json
output=art/race.gif
if [[ $# == 1 && $1 == --current ]]; then
    input=bench/lifecycle.json
    output=art/lifecycle.gif
elif [[ $# != 0 ]]; then
    echo "usage: bash art/replay.sh [--current]" >&2
    exit 2
fi

frames=$(mktemp -d "${TMPDIR:-/tmp}/bloodtrees-art.XXXXXXXX")
echo "Retaining SVG frames in $frames"
ldc2 -run art/race.d "$input" "$frames"

for frame in "$frames"/*.svg; do
    rsvg-convert --width 960 "$frame"
done | ffmpeg -nostdin -v error -y -f image2pipe -framerate 10 -c:v png -i - \
    -filter_complex 'split[raw][pal];[pal]palettegen=max_colors=128[p];[raw][p]paletteuse=dither=none:diff_mode=rectangle' \
    -loop 0 "$output"
