
// Regenerate the README illustrations (standalone, no external assets).
// From the repository root:
//   ldc2 -run art/draw.d
module draw;

import std.algorithm : clamp;
import std.array : Appender, appender;
import std.range.primitives : put;
import std.file : mkdirRecurse, write;
import std.format : format;
import std.math : PI, atan2, cos, sin;
import std.path : buildPath, dirName;
import std.stdio : writeln;

enum bg = "#171210";
enum cream = "#f3e9d7";
enum vermilion = "#e8442a";
enum panelFill = "#201613";
enum panelStroke = "#3d2b23";
enum strata = "#382620";
enum taupe = "#bda08a";
enum dark = "#221310";

struct Pt { double x, y; }

struct Rng {
    ulong s;
    ulong nextU() {
        s ^= s << 13;
        s ^= s >> 7;
        s ^= s << 17;
        return s;
    }
    double next() { return cast(double)(nextU() >> 11) * (1.0 / 9007199254740992.0); }
    double range(double lo, double hi) { return lo + (hi - lo) * next(); }
}

struct Bounds { double x0, x1, y0, y1; }
struct Limb { Pt origin; double deg; double len; double w; }
struct Arc { Pt a, c, b; double w; }

void curve(ref Appender!string app, Pt a, Pt c, Pt b, double w, string color, double opacity) {
    put(app, format(`<path d="M %.1f %.1f Q %.1f %.1f %.1f %.1f" fill="none" stroke="%s" stroke-width="%.1f" stroke-linecap="round" opacity="%.2f"/>`,
        a.x, a.y, c.x, c.y, b.x, b.y, color, w, opacity));
}

void blockAt(ref Appender!string app, Pt c, double size, string fill, string stroke = "none", double sw = 0) {
    put(app, format(`<rect x="%.1f" y="%.1f" width="%.1f" height="%.1f" rx="2" fill="%s" stroke="%s" stroke-width="%.1f"/>`,
        c.x - size / 2, c.y - size / 2, size, size, fill, stroke, sw));
}

void sharedTerminal(ref Appender!string app, ref Rng rng, Pt p, double angle, double len, double w, Bounds bounds) {
    Pt dir = Pt(cos(angle), sin(angle));
    Pt q = Pt(clamp(p.x + dir.x * len, bounds.x0, bounds.x1), clamp(p.y + dir.y * len, bounds.y0, bounds.y1));
    Pt perp = Pt(-dir.y, dir.x);
    Pt mid = Pt((p.x + q.x) / 2, (p.y + q.y) / 2);
    double bend = len * 0.30;
    curve(app, p, Pt(mid.x + perp.x * bend, mid.y + perp.y * bend), q, w * 0.66, cream, 0.85);
    curve(app, p, Pt(mid.x - perp.x * bend, mid.y - perp.y * bend), q, w * 0.66, cream, 0.75);
    blockAt(app, q, 16, vermilion, cream, 2.5);
}

