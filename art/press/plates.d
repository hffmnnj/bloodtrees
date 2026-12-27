/// Plates II to IV: shared blocks, the private edit and build output. Every
/// quantity is read from committed benchmark data and cross-checked.
module press.plates;

import press.type;
import std.algorithm : sort;
import std.array : appender;
import std.exception : enforce;
import std.format : format;

private:

string square(double x, double y, double side) {
    return format("M%s %sh%sv%sh-%sz", num(x), num(y), num(side), num(side), num(side));
}

double median(double[] values) {
    values.sort;
    return (values[($ - 1) / 2] + values[$ / 2]) / 2;
}

string mibText(double bytes) {
    return format("%.2f", mib(bytes));
}

/// A large figure with its unit set small beside it.
double figure(Doc d, ref Faces faces, double bytes, double x, double y, double size, string cls,
        Anchor anchor = Anchor.start) {
    const value = mibText(bytes);
    const unit = size * .42;
    const width = d.measure(value, size, faces.serif) + d.measure("MiB", unit, faces.serif) + size * .1;
    if (anchor == Anchor.end) x -= width;
    const w = d.text(value, x, y, size, faces.serif, cls);
    d.text("MiB", x + w + size * .1, y, unit, faces.serif, "soft");
    return width;
}

public void blocks(ref Faces faces, bool narrow) {
    auto data = load("bench/pool.json");
    const long[3] bytes = [data["initial_unique_bytes"].integer, data["after_primary_bytes"].integer,
        data["after_pool_bytes"].integer];
    enum unit = 256 * 1024;
    enforce(bytes[0] > bytes[1] && bytes[1] > bytes[2] && bytes[2] > 0);
    enforce(data["siblings"].array.length == 3
            && bytes[1] - bytes[2] == data["incremental_remapped_bytes"].integer
            && data["incremental_preview_bytes"].integer == data["incremental_remapped_bytes"].integer);
    enforce(bytes[0] % unit == 0, "The grid no longer divides evenly");
    const total = cast(size_t)(bytes[0] / unit);
    const saving = format("%.1f%%", 100.0 * (bytes[0] - bytes[2]) / bytes[0]);

    const width = narrow ? 600.0 : 1200.0;
    auto d = new Doc(width, narrow ? 884 : 746, faces);
    d.plate("FOUR CHECKOUTS", "Pl. II", ["Store it once."], narrow);
    if (narrow) {
        d.text(saving ~ " less unique file data", 36, 160, 25, faces.bold, "ink");
        d.text("One primary, three linked worktrees.", 36, 192, 21, faces.sans, "soft");
    } else {
        d.text("Unique file data in a primary checkout and three linked worktrees on Linux Btrfs.",
                56, 170, 19.5, faces.sans, "soft");
        const w = d.text("less file data", width - 56, 134, 34, faces.serif, "soft", Anchor.end);
        d.text(saving, width - 56 - w - 14, 134, 68, faces.serif, "red", Anchor.end);
    }

    static immutable labels = ["GIT WORKTREES", "COMPARED WITH PRIMARY", "POOLED TOGETHER"];
    static immutable notes = ["each checkout keeps a copy", "tracked files match the primary",
        "branches also share with each other"];
    static immutable shortNotes = [["each keeps", "its own copy"], ["matched with", "the primary"],
        ["branches share", "with each other"]];

    foreach (i; 0 .. 3) {
        const columns = narrow ? 24 : 16;
        const rows = narrow ? 10 : 15;
        const pitch = narrow ? 13.3 : 20.0;
        const side = narrow ? 11.2 : 17.0;
        double x, y;
        if (narrow) {
            const top = 226.0 + i * 184;
            d.path(format("M36 %sH564", num(top)), "line", 1);
            d.text(labels[i] == "COMPARED WITH PRIMARY" ? "VS. PRIMARY" : labels[i], 36, top + 34, 18,
                    faces.bold, "ink", Anchor.start, 1.2);
            figure(d, faces, bytes[i], 36, top + 104, 70, i == 2 ? "red" : "ink");
            foreach (j, note; shortNotes[i])
                d.text(note, 36, top + 138 + j * 26, 20, faces.sans, "soft");
            x = 248;
            y = top + 24;
        } else {
            x = 56 + i * 384;
            d.path(format("M%s 202h317", num(x)), "line", 1);
            d.text(labels[i], x, 232, 16, faces.bold, "ink", Anchor.start, 1.8);
            figure(d, faces, bytes[i], x - 2, 316, 96, i == 2 ? "red" : "ink");
            d.text(notes[i], x, 662, 17, faces.sans, "soft");
            y = 340;
        }
        // Squares fill from the bottom, one per 256 KiB; pale squares are no longer stored.
        const stored = cast(double) bytes[i] / unit;
        auto full = appender!string, pale = appender!string;
        foreach (n; 0 .. total) {
            const cx = x + (n % columns) * pitch;
            const cy = y + (rows - 1 - n / columns) * pitch;
            if (n + 1 <= stored) full.put(square(cx, cy, side));
            else {
                pale.put(square(cx, cy, side));
                const part = stored - n;
                if (part > 0)
                    full.put(format("M%s %sh%sv%sh-%sz", num(cx), num(cy + side * (1 - part)),
                            num(side), num(side * part), num(side)));
            }
        }
        if (pale.data.length) d.path(pale.data, "ghost");
        d.path(full.data, "red");
    }

    const x = narrow ? 36 : 56;
    string[] footer = narrow
        ? ["One square is 256 KiB. This measures the union", "of file extents, not free disk space.",
            "bench/pool.json"]
        : ["One square is 256 KiB. This measures the union of file extents, not free disk space.  bench/pool.json"];
    foreach (i, line; footer)
        d.text(line, x, (narrow ? 808 : 710) + i * 27, narrow ? 20 : 17, faces.sans, "soft");
    d.save(narrow ? "art/press/blocks-tall.svg" : "art/press/blocks-wide.svg",
            "Unique file data across four checkouts",
            format("%s MiB with Git worktrees, %s MiB after comparing with the primary, %s MiB when pooled: %s less.",
                mibText(bytes[0]), mibText(bytes[1]), mibText(bytes[2]), saving));
}

