#!/usr/bin/env bash
# Replay the stored measurements. No synthesized timing or fixed winner.
# Run from the repository root with LDC, librsvg, FFmpeg and the cover fonts.
set -euo pipefail

frames=$(mktemp -d "${TMPDIR:-/tmp}/bloodtrees-art.XXXXXXXX")
echo "Retaining SVG frames in $frames"
ldc2 -run art/race.d bench/race.json "$frames"

for frame in "$frames"/*.svg; do
    rsvg-convert --width 960 "$frame"
done | ffmpeg -nostdin -v error -y -f image2pipe -framerate 10 -c:v png -i - \
    -filter_complex 'split[raw][pal];[pal]palettegen=max_colors=128[p];[raw][p]paletteuse=dither=none:diff_mode=rectangle' \
    -loop 0 art/race.gif