void branch(ref Appender!string app, ref Rng rng, Pt p, double angle, double len, double w,
        int depth, Bounds bounds, Pt focus, bool root, double drift) {
    // Grow two short, gently curving segments, then fork. Forking only after
    // several segments keeps limbs smooth instead of zigzag.
    string col;
    double op;
    // One vermilion silhouette; depth fades by opacity instead of a second hue.
    col = vermilion;
    op = depth >= 3 ? 0.97 : depth == 2 ? 0.90 : depth == 1 ? 0.82 : 0.70;
    double a = angle;
    Pt cur = p;
    enum segs = 2;
    foreach (s; 0 .. segs) {
        a += drift;
        double segLen = len / segs * rng.range(0.9, 1.1);
        Pt dir = Pt(cos(a), sin(a));
        Pt end = Pt(cur.x + dir.x * segLen, cur.y + dir.y * segLen);
        bool outside = end.x < bounds.x0 + 18 || end.x > bounds.x1 - 18
            || end.y < bounds.y0 + 18 || end.y > bounds.y1 - 18;
        if (outside) {
            // Bend along the boundary instead of hooking back toward a focus.
            if (end.y < bounds.y0 + 18 && dir.y < 0)
                a += dir.x >= 0 ? 0.30 : -0.30;
            else if (end.y > bounds.y1 - 18 && dir.y > 0)
                a += dir.x >= 0 ? -0.30 : 0.30;
            if (end.x < bounds.x0 + 18 && dir.x < 0)
                a += dir.y >= 0 ? -0.30 : 0.30;
            else if (end.x > bounds.x1 - 18 && dir.x > 0)
                a += dir.y >= 0 ? 0.30 : -0.30;
            dir = Pt(cos(a), sin(a));
            end = Pt(cur.x + dir.x * segLen, cur.y + dir.y * segLen);
        }
        end.x = clamp(end.x, bounds.x0, bounds.x1);
        end.y = clamp(end.y, bounds.y0, bounds.y1);
        Pt perp = Pt(-dir.y, dir.x);
        double bend = rng.range(-0.03, 0.03) * segLen;
        Pt ctrl = Pt((cur.x + end.x) / 2 + perp.x * bend, (cur.y + end.y) / 2 + perp.y * bend);
        curve(app, cur, ctrl, end, w * (s == 0 ? 1.0 : 0.85), col, op);
        cur = end;
    }
    if (depth == 0) {
        if (rng.next() < (root ? 0.10 : 0.02)) {
            sharedTerminal(app, rng, cur, a, len * 0.9, w * 0.8, bounds);
            return;
        }
        if (rng.next() < (root ? 0.22 : 0.05)) {
            double sz = root ? rng.range(9, 13) : rng.range(7, 10.5);
            if (root && rng.next() < 0.20)
                blockAt(app, cur, sz, vermilion, cream, 1.5);
            else
                blockAt(app, cur, sz, cream);
        }
        return;
    }
    double r = rng.next();
    if (r < 0.85) {
        double s = rng.range(0.15, 0.28);
        branch(app, rng, cur, a - s, len * rng.range(0.72, 0.80), w * 0.72, depth - 1, bounds, focus, root, drift + rng.range(-0.02, 0.02));
        branch(app, rng, cur, a + s, len * rng.range(0.72, 0.80), w * 0.72, depth - 1, bounds, focus, root, drift + rng.range(-0.02, 0.02));
    } else if (r < 0.92) {
        double s = rng.range(0.17, 0.30);
        branch(app, rng, cur, a - s, len * rng.range(0.72, 0.80), w * 0.72, depth - 1, bounds, focus, root, drift + rng.range(-0.02, 0.02));
        branch(app, rng, cur, a, len * rng.range(0.72, 0.80), w * 0.66, depth - 1, bounds, focus, root, drift + rng.range(-0.02, 0.02));
        branch(app, rng, cur, a + s, len * rng.range(0.72, 0.80), w * 0.72, depth - 1, bounds, focus, root, drift + rng.range(-0.02, 0.02));
    } else {
        branch(app, rng, cur, a + rng.range(-0.06, 0.06), len * rng.range(0.78, 0.86), w * 0.85, depth - 1, bounds, focus, root, drift + rng.range(-0.02, 0.02));
    }
}

