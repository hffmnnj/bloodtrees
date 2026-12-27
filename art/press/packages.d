/// The dependency trial: four private installs of one compiler, stored five ways. Each
/// evergreen is one linked worktree, and each shadow is the tree itself laid down until its
/// length is the disk that group's node_modules took. Every quantity is derived from
/// bench/dependencies.json.
///
///     ldc2 -i -Iart -run art/press/packages.d [trial.json]
module press.packages;

import press.type;
import std.algorithm : max;
import std.array : appender;
import std.exception : enforce;
import std.format : format;
import std.math : cos, hypot, sin;

private:

struct Policy {
    string key, name, command;
}

/// Five separate groups of four worktrees. No row builds on the row above it.
static immutable Policy[5] policies = [
    Policy("plain", "Independent files", "no compaction"),
    Policy("pool", "Shared blocks", "--pool"),
    Policy("zstd", "Large files compressed once", "--zstd"),
    Policy("small", "Small files too", "--zstd --small-files"),
    Policy("both", "Compressed once, then pooled", "--zstd --small-files, then --pool"),
];

struct Trial {
    string typescript;
    double[5] bytes;
    size_t best;
}

Trial trial(string file) {
    auto data = load(file);
    enforce(number(data["trees_per_mode"]) == 4, "The plate draws four worktrees in every row: " ~ file);
    Trial t = {typescript: data["typescript"].str};
    foreach (i, policy; policies) {
        auto run = data["runs"][policy.key];
        // "Compressed once": of every four identical files, three reuse the first.
        if (i >= 2)
            enforce(number(run["files"]) == 4 * (number(run["files"]) - number(run["reused_files"])),
                    "Identical files no longer share one compressed copy: " ~ policy.key);
        t.bytes[i] = number(run["disk_bytes"]);
        enforce(t.bytes[i] > 0 && (i == 0 || t.bytes[i] < t.bytes[0]), "No saving to draw for " ~ policy.key);
        if (t.bytes[i] < t.bytes[t.best]) t.best = i;
    }
    return t;
}

/// One whorl of boughs: how far it reaches from the trunk, and where it leaves
/// the trunk and ends, measured up from the ground.
struct Whorl {
    double at, reach, tip;
}

struct Fir {
    double height, half;
    Whorl[8] whorls;
}

Fir fir(double height, double half) {
    Fir f = {height, half};
    foreach (i, ref w; f.whorls) {
        const down = i / cast(double)(f.whorls.length - 1);
        const at = height * (.875 - .74 * down);
        const reach = half * (.3 + .7 * down);
        w = Whorl(at, reach, at - reach * .34);
    }
    return f;
}

/// The outline, trunk and all, with y running up. The same crown draws the
/// body of every tree and, laid flat, every shadow. A shadow gets a stouter
/// trunk so it still shows once it is stretched.
string silhouette(const ref Fir f, double trunk) {
    auto path = appender!string;
    path.put(format("M0 %s", num(f.height)));
    double notchX(size_t i) {
        return f.whorls[i].reach * .68;
    }

    double notchY(size_t i) {
        return (f.whorls[i].at + f.whorls[i + 1].at) / 2 - 1;
    }

    foreach (i, w; f.whorls) {
        path.put(format("Q%s %s %s %s", num(w.reach * (i ? .34 : .7)), num(w.at), num(w.reach), num(w.tip)));
        if (i + 1 < f.whorls.length) path.put(format("L%s %s", num(notchX(i)), num(notchY(i))));
    }
    const foot = f.whorls[$ - 1].tip + 1.5;
    path.put(format("L%s %sL%s 0H%sL%s %s", num(trunk), num(foot), num(trunk), num(-trunk), num(-trunk),
            num(foot)));
    foreach_reverse (i, w; f.whorls) {
        path.put(format("L%s %s", num(-w.reach), num(w.tip)));
        const x = i ? -notchX(i - 1) : 0.0, y = i ? notchY(i - 1) : f.height;
        path.put(format("Q%s %s %s %s", num(-w.reach * (i ? .34 : .7)), num(w.at), num(x), num(y)));
    }
    path.put("Z");
    return path.data;
}