/// Private working-file bytes of one tool in the storage run and the four-way matrix.
long[3] privateAfterEdit() {
    auto run = load("bench/linux-btrfs.json");
    enforce(run["fixture_data_bytes"].integer == 64 << 20 && run["edit_bytes"].integer == 64 << 10);
    long[3] result = [-1, -1, -1]; // Git, git twig, btree
    foreach (row; load("bench/space.json")["large"]["exclusive_workfiles"].array) {
        const name = row["name"].str;
        const after = row["after_bytes"].integer;
        if (name == "Git") result[0] = after;
        else if (name == "git twig") result[1] = after;
        else if (name == "btree") result[2] = after;
    }
    size_t checked;
    foreach (row; run["samples"].array) {
        const tool = row["tool"].str;
        if (tool != "git" && tool != "linked") continue;
        enforce(row["after"]["workfile_bytes"].integer == result[tool == "git" ? 0 : 2],
                "The two storage runs disagree");
        ++checked;
    }
    enforce(checked == 8 && result[0] == 64 << 20 && result[1] == 64 << 10 && result[2] == 64 << 10);
    return result;
}

public void edit(ref Faces faces, bool narrow) {
    const bytes = privateAfterEdit();
    const width = narrow ? 600.0 : 1200.0;
    auto d = new Doc(width, narrow ? 884 : 926, faces);
    d.plate("AFTER THE EDIT", "Pl. III",
            narrow ? ["One edit.", "One private block."] : ["One edit. One private block."], narrow);

    // The mechanism, drawn as roots: two files, one set of blocks.
    const slot = narrow ? 60.0 : 108.0;
    const first = narrow ? 150.0 : 262.0;
    const block = narrow ? 44.0 : 72.0;
    const high = narrow ? 36.0 : 46.0;
    const upper = narrow ? 224.0 : 206.0;
    const disk = narrow ? 288.0 : 276.0;
    const lower = narrow ? 388.0 : 392.0;
    const spare = first + 6 * slot + (narrow ? 8 : 32);
    foreach (i; 0 .. 6) {
        const x = first + i * slot + block / 2;
        const lean = (i % 2 ? 1 : -1) * (narrow ? 9 : 17);
        const target = i == 2 ? spare + block / 2 : x;
        d.path(i == 2
                ? format("M%s %sC%s %s %s %s %s %s", num(x), num(upper), num(x), num(disk - 14),
                    num(target), num(upper - 2), num(target), num(disk))
                : format("M%s %sC%s %s %s %s %s %s", num(x), num(upper), num(x + lean), num(upper + 28),
                    num(x - lean), num(disk - 26), num(x), num(disk)),
                i == 2 ? "new" : "sap", narrow ? 2.5 : 3);
        d.path(format("M%s %sC%s %s %s %s %s %s", num(x), num(lower), num(x - lean), num(lower - 28),
                num(x + lean), num(disk + high + 26), num(x), num(disk + high)), "sap", narrow ? 2.5 : 3);
        d.rect(first + i * slot, disk, block, high, "red", 3);
        d.rect(x - 7, upper - 7, 14, 14, "ink", 2);
        d.rect(x - 7, lower - 7, 14, 14, "ink", 2);
    }
    d.rect(spare, disk, block, high, "gold", 3);
    const label = narrow ? 36.0 : 56.0;
    d.text("review", label, upper + 9, narrow ? 30 : 36, faces.serif, "ink");
    d.text("on disk", label, disk + high / 2 + 7, narrow ? 20 : 19, faces.sans, "soft");
    d.text("main", label, lower + 9, narrow ? 30 : 36, faces.serif, "ink");
    if (narrow) {
        d.text("new", spare + block / 2, disk + high + 28, 20, faces.bold, "gold", Anchor.middle);
        d.text("block", spare + block / 2, disk + high + 52, 20, faces.bold, "gold", Anchor.middle);
    }
    else {
        d.text("the edit:", spare + block / 2, disk + high + 34, 18, faces.bold, "gold", Anchor.middle);
        d.text("one new block", spare + block / 2, disk + high + 58, 18, faces.bold, "gold", Anchor.middle);
    }
    d.text(narrow ? "Unchanged blocks stay shared. Not hard links."
            : "Unchanged blocks stay shared. These are not hard links: each file is its own, and each edit is private.",
            label, narrow ? 436 : 448, narrow ? 20.5 : 19, faces.sans, "soft");
    d.path(format("M%s %sH%s", num(label), num(narrow ? 462 : 478), num(width - label)), "line", 1.5);

    // The measurement: 1,024 squares of 64 KiB per checkout.
    static immutable names = ["Git", "git twig", "btree"];
    const pitch = narrow ? 5.1 : 8.5;
    const side = narrow ? 4.0 : 6.9;
    const span = 31 * pitch + side;
    const top = narrow ? 570.0 : 564.0;
    // One row of 32 squares, stamped 32 times per field.
    auto strip = appender!string;
    foreach (column; 0 .. 32) strip.put(square(column * pitch, 0, side));
    d.defs = `<path id="row" d="` ~ strip.data ~ `"/>`;
    foreach (i, name; names) {
        const x = label + i * (width - 2 * label - span) / 2;
        const value = bytes[i] == 64 << 20 ? "64 MiB" : format("%d KiB", bytes[i] >> 10);
        const cls = i == 2 ? "red" : "ink";
        if (narrow) {
            d.text(name, x, 510, 34, faces.serif, cls);
            d.text(value ~ " private", x, 546, 20, faces.bold, "ink");
        } else {
            d.text(name, x, 536, 44, faces.serif, cls);
            const w = d.text("private", x + span, 534, 18, faces.sans, "soft", Anchor.end);
            d.text(value, x + span - w - 8, 534, 24, faces.bold, "ink", Anchor.end);
        }
        const lone = bytes[i] == 64 << 10;
        foreach (row; 0 .. 32)
            d.put(format(`<use href="#row" x="%s" y="%s" class="%s"/>`, num(x), num(top + row * pitch),
                    lone ? "ghost" : "red"));
        if (lone) {
            const cx = x + 20 * pitch, cy = top + 12 * pitch;
            d.rect(cx, cy, side, side, "gold");
            d.put(format(`<circle cx="%s" cy="%s" r="%s" class="halo" stroke-width="%s"/>`,
                    num(cx + side / 2), num(cy + side / 2), num(narrow ? 13 : 19), num(narrow ? 2 : 2.5)));
        }
    }
    d.css = ".halo{fill:none;stroke:#A66C06}@media (prefers-color-scheme:dark){.halo{stroke:#EAB452}}";
    string[] footer = narrow
        ? ["64 MiB checkout, 16 files edited, 4 KiB each.", "One square is 64 KiB of exclusive file data.",
            "bench/linux-btrfs.json, bench/space.json"]
        : ["A 64 MiB checkout with 16 files edited in place, 4 KiB each. One square is 64 KiB of exclusive file data.",
            "bench/linux-btrfs.json, bench/space.json"];
    foreach (i, line; footer)
        d.text(line, label, (narrow ? 790 : 876) + i * 27, narrow ? 20 : 17, faces.sans, "soft");
    d.save(narrow ? "art/press/edit-tall.svg" : "art/press/edit-wide.svg",
            "One edit makes one block private",
            "Two files share unchanged blocks; the edited file gets one new block. After 16 small edits in a 64 MiB "
            ~ "checkout, Git held 64 MiB of private file data while git twig and btree each held 64 KiB.");
}

