// ldc2 -run art/builds.d
module builds;

import std.algorithm : sort;
import std.array : appender;
import std.exception : enforce;
import std.file : readText, write;
import std.format : format;
import std.json : parseJSON;

// Use a separate baseline for each project. The two Cargo projects have
// very different sizes, so show bytes as numbers and draw relative lengths.
void main() {
    auto data = parseJSON(readText("bench/compression.json"));
    enforce(data["std"]["binary_sha256"] == data["serde"]["binary_sha256"]);
    string[] options = ["default", "zstd", "lean", "both"];
    string[] labels = ["Default", "--zstd", "--lean-cargo", "Both flags"];
    string[] projects = ["std", "serde"];
    string[] headings = ["Local crate", "With serde + serde_json"];
    enum paper = "#f6eada";
    enum red = "#ff704d";
    enum muted = "#c8a38d";
    auto svg = appender!string;
    void text(int x, int y, int size, string value, string color = paper, string anchor = "start") {
        svg.put(format(`<text x="%d" y="%d" font-size="%d" fill="%s" text-anchor="%s">%s</text>` ~ "\n",
                       x, y, size, color, anchor, value));
    }
    svg.put(`<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 1184 410" role="img" aria-labelledby="title desc">
<title id="title">Build directory size after editing one Rust source file</title>
<desc id="desc">Each column scales to its own default. Medians of four rounds per project and setting, measured with compsize on Linux Btrfs.</desc>
<rect width="1184" height="410" rx="24" fill="#171210"/>
<g font-family="Helvetica Neue, Arial, sans-serif">`);
    text(42, 64, 38, "Cargo builds after one edit");
    text(1142, 61, 22, "LINUX  /  BTRFS", muted, "end");
    text(42, 122, 21, "btree run", muted);
    foreach (i, label; labels) text(42, 175 + 51 * cast(int)i, 25, label);
    foreach (col, key; projects) {
        int x = 263 + 460 * cast(int)col;
        text(x, 122, 24, headings[col], muted);
        auto rows = data[key]["samples"].array;
        enforce(rows.length == 16);
        double baseline;
        foreach (i, option; options) {
            long[] bytes;
            int order;
            foreach (row; rows) {
                auto name = row["name"].str;
                if (name.length < 3 || name[2 .. $] != option) continue;
                enforce(name[0] >= '1' && name[0] <= '4' && name[1] == '-');
                order |= 1 << (name[0] - '1');
                enforce(row["ms"].array.length == 3 && row["disk_bytes"].integer > 0);
                enforce((row["zstd_bytes"].integer > 0) == (option == "zstd" || option == "both"));
                bytes ~= row["disk_bytes"].integer;
            }
            enforce(order == 15 && bytes.length == 4);
            sort(bytes);
            double median = (bytes[1] + bytes[2]) / 2.0;
            if (!i) baseline = median;
            enforce(median <= baseline);
            int y = 175 + 51 * cast(int)i;
            auto color = i % 2 == 0 ? paper : red;
            svg.put(format(`<rect x="%d" y="%d" width="270" height="16" rx="3" fill="#462e25"/>
<rect x="%d" y="%d" width="%.2f" height="16" rx="3" fill="%s"/>` ~ "\n",
                           x, y - 17, x, y - 17, 270 * median / baseline, color));
            text(x + 419, y, 25, format("%.2f MiB", median / 1_048_576), color, "end");
        }
    }
    text(42, 378, 22, "Each column uses its own scale. Median disk usage across four fresh checkouts per setting.", muted);
    svg.put("</g></svg>\n");
    write("art/builds.svg", svg.data);
}
