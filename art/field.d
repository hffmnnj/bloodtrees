// Six real samples per cell. Run from the repository root:
// ldc2 -run art/field.d
module field;

import std.algorithm : max, min;
import std.array : appender;
import std.exception : enforce;
import std.file : readText, write;
import std.format : format;
import std.json : parseJSON;
import std.math : abs;

void main() {
    draw(false);
    draw(true);
}

void draw(bool tuned) {
    enum paper = "#f3e9d7";
    enum ink = "#171210";
    enum muted = "#c7a28c";
    enum accent = "#ff6547";
    auto svg = appender!string;
    void text(int x, int y, int size, string value, string fill = paper, int weight = 400) {
        svg.put(format(`<text x="%d" y="%d" font-size="%d" font-weight="%d" fill="%s">%s</text>` ~ "\n",
                       x, y, size, weight, fill, value));
    }
    svg.put(`<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 1184 548" role="img" aria-labelledby="title desc">
<title id="title">Four Linux Btrfs workloads, six cycles per tool</title>
<desc id="desc">Labels show total elapsed seconds. Six bars show individual cycles, with a common zero and scale within each row. The fastest total in each row is highlighted.</desc>
<rect width="1184" height="548" rx="24" fill="#171210"/>
<g font-family="Helvetica Neue, Arial, sans-serif">`);
    text(42, 58, 36, tuned ? "Tuned checkout" : "The field test", paper, 700);
    text(338, 55, 22, "Six cycles per cell. Shorter bars are faster. Compare within a row.", muted);
    string[] names = ["btree", "Git", tuned ? "Git (4 workers)" : "git twig"];
    foreach (i, name; names) text(338 + cast(int)i * 277, 111, 24,
                                  tuned && name == "Git" ? "Stock Git" : name, paper, 700);
    text(42, 111, 20, "TRACKED PAYLOAD", muted, 700);
    string[] files = ["race", "small", "medium", "mixed"];
    if (tuned) files = ["parallel", "parallel-small", "parallel-medium", "parallel-mixed"];
    string[] profiles = ["large", "small", "medium", "mixed"];
    string[] labels = ["64 × 1 MiB", "1,024 × 500 B", "128 × 32 KiB", "Small + 8 × 1 MiB"];
    string build;
    foreach (row, file; files) {
        auto json = parseJSON(readText("bench/" ~ file ~ ".json"));
        if (!row) build = json["binary_sha256"].str;
        enforce(json["binary_sha256"].str == build && json["filesystem"].str == "btrfs"
                && json["profile"].str == profiles[row] && !json["copy"].boolean);
        double[][string] times;
        double[string] totals;
        double peak = 0;
        double best = double.max;
        foreach (result; json["results"].array) {
            auto name = result["name"].str;
            double sum = 0;
            foreach (cycle; result["cycles"].array) {
                double ms = cycle["total_ms"].get!double;
                enforce(ms > 0);
                peak = max(peak, ms);
                sum += ms;
                times[name] ~= ms;
            }
            enforce(times[name].length == 6 && abs(sum - result["elapsed_ms"].get!double) < 0.001);
            best = min(best, sum);
            totals[name] = sum;
        }
        int y = 130 + cast(int)row * 92;
        svg.put(format(`<path d="M42 %dH1142" stroke="#493027" stroke-width="2"/>`, y));
        text(42, y + 53, 25, labels[row], paper, 600);
        foreach (i, name; names) {
            int x = 338 + cast(int)i * 277;
            bool first = totals[name] == best;
            foreach (cycle, ms; times[name]) {
                double height = 53 * ms / peak;
                svg.put(format(`<rect x="%d" y="%.2f" width="13" height="%.2f" rx="3" fill="%s"/>`,
                        x + 17 * cast(int)cycle, y + 70 - height, height, first ? accent : "#a58470"));
            }
            auto label = totals[name] < 500 ? format("%.1f ms", totals[name])
                                            : format(tuned ? "%.3f s" : "%.2f s", totals[name] / 1000);
            text(x + 113, y + 56, 28, label,
                 first ? accent : paper, first ? 700 : 400);
        }
    }
    text(42, 520, 20, "Totals include creation, first status, edits, restores and clean removal. Each tree also has 33 small files.", muted);
    svg.put("</g></svg>\n");
    write(tuned ? "art/parallel.svg" : "art/field.svg", svg.data);
}
