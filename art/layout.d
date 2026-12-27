// ldc2 -run art/layout.d
module layout;

import std.array : appender;
import std.exception : enforce;
import std.file : readText, write;
import std.format : format;
import std.json : parseJSON;

void main() {
    auto data = parseJSON(readText("bench/layout.json"));
    auto info = data["fixtures"]["insert"];
    enum page = 4096;
    enum prefix = 127; // bench/stream.py:layouts
    long source = info["donor_bytes"].integer, target = info["target_bytes"].integer;
    auto inserted = (target - source) / page;
    enforce(source == (4 << 20) + 73 && target - source == (64 << 10));
    long[string] blocks;
    string[] tools = ["git", "previous", "btree"];
    foreach (name; tools) {
        auto bytes = cast(long)data["medians"]["insert"][name]["exclusive_file_bytes"].get!double;
        int rounds;
        foreach (row; data["samples"].array) {
            if (row[0].str != "insert" || row[2].str != name) continue;
            enforce(row[8].integer == bytes && row[1].integer >= 1 && row[1].integer <= 6);
            rounds |= 1 << (row[1].integer - 1);
        }
        enforce(rounds == 63 && bytes > 0 && bytes % page == 0);
        blocks[name] = bytes / page;
    }
    enforce(blocks["git"] == (target + page - 1) / page &&
            blocks["previous"] == blocks["git"] - prefix && blocks["btree"] == inserted + 1);

    auto svg = appender!string;
    enum ink = "#19120f", cream = "#f9ecdc", ash = "#c9a68e", flame = "#ff704d";
    svg.put(`<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 1184 454" role="img" aria-labelledby="title desc">
<title id="title">Insert 64 KiB. Allocate 68 KiB.</title>
<desc id="desc">A block-aligned insertion shifts the rest of the file. The new checkout shares the prefix and shifted suffix. Its private blocks contain the insertion and the final 73 bytes. Git used 4,164 KiB, btree before this change 3,656 KiB, and btree now 68 KiB.</desc>
<rect width="1184" height="454" rx="22" fill="` ~ ink ~ `"/>
<g font-family="Helvetica Neue, Arial, sans-serif">` ~ "\n");
    void text(int x, int y, int size, string label, string color = cream, string anchor = "start") {
        svg.put(format(`<text x="%d" y="%d" font-size="%d" fill="%s" text-anchor="%s">%s</text>` ~ "\n",
                       x,y,size,color,anchor,label));
    }
    text(42, 60, 37, "Insert 64 KiB. Allocate 68 KiB.");
    text(1142, 57, 21, "LINUX  /  BTRFS", ash, "end");

    // Exaggerate the insertion in the diagram, never in the measured bars.
    text(42, 119, 23, "Source", ash);
    text(42, 210, 23, "Worktree", ash);
    svg.put(`<path d="M236 123H394V189H236ZM402 123H1004L1108 189H506Z" fill="#3e2d25"/>
<path d="M236 101H394M402 101H1004M236 192H394M506 192H1108" transform="translate(0 9)" fill="none" stroke="#f9ecdc" stroke-width="22"/>
<path d="M402 201H498M1116 201H1142" stroke="#ff704d" stroke-width="22"/>
<path d="M1012 110H1038" stroke="#906e5b" stroke-width="22"/>
<path d="M394 126V183M407 126L497 183M1009 126L1100 183" fill="none" stroke="#c9a68e" stroke-width="1.5" stroke-dasharray="4 5"/>
<path d="M42 253H1142" stroke="#543b2f"/>` ~ "\n");
    text(766, 164, 22, "Shared at a new offset", cream, "middle");
    text(450, 237, 19, "insert", flame, "middle");
    text(1141, 237, 19, "tail", flame, "end");
    text(42, 290, 21, "Exclusive working-file data", ash);
    text(1142, 290, 19, "6 RUNS EACH", ash, "end");
    string[] names = ["Git", "btree before", "btree now"];
    foreach (i, name; tools) {
        int y = 330 + 45 * cast(int)i;
        auto color = i == 2 ? flame : cream;
        text(42,y,24,names[i],color);
        svg.put(format(`<rect x="236" y="%d" width="756" height="14" rx="3" fill="#39291f"/>
<rect x="236" y="%d" width="%.2f" height="14" rx="3" fill="%s"/>` ~ "\n",
                         y-15,y-15,756.0*blocks[name]/blocks["git"],color));
        text(1142,y,23,format("%,d KiB",blocks[name]*4),color,"end");
    }
    svg.put("</g></svg>\n");
    write("art/layout.svg",svg.data);
}
