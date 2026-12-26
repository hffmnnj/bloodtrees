// Render a recorded three-lane worktree benchmark replay as fixed SVG frames.
// From the repository root:
//   ldc2 -run art/race.d bench/race.json <output-frame-dir>
// Render 000.svg..079.svg at 10 fps: frames 000..049 replay the race,
// and 050..079 hold the finished leaderboard for 3.0 s.
module race;

import std.array : Appender, appender;
import std.file : exists, mkdirRecurse, readText, write;
import std.format : format;
import std.json : JSONType, JSONValue, parseJSON;
import std.math : ceil, floor, isFinite;
import std.path : buildPath;
import std.range.primitives : put;
import std.stdio : stderr, writeln;
import std.string : indexOf, strip;

enum string BG = "#171210";
enum string CREAM = "#f3e9d7";
enum string VERMILION = "#e8442a";
enum string PANEL = "#201613";
enum string PANEL_STROKE = "#3d2b23";
enum string STRATA = "#382620";
enum string TAUPE = "#bda08a";
enum string DARK = "#221310";
enum string FONT_STACK = "Helvetica Neue, Helvetica, Arial, sans-serif";

enum int FRAME_COUNT = 80;
enum int REPLAY_FRAMES = 50;
enum double MARGIN_X = 56;
enum double INNER_W = 1168;
enum double LANE_TOP = 222;
enum double LANE_H = 112;
enum double LANE_GAP = 12;
enum double TRACK_X0 = 376;
enum double TRACK_X1 = 1000;
enum double TRACK_SPAN = TRACK_X1 - TRACK_X0;
enum double TRACK_Y_OFF = 58;

enum Stage { create = 0, status = 1, edit = 2, restore = 3, remove = 4, done = 5 }

struct Cycle {
    double createMs, statusMs, editMs, restoreMs, removeMs;

    double total() const {
        return createMs + statusMs + editMs + restoreMs + removeMs;
    }
}

struct Tool {
    string name;
    Cycle[] cycles;
    double[] cycleEnd;
    double total;
}

struct Data {
    long mib;
    long edits;
    Tool[] tools;
    int narrator;
}

struct Place {
    Stage stage;
    int cycle;
    double frac;
    int phase;
}

int phaseOf(Stage s) {
    switch (s) {
        case Stage.create:
        case Stage.status: return 0;
        case Stage.edit:
        case Stage.restore: return 1;
        case Stage.remove: return 2;
        default: return 3;
    }
}

double clampD(double v, double lo, double hi) {
    if (v < lo) return lo;
    if (v > hi) return hi;
    return v;
}

int clampI(int v, int lo, int hi) {
    if (v < lo) return lo;
    if (v > hi) return hi;
    return v;
}

double maxD(double a, double b) { return a > b ? a : b; }

string xmlEscape(string s) {
    auto a = appender!string();
    foreach (char c; s) {
        switch (c) {
            case '&': put(a, "&amp;"); break;
            case '<': put(a, "&lt;"); break;
            case '>': put(a, "&gt;"); break;
            case '"': put(a, "&quot;"); break;
            case '\'': put(a, "&#39;"); break;
            default: put(a, c); break;
        }
    }
    return a.data;
}

double charEm(dchar c, bool bold) {
    if (c == ' ') return 0.278;
    if (c >= '0' && c <= '9') return 0.556;
    if (c >= 'A' && c <= 'Z') {
        switch (c) {
            case 'I': return 0.278;
            case 'J': return 0.5;
            case 'M': return 0.833;
            case 'W': return 0.944;
            case 'Q': case 'O': case 'G': return 0.778;
            case 'H': case 'N': case 'U': return 0.722;
            default: return bold ? 0.72 : 0.667;
        }
    }
    if (c >= 'a' && c <= 'z') {
        switch (c) {
            case 'i': case 'l': case 'j': return 0.25;
            case 'f': case 't': case 'r': return 0.36;
            case 'm': case 'w': return 0.78;
            case 's': case 'c': case 'z': return 0.5;
            default: return bold ? 0.58 : 0.556;
        }
    }
    switch (c) {
        case '.': case ',': case ':': case ';': case '!': case '\'': case '|': case '/': return 0.278;
        case '-': return 0.333;
        case '+': case '=': return 0.584;
        case '(': case ')': return 0.333;
        case '\u00b7': return 0.32;
        case '\u00d7': return 0.584;
        case '\u2192': return 0.9;
        default: return 0.58;
    }
}