string heroSVG() {
    auto app = appender!string();
    auto rng = Rng(0x9e3779b97f4a7c15UL);
    put(app, "<?xml version=\"1.0\" encoding=\"UTF-8\"?>\n");
    put(app, `<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 1600 400" width="1600" height="400" role="img" aria-label="bloodtrees">`);
    put(app, `<title>bloodtrees</title><desc>A vermilion branching tree whose twigs and roots end in disk blocks.</desc>`);
    put(app, format(`<rect width="1600" height="400" fill="%s"/>`, bg));
    foreach (y; [336.0, 366.0])
        put(app, format(`<path d="M 64 %.1f H 1536" fill="none" stroke="%s" stroke-width="2" opacity="0.55"/>`, y, strata));

    // Leave breathing room at the tips without moving the ground line.
    put(app, `<g transform="translate(0 35.28) scale(1 .88)">`);
    // Roots first, over the strata, ending in blocks below the ground line.
    auto rootBounds = Bounds(800, 1552, 290, 390);
    Pt rootFocus = Pt(1130, 338);
    Limb[] roots = [
        Limb(Pt(1122, 292), 128, 42, 8),
        Limb(Pt(1132, 294), 96, 46, 9),
        Limb(Pt(1140, 292), 62, 44, 8),
        Limb(Pt(1120, 292), 158, 36, 6),
        Limb(Pt(1144, 292), 28, 34, 6),
    ];
    foreach (limb; roots)
        branch(app, rng, limb.origin, limb.deg * PI / 180, limb.len, limb.w, 3, rootBounds, rootFocus, true, rng.range(-0.03, 0.03));

    // Ground line, then the tapered trunk over the root origins.
    put(app, format(`<path d="M 64 294 H 1536" fill="none" stroke="%s" stroke-width="3" stroke-linecap="round"/>`, vermilion));
    // Tapered trunk: sample a quadratic curve so width steps stay invisible.
    Pt tp0 = Pt(1130, 294), tp1 = Pt(1110, 180), tp2 = Pt(1104, 92);
    Pt tpPrev;
    foreach (k; 0 .. 13) {
        double t = cast(double)k / 12;
        double u = 1 - t;
        Pt tp = Pt(u * u * tp0.x + 2 * u * t * tp1.x + t * t * tp2.x,
                   u * u * tp0.y + 2 * u * t * tp1.y + t * t * tp2.y);
        if (k > 0) {
            Pt tpMid = Pt((tpPrev.x + tp.x) / 2, (tpPrev.y + tp.y) / 2);
            curve(app, tpPrev, tpMid, tp, 24 - 16 * t, vermilion, 1.0);
        }
        tpPrev = tp;
    }

    // Major limbs are hand-placed tapered arcs; recursive twigs grow from
    // their outer half so the crown reads as one deliberate tree.
    auto canopyBounds = Bounds(730, 1565, 14, 290);
    Pt focus = Pt(1115, 150);
    Arc[] arcs = [
        Arc(Pt(1108, 120), Pt(1045, 70), Pt(985, 60), 11),
        Arc(Pt(1106, 105), Pt(1115, 45), Pt(1135, 28), 10),
        Arc(Pt(1109, 125), Pt(1195, 80), Pt(1285, 55), 11),
        Arc(Pt(1112, 165), Pt(1020, 135), Pt(905, 150), 10),
        Arc(Pt(1113, 170), Pt(1215, 140), Pt(1345, 155), 10),
        Arc(Pt(1116, 205), Pt(1025, 205), Pt(925, 235), 8),
        Arc(Pt(1117, 210), Pt(1225, 215), Pt(1340, 245), 8),
        Arc(Pt(1110, 145), Pt(1085, 95), Pt(1040, 95), 7),
        Arc(Pt(1111, 150), Pt(1170, 105), Pt(1235, 110), 7),
    ];
    foreach (arc; arcs) {
        Pt prevA;
        foreach (k; 0 .. 9) {
            double t = cast(double)k / 8;
            double u = 1 - t;
            Pt pt = Pt(u * u * arc.a.x + 2 * u * t * arc.c.x + t * t * arc.b.x,
                       u * u * arc.a.y + 2 * u * t * arc.c.y + t * t * arc.b.y);
            if (k > 0) {
                Pt mid = Pt((prevA.x + pt.x) / 2, (prevA.y + pt.y) / 2);
                curve(app, prevA, mid, pt, arc.w * (1 - 0.72 * t), vermilion, 0.97);
            }
            if (k == 3 || k == 5 || k == 6 || k == 8) {
                double tx = 2 * u * (arc.c.x - arc.a.x) + 2 * t * (arc.b.x - arc.c.x);
                double ty = 2 * u * (arc.c.y - arc.a.y) + 2 * t * (arc.b.y - arc.c.y);
                double ta = atan2(ty, tx);
                if (k == 8) {
                    branch(app, rng, pt, ta + rng.range(-0.25, 0.25), rng.range(22, 30), 3.4, 3, canopyBounds, focus, false, rng.range(-0.03, 0.03));
                } else {
                    double side = rng.next() < 0.5 ? -1 : 1;
                    double twigAngle = ta + side * rng.range(0.30, 0.60);
                    if (sin(twigAngle) > 0.3)
                        twigAngle = ta - (twigAngle - ta);
                    branch(app, rng, pt, twigAngle, rng.range(24, 34), 4.2, 3, canopyBounds, focus, false, rng.range(-0.03, 0.03));
                }
            }
            prevA = pt;
        }
    }

    put(app, `</g>`);
    // Wordmark and a row of disk-block accents beneath it.
    put(app, format(`<text x="64" y="238" font-family="Helvetica Neue, Helvetica, Arial, sans-serif" font-size="128" font-weight="700" letter-spacing="-3" fill="%s">bloodtrees</text>`, cream));
    blockAt(app, Pt(76, 262), 15, vermilion);
    blockAt(app, Pt(99, 262), 15, cream);
    blockAt(app, Pt(122, 262), 15, "none", cream, 2);
    put(app, `</svg>`);
    return app.data;
}

