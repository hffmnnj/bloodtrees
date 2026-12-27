// Replay three recorded lifecycles at 10 fps. See art/replay.sh.
module race;

import std.algorithm : clamp, max, min, sort;
import std.array : appender;
import std.exception : enforce;
import std.file : readText, write;
import std.format : format;
import std.json : parseJSON;
import std.math : abs, ceil, isFinite;
import std.path : buildPath;

enum paper = "#f9ebd6", ash = "#dfb89e", ink = "#140b0a", flame = "#ff5737";
enum face = "Instrument Serif, Georgia, serif";
enum sans = "Liberation Sans, Arial, sans-serif";
enum stages = ["create_ms", "status_ms", "edit_ms", "restore_ms", "remove_ms"];
enum step = 100; // milliseconds

struct Cycle {
    double start;
    double[stages.length] end;
}

struct Row {
    string name;
    Cycle[6] cycles;
    double finish;
}

Row[] load(string path, out long edits, out long mib) {
    auto data = parseJSON(readText(path));
    if (auto matrix = "races" in data) {
        auto large = (*matrix)["race"];
        enforce(large["binary_sha256"].str == data["binary_sha256"].str, "Wrong build in race");
        data = large;
    }
    edits = data["edits"].integer;
    mib = data["mib"].integer;
    enforce(edits > 0 && mib > 0 && data["filesystem"].str == "btrfs");
    Row[] rows;
    bool[string] present;
    foreach (tool; data["results"].array) {
        Row row;
        row.name = tool["name"].str;
        enforce(row.name == "Git" || row.name == "git twig" || row.name == "btree");
        enforce(row.name !in present, "Duplicate row");
        present[row.name] = true;
        double clock = 0;
        enforce(tool["cycles"].array.length == row.cycles.length);
        foreach (i, raw; tool["cycles"].array) {
            auto cycle = &row.cycles[i];
            cycle.start = clock;
            foreach (j, key; stages) {
                double t = raw[key].get!double;
                enforce(isFinite(t) && t >= 0, "Bad duration: " ~ key);
                clock += t;
                cycle.end[j] = clock;
            }
            enforce(clock > cycle.start && abs(clock - cycle.start - raw["total_ms"].get!double) < .001,
                    "Cycle and phase timings disagree");
        }
        enforce(abs(clock - tool["elapsed_ms"].get!double) < .001, "Inconsistent total");
        row.finish = clock;
        rows ~= row;
    }
    enforce(rows.length == 3);
    rows.sort!((a,b) => a.finish < b.finish);
    return rows;
}

string frame(const Row[] rows, long edits, long mib, double now) {
    auto svg = appender!string;
    void label(int x, int y, int size, string value, string color = paper,
               string anchor = "start", string family = sans, int weight = 400) {
        svg.put(format(`<text x="%d" y="%d" font-size="%d" font-family="%s" text-anchor="%s" font-weight="%d" fill="%s">%s</text>` ~ "\n",
                       x, y, size, family, anchor, weight, color, value));
    }
    svg.put(`<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 960 500" width="960" height="500">
<rect width="960" height="500" fill="#140b0a"/>
<path d="M40 107H920" stroke="#563027" stroke-width="2"/>
`);
    label(38, 74, 66, "Six checkouts", paper, "start", face);
    label(918, 66, 26, format("%d MiB    /    Linux Btrfs", mib), ash, "end");
    foreach (i, name; ["Created", "Edited", "Removed"])
        label(320 + cast(int)i*160, 154, 27, name, ash, "middle");
    label(920, 154, 27, "Time", ash, "end");

    foreach (i, row; rows) {
        int y = 219 + cast(int)i*105;
        int created, edited, removed;
        bool done = now >= row.finish;
        bool first = row.finish == rows[0].finish;
        string color = first ? flame : paper;
        foreach (j, cycle; row.cycles) {
            // One bar segment per cycle. Only count a batch when all
            // of its operations have finished; never invent per-file times.
            if (now >= cycle.end[0]) ++created;
            if (now >= cycle.end[2]) ++edited;
            if (now >= cycle.end[4]) ++removed;
            double frac = clamp((now - cycle.start)/(cycle.end[4] - cycle.start), 0., 1.);
            int x = 40 + cast(int)j*148;
            svg.put(format(`<rect x="%d" y="%d" width="140" height="10" fill="#40231e"/>`, x, y+21));
            if (frac > 0)
                svg.put(format(`<rect x="%d" y="%d" width="%.2f" height="10" fill="%s"/>`,
                               x, y+21, frac*140, color));
        }
        label(40, y, 46, row.name, color, "start", face);
        foreach (j, n; [created, edited*edits, removed])
            label(320 + cast(int)j*160, y, 39, format("%d", n), color, "middle", sans, done ? 700 : 400);
        label(920, y, 39, format("%.2f s", min(now, row.finish)/1000),
              done ? color : ash, "end", sans, done ? 700 : 400);
    }
    svg.put("</svg>\n");
    return svg.data;
}

void main(string[] args) {
    enforce(args.length == 3, "usage: ldc2 -run art/race.d bench/race.json FRAME_DIR");
    long edits, mib;
    auto rows = load(args[1], edits, mib);
    int frames = cast(int)ceil(rows[$-1].finish / step) + 21;
    foreach (i; 0 .. frames) {
        auto name = buildPath(args[2], format("%04d.svg", i));
        write(name, frame(rows, edits, mib, i * step));
    }
}