double approxWidth(string s, double size, int weight = 400, double ls = 0) {
    bool bold = weight >= 600;
    double em = 0;
    int n = 0;
    foreach (dchar c; s) {
        em += charEm(c, bold);
        n++;
    }
    double width = em * size;
    if (n > 1 && ls != 0) width += (n - 1) * ls;
    return width;
}

double fitSize(string s, double ideal, double maxWidth, double minSize, int weight) {
    double w = approxWidth(s, ideal, weight);
    if (w <= maxWidth || w <= 0) return ideal;
    double sz = ideal * maxWidth / w;
    if (sz < minSize) sz = minSize;
    return floor(sz * 10) / 10.0;
}

string formatNumber(double v, int decimals) {
    string plain = decimals >= 2 ? format("%.2f", v) : format("%.1f", v);
    auto dot = plain.indexOf('.');
    string digits = dot < 0 ? plain : plain[0 .. dot];
    string tail = dot < 0 ? "" : plain[dot .. $];
    auto outA = appender!string();
    int len = cast(int) digits.length;
    foreach (i; 0 .. len) {
        if (i > 0 && ((len - i) % 3) == 0) put(outA, ",");
        put(outA, digits[i]);
    }
    put(outA, tail);
    return outA.data;
}

// ---- JSON input -----------------------------------------------------------

double getNumber(JSONValue obj, string key, string ctx) {
    auto p = key in obj.object;
    if (p is null) throw new Exception(format("%s: missing field \"%s\"", ctx, key));
    auto v = *p;
    switch (v.type) {
        case JSONType.integer: return cast(double) v.integer;
        case JSONType.uinteger: return cast(double) v.uinteger;
        case JSONType.float_: return v.floating;
        default: throw new Exception(format("%s.%s: expected a number", ctx, key));
    }
}

long getInteger(JSONValue obj, string key, string ctx, long minValue) {
    auto p = key in obj.object;
    if (p is null) throw new Exception(format("%s: missing field \"%s\"", ctx, key));
    auto v = *p;
    long val;
    if (v.type == JSONType.integer) {
        val = v.integer;
    } else if (v.type == JSONType.uinteger) {
        if (v.uinteger > cast(ulong) long.max) throw new Exception(format("%s.%s: integer out of range", ctx, key));
        val = cast(long) v.uinteger;
    } else if (v.type == JSONType.float_) {
        double f = v.floating;
        if (!isFinite(f) || floor(f) != f) throw new Exception(format("%s.%s: expected an integer", ctx, key));
        val = cast(long) f;
    } else {
        throw new Exception(format("%s.%s: expected an integer", ctx, key));
    }
    if (val < minValue) throw new Exception(format("%s.%s: expected >= %d, got %d", ctx, key, minValue, val));
    return val;
}

double getNonNegative(JSONValue obj, string key, string ctx) {
    double v = getNumber(obj, key, ctx);
    if (!isFinite(v) || v < 0) throw new Exception(format("%s.%s: expected a finite non-negative number", ctx, key));
    return v;
}

Data loadData(string path) {
    JSONValue root;
    try {
        root = parseJSON(readText(path));
    } catch (Exception e) {
        throw new Exception(format("cannot read JSON \"%s\": %s", path, e.msg));
    }
    if (root.type != JSONType.object) throw new Exception("root: expected a JSON object");

    Data d;
    d.mib = getInteger(root, "mib", "root", 1);
    d.edits = getInteger(root, "edits", "root", 1);

    auto pr = "results" in root.object;
    if (pr is null || pr.type != JSONType.array) throw new Exception("root.results: expected an array");
    auto results = pr.array;
    if (results.length != 3) throw new Exception(format("root.results: expected exactly 3 tools, got %d", results.length));

    d.tools.length = 3;
    foreach (i, rv; results) {
        string ctx = format("results[%d]", i);
        if (rv.type != JSONType.object) throw new Exception(format("%s: expected an object", ctx));
        auto pn = "name" in rv.object;
        if (pn is null || pn.type != JSONType.string) throw new Exception(format("%s.name: expected a string", ctx));
        string name = strip(pn.str);
        if (name.length == 0) throw new Exception(format("%s.name: must not be empty", ctx));

        auto pc = "cycles" in rv.object;
        if (pc is null || pc.type != JSONType.array) throw new Exception(format("%s.cycles: expected an array", ctx));
        auto cyclesJson = pc.array;
        if (cyclesJson.length != 6) throw new Exception(format("%s.cycles: expected exactly 6 cycles, got %d", ctx, cyclesJson.length));

        auto t = Tool(name, new Cycle[cyclesJson.length], new double[cyclesJson.length], 0);
        double acc = 0;
        foreach (ci, cv; cyclesJson) {
            string cctx = format("%s.cycles[%d]", ctx, ci);
            if (cv.type != JSONType.object) throw new Exception(format("%s: expected an object", cctx));
            Cycle c;
            c.createMs = getNonNegative(cv, "create_ms", cctx);
            c.statusMs = getNonNegative(cv, "status_ms", cctx);
            c.editMs = getNonNegative(cv, "edit_ms", cctx);
            c.restoreMs = getNonNegative(cv, "restore_ms", cctx);
            c.removeMs = getNonNegative(cv, "remove_ms", cctx);
            double ct = c.total();
            if (!isFinite(ct) || ct <= 0) throw new Exception(format("%s: cycle duration must be positive", cctx));
            acc += ct;
            t.cycles[ci] = c;
            t.cycleEnd[ci] = acc;
        }
        if (!isFinite(acc) || acc <= 0) throw new Exception(format("%s: total duration must be positive", ctx));
        t.total = acc;
        d.tools[i] = t;
    }

    d.narrator = 0;
    foreach (i; 1 .. d.tools.length) {
        if (d.tools[i].total > d.tools[d.narrator].total) d.narrator = cast(int) i;
    }
    return d;
}

