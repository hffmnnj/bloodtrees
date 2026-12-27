/// The cover and colophon. The cover lays D-set lettering over two unlettered
/// masters; the colophon grows its own root system from a fixed seed.
module press.cover;

import press.type;
import std.array : appender;
import std.exception : enforce;
import std.file : getSize;
import std.format : format;
import std.math : cos, PI, sin;
import std.process : pipe, spawnProcess, wait;
import std.stdio : writefln;

private:

// The cover is a printed sheet: one palette, on either page theme.
enum printed = `.ink{fill:#1D1411}.soft{fill:#5E4B40}.red{fill:#B52A15}.gold{fill:#87590A}
.lead{fill:none;stroke:#87590A;stroke-linecap:round}`;

/// Rasterizes the lettering and prints it over an unlettered master.
void composite(Doc overlay, string master, string output, string description) {
    const svg = overlay.render("Bloodtrees", description, printed);
    auto source = pipe();
    auto middle = pipe();
    auto raster = spawnProcess(["rsvg-convert"], source.readEnd, middle.writeEnd);
    auto print = spawnProcess(["magick", master, "png:-", "-composite", "-strip", "-quality", "76",
            "-define", "webp:method=6", "-define", "webp:use-sharp-yuv=1", output], middle.readEnd);
    source.writeEnd.write(svg);
    source.writeEnd.close();
    enforce(wait(raster) == 0, "rsvg-convert failed");
    enforce(wait(print) == 0, "ImageMagick failed");
    writefln("%s  %.1f KiB", output, getSize(output) / 1024.0);
}

enum alt = "Separate red maple trees above ground, one shared root system below: Git worktrees that share disk blocks, not edits.";

public void cover(ref Faces faces) {
    {
        auto d = new Doc(1600, 800, faces);
        d.text("Bloodtrees", 64, 172, 132, faces.serif, "ink");
        d.text("Git worktrees that share", 68, 248, 47, faces.serif, "ink");
        d.text("disk blocks, not edits.", 68, 300, 47, faces.serif, "ink");
        d.text("COPY ON WRITE  ·  ANOMALY BLOOD", 70, 352, 17, faces.bold, "red", Anchor.start, 2.6);
        d.text("below: one root system, shared blocks", 70, 424, 17, faces.mono, "soft");
        foreach (i, name; ["main", "review", "fix", "experiment", "agent"])
            d.text(name, [640.0, 840, 1046, 1262, 1455][i], 424, 18, faces.mono, i == 3 ? "gold" : "soft");
        d.text("one private edit", 1362, 40, 18, faces.bold, "gold", Anchor.middle);
        d.path("M1361 52C1361 70 1352 82 1345 106", "lead", 1.8);
        composite(d, "art/press/grove-wide.webp", "art/press/cover-wide.webp", alt);
    }
    {
        auto d = new Doc(900, 1143, faces);
        d.text("Bloodtrees", 450, 174, 204, faces.serif, "ink", Anchor.middle);
        d.text("Git worktrees that share", 450, 258, 66, faces.serif, "ink", Anchor.middle);
        d.text("disk blocks, not edits.", 450, 324, 66, faces.serif, "ink", Anchor.middle);
        d.text("COPY ON WRITE  ·  ANOMALY BLOOD", 450, 382, 23, faces.bold, "red", Anchor.middle, 3);
        foreach (i, name; ["main", "review", "experiment"])
            d.text(name, [196.0, 452, 710][i], 728, 26, faces.mono, i == 2 ? "gold" : "soft");
        d.text("one root system, shared blocks", 450, 1122, 24, faces.mono, "soft", Anchor.middle);
        composite(d, "art/press/grove-tall.webp", "art/press/cover-tall.webp", alt);
    }
}

/// Xorshift keeps the drawing identical on every compiler and platform.
struct Seed {
    uint state = 0x2F6B_9A1D;

    double between(double low, double high) {
        state ^= state << 13;
        state ^= state >> 17;
        state ^= state << 5;
        return low + (high - low) * ((state >> 8) / cast(double)(1 << 24));
    }
}

void grow(ref Seed seed, ref string[5] strokes, double x, double y, double angle, double length, int depth,
        double floor, double left, double right) {
    const ex = x + cos(angle) * length;
    const ey = y + sin(angle) * length;
    if (ey > floor || ex < left || ex > right) return;
    const bend = seed.between(-.28, .28) * length;
    strokes[depth] ~= format("M%s %sQ%s %s %s %s", num(x), num(y),
            num((x + ex) / 2 - sin(angle) * bend), num((y + ey) / 2 + cos(angle) * bend), num(ex), num(ey));
    if (depth == 0) return;
    foreach (side; [-1, 1]) {
        auto next = angle + side * seed.between(.22, .92);
        // Roots seek depth, then spread along the soil.
        next += (PI / 2 - next) * .16;
        grow(seed, strokes, ex, ey, next, length * seed.between(.66, .84), depth - 1, floor, left, right);
    }
}

