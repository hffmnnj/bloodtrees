// ldc2 -run art/pages.d
module pages;

import std.exception : enforce;
import std.file : readText, write;
import std.format : format;
import std.json : parseJSON;

void main() {
    auto data = parseJSON(readText("bench/pages.json"));
    auto length = data["file_bytes"].integer;
    auto unit = data["changed_bytes"].integer;
    enforce(length == 16 << 20 && unit == 256 << 10);
    int[string] counts;
    foreach (row; data["samples"].array) {
        auto tool = row[1].str;
        enforce(row[3].integer == (tool == "btree" ? unit : length));
        counts[tool]++;
    }
    foreach (tool; ["btree", "previous", "Git", "Git (4 workers)", "git twig"])
        enforce(counts[tool] == 5);
    write("art/pages.svg", format(`<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 1184 330" role="img" aria-labelledby="title desc">
<title id="title">Exclusive data for an older revision</title>
<desc id="desc">One tile equals 256 KiB. Git, git twig and btree before delta patches used 64 tiles each. With delta patches, btree used one tile.</desc>
<defs><pattern id="pages" width="11" height="38" patternUnits="userSpaceOnUse">
<rect width="8" height="38" rx="2" fill="#b58e78"/></pattern></defs>
<rect width="1184" height="330" rx="24" fill="#171210"/>
<g font-family="Helvetica Neue, Arial, sans-serif" fill="#f3e9d7">
<text x="42" y="60" font-size="36" font-weight="700">64 scattered edits</text>
<text x="1142" y="57" text-anchor="end" font-size="23" fill="#c7a28c">Exclusive file data  /  Linux Btrfs</text>
<path d="M42 89H1142" stroke="#54352a" stroke-width="2"/>
<g font-size="25" font-weight="600">
<text x="42" y="143">Git or git twig</text>
<text x="42" y="219">btree</text>
<rect x="264" y="114" width="704" height="38" fill="url(#pages)"/>
<rect x="264" y="190" width="704" height="38" fill="url(#pages)" opacity="0.23"/>
<rect x="264" y="190" width="8" height="38" rx="2" fill="#ff6547"/>
<text x="1142" y="144" text-anchor="end">%d MiB</text>
<text x="1142" y="220" text-anchor="end" fill="#ff6547">%d KiB</text>
</g>
<text x="42" y="292" font-size="22" fill="#c7a28c">One tile = 256 KiB. All five runs per tool agreed. Both Git configurations used the same space.</text>
</g></svg>
`, length >> 20, unit >> 10));
}