Place locate(const ref Tool t, double elapsed) {
    const double eps = 1e-9;
    if (elapsed >= t.total - eps) return Place(Stage.done, cast(int) t.cycles.length, 1.0, 3);
    if (elapsed < 0) elapsed = 0;
    double acc = 0;
    foreach (ci, c; t.cycles) {
        double[5] ds = [c.createMs, c.statusMs, c.editMs, c.restoreMs, c.removeMs];
        foreach (si; 0 .. 5) {
            double dur = ds[si];
            if (dur > 0 && elapsed < acc + dur - 1e-12) {
                double f = (elapsed - acc) / dur;
                f = clampD(f, 0, 1);
                Stage st = cast(Stage) si;
                return Place(st, cast(int) ci, f, phaseOf(st));
            }
            acc += dur;
        }
    }
    return Place(Stage.done, cast(int) t.cycles.length, 1.0, 3);
}

// ---- Replay clock ---------------------------------------------------------

// The replay clock is the actual recorded cumulative time of the tool with the
// largest recorded total (the narrator). All lanes share this clock. Each of
// the narrator's cycles gets a short beat inside its edit/restore micro-stages
// and at the start of its remove stage, sampled at real stage-relative clock
// values, so all narrated phases are visible at 10 fps. The clock never goes
// backward and the final totals/order use only recorded timings. The remaining
// frames divide the rest of the recorded time proportionally.
double[] buildReplayClocks(const ref Data d) {
    auto nar = d.tools[d.narrator];
    int ncycles = cast(int) nar.cycles.length;
    double[][] holds = new double[][ncycles];
    double[] editStart = new double[ncycles];
    double[] removeStart = new double[ncycles];
    double[] removeHold = new double[ncycles];
    int holdTotal = 0;

    foreach (ci; 0 .. ncycles) {
        auto c = nar.cycles[ci];
        double start = ci == 0 ? 0 : nar.cycleEnd[ci - 1];
        editStart[ci] = start + c.createMs + c.statusMs;
        removeStart[ci] = editStart[ci] + c.editMs + c.restoreMs;
        removeHold[ci] = removeStart[ci] + c.removeMs * 0.02;
        if (c.editMs > 0) {
            holds[ci] ~= editStart[ci] + c.editMs * 0.5;
            holds[ci] ~= editStart[ci] + c.editMs * 0.999;
        }
        if (c.restoreMs > 0) {
            holds[ci] ~= editStart[ci] + c.editMs + c.restoreMs * 0.99;
        }
        if (c.removeMs > 0) {
            holds[ci] ~= removeHold[ci];
        }
        holdTotal += cast(int) holds[ci].length;
    }

    int segCount = ncycles + 1;
    double[] segStart = new double[segCount];
    double[] segLen = new double[segCount];
    segStart[0] = 0;
    segLen[0] = editStart[0];
    foreach (k; 0 .. ncycles) {
        segStart[k + 1] = removeHold[k];
        double segEnd = k < ncycles - 1 ? editStart[k + 1] : nar.total;
        segLen[k + 1] = segEnd - segStart[k + 1];
        if (segLen[k + 1] < 0) segLen[k + 1] = 0;
    }
    if (segLen[0] < 0) segLen[0] = 0;

    int moving = REPLAY_FRAMES - holdTotal;
    if (moving < segCount) throw new Exception("internal error: replay frame budget too small");

    int[] counts = new int[segCount];
    foreach (j; 0 .. segCount) counts[j] = 1;
    int extra = moving - segCount;
    if (extra > 0) {
        double sumLen = 0;
        foreach (j; 0 .. segCount) sumLen += segLen[j];
        double[] frac = new double[segCount];
        int used = 0;
        foreach (j; 0 .. segCount) {
            double q = sumLen > 0 ? extra * segLen[j] / sumLen : cast(double) extra / segCount;
            int whole = cast(int) floor(q);
            counts[j] += whole;
            used += whole;
            frac[j] = q - whole;
        }
        int left = extra - used;
        while (left > 0) {
            int best = 0;
            foreach (j; 1 .. segCount) {
                if (frac[j] > frac[best]) best = j;
            }
            counts[best]++;
            frac[best] = -1;
            left--;
        }
    }

    double[] clocks;
    foreach (j; 0 .. segCount) {
        for (int i = 0; i < counts[j]; i++) {
            double cval;
            if (j == 0 && i == 0) cval = 0;
            // Start moving segments slightly early so the first sample after a
            // remove beat still lands inside a short Remove stage.
            else cval = segStart[j] + segLen[j] * ((cast(double) i + 0.15) / counts[j]);
            clocks ~= cval;
        }
        if (j < ncycles) {
            foreach (h; holds[j]) clocks ~= h;
        }
    }
    if (clocks.length != REPLAY_FRAMES) {
        throw new Exception(format("internal error: built %d replay frames, expected %d", clocks.length, REPLAY_FRAMES));
    }
    foreach (i; 1 .. clocks.length) {
        if (clocks[i] < clocks[i - 1] - 1e-9) {
            throw new Exception("internal error: replay clock moved backwards");
        }
    }
    return clocks;
}