void text(ref Appender!string app, double x, double y, string s, double size, string fill,
        double weight = 400, string anchor = "start", double ls = 0) {
    put(app, format(`<text x="%.1f" y="%.1f" text-anchor="%s" font-family="Helvetica Neue, Helvetica, Arial, sans-serif" font-size="%.1f" font-weight="%.0f" letter-spacing="%.1f" fill="%s">%s</text>`,
        x, y, anchor, size, weight, ls, fill, s));
}

void connector(ref Appender!string app, double x1, double y1, double x2, double y2, string color, double w, double op) {
    put(app, format(`<path d="M %.1f %.1f L %.1f %.1f" fill="none" stroke="%s" stroke-width="%.1f" stroke-linecap="round" opacity="%.2f"/>`,
        x1, y1, x2, y2, color, w, op));
}

void cell(ref Appender!string app, double x, double y, double w, double h, string fill,
        string stroke, double sw, string label, string labelFill) {
    put(app, format(`<rect x="%.1f" y="%.1f" width="%.1f" height="%.1f" rx="8" fill="%s" stroke="%s" stroke-width="%.1f"/>`,
        x, y, w, h, fill, stroke, sw));
    if (label.length)
        text(app, x + w / 2, y + h / 2 + 9, label, 24, labelFill, 700, "middle");
}

string sharingSVG() {
    auto app = appender!string();
    put(app, "<?xml version=\"1.0\" encoding=\"UTF-8\"?>\n");
    put(app, `<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 1280 720" width="1280" height="720" role="img" aria-label="Two files share disk blocks until one is edited">`);
    put(app, `<title>Shared blocks, split on write</title><desc>Before: file a and file b point at the same disk blocks. After file a is edited, only its changed block is copied; file b keeps the original.</desc>`);
    put(app, format(`<rect width="1280" height="720" fill="%s"/>`, bg));

    text(app, 56, 62, "one block, two files", 42, cream, 700, "start", -0.5);
    text(app, 56, 94, "Both files are writable. Their data starts out shared.", 21, taupe);
    // Legend, top right.
    put(app, format(`<rect x="982" y="40" width="18" height="18" rx="3" fill="%s"/>`, vermilion));
    text(app, 1010, 55, "shared", 20, cream);
    put(app, format(`<rect x="982" y="70" width="18" height="18" rx="3" fill="%s" stroke="%s" stroke-width="2"/>`, cream, vermilion));
    text(app, 1010, 85, "private copy", 20, cream);
    put(app, format(`<path d="M 56 116 H 1224" fill="none" stroke="%s" stroke-width="1.5"/>`, panelStroke));

    enum double pw = 544, bw = 108, bh = 58, gap = 12;
    enum double aY = 226, bY = 334, dY = 442;
    string[] nums = ["1", "2", "3", "4"];

    foreach (pi, px; [48.0, 688.0]) {
        bool after = pi == 1;
        double rowX0 = px + 38;
        double cx(int i) { return rowX0 + i * (bw + gap) + bw / 2; }

        put(app, format(`<rect x="%.1f" y="136" width="%.1f" height="470" rx="18" fill="%s" stroke="%s" stroke-width="1.5"/>`,
            px, pw, panelFill, panelStroke));
        put(app, format(`<rect x="%.1f" y="158" width="14" height="14" rx="3" fill="%s"/>`, px + 28, vermilion));
        text(app, px + 52, 171, after ? "after edit" : "before", 24, cream, 700);

        // Connectors first, underneath the blocks.
        foreach (i; 0 .. 4) {
            if (!after || i != 2)
                connector(app, cx(i), aY + bh, cx(i), bY, cream, 2.5, 0.35);
            connector(app, cx(i), bY + bh, cx(i), dY, vermilion, 3, 0.75);
        }
        if (after) {
            // File a's edited connector elbows around file b's row (through the
            // aligned gaps) down to its new private block below the disk row.
            double gx = rowX0 + 2 * (bw + gap) + bw + gap / 2;
            put(app, format(`<path d="M %.1f %.1f V 309 H %.1f V 512" fill="none" stroke="%s" stroke-width="3" stroke-linecap="round"/>`,
                cx(2), aY + bh, gx, cream));
            put(app, format(`<polygon points="%.1f,512 %.1f,499 %.1f,499" fill="%s"/>`, gx, gx - 8, gx + 8, cream));
        }

        text(app, px + 38, 214, after ? "file a - edited" : "file a", 20, after ? cream : taupe, after ? 600 : 400, "start", 1);
        text(app, px + 38, 322, "file b", 20, taupe, 400, "start", 1);
        text(app, px + 38, 430, "disk", 20, taupe, 400, "start", 1);

        foreach (i; 0 .. 4) {
            double x = rowX0 + i * (bw + gap);
            bool edited = after && i == 2;
            cell(app, x, aY, bw, bh, edited ? cream : vermilion, edited ? vermilion : "none", edited ? 4 : 0, nums[i], dark);
            cell(app, x, bY, bw, bh, vermilion, "none", 0, nums[i], dark);
            cell(app, x, dY, bw, bh, vermilion, "none", 0, nums[i], dark);
        }

        if (!after) {
            text(app, px + pw / 2, 548, "both files use the same four blocks", 21, taupe, 400, "middle");
        } else {
            double gx = rowX0 + 2 * (bw + gap) + bw + gap / 2;
            cell(app, gx - 56, 512, 112, 44, cream, vermilion, 3, "3'", dark);
            text(app, gx, 584, "file a's copy", 20, cream, 600, "middle");
        }
    }

    // Arrow between the panels.
    put(app, format(`<path d="M 602 371 H 660" fill="none" stroke="%s" stroke-width="6" stroke-linecap="round"/>`, vermilion));
    put(app, format(`<polygon points="678,371 660,360 660,382" fill="%s"/>`, vermilion));
    text(app, 640, 338, "edit", 21, cream, 600, "middle");
    text(app, 640, 362, "file a", 21, cream, 600, "middle");

    text(app, 640, 664, "file b keeps its original data", 27, cream, 600, "middle");
    put(app, format(`<rect x="580" y="678" width="120" height="4" rx="2" fill="%s"/>`, vermilion));
    put(app, `</svg>`);
    return app.data;
}

