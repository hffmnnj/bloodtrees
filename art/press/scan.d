/// The companion sheet for the sparse-index survey: one folder in leaf above a
/// seedbed of the folders left closed. Every leaf and every seed is one index
/// entry, and every quantity is derived from bench/sparse_million.json.
///
///     ldc2 -i -Iart -run art/press/scan.d
module press.scan;

import press.type;
import std.algorithm : equal, map, max, min, sort;
import std.array : appender;
import std.exception : enforce;
import std.format : format;
import std.math : abs, atan2, ceil, cos, hypot, PI, pow, round, sin, sqrt;

private:

struct Survey {
    long paths, files, closed, entries, checkouts, runs;
    double ms;
}

Survey survey(string file = "bench/sparse_million.json") {
    auto data = load(file);
    long count(string key) {
        return cast(long) number(data[key]);
    }

    Survey s = {paths: count("paths_per_tree"), files: count("selected"), entries: count("entries")};
    enforce(s.files > 0 && s.entries > s.files, "Expected files and closed folders in the index");
    s.closed = s.entries - s.files;
    // The fixture gives every folder as many files as the open one holds.
    enforce(s.paths == (s.closed + 1) * s.files, "A seed no longer stands for a folder of " ~ file);

    const before = count("before"), after = count("after");
    enforce(after > 0 && before % after == 0 && before > after && count("predicted") == before - after,
            "Cannot derive the number of checkouts");
    s.checkouts = before / after;

    enforce(data["columns"].array.map!(v => v.str)
            .equal(["tool", "elapsed_ms", "peak_process_kib", "output_blocks"]), "Sample columns moved");
    auto space = data["results"]["space"];
    double[] times;
    foreach (sample; space["samples"].array) {
        if (sample[0].str != "btree") continue;
        enforce(number(sample[3]) == 0, "The survey wrote blocks");
        times ~= number(sample[1]);
    }
    enforce(times.length > 0, "No btree samples");
    times.sort;
    s.ms = (times[($ - 1) / 2] + times[$ / 2]) / 2;
    s.runs = times.length;
    enforce(abs(s.ms - number(space["medians"]["btree"][0])) < .001, "Median disagrees with its samples");
    return s;
}

/// 2097152 -> "2,097,152"
string grouped(long n) {
    return n < 1000 ? format("%d", n) : grouped(n / 1000) ~ format(",%03d", n % 1000);
}

/// Xorshift keeps the drawing identical on every compiler and platform.
struct Seed {
    uint state = 0x5B1D_7E35;

    double between(double low, double high) {
        state ^= state << 13;
        state ^= state >> 17;
        state ^= state << 5;
        return low + (high - low) * ((state >> 8) / cast(double)(1 << 24));
    }
}

struct Point {
    double x, y;
}

/// One lobe of the crown, relative to its center.
struct Clump {
    double x, y, rx, ry;
}

/// Blue noise inside a lobed crown: one point per file.
Point[] foliage(ref Seed seed, Point center, const Clump[] clumps, size_t count) {
    double whole = 0;
    foreach (c; clumps) whole += c.rx * c.ry;
    Point[] points;
    foreach (i; 0 .. count) {
        Point best;
        double room = -1;
        foreach (attempt; 0 .. 14) {
            double pick = seed.between(0, whole);
            size_t k;
            while (k + 1 < clumps.length && pick > clumps[k].rx * clumps[k].ry) {
                pick -= clumps[k].rx * clumps[k].ry;
                ++k;
            }
            const r = sqrt(seed.between(0, 1)), a = seed.between(0, 2 * PI);
            const p = Point(center.x + clumps[k].x + cos(a) * r * clumps[k].rx,
                    center.y + clumps[k].y + sin(a) * r * clumps[k].ry);
            double nearest = double.max;
            foreach (q; points) nearest = min(nearest, hypot(p.x - q.x, p.y - q.y));
            if (nearest > room) {
                room = nearest;
                best = p;
            }
        }
        points ~= best;
    }
    return points;
}

struct Node {
    Point at;
    size_t parent;
    double girth = 0;
}

