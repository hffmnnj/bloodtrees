/// Plate I: the recorded lifecycle race, replayed at real speed.
///
/// The static geometry is the finished chart. CSS covers it with a curtain
/// that retreats on a shared clock, so viewers without animation, and anyone
/// who asks for reduced motion, see the complete result.
module press.race;

import press.type;
import std.algorithm : sort;
import std.array : appender;
import std.exception : enforce;
import std.format : format;
import std.math : abs;

private:

enum names = ["btree", "Git", "git twig"];
enum window = 4000.0; // ms across the time axis
enum hold = 3000.0; // ms the finished chart rests before replaying
enum loop = window + hold;

struct Cycle {
    double start, create, status, edit, restore, remove;
    double ready() const => start + create + status;
    double end() const => ready + edit + restore + remove;
}

struct Lane {
    string name;
    Cycle[6] cycles;
    double total;
}

auto measured(string key) {
    auto matrix = load("bench/lifecycle.json");
    auto data = matrix["races"][key];
    enforce(data["binary_sha256"].str == matrix["binary_sha256"].str, "Wrong build in " ~ key);
    enforce(data["filesystem"].str == "btrfs" && data["edits"].integer == 16 && data["mib"].integer == 64);
    return data;
}

Lane[3] lanes(string key) {
    auto data = measured(key);
    Lane[3] out_;
    bool[3] seen;
    foreach (tool; data["results"].array) {
        size_t index = names.length;
        foreach (i, name; names) if (tool["name"].str == name) index = i;
        enforce(index < names.length && !seen[index], "Unexpected tool in " ~ key);
        seen[index] = true;
        auto lane = &out_[index];
        lane.name = names[index];
        enforce(tool["cycles"].array.length == lane.cycles.length);
        double clock = 0;
        foreach (i, raw; tool["cycles"].array) {
            lane.cycles[i] = Cycle(clock, number(raw["create_ms"]), number(raw["status_ms"]),
                    number(raw["edit_ms"]), number(raw["restore_ms"]), number(raw["remove_ms"]));
            enforce(abs(lane.cycles[i].end - clock - number(raw["total_ms"])) < .01, "Phases disagree with total");
            clock = lane.cycles[i].end;
        }
        enforce(abs(clock - number(tool["elapsed_ms"])) < .01, "Cycles disagree with elapsed time");
        enforce(clock < window, "Race no longer fits the time axis");
        lane.total = clock;
    }
    enforce(seen == [true, true, true]);
    return out_;
}

double elapsed(string key, string tool) {
    foreach (row; measured(key)["results"].array)
        if (row["name"].str == tool) return number(row["elapsed_ms"]);
    throw new Exception("No " ~ tool ~ " in " ~ key);
}

double median(double[] values) {
    values.sort;
    return (values[$ / 2 - 1] + values[$ / 2]) / 2;
}

string medians(const Lane[3] all, double function(const Cycle) phase) {
    string s;
    foreach (i, lane; all) {
        double[] values;
        foreach (c; lane.cycles) values ~= phase(c);
        s ~= (i ? " / " : "") ~ format("%.0f", median(values));
    }
    return s;
}

string percent(double ms) {
    return format("%.3f%%", ms / loop * 100);
}

