/* btree space --include-ignored --json | ldc2 -run art/space.d > space.svg */
module space;

import std.exception : enforce;
import std.format : format;
import std.json : parseJSON;
import std.stdio : stdin, write, writef;
import std.string : join;

// No repository names, paths or diagnostics are copied into the graphic.
string quantity(long bytes) {
    double n = bytes;
    foreach (unit; ["B", "KiB", "MiB", "GiB", "TiB", "PiB", "EiB"]) {
        if (n < 1024) return unit == "B" ? format("%d B", bytes) : format("%.2f %s", n, unit);
        n /= 1024;
    }
    assert(0);
}

string count(long n) {
    return n < 1000 ? format("%d", n) : format("%s,%03d", count(n / 1000), n % 1000);
}

void main() {
    auto report = parseJSON(stdin.byLineCopy.join);
    enforce(report["version"].integer == 1, "Expected btree space --json version 1");
    auto scopes = report["scopes"].array;
    auto total = report["matched_bytes"].integer;
    auto complete = report["complete"].boolean;
    immutable names = ["tracked", "node_modules", "target", "build"];
    immutable labels = ["Tracked files", "Dependencies", "target", "build"];
    immutable colors = ["#ff6648", "#f8ad57", "#f3dfab", "#91c5b1"];
    enforce(scopes.length == 1 || scopes.length == names.length, "Unknown scope set");
    long sum, candidates;
    foreach (i, row; scopes) {
        enforce(row["name"].str == names[i]);
        auto matched = row["matched_bytes"].integer;
        auto comparisons = row["candidates"].integer;
        enforce(matched >= 0 && comparisons >= 0);
        candidates += comparisons;
        sum += matched;
    }
    enforce(sum == total && total >= 0, "Inconsistent total");
    auto title = complete ? "STORAGE ESTIMATE" : "PARTIAL ESTIMATE";
    auto n = report["worktrees"].integer;
    auto noun = complete ? "linked worktree" : "registration";
    if (n != 1) noun ~= "s";
    auto checks = candidates == 1 ? "comparison" : "comparisons";
    auto height = 330 + scopes.length * 79;
    writef(`<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 1184 %1$d" role="img" aria-labelledby="title desc">
<title id="title">Bloodtrees: %2$s</title>
<desc id="desc">%3$s of matching private data across %4$s %6$s. This is not guaranteed free space.</desc>
<rect width="1184" height="%1$d" rx="24" fill="#171210"/>
<g font-family="DejaVu Sans, Arial, sans-serif" fill="#f6ecdc">
<text x="48" y="56" fill="#ff6648" font-weight="700" font-size="20" letter-spacing="2">BLOODTREES   /   %2$s</text>
<text x="1136" y="56" text-anchor="end" fill="#cfab93" font-size="21">Linux   /   Btrfs</text>
<text x="44" y="148" font-weight="700" font-size="75">%3$s</text>
<text x="48" y="191" font-size="25" fill="#cfab93">of matching private blocks</text>
<text x="1136" y="135" text-anchor="end" font-size="34" font-weight="700">%4$s %6$s</text>
<text x="1136" y="185" text-anchor="end" font-size="23" fill="#cfab93">%5$s candidate %7$s</text>
<path d="M48 225H1136" stroke="#58392c" stroke-width="2"/>
`, height, title, quantity(total), count(n), count(candidates), noun, checks);
    foreach (i, row; scopes) {
        auto bytes = row["matched_bytes"].integer;
        double fraction = total > 0 ? cast(double) bytes / total : 0;
        auto y = 257 + i * 79;
        writef(`<g transform="translate(48 %d)">
<text y="31" font-size="24" font-weight="600">%s</text>
<rect x="227" y="4" width="538" height="34" rx="5" fill="#31221d"/>
<rect x="227" y="4" width="%.3f" height="34" rx="5" fill="%s"/>
<text x="880" y="30" font-size="22" text-anchor="end" fill="%s">%.1f%%</text>
<text x="1088" y="30" font-weight="600" font-size="24" text-anchor="end">%s</text>
</g>
`, y, labels[i], 538 * fraction, colors[i], colors[i], fraction * 100, quantity(bytes));
    }
    writef(`<path d="M48 %1$dH1136" stroke="#58392c" stroke-width="2"/>
<text x="48" y="%2$d" font-size="20" fill="#cfab93">%3$s</text>
</g></svg>
`, height - 81, height - 32,
        complete ? "Read-only preview. Snapshots and shared extents can limit actual space reclaimed."
                 : "Partial preview. Check the JSON for unavailable files or checkouts before using these totals.");
}
