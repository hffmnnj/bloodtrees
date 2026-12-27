// ldc2 -run art/packing.d
module packing;

import std.algorithm : sort;
import std.array : appender;
import std.exception : enforce;
import std.file : readText, write;
import std.format : format;
import std.json : parseJSON;
import std.math : sin;

double median(long[] values) {
    enforce(values.length == 4);
    values.sort;
    return (values[1] + values[2]) * 0.5;
}

void main() {
    auto data = parseJSON(readText("bench/pack.json"));
    long[] raw, packed;
    long count;
    foreach (sample; data["samples"].array) {
        auto before = sample["before"]["disk_bytes"].integer;
        auto after = sample["after"]["disk_bytes"].integer;
        enforce(before > after && after > 0 && sample["before"]["zstd_bytes"].integer == 0);
        enforce(sample["after"]["zstd_bytes"].integer > 0 && sample["repeat"]["files"].integer == 0);
        enforce(sample["preview"]["output_blocks"].integer == 0 && sample["apply"]["complete"].boolean);
        if (!count) count = sample["names"].integer;
        enforce(count == sample["names"].integer);
        raw ~= before;
        packed ~= after;
    }
    auto a = median(raw) / (1 << 20);
    auto b = median(packed) / (1 << 20);
    auto ratio = b / a;
    auto svg = appender!string;
    svg.put(`<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 1184 334" role="img" aria-labelledby="title desc">
<title id="title">Compressing an existing Cargo target directory</title>
<desc id="desc">The height of the grain at each end represents the median disk usage reported by compsize for four Linux Btrfs builds. All files remain in place.</desc>
<rect width="1184" height="334" fill="#1b100f"/>
<defs><linearGradient id="grain"><stop stop-color="#b5261b"/><stop offset=".55" stop-color="#ff6039"/><stop offset="1" stop-color="#ffc276"/></linearGradient></defs>
<g font-family="Helvetica Neue, Arial, sans-serif" fill="#f6e6cc">
`);
    void text(int x, int y, int size, string message, string anchor = "start", bool strong = false) {
        svg.put(format(`<text x="%d" y="%d" font-weight="%d" font-size="%d" text-anchor="%s" fill="%s">%s</text>` ~ "\n",
                       x, y, strong ? 700 : 400, size, anchor, strong ? "#f8ead5" : "#e3ad89", message));
    }
    // Each boundary is a slice of one flow. Vary the interior controls
    // to suggest grain, but keep the endpoints on the linear scale.
    enum height = 202;
    enum cy = 152;
    enum lines = 76;
    foreach (i; 0 .. lines) {
        double h = (i / (lines - 1.0) - 0.5) * height;
        auto y = cy + h;
        auto z = cy + h * ratio;
        double ripple = 10 * sin(i * 0.19) + 3 * sin(i * 0.46);
        double m = cy + h * 0.66 + ripple;
        auto width = (i % 11 == 0) ? 0.6 : (i % 5 == 0 ? 2.8 : 1.6);
        svg.put(format(`<path d="M325 %.2f C440 %.2f 477 %.2f 567 %.2f S732 %.2f 853 %.2f" fill="none" stroke="url(#grain)" stroke-width="%.1f"/>` ~ "\n",
                       y, y, m - 28, m, z, z, width));
    }
    foreach (j; 0 .. 2) {
        auto x = j == 0 ? 310 : 868;
        auto h = height * (j == 0 ? 1.0 : ratio);
        auto arm = j == 0 ? -8 : 8;
        svg.put(format(`<path d="M%d %.2f h%d v%.2f h%d" fill="none" stroke="#f6e6cc" stroke-width="2"/>` ~ "\n",
                       x - arm / 2, cy - h / 2, arm, h, -arm));
    }
    text(44, 99, 22, "BEFORE");
    text(44, 177, 69, format("%.2f", a), "start", true);
    text(44, 218, 26, "MiB on disk");
    text(1140, 99, 22, "AFTER", "end");
    text(1140, 177, 69, format("%.2f", b), "end", true);
    text(1140, 218, 26, "MiB on disk", "end");
    text(44, 302, 23, "Cargo / Linux Btrfs");
    text(592, 302, 25, format("%.1f%% less disk space", (1 - ratio) * 100), "middle", true);
    text(1140, 302, 23, format("Same %d files", count), "end");
    svg.put("</g>\n</svg>\n");
    write("art/packing.svg", svg.data);
}