// ---- SVG drawing ----------------------------------------------------------

void putText(ref Appender!string a, double x, double y, string s, double size, string fill,
        int weight = 400, string anchor = "start", double ls = 0) {
    string anc = anchor == "start" ? "" : format(` text-anchor="%s"`, anchor);
    string track = ls != 0 ? format(` letter-spacing="%.1f"`, ls) : "";
    put(a, format(`<text x="%.1f" y="%.1f"%s font-size="%.1f" font-weight="%d"%s fill="%s">%s</text>`,
        x, y, anc, size, weight, track, fill, xmlEscape(s)));
}

void putRect(ref Appender!string a, double x, double y, double w, double h, double rx,
        string fill, string stroke = "none", double sw = 0) {
    string st = stroke == "none" ? "" : format(` stroke="%s" stroke-width="%.1f"`, stroke, sw);
    put(a, format(`<rect x="%.1f" y="%.1f" width="%.1f" height="%.1f" rx="%.1f" fill="%s"%s/>`,
        x, y, w, h, rx, fill, st));
}

void putLine(ref Appender!string a, double x1, double y1, double x2, double y2,
        string color, double width, double opacity = 1) {
    string op = opacity >= 0.999 ? "" : format(` opacity="%.2f"`, opacity);
    put(a, format(`<path d="M %.1f %.1f L %.1f %.1f" fill="none" stroke="%s" stroke-width="%.1f" stroke-linecap="round"%s/>`,
        x1, y1, x2, y2, color, width, op));
}

void putLeaf(ref Appender!string a, double x, double y, double sc, bool up, string fill) {
    double dir = up ? -1.0 : 1.0;
    double bx = x, by = y;
    double c1x = x + 3 * sc, c1y = y + dir * 14 * sc;
    double c2x = x + 15 * sc, c2y = y + dir * 27 * sc;
    double tx = x + 38 * sc, ty = y + dir * 26 * sc;
    double r1x = x + 31 * sc, r1y = y + dir * 10 * sc;
    double r2x = x + 16 * sc, r2y = y + dir * 1 * sc;
    put(a, format(`<path d="M %.1f %.1f C %.1f %.1f %.1f %.1f %.1f %.1f C %.1f %.1f %.1f %.1f %.1f %.1f Z" fill="%s"/>`,
        bx, by, c1x, c1y, c2x, c2y, tx, ty, r1x, r1y, r2x, r2y, bx, by, fill));
    if (sc >= 0.8) {
        put(a, format(`<path d="M %.1f %.1f Q %.1f %.1f %.1f %.1f" fill="none" stroke="%s" stroke-width="%.1f" stroke-linecap="round" opacity="0.45"/>`,
            x + 5 * sc, y + dir * 4 * sc, x + 15 * sc, y + dir * 15 * sc,
            x + 29 * sc, y + dir * 21 * sc, DARK, 1.7 * sc));
    }
}