public void race(ref Faces faces, bool narrow) {
    const all = lanes("race");
    const width = narrow ? 600.0 : 1200.0;
    const height = narrow ? 1024.0 : 772.0;
    const x0 = narrow ? 40.0 : 232.0;
    const x1 = narrow ? 560.0 : 1010.0;
    const top = narrow ? 316.0 : 234.0;
    const block = narrow ? 168.0 : 132.0;
    const axis = top + 3 * block;
    double at(double ms) => x0 + ms / window * (x1 - x0);

    auto d = new Doc(width, height, faces);
    d.plate("THE FULL LIFECYCLE", "Pl. I",
            narrow ? ["Create. Edit.", "Restore. Remove."] : ["Create. Edit. Restore. Remove."], narrow);
    if (narrow) d.text("6 checkouts each · 64 MiB · Linux Btrfs", 36, 212, 22, faces.sans, "soft");
    else d.text("Six checkouts per tool, one after another  ·  64 MiB fixture  ·  Linux Btrfs  ·  replayed at real speed",
            56, 170, 19.5, faces.sans, "soft");

    // Legend.
    {
        const size = narrow ? 21.0 : 17.0;
        double x = narrow ? 36 : 56;
        double y = narrow ? 252 : 212;
        void item(string label, string kind) {
            const w = d.measure(label, size, faces.sans) + 24 + 26;
            if (x + w - 26 > width - 36) {
                x = narrow ? 36 : 56;
                y += 32;
            }
            const mid = y - size * .34;
            if (kind == "gold") d.leaf(x + 8, mid, 1, "gold", 24);
            else if (kind == "leaf") d.leaf(x + 8, mid, 1, "red");
            else d.rect(x, mid - 8, 16, 16, kind, 2);
            d.text(label, x + 24, y, size, faces.sans, "ink");
            x += w;
        }
        item("create", "red");
        item("first git status", "wash");
        item("remove", "ink");
        item("tree: checkout ready", "leaf");
        item("gold leaf: edit + restore", "gold");
    }

    d.defs ~= `<path id="lf" d="` ~ leafPath ~ `"/><g id="tree">`
        ~ `<path class="stem" stroke-width="2.4" d="M0 0C-2-8 3-15 0-25M0-14-9-23M1-12 10-23"/>`
        ~ `<use href="#lf" class="red" transform="translate(-10 -28) rotate(-28) scale(.72)"/>`
        ~ `<use href="#lf" class="red" transform="translate(-6 -39) rotate(-10) scale(.66)"/>`
        ~ `<use href="#lf" class="red" transform="translate(7 -40) rotate(16) scale(.62)"/>`
        ~ `<use href="#lf" class="red" transform="translate(0 -32) scale(1)"/>`
        ~ `<use href="#lf" class="gold" transform="translate(12 -27) rotate(32) scale(.9)"/></g>`;

    auto css = appender!string;
    const travel = x1 - x0;
    css.put(format(`
.curtain{opacity:0;transform-origin:%spx 0;animation:curtain %ss linear infinite}
@keyframes curtain{0%%{opacity:1;transform:scaleX(1)}%s,100%%{opacity:1;transform:scaleX(0)}}
.head{opacity:0;animation:head %ss linear infinite}
@keyframes head{0%%{opacity:1;transform:translateX(0)}%s{opacity:1;transform:translateX(%spx)}%s,100%%{opacity:0;transform:translateX(%spx)}}
.t{animation-duration:%ss;animation-iteration-count:infinite;animation-timing-function:cubic-bezier(.2,.8,.2,1)}
.d{animation-duration:%ss;animation-iteration-count:infinite}`,
            num(x1), num(loop / 1000), percent(window), num(loop / 1000), percent(window), num(travel),
            percent(window + 250), num(travel), num(loop / 1000), num(loop / 1000)));

    foreach (i, lane; all) {
        const y = top + i * block;
        const base = y + (narrow ? 98 : 62);
        const track = base + 2;
        const thick = narrow ? 22.0 : 24.0;
        const numbers = track + thick + (narrow ? 25 : 22);
        d.path(format("M%s %sH%s", num(narrow ? 36 : 56), num(y - (narrow ? 6 : 2)), num(width - (narrow ? 36 : 56))),
                "line", 1);
        d.text(lane.name, narrow ? 36 : 54, y + (narrow ? 44 : 86), narrow ? 46 : 46, faces.serif,
                i == 0 ? "red" : "ink");
        d.rect(x0, track, x1 - x0, thick, "ghost");

        foreach (j, c; lane.cycles) {
            d.rect(at(c.start), track, at(c.start + c.create) - at(c.start), thick, "red");
            d.rect(at(c.start + c.create), track, at(c.ready) - at(c.start + c.create), thick, "wash");
            d.rect(at(c.end - c.remove), track, at(c.end) - at(c.end - c.remove), thick, "ink");
            d.rect(at(c.start) - (j ? 1.25 : 0), track - 1, j ? 2.5 : 0, thick + 2, "paper");
            d.text(format("%d", j + 1), (at(c.start) + at(c.end)) / 2, numbers, narrow ? 19 : 15.5,
                    faces.sans, "soft", Anchor.middle);
        }

        // The curtain restores the empty track and retreats with the clock.
        d.put(`<g class="curtain">`);
        d.rect(x0 - 11, track - 11, x1 - x0 + 22, numbers + 7 - (track - 11), "paper");
        d.rect(x0, track, x1 - x0, thick, "ghost");
        d.put(`</g>`);

        foreach (j, c; lane.cycles) {
            const id = format("t%d%d", i, j);
            css.put(format("\n.%s{animation-name:%s}@keyframes %s{0%%,%s{transform:scale(0)}%s,100%%{transform:scale(1)}}",
                    id, id, id, percent(c.ready), percent(c.ready + 260)));
            d.put(format(`<g transform="translate(%s %s) scale(%s)"><use href="#tree" class="t %s"/></g>`,
                    num(at(c.ready)), num(base), narrow ? ".82" : "1", id));
        }

        const id = format("d%d", i);
        css.put(format("\n.%s{animation-name:%s}@keyframes %s{0%%,%s{opacity:0}%s,100%%{opacity:1}}",
                id, id, id, percent(lane.total), percent(lane.total + 180)));
        d.put(format(`<g class="d %s">`, id));
        d.text(format("%.2f s", lane.total / 1000), width - (narrow ? 36 : 54), y + (narrow ? 46 : 89),
                narrow ? 52 : 52, faces.serif, i == 0 ? "red" : "ink", Anchor.end);
        d.put(`</g>`);
    }

    // Shared clock.
    d.path(format("M%s %sH%s", num(x0), num(axis + 8), num(x1)), "line", 1.5);
    foreach (second; 0 .. 1 + cast(int)(window / 1000)) {
        d.path(format("M%s %sv9", num(at(second * 1000)), num(axis + 8)), "line", 1.5);
        d.text(format("%d s", second), at(second * 1000), axis + (narrow ? 38 : 36), narrow ? 19 : 16,
                faces.sans, "soft", Anchor.middle);
    }
    d.put(format(`<g class="head"><path d="M%s %sV%s" class="stem" stroke-width="2"/><path d="M%s %sl7 0-7 9-7-9Z" class="ink"/></g>`,
            num(x0), num(top + 4), num(axis + 8), num(x0), num(top + 4)));

    const create = medians(all, (const Cycle c) => c.create);
    const remove = medians(all, (const Cycle c) => c.remove);
    const tunedGit = elapsed("parallel", "Git (4 workers)");
    const tunedBtree = elapsed("parallel", "btree");
    enforce(tunedGit < tunedBtree, "Revise the tuned-run footnote");
    string[] notes = narrow
        ? ["Medians, btree / Git / git twig:",
            format("create %s ms, remove %s ms.", create, remove),
            "A separate tuned run went to Git: four workers",
            format("%.2f s, btree %.2f s on the same fixture.", tunedGit / 1000, tunedBtree / 1000)]
        : [format("Medians, btree / Git / git twig: create %s ms, remove %s ms. Git performs every removal.", create, remove),
            format("One recorded race. A separate tuned run on this fixture went to Git: four workers %.2f s, btree %.2f s.",
                    tunedGit / 1000, tunedBtree / 1000)];
    foreach (i, note; notes)
        d.text(note, narrow ? 36 : 56, axis + (narrow ? 78 : 74) + i * (narrow ? 29 : 26), narrow ? 20.5 : 17,
                faces.sans, "soft");

    css.put("\n@media (prefers-reduced-motion:reduce){.curtain,.head,.t,.d{animation:none}}");
    d.css = css.data;
    d.save(narrow ? "art/press/race-tall.svg" : "art/press/race-wide.svg",
            "Six worktree lifecycles: btree, Git and git twig",
            format("Each tool created, inspected, edited, restored and removed six worktrees on a 64 MiB Linux Btrfs fixture. "
                ~ "btree finished in %.2f seconds, Git in %.2f and git twig in %.2f. Median creation in milliseconds was %s.",
                all[0].total / 1000, all[1].total / 1000, all[2].total / 1000, create));
}
