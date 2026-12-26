// From the repository root: ldc2 -run art/draw.d
module draw;

import std.array : appender;
import std.exception : enforce;
import std.file : readText, write;
import std.format : format;
import std.json : parseJSON;
import std.math : cos, PI, sin, sqrt;

// Keep the title separate from the painted plate. GitHub needs no fonts:
// the README uses their raster composite, made by art/cover.sh.
enum title = `<svg xmlns="http://www.w3.org/2000/svg" width="1920" height="691" role="img" aria-label="Bloodtrees: Git worktrees, copy on write">
<text x="95" y="386" font-family="Instrument Serif" font-size="258" letter-spacing="-6" fill="#f9ebd6">Bloodtrees</text>
<g font-family="Liberation Sans" font-weight="600" font-size="27" letter-spacing="7" fill="#efb398">
<text x="110" y="465">GIT WORKTREES</text>
<path d="M490 441l-12 28" stroke="#ff5233" stroke-width="3"/>
<text x="533" y="465">COPY ON WRITE</text>
</g></svg>
`;

enum sans = "Helvetica Neue,Helvetica,Arial,sans-serif";
enum serif = "Georgia,Times New Roman,serif";

// Use the *same* irregular tree section for all three stations. The
// silhouettes scale by sqrt(bytes), so their areas compare directly.
string woodcut() {
    auto outp = appender!string;
    string ring(double r) {
        auto path = appender!string;
        foreach (j; 0 .. 80) {
            double t = j * (2 * PI / 80);
            double grain = 1 + .025 * sin(3*t) + .038 * cos(5*t - .12*r)
                           + .012 * cos(11*t + r*.05) + .009 * sin(23*t);
            double x = r * grain * cos(t) - (100-r)*.18;
            double y = r * grain * sin(t) + (100-r)*.09;
            path.put(format("%s%.1f %.1f", j ? "L" : "M", x, y));
        }
        return path.data ~ "Z";
    }
    outp.put(`<g id="cut" stroke-linejoin="round">`);
    outp.put(`<path fill="#9f2417" d="` ~ ring(100) ~ `"/>`);
    foreach (i; 0 .. 17) {
        auto w = [1.8, 1.0, 2.5, .85, 1.3][i % 5];
        outp.put(format(`<path stroke="#f6e6cc" fill="none" stroke-width="%.2f" d="%s"/>` ~ "\n",
                        w, ring(5 + i*5.6)));
    }
    outp.put(`<path fill="#f6e6cc" d="M-29 -96l9 28 6 21-8-19zM85 53l-34-10-16-11 16 8zM-75 73l21-34 7-13-9 13z"/></g>`);
    return outp.data;
}

void rings() {
    auto data = parseJSON(readText("bench/pool.json"));
    long[] sizes = [data["initial_unique_bytes"].integer, data["after_primary_bytes"].integer,
                    data["after_pool_bytes"].integer];
    enforce(sizes[0] > sizes[1] && sizes[1] > sizes[2] && sizes[2] > 0);
    enforce(data["siblings"].array.length == 3 &&
            sizes[1] - sizes[2] == data["incremental_remapped_bytes"].integer);
    auto svg = appender!string;
    svg.put(`<svg xmlns="http://www.w3.org/2000/svg" xmlns:xlink="http://www.w3.org/1999/xlink" viewBox="0 0 840 372" role="img" aria-labelledby="title desc">
<title id="title">Unique file data in one primary and three linked checkouts</title>
<desc id="desc">Each tree section has an area proportional to the measured union of Btrfs file extents in MiB. Smaller means less data.</desc>
<rect width="840" height="372" fill="#f6e6cc"/>
<defs>` ~ woodcut() ~ `</defs>
<g text-anchor="middle" fill="#2b140e">`);
    foreach (i, label; ["Git", "Primary only", "Pooled"]) {
        double scale = 1.075 * sqrt(cast(double)sizes[i] / sizes[0]);
        svg.put(format(`<g transform="translate(%d 0)">
<use xlink:href="#cut" transform="translate(0 141) scale(%.7f)"/>
<text y="291" font-size="27" font-family="%s">%s</text>
<text y="342" font-size="46" font-family="%s">%.2f<tspan dx="7" font-size="28">MiB</tspan></text>
</g>
`, 150+270*i, scale, sans, label, serif, sizes[i]/1048576.0));
    }
    svg.put("</g></svg>\n");
    write("art/rings.svg", svg.data);
}

