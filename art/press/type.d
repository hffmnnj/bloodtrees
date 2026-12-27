/// Typesetting for the plates: outlined glyphs from a committed atlas, one
/// theme-aware stylesheet, and a small SVG document. No fonts are needed to
/// reproduce the artwork.
module press.type;

import std.array : appender, Appender, replace;
import std.conv : to;
import std.exception : enforce;
import std.file : mkdirRecurse, readText, write;
import std.format : format;
import std.json : JSONValue, parseJSON;
import std.math : round;
import std.path : dirName;
import std.stdio : writefln;

enum Anchor { start, middle, end }

struct Glyph {
    double advance;
    string path;
}

struct Face {
    char key;
    double upm;
    Glyph[dchar] glyphs;
    double[string] kern;
}

struct Faces {
    Face serif, sans, bold, mono;
}

/// Shortest decimal form, at most two places.
string num(double value) {
    auto s = format("%.2f", value);
    while (s[$ - 1] == '0') s = s[0 .. $ - 1];
    if (s[$ - 1] == '.') s = s[0 .. $ - 1];
    return s == "-0" ? "0" : s;
}

double number(JSONValue v) {
    import std.json : JSONType;
    switch (v.type) {
        case JSONType.integer: return v.integer;
        case JSONType.uinteger: return v.uinteger;
        case JSONType.float_: return v.floating;
        default: throw new Exception("Expected a number, found " ~ v.toString);
    }
}

JSONValue load(string path) {
    return parseJSON(readText(path));
}

double mib(double bytes) {
    return bytes / (1024.0 * 1024.0);
}

Faces loadFaces(string path = "art/press/glyphs.json") {
    auto atlas = load(path);
    Face face(string name, char key) {
        auto data = atlas[name];
        Face f = {key: key, upm: number(data["upm"])};
        foreach (string c, g; data["glyphs"].object)
            f.glyphs[c.to!dstring[0]] = Glyph(number(g.array[0]), g.array[1].str);
        foreach (string pair, v; data["kern"].object) f.kern[pair] = number(v);
        return f;
    }
    return Faces(face("serif", 's'), face("sans", 'n'), face("bold", 'b'), face("mono", 'm'));
}

/// Ink on bone paper by day, bone on ink by night. Each plate carries its own
/// ground, so it stays legible whichever page it lands on.
enum theme = `
.paper{fill:#F2E8D7}.ink{fill:#1D1411}.soft{fill:#6A564A}.red{fill:#C22D16}
.gold{fill:#A66C06}.ghost{fill:#E6D9C3}.wash{fill:#B79C82}
.line{fill:none;stroke:#CDB99B}.stem{fill:none;stroke:#1D1411;stroke-linecap:round}
.root{fill:none;stroke:#3A2A22;stroke-linecap:round}.sap{fill:none;stroke:#C22D16;stroke-linecap:round}
.new{fill:none;stroke:#A66C06;stroke-linecap:round}.cut{fill:none;stroke:#F2E8D7}
@media (prefers-color-scheme:dark){
.paper{fill:#171110}.ink{fill:#F2E8D7}.soft{fill:#BBA695}.red{fill:#FF6041}
.gold{fill:#EAB452}.ghost{fill:#2B201B}.wash{fill:#806757}
.line{stroke:#44332B}.stem{stroke:#F2E8D7}.root{stroke:#C9B5A2}.sap{stroke:#FF6041}
.new{stroke:#EAB452}.cut{stroke:#171110}}`;

/// A seven-lobed maple leaf, ten units in radius.
enum leafPath = "M0-10 1.6-4 6.5-7.5 4.5-2.5 10-1.5 4.8 .8 7.5 5.5 2 3 .5 4 .4 9h-.8L-.5 4-2 3-7.5 5.5-4.8 .8-10-1.5-4.5-2.5-6.5-7.5-1.6-4Z";

final class Doc {
    double width, height;
    Faces* faces;
    Appender!string content;
    private bool[string] used;
    private Appender!string glyphDefs;
    string css;
    string defs;

    this(double width, double height, ref Faces faces) {
        this.width = width;
        this.height = height;
        this.faces = &faces;
    }

    void put(string s) {
        content.put(s);
        content.put('\n');
    }

    void rect(double x, double y, double w, double h, string cls, double rx = 0) {
        put(format(`<rect x="%s" y="%s" width="%s" height="%s"%s class="%s"/>`, num(x), num(y),
                num(w), num(h), rx > 0 ? ` rx="` ~ num(rx) ~ `"` : "", cls));
    }