void putArrow(ref Appender!string a, double x1, double x2, double y) {
    putLine(a, x1, y, x2 - 4, y, TAUPE, 2, 0.55);
    put(a, format(`<polygon points="%.1f,%.1f %.1f,%.1f %.1f,%.1f" fill="%s" opacity="0.55"/>`,
        x2, y, x2 - 8, y - 4.5, x2 - 8, y + 4.5, TAUPE));
}

void beginSvg(ref Appender!string a, string aria, string title, string desc) {
    put(a, "<?xml version=\"1.0\" encoding=\"UTF-8\"?>\n");
    put(a, format(`<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 1280 720" width="1280" height="720" role="img" aria-label="%s">`,
        xmlEscape(aria)));
    put(a, format(`<title>%s</title><desc>%s</desc>`, xmlEscape(title), xmlEscape(desc)));
    put(a, format(`<rect width="1280" height="720" fill="%s"/>`, BG));
    put(a, format(`<g font-family="%s">`, FONT_STACK));
}

void endSvg(ref Appender!string a) {
    put(a, "</g></svg>");
}

void drawPhaseRail(ref Appender!string a, int activePhase, string narratorName, int cycleNo, int cyclesTotal) {
    double x = MARGIN_X, y = 150, w = INNER_W, h = 58;
    putRect(a, x, y, w, h, 14, PANEL, PANEL_STROKE, 1.5);
    string[] steps = ["1  Create + first status", "2  Edit + restore", "3  Remove"];
    double cx = 72, py = 159, ph = 40, fs = 22;
    foreach (i, label; steps) {
        double pw = approxWidth(label, fs, 700) + 40;
        if (i == activePhase) putRect(a, cx, py, pw, ph, 10, VERMILION);
        putText(a, cx + 20, 186, label, fs, i == activePhase ? DARK : TAUPE, 700);
        cx += pw;
        if (i < steps.length - 1) {
            putArrow(a, cx + 7, cx + 27, 179);
            cx += 34;
        }
    }
    string nlabel = cycleNo > 0
        ? format("%s \u00b7 cycle %d / %d", narratorName, cycleNo, cyclesTotal)
        : format("%s \u00b7 complete", narratorName);
    double ns = 21;
    double avail = 1204 - (cx + 14);
    double nw = approxWidth(nlabel, ns, 600);
    if (nw > avail && avail > 0) {
        ns = maxD(16, ns * avail / nw);
    }
    putText(a, 1204, 186, nlabel, ns, CREAM, 600, "end");
}

void drawRaceHeader(ref Appender!string a, const ref Data d) {
    putText(a, 56, 42, "BLOODTREES / RECORDED REPLAY", 20, VERMILION, 700, "start", 2.2);
    putText(a, 54, 98, "worktree race", 62, CREAM, 700, "start", -1.8);
    putText(a, 56, 132, "Six recorded cycles per tool, replayed on one clock.", 24, TAUPE);
    putText(a, 1224, 50, format("%d CYCLES EACH \u00b7 %d TOOLS", cast(int) d.tools[0].cycles.length, cast(int) d.tools.length), 19, TAUPE, 700, "end", 1.4);
    putLeaf(a, 880, 93, 0.75, true, VERMILION);
    putText(a, 1224, 92, "one leaf = one completed cycle", 21, TAUPE, 400, "end");
}

void drawEditCells(ref Appender!string a, double x, double y, long edits, int count, int state) {
    // state 0: idle, 1: editing (first count vermilion), 2: restoring (first count cream, rest vermilion)
    int n = cast(int) edits;
    if (n < 1) n = 1;
    if (n > 24) n = 24;
    double gap = 4;
    double maxW = 252;
    double cw = (maxW - gap * (n - 1)) / n;
    if (cw > 12) cw = 12;
    if (cw < 2) cw = 2;
    double ch = 11;
    int k = clampI(count, 0, n);
    foreach (i; 0 .. n) {
        string fill;
        if (state == 0) fill = STRATA;
        else if (state == 1) fill = i < k ? VERMILION : STRATA;
        else fill = i < k ? CREAM : VERMILION;
        putRect(a, x + i * (cw + gap), y, cw, ch, 2, fill);
    }
}

