#!/usr/bin/env python3
"""Rebuild the glyph atlas the D plates are typeset from.

Only needed when the fonts or the character set change. The plates themselves
are reproduced from the committed atlas with ldc2 alone. Requires fontTools and
the four OFL fonts below.

    python3 art/press/glyphs.py
"""
import json
import subprocess
import sys
from pathlib import Path

from fontTools.pens.svgPathPen import SVGPathPen
from fontTools.ttLib import TTFont
from fontTools.varLib.instancer import instantiateVariableFont

# Printable ASCII and the few typographic marks the plates use.
CHARS = [chr(c) for c in range(32, 127)] + list("\u00b7\u00d7\u2013\u2014\u2019\u2192\u2212\u2248")

# face -> (fontconfig family, variation location)
FACES = {
    "serif": ("Instrument Serif", None),
    "sans": ("Adwaita Sans", {"opsz": 18, "wght": 450}),
    "bold": ("Adwaita Sans", {"opsz": 18, "wght": 650}),
    "mono": ("Adwaita Mono", None),
}


def locate(family):
    found = subprocess.run(
        ["fc-match", "-f", "%{family}\n%{file}", family],
        check=True, capture_output=True, text=True,
    ).stdout.split("\n")
    if family not in found[0].split(","):
        sys.exit(f"missing font: {family}")
    return found[1]


def pair_value(subtable, first, second):
    """XAdvance adjustment of one PairPos subtable, or None if it does not apply."""
    coverage = subtable.Coverage.glyphs
    if first not in coverage:
        return None
    if subtable.Format == 1:
        for record in subtable.PairSet[coverage.index(first)].PairValueRecord:
            if record.SecondGlyph == second:
                return getattr(record.Value1, "XAdvance", 0) or 0
        return None
    class1 = subtable.ClassDef1.classDefs.get(first, 0)
    class2 = subtable.ClassDef2.classDefs.get(second, 0)
    value = subtable.Class1Record[class1].Class2Record[class2].Value1
    return getattr(value, "XAdvance", 0) or 0


def kerning(font, names):
    if "GPOS" not in font:
        return {}
    table = font["GPOS"].table
    lookups = sorted({
        index
        for record in table.FeatureList.FeatureRecord if record.FeatureTag == "kern"
        for index in record.Feature.LookupListIndex
    })
    groups = []
    for index in lookups:
        lookup = table.LookupList.Lookup[index]
        subtables = [
            s.ExtSubTable if lookup.LookupType == 9 else s for s in lookup.SubTable
        ]
        groups.append([s for s in subtables if getattr(s, "LookupType", lookup.LookupType) == 2])
    pairs = {}
    for a, first in names.items():
        for b, second in names.items():
            total = 0
            for subtables in groups:
                # Within a lookup the first subtable that applies wins.
                for subtable in subtables:
                    value = pair_value(subtable, first, second)
                    if value is not None:
                        total += value
                        break
            if total:
                pairs[a + b] = round(total)
    return pairs


def face(family, location):
    font = TTFont(locate(family))
    if location:
        font = instantiateVariableFont(font, location)
    cmap, glyphs = font.getBestCmap(), font.getGlyphSet()
    names = {c: cmap[ord(c)] for c in CHARS if ord(c) in cmap}
    out = {}
    for char, name in names.items():
        pen = SVGPathPen(glyphs, ntos=lambda v: str(round(v)))
        glyphs[name].draw(pen)
        out[char] = [round(font["hmtx"][name][0]), pen.getCommands()]
    return {"upm": font["head"].unitsPerEm, "glyphs": out, "kern": kerning(font, names)}


def main():
    atlas = {key: face(*spec) for key, spec in FACES.items()}
    path = Path(__file__).with_name("glyphs.json")
    path.write_text(json.dumps(atlas, ensure_ascii=True, separators=(",", ":"), sort_keys=True) + "\n")
    for key, data in atlas.items():
        print(f"{key}: {len(data['glyphs'])} glyphs, {len(data['kern'])} kern pairs")
    print(f"{path.name}: {path.stat().st_size} bytes")


if __name__ == "__main__":
    main()