    void path(string d, string cls, double strokeWidth = 0) {
        put(format(`<path d="%s" class="%s"%s/>`, d, cls,
                strokeWidth > 0 ? ` stroke-width="` ~ num(strokeWidth) ~ `"` : ""));
    }

    void leaf(double x, double y, double scale, string cls, double rotate = 0) {
        put(format(`<path d="%s" class="%s" transform="translate(%s %s) rotate(%s) scale(%s)"/>`,
                leafPath, cls, num(x), num(y), num(rotate), num(scale)));
    }

    /// Sets one line with pair kerning and returns its width in user units.
    double text(string s, double x, double y, double size, const ref Face face, string cls,
            Anchor anchor = Anchor.start, double tracking = 0) {
        const width = measure(s, size, face, tracking);
        if (anchor == Anchor.middle) x -= width / 2;
        if (anchor == Anchor.end) x -= width;
        const k = size / face.upm;
        auto run = appender!string;
        double pen = 0;
        dchar previous = 0;
        foreach (dchar c; s) {
            if (previous) pen += face.kern.get([previous, c].to!string, 0);
            const glyph = face.glyphs[c];
            if (glyph.path.length) {
                const id = format("%c%x", face.key, cast(uint) c);
                if (id !in used) {
                    used[id] = true;
                    glyphDefs.put(format(`<path id="%s" d="%s"/>`, id, glyph.path));
                }
                run.put(pen == 0 ? format(`<use href="#%s"/>`, id)
                        : format(`<use href="#%s" x="%d"/>`, id, cast(long) round(pen)));
            }
            pen += glyph.advance + tracking / k;
            previous = c;
        }
        put(format(`<g class="%s" transform="translate(%s %s) scale(%.6f %.6f)">%s</g>`, cls,
                num(x), num(y), k, -k, run.data));
        return width;
    }

    double measure(string s, double size, const ref Face face, double tracking = 0) const {
        double units = 0;
        size_t count;
        dchar previous = 0;
        foreach (dchar c; s) {
            enforce(c in face.glyphs, format("Glyph U+%04X is not in the atlas", cast(uint) c));
            if (previous) units += face.kern.get([previous, c].to!string, 0);
            units += face.glyphs[c].advance;
            previous = c;
            ++count;
        }
        return units * size / face.upm + (count ? tracking * (count - 1) : 0);
    }

    /// The double-ruled ground shared by every data plate.
    void plate(string kicker, string numeral, string[] title, bool narrow) {
        const x = narrow ? 36 : 56;
        rect(0, 0, width, height, "paper", 10);
        put(format(`<rect x="%s" y="%s" width="%s" height="%s" class="line" stroke-width="1.5"/>`,
                num(narrow ? 12 : 16), num(narrow ? 12 : 16),
                num(width - (narrow ? 24 : 32)), num(height - (narrow ? 24 : 32))));
        text(kicker, x, narrow ? 58 : 66, narrow ? 19 : 17, faces.bold, "red", Anchor.start, 2.4);
        text(numeral, width - x, narrow ? 60 : 68, narrow ? 28 : 28, faces.serif, "soft", Anchor.end);
        foreach (i, row; title)
            text(row, x - 2, (narrow ? 116 : 130) + i * (narrow ? 56 : 62), narrow ? 58 : 66,
                    faces.serif, "ink");
    }

    string render(string title, string description, string stylesheet = theme) {
        auto svg = appender!string;
        svg.put(format(`<svg xmlns="http://www.w3.org/2000/svg" width="%s" height="%s" viewBox="0 0 %s %s" role="img" aria-labelledby="t d">`,
                num(width), num(height), num(width), num(height)));
        svg.put("\n<title id=\"t\">" ~ escape(title) ~ "</title>\n<desc id=\"d\">" ~ escape(description) ~ "</desc>\n");
        if (stylesheet.length || css.length) svg.put("<style>" ~ stylesheet ~ css ~ "\n</style>\n");
        if (glyphDefs.data.length || defs.length) svg.put("<defs>" ~ glyphDefs.data ~ defs ~ "</defs>\n");
        svg.put(content.data);
        svg.put("</svg>\n");
        return svg.data;
    }

    void save(string file, string title, string description) {
        const svg = render(title, description);
        mkdirRecurse(file.dirName);
        write(file, svg);
        writefln("%s  %.1f KiB", file, svg.length / 1024.0);
    }
}

string escape(string s) {
    return s.replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;").replace(`"`, "&quot;");
}