void scale() {
    auto data = parseJSON(readText("bench/linux-btrfs.json"));
    long full = data["fixture_data_bytes"].integer;
    long edit = data["edit_bytes"].integer;
    enforce(full == (64 << 20) && edit == (64 << 10));
    int[string] checked;
    foreach (row; data["samples"].array) {
        string tool = row["tool"].str;
        if (tool != "git" && tool != "linked") continue;
        enforce(row["after"]["workfile_bytes"].integer == (tool == "git" ? full : edit));
        ++checked[tool];
    }
    enforce(checked["linked"] == 4 && checked["git"] == 4);
    write("art/scale.svg", `<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 840 312" role="img" aria-labelledby="title desc">
<title id="title">Exclusive working-file data after edits: 64 MiB versus 64 KiB</title>
<desc id="desc">The entire field is Git. One square is btree. Each of the 1,024 squares represents 64 KiB.</desc>
<defs><pattern id="tiles" width="12" height="12" patternUnits="userSpaceOnUse">
<rect width="9" height="9" fill="#d33221"/></pattern></defs>
<rect width="840" height="312" fill="#140b0a"/>
<g font-family="` ~ sans ~ `" font-size="28" fill="#f9ebd6">
<text x="36" y="54">Git</text><text x="96" y="54" font-weight="700">64 MiB</text>
<text x="670" y="54" text-anchor="end">btree</text><text x="801" y="54" text-anchor="end" font-weight="700">64 KiB</text>
</g>
<rect x="36" y="84" width="768" height="192" fill="url(#tiles)"/>
<rect x="792" y="84" width="9" height="9" fill="#f9ebd6"/>
<path d="M796.5 65V79" stroke="#f9ebd6" stroke-width="2"/>
</svg>
`);
}

void sharing() {
    auto svg = appender!string;
    svg.put(`<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 840 314" role="img" aria-labelledby="title desc">
<title id="title">An edit makes one block private</title>
<desc id="desc">File A and file B still share three red blocks. File A now has a private third block. B still reads its original third block.</desc>
<rect width="840" height="314" fill="#140b0a"/>
<g font-family="` ~ sans ~ `" font-size="29" fill="#f9ebd6">
<text x="45" y="70">File A</text><text x="45" y="270">File B</text>
<text x="788" y="166" text-anchor="end">A’s edit</text></g>
<g stroke-linejoin="round" stroke-width="3" fill="none">`);
    foreach (i; 0 .. 4) {
        int x = 220 + 112*i;
        svg.put(format(`<g transform="translate(%d 0)">
<path d="M-40 37h80v36h-80zM-40 237h80v36h-80z" stroke="#deab8d"/>
<path d="M0 182V237%s" stroke="#e64129"/>
<rect x="-40" y="130" width="80" height="52" fill="#e23a22"/>
</g>
`, x, i == 2 ? "" : "M0 73V130"));
    }
    svg.put(`<path stroke="#140b0a" stroke-width="11" d="M444 73C444 116 659 67 659 130"/>
<path stroke="#f9ebd6" d="M444 73C444 116 659 67 659 130"/>
<rect x="641" y="130" width="36" height="52" fill="#f9ebd6"/>
</g></svg>
`);
    write("art/sharing.svg", svg.data);
}

void main() {
    write("art/hero.svg", title);
    rings();
    scale();
    sharing();
}
