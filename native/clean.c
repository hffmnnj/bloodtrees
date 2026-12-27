// Guarded removal of a single managed build artifact. The caller supplies
// identities from a fresh walk, never a path parsed from the manifest.
#if defined(__linux__) && !defined(_GNU_SOURCE)
#define _GNU_SOURCE
#endif
#include <stdint.h>
#include <string.h>

// Three (device, low file ID, high file ID) tuples, then the file shape.
enum { state_id = 0, build_id = 3, file_id = 6, file_size = 9, links, removed, fields };
enum { refused = -1, pending = -2, incomplete = -3 };

#ifdef _WIN32
#define WIN32_LEAN_AND_MEAN
#include <windows.h>

static int same_id(HANDLE h, const uint64_t *id) {
    FILE_ID_INFO f;
    return GetFileInformationByHandleEx(h, FileIdInfo, &f, sizeof f) &&
        f.VolumeSerialNumber == id[0] && !memcmp(f.FileId.Identifier, id + 1, 16);
}

static int time_matches(int64_t ns, int64_t ticks) {
    if (!ticks) return ns == 0;
    return !(ns % 100) && ns / 100 + 116444736000000000LL == ticks;
}

// An open directory handle without FILE_SHARE_DELETE pins the directory
// name. Never enter a reparse point. The final delete uses a file handle.
static HANDLE open_dir(const wchar_t *name, const uint64_t *id) {
    HANDLE dir = CreateFileW(name, FILE_READ_ATTRIBUTES, FILE_SHARE_READ | FILE_SHARE_WRITE,
        NULL, OPEN_EXISTING, FILE_FLAG_BACKUP_SEMANTICS | FILE_FLAG_OPEN_REPARSE_POINT, NULL);
    if (dir == INVALID_HANDLE_VALUE) return dir;
    BY_HANDLE_FILE_INFORMATION info;
    if (GetFileInformationByHandle(dir, &info) && (info.dwFileAttributes & FILE_ATTRIBUTE_DIRECTORY) &&
        !(info.dwFileAttributes & FILE_ATTRIBUTE_REPARSE_POINT) && (!id || same_id(dir, id))) return dir;
    CloseHandle(dir);
    return INVALID_HANDLE_VALUE;
}

int32_t bt_clean_open(void) { return 0; }
int32_t bt_clean_close(int32_t watch) { return watch; }

static int64_t retire(const char *root, const char *rel, const uint64_t *g,
                      int64_t modified, int64_t changed, int32_t watch) {
    wchar_t path[32768];
    int n = MultiByteToWideChar(CP_UTF8, MB_ERR_INVALID_CHARS, root, -1, path, 32768);
    if (watch || !n || n > 32760) return refused;
    HANDLE state = open_dir(path, g + state_id);
    if (state == INVALID_HANDLE_VALUE) return refused;
    HANDLE build = INVALID_HANDLE_VALUE, file = INVALID_HANDLE_VALUE;
    HANDLE *pinned = NULL;
    int held = 0;
    int64_t result = refused;
    if (g[build_id + 1] || g[build_id + 2]) {
        memcpy(path + n - 1, L"\\build", 7 * sizeof(wchar_t));
        n += 6;
        build = open_dir(path, g + build_id);
        if (build == INVALID_HANDLE_VALUE) goto done;
    }
    path[n - 1] = L'\\';
    int len = MultiByteToWideChar(CP_UTF8, MB_ERR_INVALID_CHARS, rel, -1, path + n, 32768 - n);
    if (!len) goto done;
    // OPEN_REPARSE_POINT applies only to the final component. Pin every
    // prefix until the leaf is closed; never follow a nested junction.
    for (int i = n; i < n + len; i++) {
        if (path[i] != L'\\') continue;
        if (!pinned) {
            pinned = HeapAlloc(GetProcessHeap(), 0, sizeof(HANDLE) * len);
            if (!pinned) goto done;
        }
        path[i] = 0;
        HANDLE dir = open_dir(path, NULL);
        if (dir == INVALID_HANDLE_VALUE) goto done;
        pinned[held++] = dir;
        path[i] = L'\\';
    }
    file = CreateFileW(path, DELETE | FILE_READ_ATTRIBUTES, FILE_SHARE_READ, NULL, OPEN_EXISTING,
                       FILE_FLAG_OPEN_REPARSE_POINT, NULL);
    if (file == INVALID_HANDLE_VALUE) goto done;
    BY_HANDLE_FILE_INFORMATION info;
    FILE_BASIC_INFO basic;
    if (!GetFileInformationByHandle(file, &info) ||
        info.dwFileAttributes & (FILE_ATTRIBUTE_DIRECTORY | FILE_ATTRIBUTE_REPARSE_POINT) ||
        !same_id(file, g + file_id) || info.nNumberOfLinks != g[links] ||
        (((uint64_t)info.nFileSizeHigh << 32) | info.nFileSizeLow) != g[file_size]) goto done;
    ULARGE_INTEGER time;
    time.LowPart = info.ftLastWriteTime.dwLowDateTime;
    time.HighPart = info.ftLastWriteTime.dwHighDateTime;
    if (!time_matches(modified, (int64_t)time.QuadPart)) goto done;
    time.LowPart = info.ftCreationTime.dwLowDateTime;
    time.HighPart = info.ftCreationTime.dwHighDateTime;
    if (GetFileInformationByHandleEx(file, FileBasicInfo, &basic, sizeof basic) && basic.ChangeTime.QuadPart > 0)
        time.QuadPart = basic.ChangeTime.QuadPart;
    // Removing an earlier hard link can change ChangeTime at handle close.
    if (!g[removed] && !time_matches(changed, (int64_t)time.QuadPart)) goto done;
    FILE_DISPOSITION_INFO disposition = { TRUE };
    if (SetFileInformationByHandle(file, FileDispositionInfo, &disposition, sizeof disposition)) result = 0;
done:
    if (file != INVALID_HANDLE_VALUE && !CloseHandle(file)) result = incomplete;
    while (held) if (!CloseHandle(pinned[--held])) result = incomplete;
    if (pinned && !HeapFree(GetProcessHeap(), 0, pinned)) result = incomplete;
    if (build != INVALID_HANDLE_VALUE && !CloseHandle(build)) result = incomplete;
    return CloseHandle(state) ? result : incomplete;
}
#else
#include <errno.h>
#include <fcntl.h>
#include <limits.h>
#include <stdio.h>
#include <sys/stat.h>
#include <unistd.h>
#ifdef __APPLE__
#include <sys/event.h>
#define BT_MTIME st_mtimespec
#define BT_CTIME st_ctimespec
#define BT_PIN O_EVTONLY
#else
#include <sys/inotify.h>
#define BT_MTIME st_mtim
#define BT_CTIME st_ctim
#define BT_PIN O_PATH
#endif