string stageLabel(const ref Data d, const ref Tool t, Place pl, out int cellCount, out int cellState, out int weight) {
    cellCount = 0;
    cellState = 0;
    weight = 400;
    int edits = cast(int) d.edits;
    switch (pl.stage) {
        case Stage.create:
            return format("create %d MiB worktree", d.mib);
        case Stage.status:
            return "first git status";
        case Stage.edit: {
            int n = pl.frac <= 0 ? 0 : cast(int) ceil(edits * pl.frac - 1e-9);
            n = clampI(n, 0, edits);
            cellCount = n;
            cellState = 1;
            weight = 600;
            return format("edit %d/%d files \u00b7 4 KiB", n, edits);
        }
        case Stage.restore: {
            int n = cast(int) floor(edits * pl.frac + 0.5);
            n = clampI(n, 0, edits);
            cellCount = n;
            cellState = 2;
            weight = 600;
            return "restore bytes in place";
        }
        case Stage.remove:
            return "remove clean worktree";
        case Stage.done:
            weight = 600;
            return format("complete \u00b7 %d cycles", cast(int) t.cycles.length);
        default:
            return "";
    }
}

void drawLane(ref Appender!string a, const ref Data d, const ref Tool t, int laneIndex, double elapsed) {
    double y = LANE_TOP + laneIndex * (LANE_H + LANE_GAP);
    double yc = y + TRACK_Y_OFF;
    putRect(a, MARGIN_X, y, INNER_W, LANE_H, 16, PANEL, PANEL_STROKE, 1.5);

    double nameSize = fitSize(t.name, 31, 262, 20, 700);
    putText(a, 80, y + 35, t.name, nameSize, CREAM, 700, "start", -0.3);

    double e = clampD(elapsed, 0, t.total);
    Place pl = locate(t, e);
    bool isDone = pl.stage == Stage.done;

    int cellCount, cellState, stageWeight;
    string sl = stageLabel(d, t, pl, cellCount, cellState, stageWeight);
    double stSize = fitSize(sl, 22, 278, 17, stageWeight);
    string stColor = (cellState != 0 || isDone) ? CREAM : TAUPE;
    putText(a, 80, y + 65, sl, stSize, stColor, stageWeight);
    drawEditCells(a, 80, y + 79, d.edits, cellCount, cellState);

    // Track
    putLine(a, TRACK_X0, yc, TRACK_X1, yc, STRATA, 4);
    putLine(a, TRACK_X1, yc - 12, TRACK_X1, yc + 12, TAUPE, 2, 0.45);
    double p = e / t.total;
    double xTip = TRACK_X0 + TRACK_SPAN * p;
    if (p > 0) putLine(a, TRACK_X0, yc, xTip, yc, VERMILION, 5);

    int ncycles = cast(int) t.cycles.length;
    foreach (k; 0 .. ncycles) {
        if (e >= t.cycleEnd[k] - 1e-9) {
            double nx = TRACK_X0 + TRACK_SPAN * (t.cycleEnd[k] / t.total);
            double nextX = (k + 1 < ncycles)
                ? TRACK_X0 + TRACK_SPAN * (t.cycleEnd[k + 1] / t.total)
                : TRACK_X1 + 46;
            double avail = nextX - nx;
            double sc = clampD(avail / 44.0, 0.58, 1.0);
            putLeaf(a, nx, yc, sc, (k % 2) == 0, VERMILION);
        }
    }

    // Tip: cream block while running, vermilion terminal block when complete.
    if (isDone) putRect(a, xTip - 11, yc - 11, 22, 22, 4, VERMILION, CREAM, 3);
    else putRect(a, xTip - 11, yc - 11, 22, 22, 4, CREAM, VERMILION, 3);

    // Live elapsed readout
    double shown = isDone ? t.total : e;
    string num = formatNumber(shown, 1);
    double numSize = 30;
    double nw = approxWidth(num, numSize, 700);
    if (nw > 158) numSize = maxD(20, numSize * 158 / nw);
    putText(a, 1202, y + 55, num, numSize, CREAM, 700, "end");
    putText(a, 1202, y + 82, "ms elapsed", 19, TAUPE, 400, "end");
}