/// An engraved fir: arched boughs, each set with needles.
string needles(const ref Fir f) {
    auto boughs = appender!string, spines = appender!string;
    const unit = f.height / 60;

    void needle(double x, double y, double dx, double dy, double turn, double length) {
        const c = cos(turn), s = sin(turn);
        spines.put(format("M%s %sl%s %s", num(x), num(y), num((dx * c - dy * s) * length),
                num((dx * s + dy * c) * length)));
    }

    foreach (w; f.whorls)
        foreach (side; [-1.0, 1.0]) {
            const cx = side * w.reach * .45, cy = w.at + .5 * unit, ex = side * w.reach, ey = w.tip;
            boughs.put(format("M0 %sQ%s %s %s %s", num(w.at), num(cx), num(cy), num(ex), num(ey)));
            const count = cast(int)(w.reach / (2.1 * unit)) + 1;
            foreach (k; 1 .. count + 1) {
                const t = k / cast(double) count, u = 1 - t;
                const x = 2 * u * t * cx + t * t * ex;
                const y = u * u * w.at + 2 * u * t * cy + t * t * ey;
                double dx = 2 * u * cx + 2 * t * (ex - cx);
                double dy = 2 * u * (cy - w.at) + 2 * t * (ey - cy);
                const len = hypot(dx, dy);
                dx /= len;
                dy /= len;
                const size = unit * (1 - .3 * t);
                // Long needles hang below the bough, short ones bristle above it.
                needle(x, y, dx, dy, -side * .92, 5.2 * size);
                needle(x, y, dx, dy, side * .8, 2.9 * size);
            }
        }
    foreach (k; 0 .. 4) {
        const y = f.height * (.85 + .033 * k), spread = (2.6 - .4 * k) * unit;
        spines.put(format("M%s %sL0 %sL%s %s", num(-spread), num(y), num(y + 3 * unit), num(spread), num(y)));
    }
    const stem = 1.5 * unit;
    return format(`<g id="fir"><path d="%s" class="body"/><path d="M%s 0L0 %sL%s 0Z" class="bole"/>`,
            silhouette(f, stem), num(-stem), num(f.height), num(stem))
        ~ format(`<path d="%s" class="bough" stroke-width="%s"/><path d="%s" class="needle" stroke-width="%s"/></g>`,
                boughs.data, num(1.25 * unit), spines.data, num(1.05 * unit));
}

/// Where one row stands. `zero` is the front trunk, where every shadow starts.
struct Ground {
    double zero, base, depth, scale;
}

/// Four identical trees, the ray that grazes the front one and the shadow it
/// lays down. Returns where the shadow ends.
double row(Doc d, const ref Fir f, const Ground g, double bytes, double spacing, double edge) {
    const length = mib(bytes) * g.scale;
    // Laid on the ground line: the stretched trunk starts at the foot of the front tree.
    const middle = g.base + .15 * g.depth;
    const tip = g.zero + length;
    d.path(format("M%s %sH%s", num(g.zero - 3 * spacing - f.half), num(g.base), num(edge)), "line", 1);
    // Width of tree becomes depth of shadow, height becomes length.
    d.put(format(`<use href="#umbra" class="shade" transform="matrix(0 %.5f %.5f 0 %s %s)"/>`,
            g.depth / 2 / f.half, length / f.height, num(g.zero), num(middle)));
    // Treetop to the tip of the shadow: a low sun throws the long one.
    d.path(format("M%s %sL%s %s", num(g.zero), num(g.base - f.height), num(tip), num(middle)), "ray", 1.9);

    foreach (i; 0 .. 4)
        d.put(format(`<use href="#fir" transform="translate(%s %s) scale(1 -1)"/>`,
                num(g.zero - (3 - i) * spacing), num(g.base)));
    return tip;
}

enum unitRatio = .42;

double figureWidth(Doc d, ref Faces faces, double bytes, double size) {
    return d.measure(format("%.2f", mib(bytes)), size, faces.serif) + d.measure("MiB", size * unitRatio, faces.serif)
        + size * .1;
}