struct Build {
    string label;
    double bytes;
    string cls;
}

Build[3] packed() {
    auto data = load("bench/pack-peers.json");
    double before = 0, alone = 0, shared_ = 0;
    size_t[2] runs;
    foreach (run; data["runs"].array) {
        const current = run["binary_sha256"].str == data["current"].str;
        enforce(current || run["binary_sha256"].str == data["control"].str);
        before += number(run["before"]["disk_bytes"]) / data["runs"].array.length;
        (current ? shared_ : alone) += number(run["after"]["disk_bytes"]);
        ++runs[current];
    }
    enforce(runs == [2, 2]);
    return [Build("Built, then edited", before, "ink"), Build("Compressed", alone / 2, "wash"),
        Build("Compressed and shared", shared_ / 2, "red")];
}

struct Fresh {
    Build[3] sizes;
    double[2] rebuild; // default, zstd
}

Fresh fresh() {
    auto samples = load("bench/compression.json")["serde"]["samples"].array;
    double[][string] bytes, edited;
    foreach (sample; samples) {
        const name = sample["name"].str;
        const mode = name[2 .. $];
        bytes[mode] ~= number(sample["disk_bytes"]);
        edited[mode] ~= number(sample["ms"].array[2]);
    }
    foreach (mode; ["default", "zstd", "both"]) enforce(bytes[mode].length == 4);
    return Fresh([Build("cargo build", median(bytes["default"]), "ink"),
        Build("--zstd", median(bytes["zstd"]), "red"),
        Build("--zstd --lean-cargo", median(bytes["both"]), "red")],
            [median(edited["default"]), median(edited["zstd"])]);
}

