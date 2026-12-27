/// Reproduce the README artwork from committed data:
///
///     ldc2 -i -Iart -run art/press/main.d
module main;

import press.cover;
import press.plates;
import press.race;
import press.type;

void main() {
    auto faces = loadFaces();
    cover(faces);
    race(faces, false);
    race(faces, true);
    foreach (narrow; [false, true]) {
        blocks(faces, narrow);
        edit(faces, narrow);
        builds(faces, narrow);
        colophon(faces, narrow);
    }
}
