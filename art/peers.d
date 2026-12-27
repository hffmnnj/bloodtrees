// ldc2 -run art/peers.d
module peers;

import std.algorithm : sum;
import std.array : appender;
import std.exception : enforce;
import std.file : readText, write;
import std.format : format;
import std.json : parseJSON;
import std.math : sin;

void main() {
    auto data = parseJSON(readText("bench/pack-peers.json"));
    long[] before, separate, together;
    long names, reused;
    foreach (run; data["runs"].array) {
        const raw = run["before"]["disk_bytes"].integer;
        const packed = run["after"]["disk_bytes"].integer;
        enforce(raw > packed && packed > 0 && run["together"].boolean);
        enforce(run["preview"]["output_blocks"].integer == 0 && run["repeat"]["files"].integer == 0);
        enforce(run["apply"]["complete"].boolean && run["samples"].array.length == 4);
        long total;
        foreach (tree; run["samples"].array) total += tree["names"].integer;
        if (!names) names = total;
        enforce(total == names);
        before ~= raw;
        if (run["binary_sha256"] == data["control"]) {
            separate ~= packed;
        } else {
            enforce(run["binary_sha256"] == data["current"]);
            auto n = run["apply"]["reused_files"].integer;
            if (!reused) reused = n;
            enforce(n == reused && n > 0 && n == run["preview"]["reused_files"].integer);
            together ~= packed;
        }
    }
    enforce(separate.length == 2 && together.length == 2);
    auto sizes = [before.sum / 4.0, separate.sum / 2.0, together.sum / 2.0];
    enforce(sizes[2] < sizes[1] && sizes[1] < sizes[0]);
    auto svg = appender!string;
    svg.put(`<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 1184 402" role="img" aria-labelledby="t d">
<title id="t">Four Cargo builds, measured together</title>
<desc id="d">Stored file data on Linux Btrfs before compaction, after compression, and after combining compression with sharing. Bar lengths start at zero and are proportional to bytes.</desc>
<defs>
<linearGradient id="b"><stop stop-color="#251311"/><stop offset="1" stop-color="#170f0e"/></linearGradient>
<linearGradient id="heat"><stop stop-color="#ff5335"/><stop offset="1" stop-color="#ffc065"/></linearGradient>
<pattern id="grain" width="196" height="40" patternUnits="userSpaceOnUse">
`);
    foreach (i; 0 .. 12) {
        auto x = 1.0 + i * 3.4;
        auto r = sin(i * .4) * 4;
        svg.put(format(`<path d="M0 %.1f C60 %.1f 97 %.1f 140 %.1f S174 %.1f 196 %.1f" stroke="#32150e" opacity=".42" fill="none" stroke-width="%.1f"/>` ~ "\n",
                       x, x, x + 2 * r, x + r, x, x, i % 4 == 0 ? 1.7 : 0.7));
    }
    svg.put(`</pattern>
</defs>
<rect width="1184" height="402" fill="url(#b)"/>
<g font-family="Helvetica Neue, Arial, sans-serif">
`);
    void text(int x, int y, int size, string label, string color = "#f4e3c7", string anchor = "start", int weight = 400) {
        svg.put(format(`<text x="%d" y="%d" font-size="%d" font-weight="%d" fill="%s" text-anchor="%s">%s</text>` ~ "\n",
                       x, y, size, weight, color, anchor, label));
    }
    text(42, 59, 34, "Four worktrees after a rebuild", "#faedda", "start", 700);
    text(1142, 56, 24, "Cargo   /   Linux Btrfs", "#e1a17f", "end");
    auto labels = ["Before", "Compress", "Compress + share"];
    auto colors = ["#dfb996", "#f7794d", "url(#heat)"];
    foreach (i, size; sizes) {
        auto y = 95 + 78 * i;
        auto w = 650 * size / sizes[0];
        text(42, cast(int)y + 29, 25, labels[i]);
        foreach (color; [colors[i], "url(#grain)"]) {
            svg.put(format(`<rect x="287" y="%d" width="%.2f" height="40" fill="%s"/>` ~ "\n", y, w, color));
        }
        text(1142, cast(int)y + 31, 32, format("%.2f MiB", size / (1 << 20)),
             i == 2 ? "#ffb26b" : "#f6e6cb", "end", 700);
    }
    svg.put(`<path d="M42 319H1142" stroke="#6e3e30"/>`);
    text(42, 370, 26, format("%d files kept   /   %d duplicates reused", names, reused), "#e5ad8c");
    text(1142, 370, 30, format("%.1f%% less on disk", (1 - sizes[2] / sizes[0]) * 100), "#ff9264", "end", 700);
    svg.put("</g>\n</svg>\n");
    write("art/peers.svg", svg.data);
}