public void builds(ref Faces faces, bool narrow) {
    const existing = packed();
    const newer = fresh();
    const width = narrow ? 600.0 : 1200.0;
    const label = narrow ? 36.0 : 56.0;
    auto d = new Doc(width, narrow ? 1012 : 776, faces);
    d.plate("BUILD OUTPUT", "Pl. IV",
            narrow ? ["Keep the build,", "not the bulk."] : ["Keep the build, not the bulk."], narrow);

    void section(const Build[3] rows, double y, string[] heading, bool mono) {
        d.path(format("M%s %sH%s", num(label), num(y), num(width - label)), "line", 1.5);
        foreach (i, line; heading)
            d.text(line, label, y + 34 + i * 27, narrow ? 18 : 16.5, faces.bold, "ink", Anchor.start, 1.8);
        const start = y + (narrow ? 34 + 27 * (cast(double) heading.length - 1) + 20 : 54);
        foreach (i, row; rows) {
            const top = start + i * (narrow ? 80.0 : 58.0);
            const size = narrow ? 21.0 : (mono ? 18.0 : 20.0);
            const face = mono ? &faces.mono : &faces.sans;
            const share = row.bytes / rows[0].bytes;
            if (narrow) {
                d.text(row.label, label, top + 20, size, *face, "ink");
                d.rect(label, top + 32, 340, 26, "ghost");
                d.rect(label, top + 32, 340 * share, 26, row.cls);
                figure(d, faces, row.bytes, width - label, top + 58, 40, row.cls == "red" ? "red" : "ink",
                        Anchor.end);
            } else {
                d.text(row.label, label, top + 28, size, *face, "ink");
                d.rect(316, top + 4, 610, 36, "ghost");
                d.rect(316, top + 4, 610 * share, 36, row.cls);
                figure(d, faces, row.bytes, width - label, top + 36, 46, row.cls == "red" ? "red" : "ink",
                        Anchor.end);
            }
        }
    }

    section(existing, narrow ? 206 : 178,
            narrow ? ["FOUR CARGO WORKTREES", "COMPRESS WHAT EXISTS"]
            : ["FOUR CARGO WORKTREES  ·  COMPRESS WHAT IS ALREADY BUILT"], false);
    section(newer.sizes, narrow ? 544 : 432,
            narrow ? ["ONE RUST PROJECT WITH SERDE", "COMPRESS NEW BUILDS, OWN SCALE"]
            : ["ONE RUST PROJECT WITH SERDE  ·  COMPRESS NEW BUILDS AS THEY LAND  ·  SEPARATE SCALE"], true);

    const rebuild = format("%.0f ms with --zstd, %.0f ms without", newer.rebuild[1], newer.rebuild[0]);
    string[] footer = narrow
        ? ["compsize disk usage on Linux Btrfs.", "Median rebuild after the edit:", rebuild ~ ".",
            "bench/pack-peers.json, compression.json"]
        : ["compsize disk usage on Linux Btrfs after a source edit. Median rebuild: " ~ rebuild ~ ".",
            "bench/pack-peers.json, bench/compression.json"];
    foreach (i, line; footer)
        d.text(line, label, (narrow ? 902 : 718) + i * 27, narrow ? 20 : 17, faces.sans, "soft");
    d.save(narrow ? "art/press/builds-tall.svg" : "art/press/builds-wide.svg",
            "Build output on Linux Btrfs, before and after compression",
            format("Four existing Cargo builds: %s MiB, %s MiB compressed, %s MiB compressed and shared. "
                ~ "A new build of one project with serde: %s MiB, %s MiB with --zstd, %s MiB with --zstd --lean-cargo.",
                mibText(existing[0].bytes), mibText(existing[1].bytes), mibText(existing[2].bytes),
                mibText(newer.sizes[0].bytes), mibText(newer.sizes[1].bytes), mibText(newer.sizes[2].bytes)));
}
