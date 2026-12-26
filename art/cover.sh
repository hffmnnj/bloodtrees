#!/usr/bin/env bash
# Use the D-generated lettering over the unlettered, compressed master.
set -euo pipefail
for font in 'Instrument Serif' 'Liberation Sans'; do
    if [[ "$(fc-match -f '%{family}' "$font")" != "$font" ]]; then
        echo "Missing font: $font" >&2
        exit 1
    fi
done
rsvg-convert art/hero.svg | magick art/grove.webp png:- -composite \
    -strip -quality 92 -define webp:method=6 art/hero.webp