/// A large figure with its unit set small beside it, as on the plates.
double figure(Doc d, ref Faces faces, double bytes, double x, double y, double size, string cls,
        Anchor anchor = Anchor.start) {
    const width = figureWidth(d, faces, bytes, size);
    if (anchor == Anchor.end) x -= width;
    const w = d.text(format("%.2f", mib(bytes)), x, y, size, faces.serif, cls);
    d.text("MiB", x + w + size * .1, y, size * unitRatio, faces.serif, "soft");
    return width;
}

void fits(Doc d, string s, double size, const ref Face face, double room, double tracking = 0) {
    enforce(d.measure(s, size, face, tracking) <= room, "Line overflows the sheet: " ~ s);
}

enum styles = `
.body{fill:#1F4A37;fill-opacity:.2}
.bole{fill:#3A2A22}
.bough{fill:none;stroke:#173B2C;stroke-linecap:round}
.needle{fill:none;stroke:#24543E;stroke-linecap:round}
.shade{fill:#617766}
.ray{fill:none;stroke:#A66C06;stroke-linecap:round;stroke-dasharray:0 6}
@media (prefers-color-scheme:dark){
.body{fill:#6FA98A;fill-opacity:.2}.bole{fill:#C9B5A2}
.bough{stroke:#A9D1BA}.needle{stroke:#7DB597}.shade{fill:#668673}
.ray{stroke:#EAB452}}`;