void drawRaceFooter(ref Appender!string a, const ref Data d) {
    putLine(a, MARGIN_X, 594, 1224, 594, PANEL_STROKE, 1.5);
    putRect(a, 56, 611, 12, 12, 2, VERMILION);

    string lead = "Every cycle:";
    string line1 = format("create %d MiB detached linked worktree \u2192 first git status \u2192 edit %d files \u00d7 4 KiB",
        d.mib, d.edits);
    string line2 = "\u2192 restore original bytes in place \u2192 remove the clean worktree";
    double fs = 23;
    double lw = approxWidth(lead, fs, 700) + 10 + approxWidth(line1, fs, 400);
    if (lw > 1128) fs = maxD(19, fs * 1128 / lw);
    putText(a, 80, 625, lead, fs, CREAM, 700);
    putText(a, 80 + approxWidth(lead, fs, 700) + 10, 625, line1, fs, TAUPE, 400);
    putText(a, 80, 654, line2, fs, TAUPE, 400);

    string note = "Recorded replay \u00b7 elapsed = create + status + edit + restore + remove; harness time excluded.";
    double ns = 20;
    double nw = approxWidth(note, ns, 400);
    if (nw > 1128) ns = maxD(17, ns * 1128 / nw);
    putText(a, 80, 682, note, ns, TAUPE, 400);
}

string renderRaceFrame(const ref Data d, double clock, int frameIndex) {
    auto a = appender!string();
    beginSvg(a,
        format("Bloodtrees worktree race replay, frame %d of %d", frameIndex, REPLAY_FRAMES),
        "worktree race",
        format("Recorded replay of six worktree cycles per tool. Each cycle creates a detached linked worktree of %d MiB, runs git status, edits %d files with 4 KiB each, restores the original bytes in place, then removes the clean worktree. Elapsed is the sum of the five recorded stage times.", d.mib, d.edits));
    drawRaceHeader(a, d);

    auto nar = d.tools[d.narrator];
    double narElapsed = clock < nar.total ? clock : nar.total;
    Place np = locate(nar, narElapsed);
    int active = np.stage == Stage.done ? -1 : np.phase;
    int cycleNo = np.stage == Stage.done ? -1 : np.cycle + 1;
    drawPhaseRail(a, active, nar.name, cycleNo, cast(int) nar.cycles.length);

    foreach (i, ref t; d.tools) {
        double laneElapsed = clock < t.total ? clock : t.total;
        drawLane(a, d, t, cast(int) i, laneElapsed);
    }
    drawRaceFooter(a, d);
    endSvg(a);
    return a.data;
}

// ---- Final leaderboard ----------------------------------------------------

void drawFinalHeader(ref Appender!string a) {
    putText(a, 56, 42, "BLOODTREES / RECORDED REPLAY", 20, VERMILION, 700, "start", 2.2);
    putText(a, 54, 98, "recorded totals", 62, CREAM, 700, "start", -1.8);
    putText(a, 56, 132, "Six recorded cycles per tool, ranked by elapsed time.", 24, TAUPE);
    putText(a, 1224, 50, "FINAL BOARD", 19, TAUPE, 700, "end", 1.6);
    putText(a, 1224, 92, "lowest recorded total first", 21, TAUPE, 400, "end");
}