// A woodcut cross-section. The rings are decorative, not a second scale.
string ringsSVG() {
    auto app = appender!string();
    put(app, `<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 1440 395" width="1440" height="395" role="img">
<title>One part in 1,024</title>
<desc>On Btrfs, after editing sixteen files, btree used 64 KiB of private file extents to Git's 64 MiB.</desc>
<rect width="1440" height="395" fill="#f3e9d7"/>`);
    auto rng = Rng(0x3ad3b8);
    foreach (k; 1 .. 50) {
        double r = k * 7.4;
        double w = (k % 6 == 0 ? 3.8 : 1.9) + rng.range(-0.5, 0.4);
        string ink = k < 6 || (k >= 21 && k <= 24) ? vermilion : dark;
        put(app, format(`<path fill="none" stroke="%s" stroke-width="%.2f" d="M`, ink, w));
        foreach (i; 0 .. 180) {
            double a = 2 * PI * i / 180;
            double f = r * (1 + 0.055*cos(3*a + r/210) + 0.04*sin(5*a - r/100) + 0.02*sin(8*a)
                                + 0.013*cos(12*a + r/90)) + rng.range(-0.55, 0.55);
            double x = 1150 + 1.11*f*cos(a) + 0.13*r + 0.1*f*sin(a);
            double y = 183 + 0.89*f*sin(a) + 0.12*r;
            put(app, format("%.1f,%.1f ", x, y));
        }
        put(app, `Z"/>`);
    }
    put(app, `<circle cx="1150" cy="183" r="6" fill="#e8442a"/>`);
    blockAt(app, Pt(69, 57), 19, vermilion);
    text(app, 95, 66, "EXCLUSIVE FILE DATA    /    BTRFS", 25, dark, 700, "start", 2.5);
    text(app, 48, 225, "1", 164, dark, 700);
    text(app, 160, 225, "/", 164, vermilion, 400);
    text(app, 236, 225, "1,024", 164, dark, 700, "start", -6);
    text(app, 58, 303, "64 KiB for btree. 64 MiB for Git.", 39, dark, 700, "start", -0.8);
    text(app, 60, 353, "After 16 in-place edits of 4 KiB each.", 31, dark);
    put(app, `</svg>`);
    return app.data;
}

int main() {
    string outDir = dirName(__FILE__);
    if (outDir.length == 0)
        outDir = ".";
    mkdirRecurse(outDir);
    string heroPath = buildPath(outDir, "hero.svg");
    string sharingPath = buildPath(outDir, "sharing.svg");
    string ringsPath = buildPath(outDir, "rings.svg");
    write(heroPath, heroSVG());
    write(sharingPath, sharingSVG());
    write(ringsPath, ringsSVG());
    writeln("wrote ", heroPath);
    writeln("wrote ", sharingPath);
    writeln("wrote ", ringsPath);
    return 0;
}