public void packages(ref Faces faces, const Trial t, bool narrow) {
    const width = narrow ? 600.0 : 1200.0;
    const margin = narrow ? 36.0 : 56.0;
    const right = width - margin;
    const first = narrow ? 460.0 : 300.0;
    const pitch = narrow ? 170.0 : 146.0;
    const last = first + (policies.length - 1) * pitch;
    const string[] notes = narrow
        ? ["Each fir is one linked worktree. A shadow is", "as long as the disk its row’s four",
            "node_modules take. Each row is its own four", "worktrees, so rows do not add up.",
            "btree rows use compact --dependencies.", "compsize  ·  bench/dependencies.json"]
        : ["btree rows use compact --dependencies."];

    const tree = fir(narrow ? 62 : 74, narrow ? 13 : 20);
    const spacing = narrow ? 27.0 : 36.0;
    const depth = narrow ? 22.0 : 26.0;
    const zero = margin + 3 * spacing + tree.half;
    const rule = last + (narrow ? 96 : 74);
    const height = rule + (narrow ? 34 : 32) + (notes.length - 1) * 27 + (narrow ? 42 : 40);
    auto d = new Doc(width, height, faces);
    d.css = styles;
    d.defs = needles(tree) ~ `<path id="umbra" d="` ~ silhouette(tree, .3 * tree.half) ~ `"/>`;
    d.plate(format("TYPESCRIPT %s  ·  %s", t.typescript, narrow ? "LINUX BTRFS" : "FOUR LINKED WORKTREES"), "",
            narrow ? ["Same trees.", "Shorter shadows."] : ["Same trees. Shorter shadows."], narrow);

    const plain = t.bytes[0], least = t.bytes[t.best];
    const saving = format("%.1f%%", 100 * (plain - least) / plain);
    const total = format("%.2f MiB → %.2f MiB in total", mib(plain), mib(least));
    if (narrow) {
        const w = d.text(saving, margin - 2, 254, 80, faces.serif, "red");
        d.text("less on disk", margin + w + 14, 254, 34, faces.serif, "soft");
        d.text(total, margin, 290, 22, faces.bold, "ink");
        const string[2] lead = ["Disk used by node_modules alone, in four",
            "worktrees with private installs of one compiler."];
        foreach (i, line; lead) {
            fits(d, line, 20.5, faces.sans, right - margin);
            d.text(line, margin, 326 + i * 28, 20.5, faces.sans, "soft");
        }
    } else {
        const w = d.text("less on disk", right, 126, 34, faces.serif, "soft", Anchor.end);
        const v = d.text(saving, right - w - 14, 126, 72, faces.serif, "red", Anchor.end);
        const figures = d.text(total, right, 170, 19.5, faces.bold, "ink", Anchor.end);
        enforce(d.measure("Same trees. Shorter shadows.", 66, faces.serif) + w + v + 14 + 32 <= right - margin,
                "The headline meets the figure");
        const lead = "node_modules only. One private compiler install per worktree, on Linux Btrfs.";
        fits(d, lead, 19.5, faces.sans, right - margin - figures - 32);
        d.text(lead, margin, 170, 19.5, faces.sans, "soft");
    }

    // The key sits in the air the short shadows leave, so their ground stops short of it.
    static immutable key = ["Each fir is one linked worktree.", "Each row casts one shadow: the disk",
        "its four node_modules take (compsize).", "Each row is a separate set of four,",
        "so the rows do not add up."];
    double keyWidth = 0;
    foreach (line; key) keyWidth = max(keyWidth, d.measure(line, 17, faces.sans));

    // One scale for all five shadows, from zero at the front trunk.
    const reach = right - zero - (narrow ? 0 : 14 + figureWidth(d, faces, plain, 52));
    const scale = reach / mib(plain);
    foreach (i, policy; policies) {
        const base = first + i * pitch;
        const Ground g = {zero, base, depth, scale};
        const edge = narrow || i < 2 ? right : right - keyWidth - 48;
        const tip = row(d, tree, g, t.bytes[i], spacing, edge);
        const cls = i == t.best ? "red" : "ink";
        const under = base + 46;
        if (narrow) {
            // High enough that the longest ray passes under its figure.
            const w = figure(d, faces, t.bytes[i], right, base - 24, 48, cls, Anchor.end);
            enforce(right - w > zero + 40, "A figure runs into the trees");
            fits(d, policy.name, 22, faces.bold, right - zero);
            d.text(policy.name, zero, under, 22, faces.bold, cls);
            fits(d, policy.command, 18, faces.mono, right - zero);
            d.text(policy.command, zero, under + 28, 18, faces.mono, "soft");
        } else {
            // Beside the tip, but never inside the front tree when a shadow is very short.
            const x = max(tip + 14, zero + tree.half + 12);
            const w = figure(d, faces, t.bytes[i], x, base - 7, 52, cls);
            enforce(x + w <= edge + 1, "A figure leaves the sheet or meets the key: " ~ policy.key);
            const n = d.text(policy.name, zero, under, 19, faces.bold, cls);
            d.text(policy.command, zero + n + 16, under, 16, faces.mono, "soft");
        }
    }

    d.path(format("M%s %sH%s", num(margin), num(rule), num(right)), "line", 1.5);
    foreach (i, line; notes) {
        fits(d, line, narrow ? 20 : 17, faces.sans, right - margin);
        d.text(line, margin, rule + (narrow ? 34 : 32) + i * 27, narrow ? 20 : 17, faces.sans, "soft");
    }
    if (!narrow) {
        d.text("bench/dependencies.json", right, rule + 32, 17, faces.sans, "soft", Anchor.end);
        const y = first + 2 * pitch - 40;
        d.text("Reading the shadows", right, y, 19, faces.bold, "ink", Anchor.end);
        foreach (i, line; key) d.text(line, right, y + 34 + i * 26, 17, faces.sans, "soft", Anchor.end);
    }

    string list;
    foreach (i, policy; policies)
        list ~= format("%s%s (%s), %.2f MiB", i ? "; " : "", policy.name, policy.command, mib(t.bytes[i]));
    d.save(narrow ? "art/press/packages-tall.svg" : "art/press/packages-wide.svg",
            "Same trees, shorter shadows: node_modules disk use for four TypeScript installs",
            format("Five rows, each a separate group of four linked worktrees with a private install of TypeScript "
                ~ "%s. In every row the same four evergreen trees stand above a shadow whose length is the measured "
                ~ "disk use of that group’s node_modules, measured by compsize on Linux Btrfs. %s. From independent files to the smallest "
                ~ "result: %s less.", t.typescript, list, saving));
}

void main(string[] args) {
    auto faces = loadFaces();
    const t = trial(args.length > 1 ? args[1] : "bench/dependencies.json");
    packages(faces, t, false);
    packages(faces, t, true);
}