// Rename advances ctime itself. Watch the pinned inode across that gap
// so an in-place rewrite with restored size and mtime isn't discarded.
// One queue per cleanup, one short-lived watch per claimed file.
int32_t bt_clean_open(void) {
#ifdef __APPLE__
    return kqueue();
#else
    return inotify_init1(IN_NONBLOCK | IN_CLOEXEC);
#endif
}

int32_t bt_clean_close(int32_t watch) { return close(watch); }

static int monitor(int queue, int pin) {
#ifdef __APPLE__
    struct kevent ev;
    EV_SET(&ev, pin, EVFILT_VNODE, EV_ADD | EV_ONESHOT, NOTE_WRITE | NOTE_EXTEND | NOTE_REVOKE | NOTE_DELETE, 0, NULL);
    return kevent(queue, &ev, 1, NULL, 0, NULL);
#else
    char path[48];
    int n = snprintf(path, sizeof path, "/proc/self/fd/%d", pin);
    if (n <= 0 || (size_t)n >= sizeof path) return -1;
    return inotify_add_watch(queue, path, IN_MODIFY | IN_CLOSE_WRITE | IN_ATTRIB);
#endif
}

static int quiet(int queue, int token) {
#ifdef __APPLE__
    // Closing the pinned descriptor removes its registration.
    struct kevent ev;
    const struct timespec now = { 0, 0 };
    return !token && kevent(queue, NULL, 0, &ev, 1, &now) == 0;
#else
    // The expected first event is our own watch removal. Anything
    // else, including a queue overflow or read error, stops cleanup.
    struct inotify_event event;
    return !inotify_rm_watch(queue, token) && read(queue, &event, sizeof event) == sizeof event &&
        event.wd == token && event.mask == IN_IGNORED;
#endif
}

static int same_id(const struct stat *s, const uint64_t *id) {
    return (uint64_t)s->st_dev == id[0] && s->st_ino == id[1] && !id[2];
}

static int time_matches(int64_t ns, struct timespec t) {
    int64_t sec = ns / 1000000000, rem = ns % 1000000000;
    if (rem < 0) { sec--; rem += 1000000000; }
    return sec == t.tv_sec && rem == t.tv_nsec;
}

static int same_file(const struct stat *s, const uint64_t *g, int64_t modified) {
    return S_ISREG(s->st_mode) && same_id(s, g + file_id) && s->st_nlink == g[links] &&
        (uint64_t)s->st_size == g[file_size] && time_matches(modified, s->BT_MTIME);
}

static int claim(int from, const char *name, int to, const char *dest) {
#ifdef __APPLE__
    return renameatx_np(from, name, to, dest, RENAME_EXCL);
#else
    return renameat2(from, name, to, dest, RENAME_NOREPLACE);
#endif
}

