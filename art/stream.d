// ldc2 -run art/stream.d
module stream;

import std.algorithm : max, sort;
import std.array : appender;
import std.exception : enforce;
import std.file : readText, write;
import std.format : format;
import std.json : parseJSON;
import std.math : abs;

void main() {
    auto data = parseJSON(readText("bench/stream.json"));
    auto samples = data["samples"].array;
    enforce(samples.length == 144 && data["columns"][5].str == "ready_ms"
            && data["columns"][8].str == "exclusive_file_bytes");
    string[] cases = ["mixed", "all", "many", "few", "longer", "shorter", "text", "clean"];
    string[] labels = ["12 of 32 changed", "16 of 16 changed", "80 of 80 changed", "2 of 80 changed",
                       "Longer source", "Shorter source", "Text edits", "Clean HEAD"];
    string[] tools = ["btree", "git"];
    enum red = "#ff704d";
    enum paper = "#f6eada";
    enum soft = "#c8a38d";
    double peak = 0;
    double[string] times;
    long[string] bytes;
    foreach (tag; cases) foreach (tool; tools) {
        auto key = tag ~ tool;
        auto med = data["medians"][tag][tool];
        times[key] = med["ready_ms"].get!double;
        bytes[key] = cast(long)med["exclusive_file_bytes"].get!double;
        double[] runs;
        foreach (row; samples) if (row[0].str == tag && row[2].str == tool) {
            enforce(row[8].integer == bytes[key]);
            runs ~= row[5].get!double;
        }
        sort(runs);
        enforce(runs.length == 6 && abs((runs[2] + runs[3]) / 2 - times[key]) < 0.001);
        peak = max(peak, times[key]);
    }

    enforce(peak > 0);
    auto svg = appender!string;
    void text(int x, int y, int size, string value, string color = paper, string anchor = "start") {
        svg.put(format(`<text x="%s" y="%s" font-size="%s" fill="%s" text-anchor="%s">%s</text>` ~ "\n",
                       x, y, size, color, anchor, value));
    }
    svg.put(`<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 1184 676" role="img" aria-labelledby="title desc">
<title id="title">Eight Btrfs comparisons: ready time and exclusive working-file data</title>
<desc id="desc">Shorter bars mean less time through the first Git status. Percentages compare exclusive file extents with stock Git. Each row uses six runs per tool.</desc>
<rect width="1184" height="676" rx="24" fill="#171210"/>
<g font-family="Helvetica Neue, Arial, sans-serif">`);
    text(42, 61, 38, "Time to first status");
    text(1142, 58, 22, "LINUX  /  BTRFS", soft, "end");
    text(42, 115, 20, "CHECKOUT", soft);
    text(315, 115, 20, "MEDIAN TIME", soft);
    text(812, 115, 21, "btree", red, "end");
    text(930, 115, 21, "Git", paper, "end");
    text(1142, 115, 20, "LESS DATA", soft, "end");
    foreach (i, tag; cases) {
        int y = 135 + cast(int)i * 58;
        svg.put(format(`<path d="M42 %sH1142" stroke="#50352c"/>`, y));
        text(42, y + 37, 24, labels[i]);
        foreach (j, tool; tools) {
            auto color = j ? paper : red;
            auto value = times[tag ~ tool];
            svg.put(format(`<rect x="315" y="%d" width="%.2f" height="10" rx="5" fill="%s"/>`,
                           y + 16 + 15 * cast(int)j, 380 * value / peak, color));
            text(j ? 930 : 812, y + 37, 23, format("%.0f ms", value), color, "end");
        }
        enforce(bytes[tag ~ "git"] > 0);
        auto reduction = 100.0 * (1.0 - cast(double)bytes[tag ~ "btree"] / bytes[tag ~ "git"]);
        text(1142, y + 37, 25, format("%.1f%%", reduction), paper, "end");
    }
    text(42, 642, 21, "Less data = reduction in exclusive file extents vs Git. Does not include metadata or Git administration.", soft);
    svg.put("</g></svg>\n");
    write("art/stream.svg", svg.data);
}