/// One strand of the shared braid: a gentle wave sampled into quadratic arcs.
string braid(double from, double to, double depth, double swing, double period, double phase) {
    double y(double x) => depth + swing * sin(2 * PI * x / period + phase);
    enum steps = 72;
    const step = (to - from) / steps;
    auto s = format("M%s %s", num(from), num(y(from)));
    foreach (i; 1 .. steps) {
        const x = from + i * step;
        s ~= format("Q%s %s %s %s", num(x), num(y(x)), num(x + step / 2), num((y(x) + y(x + step)) / 2));
    }
    return s ~ format("L%s %s", num(to), num(y(to)));
}

public void colophon(ref Faces faces, bool narrow) {
    const width = narrow ? 600.0 : 1200.0;
    const height = narrow ? 420.0 : 384.0;
    const soil = narrow ? 230.0 : 196.0;
    auto d = new Doc(width, height, faces);
    d.rect(0, 0, width, height, "paper", 10);

    const center = width / 2;
    d.leaf(center - 11, narrow ? 44 : 40, 1.45, "red", -18);
    d.leaf(center + 14, narrow ? 48 : 44, 1.0, "gold", 26);
    d.text("Bloodtrees", center, narrow ? 116 : 112, narrow ? 62 : 68, faces.serif, "ink", Anchor.middle);
    if (narrow) {
        d.text("Written in Anomaly Blood.", center, 154, 21, faces.sans, "soft", Anchor.middle);
        d.text("Plates typeset and drawn in D.", center, 184, 21, faces.sans, "soft", Anchor.middle);
    } else d.text("Written in Anomaly Blood. Plates typeset and drawn in D.", center, 154, 19, faces.sans, "soft",
            Anchor.middle);

    const double[] trunks = narrow ? [56.0, 178, 300, 422, 544] : [130.0, 282, 444, 600, 756, 918, 1070];
    Seed seed;
    string[5] fine;
    foreach (x; trunks)
        foreach (angle; [.3, .95, 1.57, 2.2, 2.85])
            grow(seed, fine, x, soil, angle + seed.between(-.14, .14), seed.between(30, 46) * (narrow ? .9 : 1), 4,
                    height - 18, 18, width - 18);
    foreach (depth, stroke; fine) d.path(stroke, "root", [.55, .75, 1.05, 1.5, 2.3][depth]);

    // Every trunk drops into the same braid: the blocks they all read.
    const from = trunks[0], to = trunks[$ - 1];
    const swing = narrow ? 17.0 : 20.0;
    const period = narrow ? 244.0 : 318.0;
    auto strands = appender!string;
    foreach (k; 0 .. 3)
        strands.put(braid(from, to, soil + (narrow ? 70 : 72) + k * 9, swing, period + k * 26, k * 2.1));
    foreach (i, x; trunks) {
        const lean = seed.between(-22, 22);
        strands.put(format("M%s %sC%s %s %s %s %s %s", num(x), num(soil), num(x + lean), num(soil + 30),
                num(x - lean), num(soil + 46), num(x + lean / 3), num(soil + (narrow ? 76 : 78) + seed.between(-6, 12))));
    }
    d.path(strands.data, "root", narrow ? 5 : 6.5);
    d.path(strands.data, "sap", narrow ? 1.8 : 2.4);
    d.path(format("M%s %sH%s", num(narrow ? 22 : 56), num(soil), num(width - (narrow ? 22 : 56))), "stem", 1.6);

    // Flanking trees, the last with its single edit.
    d.defs = `<path id="lf" d="` ~ leafPath ~ `"/>`;
    const double[] crowns = narrow ? [56.0, 544] : [130.0, 282, 918, 1070];
    foreach (i, x; crowns) {
        const scale = narrow ? 1.9 : (i == 0 || i == 3 ? 1.75 : 2.2);
        d.put(format(`<g transform="translate(%s %s) scale(%s)">`, num(x), num(soil), num(scale)));
        d.path("M0 0C-2-8 3-15 0-26M0-14-9-23M1-12 10-23", "stem", 1.7);
        foreach (leaf; [[-10.0, -28, -28, .72], [11, -28, 30, .76], [-6, -39, -10, .66], [7, -40, 16, .62], [0.0, -32, 0, 1]])
            d.put(format(`<use href="#lf" class="red" transform="translate(%s %s) rotate(%s) scale(%s)"/>`,
                    num(leaf[0]), num(leaf[1]), num(leaf[2]), num(leaf[3])));
        if (i == crowns.length - 1)
            d.put(`<use href="#lf" class="gold" transform="translate(12 -27) rotate(32) scale(.9)"/>`);
        d.put(`</g>`);
    }
    d.save(narrow ? "art/press/colophon-tall.svg" : "art/press/colophon-wide.svg", "Bloodtrees",
            "Written in Anomaly Blood. Plates typeset and drawn in D.");
}
