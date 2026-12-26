// Compare two complete passes, without pooling their timings.
// Run at the repository root: ldc2 -run art/repeat.d
module repeat;

import std.algorithm : max, min;
import std.array : appender;
import std.exception : enforce;
import std.file : readText, write;
import std.format : format;
import std.json : JSONValue, parseJSON;
import std.math : abs;

double margin(JSONValue race) {
    double btree, fastest = double.max;
    enforce(race["results"].array.length == 3 && race["edits"].integer == 16);
    foreach (tool; race["results"].array) {
        double total = 0;
        enforce(tool["cycles"].array.length == 6);
        foreach (cycle; tool["cycles"].array) total += cycle["total_ms"].get!double;
        enforce(total > 0 && abs(total - tool["elapsed_ms"].get!double) < 0.001);
        if (tool["name"].str == "btree") btree = total;
        else fastest = min(fastest, total);
    }
    enforce(btree > 0 && fastest < double.max);
    return 100 * (fastest - btree) / fastest;
}

void main() {
    string[] files = ["race", "small", "medium", "mixed", "parallel", "parallel-small",
                      "parallel-medium", "parallel-mixed", "medium-copy", "tmpfs"];
    string[] labels = ["Large", "Small", "Medium", "Mixed", "Large", "Small", "Medium", "Mixed",
                       "Forced copy", "tmpfs"];
    auto followup = parseJSON(readText("bench/confirmation.json"))["races"];
    double[2][10] delta;
    double peak = 1;
    int[2] wins;
    string[2] builds;
    foreach (i, file; files) {
        auto first = parseJSON(readText("bench/" ~ file ~ ".json"));
        auto second = followup[file];
        foreach (key; ["fixture", "filesystem", "copy", "order", "git", "twig", "host"])
            enforce(first[key] == second[key], "inconsistent " ~ key ~ " for " ~ file);
        foreach (j, race; [first, second]) {
            if (!i) builds[j] = race["binary_sha256"].str;
            enforce(builds[j] == race["binary_sha256"].str);
            delta[i][j] = margin(race);
            peak = max(peak, abs(delta[i][j]));
            if (delta[i][j] > 0) ++wins[j];
        }
    }

    enum paper = "#f3e9d7", muted = "#c7a28c", hot = "#ff6547";
    auto svg = appender!string;
    void text(int x, int y, int size, string value, string color = paper, int weight = 400) {
        svg.put(format(`<text x="%d" y="%d" font-size="%d" font-weight="%d" fill="%s">%s</text>` ~ "\n",
                       x, y, size, weight, color, value));
    }
    svg.put(`<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 1184 702" role="img" aria-labelledby="title desc">
<title id="title">How often did btree finish first?</title>
<desc id="desc">Each cell compares six complete cycles against the fastest rival. The center mark is a tie. Bars to the right show time saved by btree; bars to the left show extra time.</desc>
<rect width="1184" height="702" rx="24" fill="#171210"/>
<g font-family="Helvetica Neue, Arial, sans-serif">`);
    text(42, 61, 39, "Does it repeat?", paper, 700);
    text(389, 54, 23, "Time saved by btree vs the fastest rival in each test.", muted);
    text(42, 120, 20, "RIVALS", muted, 700);
    text(237, 120, 20, "CASE", muted, 700);
    foreach (j, label; ["First run", "After lock fix"])
        text(429 + cast(int)j * 370, 120, 24, format("%s   ·   %d / 10 wins", label, wins[j]), paper, 700);
    foreach (i, values; delta) {
        int y = 170 + cast(int)i * 45 + (i >= 4 ? 14 : 0) + (i >= 8 ? 14 : 0);
        if (i == 0 || i == 4 || i == 8) {
            svg.put(format(`<path d="M42 %dH1142" stroke="#54352a" stroke-width="2"/>`, y - 31));
            text(42, y, 22, i == 4 ? "Git + tuned Git" : "Git + git twig", muted, 600);
        }
        text(237, y, 23, labels[i], paper, 600);
        foreach (j, value; values) {
            int axis = 545 + cast(int)j * 370;
            double width = 116 * abs(value) / peak;
            string color = value > 0 ? hot : muted;
            svg.put(format(`<rect x="%.2f" y="%d" width="%.2f" height="16" rx="3" fill="%s"/>`,
                           value > 0 ? axis : axis - width, y - 16, width, color));
            svg.put(format(`<path d="M%d %dv28" stroke="#f3e9d7" stroke-width="2"/>`, axis, y - 22));
            text(axis + 130, y, 23, format("%+.1f%%", value), color, 700);
        }
    }
    text(42, 661, 21, "Left: extra time. Right: time saved. Each bar covers six cycles, including first status and clean removal.", muted);
    svg.put("</g></svg>\n");
    write("art/repeat.svg", svg.data);
}