/// Space colonization: limbs grow toward the leaves that still need one.
Node[] colonize(ref Seed seed, Point base, double fork, const Point[] leaves, double step, out size_t[] holder) {
    Node[] nodes = [Node(base, 0)];
    while (nodes[$ - 1].at.y - step > fork)
        nodes ~= Node(Point(base.x + 2.2 * sin((base.y - nodes[$ - 1].at.y) / 34), nodes[$ - 1].at.y - step),
                nodes.length - 1);

    auto reached = new bool[leaves.length];
    const kill = step * 1.6;
    foreach (iteration; 0 .. 600) {
        auto pull = new Point[nodes.length];
        auto wanted = new uint[nodes.length];
        foreach (ref p; pull) p = Point(0, 0);
        bool waiting;
        foreach (i, leaf; leaves) {
            if (reached[i]) continue;
            size_t best;
            double d = double.max;
            foreach (j, n; nodes) {
                const dist = hypot(leaf.x - n.at.x, leaf.y - n.at.y);
                if (dist < d) {
                    d = dist;
                    best = j;
                }
            }
            if (d <= kill) {
                reached[i] = true;
                continue;
            }
            pull[best].x += (leaf.x - nodes[best].at.x) / d;
            pull[best].y += (leaf.y - nodes[best].at.y) / d;
            ++wanted[best];
            waiting = true;
        }
        if (!waiting) break;
        const grown = nodes.length;
        foreach (j; 0 .. grown) {
            if (!wanted[j]) continue;
            double dx = pull[j].x / wanted[j], dy = pull[j].y / wanted[j] - .16;
            dx += seed.between(-.08, .08);
            const len = hypot(dx, dy);
            if (len < 1e-6) continue;
            const next = Point(nodes[j].at.x + dx / len * step, nodes[j].at.y + dy / len * step);
            bool crowded;
            foreach (n; nodes)
                if (hypot(next.x - n.at.x, next.y - n.at.y) < step * .45) {
                    crowded = true;
                    break;
                }
            if (!crowded) nodes ~= Node(next, j);
        }
        if (nodes.length == grown) break;
    }

    holder = new size_t[leaves.length];
    foreach (i, leaf; leaves) {
        double d = double.max;
        foreach (j, n; nodes) {
            const dist = hypot(leaf.x - n.at.x, leaf.y - n.at.y);
            if (dist < d) {
                d = dist;
                holder[i] = j;
            }
        }
        enforce(d < step * 6, "A leaf was left without a twig");
    }
    return nodes;
}

/// The pipe model: every limb is as thick as the leaves it feeds require.
void thicken(Node[] nodes, const size_t[] holder, double tip) {
    enum n = 2.35;
    auto flow = new double[nodes.length];
    flow[] = 0;
    foreach (j; holder) flow[j] += pow(tip, n);
    for (size_t i = nodes.length - 1; i > 0; --i) flow[nodes[i].parent] += flow[i];
    foreach (i, ref node; nodes) node.girth = 2 * pow(flow[i], 1 / n);
}

/// Settles the zigzag that stepwise growth leaves behind.
void smooth(Node[] nodes, int passes) {
    foreach (pass; 0 .. passes) {
        auto sum = new Point[nodes.length];
        auto weight = new double[nodes.length];
        foreach (ref p; sum) p = Point(0, 0);
        weight[] = 0;
        foreach (i; 1 .. nodes.length) {
            const p = nodes[i].parent;
            const w = max(.05, nodes[i].girth);
            sum[p].x += nodes[i].at.x * w;
            sum[p].y += nodes[i].at.y * w;
            weight[p] += w;
        }
        foreach (i; 1 .. nodes.length) {
            if (weight[i] == 0) continue;
            const up = nodes[nodes[i].parent].at;
            const child = Point(sum[i].x / weight[i], sum[i].y / weight[i]);
            nodes[i].at = Point((up.x + 2 * nodes[i].at.x + child.x) / 4, (up.y + 2 * nodes[i].at.y + child.y) / 4);
        }
    }
}

string tenth(double v) {
    auto s = format("%.1f", v);
    if (s[$ - 2 .. $] == ".0") s = s[0 .. $ - 2];
    return s == "-0" ? "0" : s;
}