string renderFinalFrame(const ref Data d) {
    auto a = appender!string();
    beginSvg(a,
        "Bloodtrees worktree race final leaderboard",
        "worktree race: recorded totals",
        format("Final recorded totals for three tools over six worktree cycles each. Every cycle creates a detached linked %d MiB worktree, runs git status, edits %d files with 4 KiB each, restores original bytes in place, and removes the clean worktree. Recorded elapsed is the sum of all five stage timings; harness time is excluded.", d.mib, d.edits));
    drawFinalHeader(a);

    int[3] order = [0, 1, 2];
    foreach (i; 0 .. 3) {
        foreach (j; i + 1 .. 3) {
            if (d.tools[order[j]].total < d.tools[order[i]].total - 1e-9) {
                int tmp = order[i]; order[i] = order[j]; order[j] = tmp;
            }
        }
    }
    int[3] ranks;
    foreach (ri; 0 .. 3) {
        int idx = order[ri];
        int r = 1;
        foreach (rj; 0 .. 3) {
            if (d.tools[order[rj]].total < d.tools[idx].total - 1e-9) r++;
        }
        ranks[idx] = r;
    }

    foreach (ri; 0 .. 3) {
        int idx = order[ri];
        auto t = d.tools[idx];
        double y = 154 + ri * 126;
        bool top = ranks[idx] == 1;

        putRect(a, MARGIN_X, y, INNER_W, 112, 18, PANEL, top ? VERMILION : PANEL_STROKE, top ? 2.5 : 1.5);
        putRect(a, 80, y + 29, 54, 54, 11, top ? VERMILION : STRATA, top ? "none" : PANEL_STROKE, top ? 0 : 1.5);
        putText(a, 107, y + 67, format("%d", ranks[idx]), 31, top ? DARK : CREAM, 700, "middle");

        double ns = fitSize(t.name, 34, 230, 22, 700);
        putText(a, 158, y + 46, t.name, ns, CREAM, 700, "start", -0.3);

        int n = cast(int) t.cycles.length;
        long editsTotal = cast(long) n * d.edits;
        string counts = format("%d/%d cycles \u00b7 %d/%d worktrees removed \u00b7 %d file edits", n, n, n, n, editsTotal);
        double cs = fitSize(counts, 23, 480, 19, 400);
        putText(a, 158, y + 80, counts, cs, TAUPE, 400);

        // Six-leaf twig: one leaf per completed cycle.
        double stemY = y + 58;
        double sx0 = 668, step = 26.5;
        putLine(a, sx0, stemY, sx0 + step * (n - 1) + 6, stemY, VERMILION, 4);
        foreach (k; 0 .. n) {
            putLeaf(a, sx0 + k * step, stemY, 0.62, (k % 2) == 0, VERMILION);
        }

        string num = formatNumber(t.total, 2);
        double es = 48;
        double ew = approxWidth(num, es, 700);
        if (ew > 340) es = maxD(30, es * 340 / ew);
        putText(a, 1202, y + 58, num, es, CREAM, 700, "end");
        putText(a, 1202, y + 86, "ms elapsed", 20, TAUPE, 400, "end");
    }

    // Aggregate counts, computed from the validated input.
    int totalCycles = 0;
    foreach (ref t; d.tools) totalCycles += cast(int) t.cycles.length;
    long totalEdits = cast(long) totalCycles * d.edits;

    double py = 538, ph = 86;
    putRect(a, MARGIN_X, py, INNER_W, ph, 16, PANEL, PANEL_STROKE, 1.5);
    string[4] values = [
        format("%d", totalCycles),
        format("%d / %d", totalCycles, totalCycles),
        format("%d", totalEdits),
        format("%d MiB", d.mib)
    ];
    string[4] labels = [
        "cycles completed",
        "clean worktree removals",
        "file edits \u00b7 4 KiB each",
        "fixture per worktree"
    ];
    double[4] xs = [86, 364, 642, 920];
    foreach (i; 0 .. 4) {
        if (i > 0) putLine(a, xs[i] - 18, py + 18, xs[i] - 18, py + 68, PANEL_STROKE, 1.5);
        putText(a, xs[i], py + 40, values[i], 36, CREAM, 700, "start", -0.4);
        double ls = fitSize(labels[i], 21.5, 250, 18, 400);
        putText(a, xs[i], py + 69, labels[i], ls, TAUPE, 400);
    }

    putText(a, 56, 654, "Recorded replay \u00b7 elapsed = create + status + edit + restore + remove; harness time excluded.", 21, TAUPE);
    putText(a, 56, 682, "Edit, restore, and remove beats are held for legibility; totals and ranks use only recorded timings.", 21, TAUPE);
    endSvg(a);
    return a.data;
}

// ---- CLI ------------------------------------------------------------------

int run(string[] args) {
    if (args.length != 3) {
        stderr.writeln("usage: ldc2 -run art/race.d <bench.json> <output-frame-dir>");
        return 2;
    }
    auto d = loadData(args[1]);
    string outDir = args[2];
    if (!exists(outDir)) mkdirRecurse(outDir);

    auto clocks = buildReplayClocks(d);
    foreach (f; 0 .. FRAME_COUNT) {
        string svg = f < REPLAY_FRAMES ? renderRaceFrame(d, clocks[f], f) : renderFinalFrame(d);
        write(buildPath(outDir, format("%03d.svg", f)), svg);
    }
    writeln(format("wrote %d frames (000.svg..%03d.svg), %d lanes x %d cycles, to %s",
        FRAME_COUNT, FRAME_COUNT - 1, cast(int) d.tools.length, cast(int) d.tools[0].cycles.length, outDir));
    return 0;
}

int main(string[] args) {
    try {
        return run(args);
    } catch (Exception e) {
        stderr.writeln("race: ", e.msg);
        return 1;
    }
}