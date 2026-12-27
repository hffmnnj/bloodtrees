// ldc2 -run art/rolling.d
module rolling;

import std.algorithm : sum;
import std.array : appender;
import std.exception : enforce;
import std.file : readText, write;
import std.format : format;
import std.json : parseJSON;

void main() {
    auto data = parseJSON(readText("bench/pack-rolling.json"));
    long[4] files, reused;
    long[] control, current;
    foreach (run; data["runs"].array) {
        auto size = run["after"]["disk_bytes"].integer;
        enforce(size > 0 && size < run["before"]["disk_bytes"].integer && run["rolling"].boolean);
        const previous = run["binary_sha256"] == data["control"];
        enforce(previous || run["binary_sha256"] == data["current"]);
        enforce(run["samples"].array.length == 4);
        foreach (i, sample; run["samples"].array) {
            auto row = sample["apply"];
            auto n = row["files"].integer, copies = row["reused_files"].integer;
            enforce(row["complete"].boolean && row["apply"].boolean && !sample["repeat"]["files"].integer);
            enforce(n == sample["preview"]["files"].integer && copies == sample["preview"]["reused_files"].integer);
            enforce(n == 29 && copies >= 0 && copies <= n);
            enforce(previous ? copies == 0 : (current.length == 0 || reused[i] == copies));
            files[i] = n;
            if (!previous) reused[i] = copies;
        }
        if (previous) control ~= size;
        else current ~= size;
    }
    enforce(current.length == 2 && control.length == 2 && current.sum < control.sum && reused[0] == 0);
    auto svg = appender!string;
    svg.put(`<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 1184 474" role="img" aria-labelledby="title d">
<title id="title">Cargo builds packed over four separate runs</title>
<desc id="d">Each mark is one output. The first pass encodes every file. Each later pass can reuse files from earlier builds, even when the new checkout comes first. Sizes compare mean stored data across both versions.</desc>
<defs>
<linearGradient id="bg" x2="1" y2="1"><stop stop-color="#180f0e"/><stop offset="1" stop-color="#32140c"/></linearGradient>
<pattern id="fresh" width="24" height="40" patternUnits="userSpaceOnUse"><rect x="2" y="4" width="17" height="32" rx="4" fill="#fd744a"/></pattern>
<pattern id="reused" width="24" height="40" patternUnits="userSpaceOnUse"><rect x="3" y="5" width="15" height="30" rx="3" stroke="#ffd499" stroke-width="2" fill="none"/><path d="M6 20h9" stroke="#ffd499" stroke-width="2"/></pattern>
</defs>
<rect width="1184" height="474" fill="url(#bg)" rx="20"/>
<g font-family="DejaVu Sans, Arial, sans-serif" fill="#f6e6d1">
`);
    void text(int x, int y, int size, string words, string color = "#f6e6d1", string anchor = "start", int weight = 400) {
        svg.put(format(`<text x="%d" y="%d" font-size="%d" font-weight="%d" text-anchor="%s" fill="%s">%s</text>` ~ "\n",
                       x, y, size, weight, anchor, color, words));
    }
    text(48, 57, 33, "One more build at a time", "#fbebd4", "start", 700);
    text(1136, 56, 23, "Cargo   /   Linux Btrfs", "#df9a7e", "end");
    text(48, 109, 21, "New checkout");
    text(216, 109, 21, "Compressed", "#fd8059");
    text(906, 109, 21, "Reused", "#ffd499", "end");
    text(1136, 109, 21, "Files reused", "#ffd499", "end");
    foreach (i, n; files) {
        int y = 128 + cast(int)i * 54;
        text(48, y+28, 23, format("Build %d", i+1));
        auto width = (n-reused[i]) * 24;
        svg.put(format(`<svg x="216" y="%d" width="696" height="40"><rect width="%d" height="40" fill="url(#fresh)"/><rect x="%d" width="%d" height="40" fill="url(#reused)"/></svg>` ~ "\n",
                       y, width, width, reused[i] * 24));
        text(1136, y+29, 26, format("%d / %d", reused[i], n), "#ffda9f", "end", 700);
    }
    svg.put(`<path d="M48 364H1136" stroke="#78402c" stroke-width="2"/>`);
    text(48, 425, 32, format("%.2f → %.2f MiB", control.sum / 2097152.0, current.sum / 2097152.0), "#fff2d9", "start", 700);
    text(1136, 425, 29, format("%d files reused   /   %.1f%% less storage", reused[].sum,
        100.0 * (control.sum - current.sum) / control.sum), "#ff9966", "end", 700);
    svg.put("</g>\n</svg>\n");
    write("art/rolling.svg", svg.data);
}