/// The last node of the single stem, where the first limbs part.
size_t forkOf(const Node[] nodes) {
    size_t at;
    while (true) {
        size_t next, children;
        foreach (i; at + 1 .. nodes.length)
            if (nodes[i].parent == at && nodes[i].girth > 0) {
                next = i;
                ++children;
            }
        if (children != 1) return at;
        at = next;
    }
}

/// The bole as one smooth shape, swelling into its root flare.
void bole(Doc d, const Node[] nodes, size_t fork, double center, double soil) {
    const top = nodes[fork].at;
    const half = nodes[fork].girth / 2;
    enum steps = 40;
    auto left = appender!string, right = appender!(string[]);
    foreach (i; 0 .. steps + 1) {
        const t = i / cast(double) steps;
        const y = top.y + t * (soil - top.y);
        const x = top.x + (center - top.x) * t + 2.4 * sin(t * PI);
        const w = half * (1 + .35 * pow(t, 2) + 2.1 * pow(t, 11));
        left.put(format("%s%s %s", i ? "L" : "M", tenth(x - w), tenth(y)));
        right.put(format("L%s %s", tenth(x + w), tenth(y)));
    }
    foreach_reverse (point; right.data) left.put(point);
    d.path(left.data ~ "Z", "bole");
    d.put(format(`<circle cx="%s" cy="%s" r="%s" class="bole"/>`, num(top.x), num(top.y), num(half)));
    // Cut lines, as an engraver would score the bark.
    const h = soil - top.y;
    d.path(format("M%s %sq%s %s %s %sM%s %sq%s %s %s %sM%s %sq%s %s %s %s",
            num(center - half * .7), num(soil - 7), num(half * .5), num(-h * .2), num(half * .1), num(-h * .42),
            num(center + half * .05), num(soil - h * .24), num(half * .5), num(-h * .18), num(half * .1), num(-h * .4),
            num(center + half * .75), num(soil - 5), num(-half * .2), num(-h * .14), num(0), num(-h * .28)),
            "grain", 1.3);
}

/// Branches above the fork, batched into one path for each rounded width.
void limbs(Doc d, const Node[] nodes, size_t fork) {
    string[long] strokes;
    foreach (i; fork + 1 .. nodes.length) {
        if (nodes[i].girth <= 0) continue; // feeds no leaf
        const from = nodes[nodes[i].parent].at, to = nodes[i].at;
        const key = cast(long) round(max(1.0, nodes[i].girth) * 2);
        strokes[key] ~= format("M%s %sL%s %s", tenth(from.x), tenth(from.y), tenth(to.x), tenth(to.y));
    }
    auto widths = strokes.keys;
    widths.sort!((a, b) => a > b);
    foreach (w; widths) d.path(strokes[w], "limb", w / 2.0);
}

/// One maple leaf for each file, on its own petiole, hung from the nearest twig.
void crown(Doc d, ref Seed seed, const Node[] nodes, const Point[] leaves, const size_t[] holder, double size) {
    static struct Leaf {
        Point at;
        double turn, scale;
        int tone;
    }

    auto petioles = appender!string;
    Leaf[] placed;
    foreach (i, at; leaves) {
        const twig = nodes[holder[i]].at;
        double dx = at.x - twig.x, dy = at.y - twig.y;
        const len = max(1e-6, hypot(dx, dy));
        // Leaves lean away from their twig and sag a little.
        const turn = atan2(dy / len + .35, dx / len) * 180 / PI + 90 + seed.between(-30, 30);
        const scale = size * seed.between(.82, 1.14);
        const roll = seed.between(0, 1);
        placed ~= Leaf(at, turn, scale, roll < .2 ? 1 : roll < .4 ? 2 : 0);
        petioles.put(format("M%s %sL%s %s", tenth(twig.x), tenth(twig.y), tenth(at.x), tenth(at.y)));
    }
    d.path(petioles.data, "limb", 1);
    placed.sort!((a, b) => a.at.y > b.at.y);
    static immutable tones = ["l0", "l1", "l2"];
    foreach (leaf; placed)
        d.put(format(`<use href="#lf" class="%s" transform="translate(%s %s) rotate(%s) scale(%.2f)"/>`,
                tones[leaf.tone], tenth(leaf.at.x), tenth(leaf.at.y), cast(long) round(leaf.turn), leaf.scale));
}