// Rewalk after claiming too: a held directory fd alone still works if
// someone moves the directory (or the whole build) outside its root.
static int open_parent(int state, const uint64_t *g, const char *rel, const char **leaf) {
    *leaf = rel;
    if (!g[build_id + 1]) return state;
    const int flags = O_DIRECTORY | O_RDONLY | O_CLOEXEC | O_NOFOLLOW;
    int parent = openat(state, "build", flags);
    if (parent < 0) return -1;
    struct stat s;
    if (fstat(parent, &s) || !same_id(&s, g + build_id)) {
        close(parent);
        return -1;
    }
    const char *sep;
    while ((sep = strchr(*leaf, '/'))) {
        char name[NAME_MAX + 1];
        size_t len = (size_t)(sep - *leaf);
        if (len >= sizeof name) { close(parent); return -1; }
        memcpy(name, *leaf, len);
        name[len] = 0;
        int dir = openat(parent, name, flags);
        if (close(parent) || dir < 0) {
            if (dir >= 0) close(dir);
            return -1;
        }
        parent = dir;
        *leaf = sep + 1;
    }
    return parent;
}

static int still_under(const char *root, const char *rel, int state, int parent, const uint64_t *g) {
    struct stat before, after;
    if (lstat(root, &after) || !S_ISDIR(after.st_mode) || !same_id(&after, g + state_id)) return 0;
    if (parent == state) return 1;
    const char *leaf;
    int current = open_parent(state, g, rel, &leaf);
    if (current < 0) return 0;
    int ok = !fstat(parent, &before) && !fstat(current, &after) &&
        before.st_dev == after.st_dev && before.st_ino == after.st_ino;
    return !close(current) && ok;
}

// The managed operation lock serializes one private slot. If a name is
// replaced just as we claim it, put it back without clobbering anything.
// On interruption or a failed restore, never reuse an occupied slot.
static int64_t retire(const char *root, const char *rel, const uint64_t *g,
                      int64_t modified, int64_t changed, int32_t watch) {
    int state = open(root, O_DIRECTORY | O_RDONLY | O_CLOEXEC | O_NOFOLLOW);
    if (state < 0) return refused;
    int parent = -1, pin = -1;
    int64_t result = refused;
    const char *slot = "clean-pending";
    const char *name;
    struct stat s;
    if (fstat(state, &s) || !same_id(&s, g + state_id)) goto done;
    parent = open_parent(state, g, rel, &name);
    if (parent < 0) goto done;
    pin = openat(parent, name, BT_PIN | O_NOFOLLOW | O_CLOEXEC | O_NONBLOCK);
    if (pin < 0 || fstat(pin, &s) || !S_ISREG(s.st_mode)) goto done;
    int token = monitor(watch, pin);
    if (token < 0 || fstat(pin, &s) || !same_file(&s, g, modified) || !time_matches(changed, s.BT_CTIME)) goto done;
    if (claim(parent, name, state, slot)) {
        if (errno == EEXIST) result = pending;
        goto done;
    }
    if (!still_under(root, rel, state, parent, g) ||
        fstatat(state, slot, &s, AT_SYMLINK_NOFOLLOW) || !same_file(&s, g, modified) || !quiet(watch, token) ||
        unlinkat(state, slot, 0)) {
        if (claim(state, slot, parent, name)) result = pending;
        goto done;
    }
    if (g[links] == 1) { result = 0; goto done; }
    // Unlink advances ctime. Read its new value from the same pinned
    // inode so a subsequent alias must still match, not just by size.
    if (fstat(pin, &s) || s.st_nlink != g[links] - 1 ||
        s.BT_CTIME.tv_sec < 0 || s.BT_CTIME.tv_sec >= INT64_MAX / 1000000000) result = incomplete;
    else result = (int64_t)s.BT_CTIME.tv_sec * 1000000000 + s.BT_CTIME.tv_nsec;
done:
    if (pin >= 0 && close(pin)) result = incomplete;
    if (parent >= 0 && parent != state && close(parent)) result = incomplete;
    return close(state) ? incomplete : result;
}
#endif

int64_t bt_retire_output(const char *root, const char *rel, const uint64_t *guard, size_t count,
                         int64_t modified, int64_t changed, int32_t watch) {
    if (count != fields || !guard || !*root || !*rel || !guard[links] ||
        (!guard[state_id + 1] && !guard[state_id + 2]) ||
        (!guard[file_id + 1] && !guard[file_id + 2])) return refused;
    if (!guard[build_id + 1] && !guard[build_id + 2] && strcmp(rel, "outputs.json")) return refused;
#ifndef _WIN32
    if (guard[build_id + 2]) return refused;
#endif
    // Only single, non-dot components can enter the descriptor walk.
    const char *start = rel;
    for (const char *p = rel; ; p++) {
#ifdef _WIN32
        if (*p == ':' || *p == '/') return refused;
        if (*p != '\\' && *p) continue;
        if (p > start && (p[-1] == ' ' || p[-1] == '.')) return refused;
#else
        if (*p != '/' && *p) continue;
#endif
        if (p == start || (p - start == 1 && *start == '.') ||
            (p - start == 2 && !memcmp(start, "..", 2))) return refused;
        if (!*p) break;
        start = p + 1;
    }
    return retire(root, rel, guard, modified, changed, watch);
}
