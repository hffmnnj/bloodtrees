/* btree space --include-ignored --json | ldc2 -run art/space.d > space.svg */
module space;

import std.exception : enforce;
import std.format : format;
import std.json : JSONType, JSONValue, parseJSON;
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

// Only the scopes without a compression estimate are common to both plans.
void compare(JSONValue doc, JSONValue report, long total, long n) {
    auto pack = doc["compression"];
    bool web = ("web_compression" in doc) !is null;
    auto packages = "dependency_compression" in doc;
    bool dependencies = packages !is null && packages.type != JSONType.null_;
    enforce(web ? packages !is null : (packages is null || dependencies));
    enforce(doc["version"].integer == (web ? 3 : dependencies ? 2 : 1));
    enforce(pack["version"].integer == 1 && !pack["apply"].boolean);
    auto scopes = report["scopes"].array;
    enforce(scopes.length == (web ? 5 : 4));
    auto commonBytes = scopes[0]["matched_bytes"].integer;
    auto packed = pack["estimated_savings_bytes"].integer;
    long files = pack["files"].integer, copies = pack["reused_files"].integer;
    enforce(packed >= 0 && files >= copies && copies >= 0);
    bool valid = report["complete"].boolean && pack["complete"].boolean;
    if (!dependencies) commonBytes += scopes[1]["matched_bytes"].integer;
    foreach (key; ["dependency_compression", "web_compression"]) {
        if (key == "web_compression" ? !web : !dependencies) continue;
        auto other = doc[key];
        enforce(other["version"].integer == 1 && !other["apply"].boolean);
        auto size = other["estimated_savings_bytes"].integer;
        auto more = other["files"].integer;
        auto reused = other["reused_files"].integer;
        enforce(size >= 0 && size <= long.max - packed);
        enforce(more >= reused && reused >= 0 && more <= long.max - files);
        packed += size;
        files += more;
        copies += reused;
        valid = valid && other["complete"].boolean;
    }
    auto combined = doc["estimated_savings_bytes"].integer;
    enforce(packed >= 0 && combined >= commonBytes && combined - commonBytes == packed);
    auto complete = doc["complete"].boolean;
    enforce(complete == valid);
    enforce(n >= 0 && files >= copies && copies >= 0);
    auto high = total > combined ? total : combined;
    auto title = complete ? "STORAGE ESTIMATES" : "PARTIAL ESTIMATES";
    writef(`<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 1184 486" role="img" aria-labelledby="title d">
<title id="title">Bloodtrees: %s</title>
<desc id="d">%s are common to both estimates. The second plan uses compression with duplicate sharing. The estimates overlap.</desc>
<rect width="1184" height="486" rx="24" fill="#171210"/>
<g font-family="DejaVu Sans, Arial, sans-serif" fill="#f6ecdc">
<text x="48" y="56" fill="#ff6648" font-weight="700" font-size="20" letter-spacing="2">BLOODTREES   /   %s</text>
<text x="1136" y="56" text-anchor="end" fill="#cfab93" font-size="21">%s %s   /   Linux Btrfs</text>
`, title, dependencies ? "Matching tracked files" : "Matching tracked files and dependencies",
        title, count(n), n == 1 ? "worktree" : "worktrees");
    auto amounts = [total, combined];
    auto colors = ["#f6bf75", "#ff6849"];
    auto labels = ["Share matching blocks", dependencies ? "Compress builds and dependencies" : "Share blocks and compress builds"];
    if (web) labels[1] = dependencies ? "Compress builds, dependencies and web assets" : "Share blocks and compress builds and web assets";
    foreach (i, bytes; amounts) {
        int y = 127 + 112 * cast(int)i;
        double w = high > 0 ? 1088.0 * bytes / high : 0;
        double common = high > 0 ? 1088.0 * commonBytes / high : 0;
        writef(`<text x="48" y="%d" font-size="27" font-weight="600">%s</text>
<text x="1136" y="%d" text-anchor="end" font-size="34" font-weight="700">%s</text>
<rect x="48" y="%d" width="1088" height="48" fill="#36241e"/>
<rect x="48" y="%d" width="%.3f" height="48" fill="%s"/>
<rect x="48" y="%d" width="%.3f" height="48" fill="#f3dfbc"/>
`, y, labels[i], y, quantity(bytes), y+18, y+18, w, colors[i], y+18, common);
    }
    writef(`<rect x="48" y="346" width="19" height="19" fill="#f3dfbc"/>
<text x="80" y="363" font-size="22">%s: %s</text>
<text x="1136" y="363" font-size="22" text-anchor="end">%s %s   /   %s %s</text>
<path d="M48 400H1136" stroke="#58392c" stroke-width="2"/>
<text x="48" y="449" font-size="21" fill="#cfab93">%s</text>
</g></svg>
`, dependencies ? "Tracked files" : "Tracked + dependencies", quantity(commonBytes), count(files),
        files == 1 ? "file" : "files", count(copies), copies == 1 ? "duplicate" : "duplicates",
        complete ? "Read-only preview. Compare the two estimates; do not add them."
                 : "Partial preview. Check unavailable files and worktrees before comparing totals.");
}

void main() {
    auto doc = parseJSON(stdin.byLineCopy.join);
    auto report = "pool" in doc ? doc["pool"] : doc;
    enforce(report["version"].integer == 1, "Expected btree space --json version 1");
    auto scopes = report["scopes"].array;
    auto total = report["matched_bytes"].integer;
    auto complete = report["complete"].boolean;
    immutable names = ["tracked", "node_modules", "target", "build", "web"];
    immutable labels = ["Tracked files", "Dependencies", "target", "build", "Web assets"];
    immutable colors = ["#ff6648", "#f8ad57", "#f3dfab", "#91c5b1", "#e9a7bd"];
    enforce(scopes.length == 1 || scopes.length == 4 || scopes.length == names.length, "Unknown scope set");
    long sum, candidates;
    foreach (i, row; scopes) {
        enforce(row["name"].str == names[i]);
        auto matched = row["matched_bytes"].integer;
        auto comparisons = row["candidates"].integer;
        enforce(matched >= 0 && comparisons >= 0);
        enforce(comparisons <= long.max - candidates && matched <= long.max - sum, "Report out of range");
        candidates += comparisons;
        sum += matched;
    }
    enforce(sum == total && total >= 0, "Inconsistent total");
    auto title = complete ? "STORAGE ESTIMATE" : "PARTIAL ESTIMATE";
    auto n = report["worktrees"].integer;
    enforce(n >= 0);
    if ("pool" in doc) return compare(doc, report, total, n);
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