/// Teardrop seeds in sixteen tilts, each one closed curve from its tip.
string[16] seedShapes(double length) {
    string[16] shapes;
    foreach (i, ref shape; shapes) {
        const a = (i - 7.5) * 5.5 * PI / 180;
        const reach = length * 4 / 3, spread = length * 1.14;
        string control(double x, double y) {
            return tenth(x * cos(a) - y * sin(a)) ~ " " ~ tenth(x * sin(a) + y * cos(a));
        }

        shape = "c" ~ control(spread, reach) ~ " " ~ control(-spread, reach) ~ " 0 0z";
    }
    return shapes;
}

struct Bed {
    double x, y, pitch;
    size_t columns;
}

/// The closed folders in rows. One place is left for the seed that grew.
Point seedbed(Doc d, ref Seed seed, const Bed bed, size_t places, size_t open, double length) {
    const shapes = seedShapes(length);
    auto dormant = appender!string;
    Point sprouted;
    size_t drawn;
    foreach (i; 0 .. places) {
        const x = bed.x + (i % bed.columns) * bed.pitch;
        const y = bed.y + (i / bed.columns) * bed.pitch;
        if (i == open) {
            sprouted = Point(x, y);
            continue;
        }
        const tip = y - length / 2 + seed.between(-.5, .5);
        dormant.put(format("M%s %s%s", tenth(x + seed.between(-.5, .5)), tenth(tip),
                shapes[cast(size_t) seed.between(0, shapes.length)]));
        ++drawn;
    }
    enforce(drawn == places - 1);
    d.path(dormant.data, "seed");
    return sprouted;
}

void fits(Doc d, string s, double size, const ref Face face, double room, double tracking = 0) {
    enforce(d.measure(s, size, face, tracking) <= room, "Line overflows the sheet: " ~ s);
}

/// A large figure with its unit set small beside it, as on the plates.
double figure(Doc d, ref Faces faces, string value, string unit, double x, double y, double size, string cls,
        Anchor anchor = Anchor.start) {
    const small = size * .42;
    const gap = unit.length ? size * .1 : 0;
    const width = d.measure(value, size, faces.serif) + (unit.length ? d.measure(unit, small, faces.serif) + gap : 0);
    if (anchor == Anchor.end) x -= width;
    const w = d.text(value, x, y, size, faces.serif, cls);
    if (unit.length) d.text(unit, x + w + gap, y, small, faces.serif, "soft");
    return width;
}

enum styles = `
.limb{fill:none;stroke:#2A1B15;stroke-linecap:round;stroke-linejoin:round}
.bole{fill:#2A1B15}
.seed{fill:#8E725E}
.grain{fill:none;stroke:#F2E8D7;stroke-linecap:round;opacity:.45}
.l0{fill:#C22D16}.l1{fill:#9E2412}.l2{fill:#DA4A2B}
.l0,.l1,.l2{stroke:#F2E8D7;stroke-width:.9;stroke-linejoin:round}
.husk{fill:#C22D16}
@media (prefers-color-scheme:dark){
.limb{stroke:#BFA893}.bole{fill:#BFA893}.seed{fill:#8A7362}.grain{stroke:#171110}
.l0{fill:#FF6041}.l1{fill:#D9452B}.l2{fill:#FF8466}
.l0,.l1,.l2{stroke:#171110}.husk{fill:#FF6041}}`;

public void scan(ref Faces faces, bool narrow) {
    const s = survey();
    const paths = grouped(s.paths), files = grouped(s.files), closed = grouped(s.closed),
        entries = grouped(s.entries), each = grouped(s.paths / (s.closed + 1));

    const width = narrow ? 600.0 : 1200.0;
    const margin = narrow ? 36.0 : 56.0;
    const soil = narrow ? 764.0 : 592.0;
    const places = cast(size_t)(s.closed + 1);
    // Twice as wide as tall on the wide sheet, square on the narrow one.
    const columns = cast(size_t) ceil(sqrt(cast(double) places * (narrow ? 1 : 4)));
    const rows = (places + columns - 1) / columns;
    const pitch = (width - 2 * (narrow ? 38 : 60)) / (columns - 1);
    enforce(pitch > 5.5 && rows * pitch < (narrow ? 540 : 290), "The seedbed no longer fits the sheet");
    const Bed bed = {(width - (columns - 1) * pitch) / 2, soil + 18, pitch, columns};
    const bedEnd = bed.y + (rows - 1) * pitch;
    const height = bedEnd + (narrow ? 188 : 112);

    auto d = new Doc(width, round(height), faces);
    d.css = styles;
    d.defs = `<path id="lf" d="` ~ leafPath ~ `"/>`;
    d.plate("SPARSE INDEX  ·  " ~ paths ~ " PATHS", "",
            narrow ? ["One folder in leaf.", "The rest stay seeds."] : ["One folder in leaf. The rest stay seeds."],
            narrow);
    fits(d, narrow ? "The rest stay seeds." : "One folder in leaf. The rest stay seeds.", narrow ? 58 : 66,
            faces.serif, width - 2 * margin + 4);

    // The arithmetic of the index, said once.
    const terms = format("%s files + %s closed folders", files, closed);
    const sum = format("= %s index entries in each checkout", entries);
    if (narrow) {
        fits(d, terms, 25, faces.sans, width - 2 * margin);
        fits(d, sum, 25, faces.bold, width - 2 * margin);
        d.text(terms, margin, 214, 25, faces.sans, "soft");
        d.text(sum, margin, 247, 25, faces.bold, "ink");
    } else {
        const w = d.text(terms, margin, 172, 21, faces.sans, "soft");
        fits(d, sum, 21, faces.bold, width - 2 * margin - w - 8);
        d.text(sum, margin + w + 8, 172, 21, faces.bold, "ink");
    }

    // The open folder: a leaf for every file in it, on limbs sized to carry them.
    Seed seed;
    // Tiers of foliage with sky between them, so the limbs stay in view.
    const Point heart = narrow ? Point(width / 2, 446) : Point(width / 2, 330);
    const Clump[] tiers = narrow
        ? [Clump(2, -128, 96, 44), Clump(-124, -84, 100, 44), Clump(122, -88, 100, 44), Clump(-2, -48, 92, 42),
            Clump(-182, -14, 78, 40), Clump(184, -18, 80, 40), Clump(-90, 20, 92, 40), Clump(94, 22, 92, 40),
            Clump(-172, 70, 80, 34), Clump(174, 72, 80, 34), Clump(4, 40, 66, 34)]
        : [Clump(4, -98, 92, 36), Clump(-124, -66, 102, 36), Clump(130, -72, 100, 36), Clump(-4, -40, 86, 32),
            Clump(-238, -8, 92, 32), Clump(244, -12, 96, 32), Clump(-106, 4, 92, 32), Clump(112, 6, 96, 32),
            Clump(-204, 62, 90, 30), Clump(208, 64, 90, 30), Clump(2, 30, 62, 28)];
    const leaves = foliage(seed, heart, tiers, cast(size_t) s.files);
    enforce(leaves.length == s.files);
    size_t[] holder;
    const fork = narrow ? 608.0 : 484.0;
    auto wood = colonize(seed, Point(width / 2, soil), fork, leaves, narrow ? 9 : 8.5, holder);
    thicken(wood, holder, narrow ? 1.0 : .95);
    smooth(wood, 5);
    const crotch = forkOf(wood);
    const trunk = wood[crotch].girth;
    enforce(crotch > 0 && wood[crotch].at.y < soil - 60, "The tree forks too close to the ground");

    // The soil line, and a root flare where the trunk meets it.
    d.path(format("M%s %sH%s", num(narrow ? 22 : 40), num(soil), num(width - (narrow ? 22 : 40))), "stem", 1.6);
    bole(d, wood, crotch, width / 2, soil);
    limbs(d, wood, crotch);
    crown(d, seed, wood, leaves, holder, narrow ? .92 : .9);

    // Below ground: one seed for every folder left closed, and the one that grew.
    const open = 2 * columns + columns / 2;
    enforce(open < places);
    const home = seedbed(d, seed, bed, places, open, narrow ? 5.6 : 6.8);
    // The one seed that grew, and its taproot.
    d.path(format("M%s %sC%s %s %s %s %s %s", num(width / 2), num(soil), num(width / 2 - 8), num(soil + 14),
            num(home.x + 9), num(home.y - 18), num(home.x), num(home.y - 5)), "sap", 3);
    d.put(format(`<path d="M0 0c13 15-13 15 0 0z" class="husk" transform="translate(%s %s)"/>`, num(home.x),
            num(home.y - 6)));

    // What is checked out, and what the survey cost.
    const time = s.ms < 999.5 ? format("%.0f", s.ms) : format("%.2f", s.ms / 1000);
    const unit = s.ms < 999.5 ? "ms" : "s";
    const linked = s.checkouts - 1;
    if (narrow) {
        const y = soil - 80;
        const left = figure(d, faces, files, "", margin, y, 76, "red");
        d.text("files checked out", margin, y + 32, 22, faces.bold, "ink");
        d.text("one leaf each", margin, y + 60, 21, faces.sans, "soft");
        const right = figure(d, faces, time, unit, width - margin, y, 76, "ink", Anchor.end);
        d.text("to survey", width - margin, y + 32, 22, faces.bold, "ink", Anchor.end);
        d.text(format("%s checkouts", s.checkouts), width - margin, y + 60, 21, faces.sans, "soft", Anchor.end);
        enforce(max(left, right, d.measure("files checked out", 22, faces.bold)) < width / 2 - margin - trunk * 2,
                "A figure runs into the trunk");
    } else {
        const y = soil - 76;
        const left = figure(d, faces, files, "", margin - 3, y, 96, "red");
        d.text("files checked out", margin, y + 32, 19, faces.bold, "ink");
        d.text("one leaf, one index entry", margin, y + 58, 17, faces.sans, "soft");
        const right = figure(d, faces, time, unit, width - margin, y, 96, "ink", Anchor.end);
        d.text(format("to survey %s checkouts", s.checkouts), width - margin, y + 32, 19, faces.bold, "ink",
                Anchor.end);
        d.text(format("primary + %s linked", linked), width - margin, y + 58, 17, faces.sans, "soft", Anchor.end);
        enforce(max(left, right) < width / 2 - margin - 120, "A figure runs into the tree");
    }

    const caption = bedEnd + (narrow ? 58 : 50);
    if (narrow) {
        const w = figure(d, faces, closed, "", margin - 1, caption, 52, "ink");
        d.text("folders stay closed.", margin + w + 14, caption, 23, faces.bold, "ink");
        const line = format("Each seed is one entry for %s paths.", each);
        fits(d, line, 22, faces.sans, width - 2 * margin);
        d.text(line, margin, caption + 40, 22, faces.sans, "soft");
        const string[2] foot = [format("btree space: median of %s runs, primary + %s linked.", s.runs, linked),
            "Linux Btrfs  ·  bench/sparse_million.json"];
        foreach (i, f; foot) {
            fits(d, f, 20, faces.sans, width - 2 * margin);
            d.text(f, margin, caption + 78 + i * 27, 20, faces.sans, "soft");
        }
    } else {
        const w = figure(d, faces, closed, "", margin - 2, caption + 18, 64, "ink");
        d.text("folders stay closed.", margin + w + 14, caption - 6, 19, faces.bold, "ink");
        const line = format("Each seed is one index entry for %s paths.", each);
        d.text(line, margin + w + 14, caption + 18, 17, faces.sans, "soft");
        d.text(format("btree space on Linux Btrfs, median of %s runs", s.runs), width - margin, caption - 6, 17,
                faces.sans, "soft", Anchor.end);
        d.text("bench/sparse_million.json", width - margin, caption + 18, 17, faces.sans, "soft", Anchor.end);
    }

    d.save(narrow ? "art/press/scan-tall.svg" : "art/press/scan-wide.svg",
            "One folder in leaf: surveying a sparse index",
            format("A red maple with %s leaves stands over %s dormant seeds. Each checkout of a %s-path project "
                ~ "has %s files checked out and %s folders left closed, so its sparse index holds %s entries: "
                ~ "one for each leaf and seed. Each closed folder stands for %s paths that are not listed. "
                ~ "btree space surveyed %s checkouts, the primary and %s linked, in %s %s, the median of %s runs.",
                files, closed, paths, files, closed, entries, each, s.checkouts, linked, time, unit, s.runs));
}

void main() {
    auto faces = loadFaces();
    scan(faces, false);
    scan(faces, true);
}
