// Create a new, independent file by sharing extents. A miss is ordinary:
// Git will check out the blob instead.
#if defined(__linux__) && !defined(_GNU_SOURCE)
#define _GNU_SOURCE
#endif
#include <string.h>
#include <stdint.h>
#ifdef _WIN32
#define WIN32_LEAN_AND_MEAN
#include <windows.h>
#include <winioctl.h>

static int wide(const char *s, wchar_t *w) {
    return MultiByteToWideChar(CP_UTF8, MB_ERR_INVALID_CHARS, s, -1, w, 32768);
}

// ReFS uses 4 KiB or 64 KiB clusters. If the volume can't be queried,
// a 64 KiB boundary is conservative for both.
static DWORD cluster_size(const wchar_t *path) {
    wchar_t root[32768];
    DWORD sectors, bytes, available, total;
    if (GetVolumePathNameW(path, root, 32768) &&
        GetDiskFreeSpaceW(root, &sectors, &bytes, &available, &total) &&
        (ULONGLONG)sectors * bytes == 4096)
        return 4096;
    return 65536;
}

// Clone the aligned prefix in bounded requests, then copy any partial unit.
static int duplicate(HANDLE in, HANDLE out, DWORD cluster) {
    LARGE_INTEGER size;
    if (!GetFileSizeEx(in, &size) || size.QuadPart < cluster ||
        !SetFilePointerEx(out, size, NULL, FILE_BEGIN) || !SetEndOfFile(out))
        return 0;
    DUPLICATE_EXTENTS_DATA part = {0};
    part.FileHandle = in;
    LONGLONG left = size.QuadPart;
    DWORD returned;
    while (left >= cluster) {
        part.ByteCount.QuadPart = left > (1LL << 30) ? (1LL << 30) : left - left % cluster;
        if (!DeviceIoControl(out, FSCTL_DUPLICATE_EXTENTS_TO_FILE, &part,
                             sizeof part, NULL, 0, &returned, NULL))
            return 0;
        part.SourceFileOffset.QuadPart += part.ByteCount.QuadPart;
        part.TargetFileOffset = part.SourceFileOffset;
        left -= part.ByteCount.QuadPart;
    }
    if (!left) return 1;
    BYTE tail[65536];
    DWORD n;
    return SetFilePointerEx(in, part.SourceFileOffset, NULL, FILE_BEGIN) &&
           SetFilePointerEx(out, part.TargetFileOffset, NULL, FILE_BEGIN) &&
           ReadFile(in, tail, (DWORD)left, &n, NULL) && n == left &&
           WriteFile(out, tail, (DWORD)left, &n, NULL) && n == left;
}

static int wide_path(const char *s, size_t len, wchar_t *w) {
    if (!len || len > 3 * 32767 || memchr(s, 0, len)) return 0;
    int n = MultiByteToWideChar(CP_UTF8, MB_ERR_INVALID_CHARS, s, (int)len, w, 32767);
    w[n] = 0;
    return n;
}

static int copy_windows(HANDLE in, HANDLE out);

static int windows_id(HANDLE h, const uint64_t *id) {
    FILE_ID_INFO info;
    return GetFileInformationByHandleEx(h, FileIdInfo, &info, sizeof info) &&
        info.VolumeSerialNumber == id[0] && !memcmp(info.FileId.Identifier, id + 1, 16);
}

// A failed clone in a checkout stage is a normal miss. For a
// conversion we need the actual working bytes, so keep the exclusive
// handle and finish an ordinary copy without reopening the name.
static int windows_file(const wchar_t *src, const wchar_t *dst, const uint64_t *original) {
    HANDLE in = CreateFileW(src, GENERIC_READ, FILE_SHARE_READ, NULL, OPEN_EXISTING,
                            FILE_FLAG_OPEN_REPARSE_POINT, NULL);
    int result = original ? -1 : 0;
    if (in == INVALID_HANDLE_VALUE) return result;
    BY_HANDLE_FILE_INFORMATION info;
    if (GetFileInformationByHandle(in, &info) &&
        !(info.dwFileAttributes & (FILE_ATTRIBUTE_DIRECTORY | FILE_ATTRIBUTE_REPARSE_POINT)) &&
        (!original || windows_id(in, original))) {
        DWORD flags = GENERIC_READ | GENERIC_WRITE | (original ? 0 : DELETE);
        HANDLE out = CreateFileW(dst, flags, 0, NULL, CREATE_NEW, FILE_ATTRIBUTE_NORMAL, NULL);
        if (out != INVALID_HANDLE_VALUE) {
            if (duplicate(in, out, cluster_size(src))) result = 1;
            else if (original) result = copy_windows(in, out);
            else {
                FILE_DISPOSITION_INFO remove = { TRUE };
                if (!SetFileInformationByHandle(out, FileDispositionInfo, &remove, sizeof remove)) result = -1;
            }
            if (!CloseHandle(out)) result = -1;
        }
    }
    return CloseHandle(in) ? result : -1;
}

int bt_clone(const char *from, size_t n, const char *to, size_t m, int mode) {
    (void)mode;
    wchar_t src[32768], dst[32768];
    if (!wide_path(from, n, src) || !wide_path(to, m, dst)) return 0;
    return windows_file(src, dst, NULL);
}
#else
#include <errno.h>
#include <fcntl.h>
#include <sys/stat.h>
#include <sys/resource.h>
#include <unistd.h>
#ifdef __APPLE__
#include <sys/clonefile.h>
static int open_checked(const char *path, int flags) {
    return open(path, (flags & ~O_NOFOLLOW) | O_NOFOLLOW_ANY);
}
#else
#include <dirent.h>
#include <dlfcn.h>
#include <linux/btrfs.h>
#include <linux/fs.h>
#include <linux/fiemap.h>
#include <linux/magic.h>
#include <linux/openat2.h>
#include <pthread.h>
#include <stdio.h>
#include <stdlib.h>
#include <sys/ioctl.h>
#include <sys/syscall.h>
#include <sys/vfs.h>
#include <sys/statvfs.h>
#include <sys/xattr.h>

static int open_source(int dir, const char *from, unsigned flags) {
    struct open_how how = { .flags = flags, .resolve = RESOLVE_NO_SYMLINKS };
    if (dir != AT_FDCWD) how.resolve |= RESOLVE_BENEATH;
    return syscall(SYS_openat2, dir, from, &how, sizeof(how));
}

// Older kernels can clone and compare files too. Keep the same no-link
// rule on every component, not just the leaf. Both callers supply
// absolute paths and O_NOFOLLOW.
static int open_checked(const char *path, int flags) {
    int fd = open_source(AT_FDCWD, path, flags);
    if (fd >= 0 || errno != ENOSYS || *path != '/') return fd;
    const int dirs = O_PATH | O_DIRECTORY | O_NOFOLLOW | O_CLOEXEC;
    int parent = open("/", dirs);
    if (parent < 0) return -1;
    const char *name = path + 1, *slash;
    while ((slash = strchr(name, '/'))) {
        char part[256];
        size_t n = slash - name;
        if (!n || n >= sizeof part) { close(parent); return -1; }
        memcpy(part, name, n);
        part[n] = 0;
        int child = openat(parent, part, dirs);
        close(parent);
        if (child < 0) return -1;
        parent = child;
        name = slash + 1;
    }
    fd = openat(parent, name, flags);
    close(parent);
    return fd;
}

#endif

// Borrow the two Blood slices, terminating them only for the system
// calls. Both supported POSIX hosts limit pathnames to at most 4 KiB.
int bt_clone(const char *src, size_t n, const char *dst, size_t m, int mode) {
    char from[4096], to[4096];
    if (!n || n >= sizeof from || !m || m >= sizeof to || memchr(src, 0, n) || memchr(dst, 0, m)) return 0;
    memcpy(from, src, n);
    memcpy(to, dst, m);
    from[n] = to[m] = 0;
    int flags = O_RDONLY | O_NOFOLLOW | O_NONBLOCK | O_CLOEXEC;
    int in = open_checked(from, flags);
    if (in < 0) return 0;
    struct stat st;
    if (fstat(in, &st) || !S_ISREG(st.st_mode) || !st.st_size) {
        close(in);
        return 0;
    }
#ifdef __APPLE__
    int created = fclonefileat(in, AT_FDCWD, to, 0) == 0;
    // chmod ignores the umask. Keep clones private rather than widening
    // access or briefly changing the process-wide umask.
    int ok = created && chmod(to, mode & 0700) == 0;
#else
    int out = open(to, O_CREAT | O_EXCL | O_RDWR | O_CLOEXEC, mode & 0777);
    int created = out >= 0;
    int ok = created && ioctl(out, FICLONE, in) == 0;
    // Clones share extents, not the page cache. Overlap the first reads
    // for Git verification with the remaining clones in this batch.
    if (ok && st.st_size >= 2048)
        (void)posix_fadvise(out, 0, 1048576, POSIX_FADV_WILLNEED);
    if (created && close(out)) ok = 0;
#endif
    close(in);
    if (created && !ok && unlink(to)) return -1;
    return ok;
}
#endif

// readdir includes names that a UTF-8-only listing might omit. Blood
// already rechecked the identity of each expected file after hashing.
int bt_exact_count(const char *from, int expected) {
#if defined(__linux__)
    int fd = open(from, O_RDONLY | O_DIRECTORY | O_NOFOLLOW | O_CLOEXEC);
    if (fd < 0) return 0;
    DIR *dir = fdopendir(fd);
    if (!dir) { close(fd); return 0; }
    int count = 0;
    errno = 0;
    for (struct dirent *e; (e = readdir(dir)); ) {
        if (strcmp(e->d_name, ".") && strcmp(e->d_name, "..")) count++;
    }
    int error = errno;
    return !closedir(dir) && !error && count == expected;
#else
    (void)from;
    (void)expected;
    return 0;
#endif
}

// -2 just prepares a parent, -1 publishes one file. A directory collision
// may fall back to single-file moves, but no move replaces an existing name.
int bt_publish(const char *from, const char *root, const char *name, int expected) {
#if defined(__linux__)
    if (expected >= 0 && !bt_exact_count(from, expected)) return -1;
    if (!expected) return rmdir(from) == 0 ? 1 : -1;
    int flags = O_PATH | O_DIRECTORY | O_NOFOLLOW | O_CLOEXEC;
    int parent = open(root, flags);
    if (parent < 0) return -1;
    int result = -1;
    // Walk from the destination by descriptor. Never follow a symlink
    // that an editor or a concurrent process left in a parent component.
    const char *slash;
    while ((slash = strchr(name, '/'))) {
        char part[256];
        size_t len = (size_t)(slash - name);
        if (!len || len >= sizeof part) goto done;
        memcpy(part, name, len);
        part[len] = '\0';
        if (!strcmp(part, ".") || !strcmp(part, "..")) goto done;
        int next = openat(parent, part, flags);
        if (next < 0 && errno == ENOENT) {
            if (mkdirat(parent, part, 0777) && errno != EEXIST) goto done;
            next = openat(parent, part, flags);
        }
        if (next < 0) goto done;
        close(parent);
        parent = next;
        name = slash + 1;
    }
    if (expected == -2) result = 1;
    else if (renameat2(AT_FDCWD, from, parent, name, RENAME_NOREPLACE) == 0) result = 1;
    else if (expected > 0 && errno == EEXIST) result = 0;
    else if (errno == ENOSYS || errno == EINVAL || errno == EOPNOTSUPP) {
        // linkat never replaces an existing name. Its source is the
        // private clone, not the editable source worktree. A successful
        // move leaves the new inode with exactly one name.
        if (expected > 0) result = 0;
        else if (!linkat(AT_FDCWD, from, parent, name, 0) && !unlink(from)) result = 1;
    }
done:
    close(parent);
    return result;
#else
    (void)from;
    (void)root;
    (void)name;
    (void)expected;
    return 0;
#endif
}

// A rename keeps the staging inode's ACL and group. If either parent
// has inheritance rules, let Git create the checkout directly instead.
int bt_volume(const char *dir) {
#if defined(__linux__)
    struct stat st;
    if (stat(dir, &st) || (st.st_mode & S_ISGID) ||
        getxattr(dir, "system.posix_acl_default", NULL, 0) >= 0 ||
        (errno != ENODATA && errno != EOPNOTSUPP)) return 0;
    struct statfs fs;
    if (!statfs(dir, &fs) && fs.f_type == BTRFS_SUPER_MAGIC) return 2;
    int flags = O_TMPFILE | O_RDWR | O_CLOEXEC;
    int a = open(dir, flags, 0600);
    if (a < 0) return 1;
    int b = open(dir, flags, 0600);
    int unsupported = b >= 0 && ioctl(b, FICLONE, a) < 0 &&
                      (errno == EOPNOTSUPP || errno == ENOTTY);
    if (b >= 0) close(b);
    close(a);
    if (unsupported) return 0;
#elif defined(_WIN32)
    wchar_t path[32768], root[32768];
    DWORD flags;
    if (wide(dir, path) && GetVolumePathNameW(path, root, 32768) &&
        GetVolumeInformationW(root, NULL, 0, NULL, NULL, &flags, NULL, 0) &&
        !(flags & FILE_SUPPORTS_BLOCK_REFCOUNTING)) return 0;
#else
    (void)dir;
#endif
    return 1;
}

#include <stdint.h>

#if defined(__linux__)
static int zstd_property(int fd, int enable) {
    const char property[] = "btrfs.compression";
    if (enable && fsetxattr(fd, property, "zstd", 4, 0)) return -1;
    char value[32];
    ssize_t n = fgetxattr(fd, property, value, sizeof value);
    if (n < 0) return errno == ENODATA ? 0 : -1;
    // A directory already configured by the user can have a level suffix.
    return (n == 4 || (!enable && n > 5 && value[4] == ':')) && !memcmp(value, "zstd", 4);
}
#endif

// Check that the property can be set before creating a branch or a
// worktree registration. Neither the parent nor a named file is changed.
int bt_can_zstd(const char *parent) {
#if defined(__linux__)
    int dir = open_source(AT_FDCWD, parent, O_RDONLY | O_DIRECTORY | O_CLOEXEC);
    if (dir < 0) return 0;
    struct stat st;
    struct statfs fs;
    int result = 0;
    if (!fstatfs(dir, &fs) && fs.f_type == BTRFS_SUPER_MAGIC &&
        !fstat(dir, &st) && !(st.st_mode & S_ISGID) &&
        fgetxattr(dir, "system.posix_acl_default", NULL, 0) < 0 && errno == ENODATA) {
        int probe = openat(dir, ".", O_TMPFILE | O_EXCL | O_RDWR | O_CLOEXEC, 0700);
        if (probe >= 0) {
            result = !fstat(probe, &st) && (st.st_mode & 07777) == 0700 && zstd_property(probe, 1) == 1;
            if (close(probe)) result = 0;
        }
    }
    return close(dir) ? 0 : result;
#else
    (void)parent;
    return 0;
#endif
}

// Set compression only on a new, private directory. Existing directories
// are queried, never converted or recursively rewritten.
int bt_zstd(const char *path, uint64_t dev, uint64_t inode, int enable) {
#if defined(__linux__)
    int fd = open_source(AT_FDCWD, path, O_RDONLY | O_DIRECTORY | O_CLOEXEC);
    if (fd < 0) return -1;
    struct stat st;
    struct statfs fs;
    int result = -1;
    if (inode && !fstat(fd, &st) && st.st_dev == dev && st.st_ino == inode &&
        !fstatfs(fd, &fs) && fs.f_type == BTRFS_SUPER_MAGIC &&
        (!enable || (st.st_uid == geteuid() && (st.st_mode & 07777) == 0700 &&
                     fgetxattr(fd, "system.posix_acl_default", NULL, 0) < 0 && errno == ENODATA)))
        result = zstd_property(fd, enable);
    return close(fd) ? -1 : result;
#else
    (void)path; (void)dev; (void)inode; (void)enable;
    return -1;
#endif
}

#ifdef __linux__
// Reuse only the immediately preceding parent descriptor. Every file
// used for sharing must still be reopened and checked at the operation.
static int path_stats(const char *dir, const unsigned char *paths, size_t length,
                      int64_t *sizes, uint64_t *entries, size_t count) {
    int root = open_source(AT_FDCWD, dir, O_PATH | O_DIRECTORY | O_CLOEXEC);
    if (root < 0) return 0;
    int parent = -1;
    char last[4097] = "";
    size_t prefix = 0;
    size_t i = 0;
    while (length && i < count) {
        const char *name = (const char *)paths;
        size_t n = strnlen(name, length);
        if (!n || n == length) break;
        // Blood marks eligible relative paths in the size slot. Keep
        // record positions even for a name it deliberately skipped.
        if (entries && !entries[4*i]) {
            i++;
            paths += n + 1;
            length -= n + 1;
            continue;
        }
        if (n > 4096 || name[0] == '/') break;
        const char *slash = strrchr(name, '/');
        if (slash) {
            size_t k = slash - name;
            if (k != prefix || memcmp(last, name, k)) {
                if (parent >= 0) close(parent);
                memcpy(last, name, k);
                last[k] = 0;
                prefix = k;
                parent = open_source(root, last, O_PATH | O_DIRECTORY | O_CLOEXEC);
                if (entries && parent < 0 && errno != ENOENT && errno != ENOTDIR) break;
            }
        }
        struct stat st;
        int p = slash ? parent : root;
        const char *leaf = slash ? slash + 1 : name;
        int found = p >= 0 && !fstatat(p, leaf, &st, AT_SYMLINK_NOFOLLOW);
        if (entries && p >= 0 && !found && errno != ENOENT && errno != ENOTDIR) break;
        int regular = found && S_ISREG(st.st_mode);
        if (sizes) sizes[i] = regular ? st.st_size : -1;
        else {
            entries[4*i] = regular ? st.st_size : 0;
            entries[4*i+1] = regular ? st.st_dev : 0;
            entries[4*i+2] = regular ? st.st_ino : 0;
            entries[4*i+3] = regular ? st.st_nlink : 0;
        }
        i++;
        paths += n + 1;
        length -= n + 1;
    }
    if (parent >= 0) close(parent);
    close(root);
    return i == count && !length;
}
#endif

int bt_source_lengths(const char *dir, const unsigned char *paths, size_t length,
                      int64_t *sizes, size_t count) {
#ifdef __linux__
    return path_stats(dir, paths, length, sizes, NULL, count);
#else
    (void)dir; (void)paths; (void)length; (void)sizes; (void)count;
    return 0;
#endif
}

int bt_ignored_stats(const char *dir, const unsigned char *paths, size_t length,
                     uint64_t *entries, size_t count) {
#ifdef __linux__
    return !(count % 4) && path_stats(dir, paths, length, NULL, entries, count / 4);
#else
    (void)dir; (void)paths; (void)length; (void)entries; (void)count;
    return 0;
#endif
}

// Compare-and-share is deliberately different from a clone: the kernel
// must compare every byte before remapping an existing destination. Never
// emulate this with copy, truncate or rename on a live checkout.
#if defined(__linux__)
static int64_t compare_at(int src, int dst, uint64_t from, uint64_t to, uint64_t len) {
    _Alignas(struct file_dedupe_range) unsigned char buf[
        sizeof(struct file_dedupe_range) + sizeof(struct file_dedupe_range_info)] = {0};
    struct file_dedupe_range *q = (void *)buf;
    q->src_offset = from;
    q->info[0].dest_offset = to;
    q->src_length = len;
    q->dest_count = 1;
    q->info[0].dest_fd = dst;
    if (ioctl(src, FIDEDUPERANGE, q) < 0 || q->info[0].status < 0)
        return -1;
    return q->info[0].status == FILE_DEDUPE_RANGE_SAME ? (int64_t)q->info[0].bytes_deduped : 0;
}

static int64_t compare_range(int src, int dst, uint64_t off, uint64_t len) {
    return compare_at(src, dst, off, off, len);
}

// A pool may span many registered worktrees. Never follow a symlink,
// including in an ancestor, even if the tree changes after enumeration.
static int pool_open_count(const char *path, int write_access, struct stat *st, nlink_t links) {
    if (!*path) return -1;
    struct open_how how = {
        .flags = O_CLOEXEC | O_NONBLOCK | O_NOATIME | (write_access ? O_RDWR : O_RDONLY),
        .resolve = RESOLVE_NO_SYMLINKS
    };
    int fd = syscall(SYS_openat2, AT_FDCWD, path, &how, sizeof(how));
    // A group member can have normal file access without permission
    // to suppress access-time updates. Never relax path resolution.
    if (fd < 0 && errno == EPERM) {
        how.flags &= ~O_NOATIME;
        fd = syscall(SYS_openat2, AT_FDCWD, path, &how, sizeof(how));
    }
    if (fd >= 0 && (fstat(fd, st) || !S_ISREG(st->st_mode) || st->st_nlink != links)) {
        close(fd);
        return -1;
    }
    return fd;
}

static int pool_open(const char *path, int write_access, struct stat *st) {
    return pool_open_count(path, write_access, st, 1);
}

enum { pool_block = 4096 };

struct donor {
    const char *path;
    int fd;
    struct stat st;
};

static int64_t pool_run(int donor, int dst, off_t start, off_t end, int apply) {
    if (donor < 0) return 0;
    int64_t len = end - start;
    if (apply && compare_range(donor, dst, start, len) != len) return -1;
    return (len + pool_block - 1) & ~(int64_t)(pool_block - 1);
}

// Use each private allocation at most once, preferring the primary.
// Matching runs are hints: the kernel compares again at the actual remap.
static int64_t pool_extent(struct donor donors[2], int dst, const struct stat *st,
                           off_t start, off_t end, int apply) {
    enum { blocks = 8 };
    unsigned char bytes[blocks * pool_block], source[sizeof bytes];
    int donor = -1;
    int64_t total = 0;
    off_t run = start;
    for (off_t pos = start; pos < end; ) {
        size_t n = end - pos < (off_t)sizeof bytes ? (size_t)(end - pos) : sizeof bytes;
        if (pread(dst, bytes, n, pos) != (ssize_t)n) return -1;
        size_t left = (n + pool_block - 1) / pool_block;
        int pick[blocks];
        for (size_t i = 0; i < left; i++) pick[i] = -1;
        for (int i = 0; i < 2 && left; i++) {
            // Inline, pending and shared extents don't need a donor at
            // all. Open the second only if the first leaves a gap.
            struct donor *d = &donors[i];
            if (d->path) {
                d->fd = pool_open(d->path, 0, &d->st);
                d->path = NULL;
            }
            if (d->fd < 0 || d->st.st_dev != st->st_dev || d->st.st_ino == st->st_ino ||
                d->st.st_size <= pos) continue;
            size_t have = d->st.st_size - pos < (off_t)n ? (size_t)(d->st.st_size - pos) : n;
            // A partial final block can only be shared at the same EOF.
            if (d->st.st_size != st->st_size) have -= have % pool_block;
            if (!have) continue;
            if (pread(d->fd, source, have, pos) != (ssize_t)have) return -1;
            for (size_t j = 0; j < have; j += pool_block) {
                size_t len = have - j < pool_block ? have - j : pool_block;
                if (pick[j / pool_block] < 0 && !memcmp(bytes + j, source + j, len)) {
                    pick[j / pool_block] = d->fd;
                    left--;
                }
            }
        }
        if (donors[0].fd < 0 && donors[1].fd < 0) return -1;
        for (size_t j = 0; j < n; j += pool_block) {
            off_t at = pos + (off_t)j;
            if (pick[j / pool_block] == donor && at - run < 16 * 1024 * 1024) continue;
            int64_t size = pool_run(donor, dst, run, at, apply);
            if (size < 0) return -1;
            total += size;
            donor = pick[j / pool_block];
            run = at;
        }
        pos += n;
    }
    int64_t size = pool_run(donor, dst, run, end, apply);
    return size < 0 ? -1 : total + size;
}

// Do not request FIEMAP_FLAG_SYNC on a preview. Inline, compressed,
// shared, pending and unknown mappings never count toward savings.
static int64_t pool_private(struct donor donors[2], int dst, const struct stat *st, int apply) {
    enum { page = 64 };
    _Alignas(struct fiemap) unsigned char buf[sizeof(struct fiemap) + page * sizeof(struct fiemap_extent)];
    struct fiemap *map = (void *)buf;
    uint64_t cursor = 0, size = st->st_size;
    int64_t total = 0;
    while (cursor < size) {
        memset(buf, 0, sizeof(buf));
        map->fm_start = cursor;
        map->fm_length = size - cursor;
        map->fm_extent_count = page;
        if (ioctl(dst, FS_IOC_FIEMAP, map) < 0) return -1;
        if (!map->fm_mapped_extents) break;
        for (unsigned i = 0; i < map->fm_mapped_extents; i++) {
            const struct fiemap_extent *e = &map->fm_extents[i];
            uint64_t off = e->fe_logical, end = off + e->fe_length;
            if (off < cursor || end <= off) return -1;
            cursor = end;
            if (off >= size || off % pool_block || end % pool_block ||
                (e->fe_flags & ~FIEMAP_EXTENT_LAST)) continue;
            int64_t matched = pool_extent(donors, dst, st, off, end < size ? end : size, apply);
            if (matched < 0) return -1;
            total += matched;
        }
        if (map->fm_extents[map->fm_mapped_extents - 1].fe_flags & FIEMAP_EXTENT_LAST) break;
    }
    return total;
}
#endif

int bt_delta_close(int in, int fd, int parent) {
#if defined(__linux__)
    int status = close(in);
    if (close(fd)) status = -1;
    return close(parent) ? -1 : status;
#else
    (void)in; (void)fd; (void)parent;
    return -1;
#endif
}

// Pin the private stage through publication. On a miss (0) its original
// candidate is still named. On success the caller takes all three fds.
int bt_delta_open(const char *dir, const char *name, uint64_t dev, uint64_t inode,
                  int mode, uint64_t size, int32_t *fds, size_t count) {
#if defined(__linux__)
    if (count != 3 || !*name || strchr(name, '/') || !inode || size > INT64_MAX) return -1;
    int flags = O_RDONLY | O_CLOEXEC;
    int parent = open_source(AT_FDCWD, dir, flags | O_DIRECTORY);
    // A restricted or older kernel can refuse openat2. A redirected
    // or missing staging directory is not an ordinary unsupported call.
    if (parent < 0) {
        switch (errno) {
            case ENOSYS: case EPERM: case EACCES: case EINVAL: case EOPNOTSUPP: return 0;
            default: return -1;
        }
    }
    int in = open_source(parent, name, flags | O_NONBLOCK);
    struct stat st;
    if (in < 0 || fstat(in, &st) || st.st_dev != dev || st.st_ino != inode ||
        st.st_nlink != 1 || !S_ISREG(st.st_mode)) {
        if (in >= 0) close(in);
        close(parent);
        return -1;
    }
    int out = openat(parent, ".", O_TMPFILE | O_RDWR | O_CLOEXEC, mode & 0777);
    if (out < 0) {
        int error = close(in);
        return close(parent) || error ? -1 : 0;
    }
    // Establish EOF up front: a new suffix may consist entirely of holes.
    if (ftruncate(out, size)) return bt_delta_close(in, out, parent);
    if (fstatat(parent, name, &st, AT_SYMLINK_NOFOLLOW) || st.st_dev != dev ||
        st.st_ino != inode || st.st_nlink != 1 || unlinkat(parent, name, 0)) {
        bt_delta_close(in, out, parent);
        return -1;
    }
    fds[0] = in;
    fds[1] = out;
    fds[2] = parent;
    return 1;
#else
    (void)dir; (void)name; (void)dev; (void)inode; (void)mode; (void)size; (void)fds; (void)count;
    return 0;
#endif
}

#if defined(__linux__)
// The length difference predicts an aligned suffix after an insertion or
// deletion. Only clone runs already compared with Git's blob. A failed
// range clone can still use those same bytes from the held private file.
enum { delta_blocks = 8, delta_window = delta_blocks * pool_block, delta_slots = 256 };
// Every real source displacement is a multiple of the sector size.
enum { write_data = 1, hole = 2 };

static uint64_t mix_bytes(uint64_t hash, const unsigned char *buf, size_t n);

static int64_t page_hint(const unsigned char *p) {
    uint64_t v = mix_bytes(0, p, 16);
    v = mix_bytes(v, p + pool_block / 2, 16);
    return (int64_t)(mix_bytes(v, p + pool_block - 16, 16) & INT64_MAX);
}

// A pair of changed pages can signal a move even when EOF did not move.
// Keep only a ring of nearby page hints, never an index of the entire
// file. Read each new sector at most once for discovery. A hit only
// suggests an offset for the full comparison below.
static off_t find_move(int in, off_t source, off_t offset, const unsigned char *blob, size_t len,
                       const off_t *op, int64_t *cursor, unsigned char *buf) {
    size_t first = 0, blocks = len / pool_block;
    while (first + 1 < blocks && (op[first] != write_data || op[first + 1] != write_data)) first++;
    if (first + 1 >= blocks) return 0;
    off_t page = offset / pool_block;
    off_t start = page > delta_slots / 2 ? page - delta_slots / 2 : 0;
    off_t end = start + delta_slots;
    if (end > source / pool_block) end = source / pool_block;
    if (end <= start + 1) return 0;
    int64_t *keys = cursor + 1;
    for (off_t i = *cursor > start ? *cursor : start; i < end; ) {
        size_t n = end - i > delta_blocks ? delta_blocks : (size_t)(end - i);
        ssize_t bytes = (ssize_t)(n * pool_block);
        if (pread(in, buf, bytes, i * pool_block) != bytes) return 0;
        for (size_t j = 0; j < n; j++) keys[(i + j) % delta_slots] = page_hint(buf + j * pool_block);
        i += n;
    }
    *cursor = end;
    for (size_t i = first; i + 1 < blocks; i++) {
        if (op[i] != write_data || op[i + 1] != write_data) continue;
        int64_t a = page_hint(blob + i * pool_block);
        int64_t b = page_hint(blob + (i + 1) * pool_block);
        for (off_t j = start; j + 1 < end; j++) {
            off_t d = j - page - (off_t)i;
            if (d && keys[j % delta_slots] == a && keys[(j + 1) % delta_slots] == b) return d * pool_block;
        }
    }
    return 0;
}

// Partial EOF sectors can only be shared when they end both files.
// Read a bounded span even for a shift that crosses either end.
static int check_move(int in, off_t source, off_t target, off_t offset, off_t move,
                      const unsigned char *blob, size_t len, off_t *op, unsigned char *buf) {
    if (move % pool_block || move > INT64_MAX - offset) return 0;
    off_t pos = offset + move;
    if (pos >= source || pos <= -(off_t)len) return 0;
    size_t first = pos < 0 ? (size_t)-pos : 0;
    while (first < len && op[first / pool_block] != write_data) first += pool_block;
    if (first >= len || pos > source - (off_t)first) return 0;
    off_t begin = pos + (off_t)first;
    if (begin >= source) return 0;
    size_t n = len - first;
    if (source - begin < (off_t)n) n = (size_t)(source - begin);
    if (move != source - target) n -= n % pool_block;
    if (!n) return 0;
    if (pread(in, buf, n, begin) != (ssize_t)n) return -1;
    int found = 0;
    for (size_t i = 0; i < n; i += pool_block) {
        size_t k = (first + i) / pool_block;
        size_t bytes = n - i < pool_block ? n - i : pool_block;
        if (op[k] == write_data && !memcmp(buf + i, blob + first + i, bytes)) {
            op[k] = move;
            found = 1;
        }
    }
    return found;
}

static int64_t clone_run(int in, int out, off_t dest, off_t delta, size_t len,
                         unsigned char scratch[delta_window]) {
    off_t src = dest + delta;
    if (src < 0 || delta % pool_block) return -1;
    struct file_clone_range q = { .src_fd = in, .src_offset = src,
        .src_length = len, .dest_offset = dest };
    if (!ioctl(out, FICLONERANGE, &q)) return (int64_t)len;
    while (len) {
        size_t n = len < delta_window ? len : delta_window;
        if (pread(in, scratch, n, src) != (ssize_t)n || pwrite(out, scratch, n, dest) != (ssize_t)n) return -1;
        src += n;
        dest += n;
        len -= n;
    }
    return 0;
}
#endif

// Read the private candidate, not the anonymous output.
// Sequential readahead on the output can turn tiny writes into large
// dirty folios. Every window starts at a whole block.
int64_t bt_delta_write(int in, int fd, uint64_t offset, const unsigned char *blob, size_t len,
                       int64_t *pending, size_t count) {
#if defined(__linux__)
    unsigned char buf[delta_window];
    static const unsigned char zero[pool_block];
    struct stat st, source;
    if (offset % pool_block || len > sizeof buf || !len || offset > INT64_MAX - sizeof buf ||
        count != 4 + delta_slots || !pending || pending[0] > (int64_t)offset || pending[0] < 0 || pending[0] % pool_block ||
        pending[1] % pool_block || pending[2] % pool_block || pending[2] < -delta_slots * pool_block ||
        pending[2] > delta_slots * pool_block || pending[3] < 0 ||
        fstat(fd, &st) || st.st_nlink || !S_ISREG(st.st_mode) ||
        fstat(in, &source) || source.st_nlink || !S_ISREG(source.st_mode) ||
        source.st_dev != st.st_dev || source.st_ino == st.st_ino || pending[3] > source.st_size / pool_block ||
        pending[1] < pending[0] - (int64_t)offset || pending[1] > INT64_MAX - (int64_t)offset ||
        (pending[0] && pending[1] + (int64_t)offset > source.st_size) ||
        offset + len > (uint64_t)st.st_size || (len % pool_block && offset + len != (uint64_t)st.st_size)) return -1;
    off_t delta = source.st_size - st.st_size;
    off_t op[delta_blocks];
    for (size_t i = 0; i < len; i += pool_block) {
        size_t size = len - i < pool_block ? len - i : pool_block;
        op[i / pool_block] = !memcmp(blob + i, zero, size) ? hole : write_data;
    }
    // Continue a long run before probing its old offset again. Each
    // pass reads only if there are nonzero, unmatched pages left.
    off_t shifts[] = { pending[1], 0, delta, pending[2] };
    for (size_t i = 0; i < sizeof shifts / sizeof *shifts; i++) {
        size_t j = 0;
        while (j < i && shifts[j] != shifts[i]) j++;
        if (j == i && check_move(in, source.st_size, st.st_size, offset, shifts[i], blob, len, op, buf) < 0) return -1;
    }
    off_t move = find_move(in, source.st_size, offset, blob, len, op, pending + 3, buf);
    if (move && move != pending[2] && move != delta) {
        int found = check_move(in, source.st_size, st.st_size, offset, move, blob, len, op, buf);
        if (found < 0) return -1;
        if (found) pending[2] = move;
    }
    // Keep one contiguous source run across window boundaries.
    size_t matched = 0;
    for (size_t i = 0; ; ) {
        if (i == len && offset + i < (uint64_t)st.st_size) break;
        size_t at = i / pool_block;
        if (pending[0] && (i == len || op[at] != pending[1])) {
            size_t size = (size_t)pending[0];
            int64_t shared = clone_run(in, fd, offset + i - size, pending[1], size, buf);
            if (shared < 0) return -1;
            matched += (size_t)shared;
            pending[0] = pending[1] = 0;
        }
        if (i == len) break;
        size_t end = i + pool_block;
        while (end < len && op[at] == op[end / pool_block]) end += pool_block;
        if (end > len) end = len;
        size_t bytes = end - i;
        switch (op[at]) {
            case hole: break;
            case write_data:
                if (pwrite(fd, blob + i, bytes, offset + i) != (ssize_t)bytes) return -1;
                break;
            default:
                pending[0] += (int64_t)bytes;
                pending[1] = op[at];
        }
        i = end;
    }
    return (int64_t)matched;
#else
    (void)in; (void)fd; (void)offset; (void)blob; (void)len; (void)pending; (void)count;
    return -1;
#endif
}

int bt_delta_finish(int in, int fd, int parent, const char *name, uint64_t size) {
#if defined(__linux__)
    struct stat st;
    int status = -1;
    if (!fstat(fd, &st) && !st.st_nlink && (uint64_t)st.st_size == size &&
        *name && !strchr(name, '/')) {
        status = !linkat(fd, "", parent, name, AT_EMPTY_PATH) ? 1 : errno == EEXIST ? -1 : 0;
    }
    return bt_delta_close(in, fd, parent) ? -1 : status;
#else
    (void)in; (void)fd; (void)parent; (void)name; (void)size;
    return -1;
#endif
}

#if defined(__linux__)
// Only a complete run of ordinary, shared mappings can skip the read.
// A fragmented file can still supply a donor but never group it using
// just its first physical address. Long or uncertain maps fall through.
static int wholly_shared(int fd, uint64_t size, uint64_t *physical) {
    enum { limit = 32 };
    _Alignas(struct fiemap) unsigned char raw[sizeof(struct fiemap) + limit * sizeof(struct fiemap_extent)];
    struct fiemap *map = (void *)raw;
    memset(map, 0, sizeof(*map));
    map->fm_length = size;
    map->fm_extent_count = limit;
    if (ioctl(fd, FS_IOC_FIEMAP, map) || !map->fm_mapped_extents) return 0;
    uint64_t offset = 0;
    for (unsigned i = 0; i < map->fm_mapped_extents; i++) {
        const struct fiemap_extent *e = &map->fm_extents[i];
        if (offset != e->fe_logical || !e->fe_length || e->fe_length > UINT64_MAX - offset ||
            (e->fe_flags & ~FIEMAP_EXTENT_LAST) != FIEMAP_EXTENT_SHARED) return 0;
        offset += e->fe_length;
    }
    if (offset < size) return 0;
    *physical = map->fm_mapped_extents == 1 ? map->fm_extents[0].fe_physical : 0;
    return 1;
}

static uint64_t mix_bytes(uint64_t hash, const unsigned char *buf, size_t n) {
    size_t i = 0;
    for (; i + 8 <= n; i += 8) {
        uint64_t word;
        memcpy(&word, buf + i, sizeof word);
        hash ^= word;
        hash = ((hash << 27) | (hash >> 37)) * UINT64_C(11400714819323198485);
    }
    for (; i < n; i++) hash = (hash ^ buf[i]) * UINT64_C(1099511628211);
    return hash;
}

static int64_t hint_key(uint64_t hash) {
    return (int64_t)((hash ^ (hash >> 32)) & INT64_MAX);
}

static int64_t read_hint(int fd, off_t size) {
    unsigned char buf[32768];
    uint64_t hash = size;
    for (off_t off = 0; off < size;) {
        off_t left = size - off;
        size_t n = left < (off_t)sizeof buf ? (size_t)left : sizeof buf;
        if (pread(fd, buf, n, off) != (ssize_t)n) return -1;
        hash = mix_bytes(hash, buf, n);
        off += n;
    }
    return hint_key(hash);
}
#endif

// A word-at-a-time fingerprint partitions dependency versions even when
// filenames change. It's only a hint. Both pool_extent and the kernel
// still compare the actual bytes before any remap.
int64_t bt_pool_hint(const char *path, uint64_t dev, uint64_t inode, uint64_t *mapped, size_t count) {
#if defined(__linux__)
    struct stat st;
    int fd = pool_open(path, 0, &st);
    if (fd < 0) return -1;
    int64_t result = -1;
    if (st.st_dev == dev && st.st_ino == inode) {
        if (count && st.st_size > 0 && wholly_shared(fd, st.st_size, mapped)) {
            close(fd);
            return -2;
        }
        result = read_hint(fd, st.st_size);
    }
    close(fd);
    return result;
#else
    (void)path; (void)dev; (void)inode; (void)mapped; (void)count;
    return -1;
#endif
}

// A read-only survey must distinguish an empty match set from an
// unsupported volume, even when no file has an eligible donor.
int bt_pool_volume(const char *path) {
#if defined(__linux__)
    struct statfs fs;
    int fd = open_source(AT_FDCWD, path, O_PATH | O_DIRECTORY | O_CLOEXEC);
    if (fd < 0) return 0;
    int supported = !fstatfs(fd, &fs) && fs.f_type == BTRFS_SUPER_MAGIC && fs.f_bsize == pool_block;
    close(fd);
    return supported;
#else
    (void)path;
    return 0;
#endif
}

int64_t bt_pool(const char *primary, const char *peer, const char *to,
                uint64_t dev, uint64_t inode, int apply) {
#if defined(__linux__)
    struct stat st, after;
    struct statfs fs;
    int dst = pool_open(to, apply, &st);
    if (dst < 0) return -1;
    int64_t total = -1;
    if (inode && st.st_dev == dev && st.st_ino == inode && !fstatfs(dst, &fs) &&
        fs.f_type == BTRFS_SUPER_MAGIC && fs.f_bsize == pool_block) {
        struct donor donors[2] = { { .path = primary, .fd = -1 }, { .path = peer, .fd = -1 } };
        total = pool_private(donors, dst, &st, apply);
        if (fstat(dst, &after) || after.st_nlink != 1 || after.st_size != st.st_size ||
            after.st_mtim.tv_sec != st.st_mtim.tv_sec ||
            after.st_mtim.tv_nsec != st.st_mtim.tv_nsec) total = -1;
        for (int i = 0; i < 2; i++) if (donors[i].fd >= 0) close(donors[i].fd);
    }
    close(dst);
    return total;
#else
    (void)primary; (void)peer; (void)to; (void)dev; (void)inode; (void)apply;
    return -1;
#endif
}

#if defined(__linux__)

enum { pack_min = pool_block + 1, pack_unit = 128 * 1024, pack_max = 1024 * 1024 * 1024 };
typedef size_t (*compress_fn)(void *, size_t, const void *, size_t, int);

// Keep one process-lifetime reference for the parallel scan. Opening
// and unloading libzstd for every small artifact can cost more than zstd.
static pthread_once_t zstd_once = PTHREAD_ONCE_INIT;
static compress_fn pack_compress;
static void pack_load(void) {
    void *lib = dlopen("libzstd.so.1", RTLD_NOW | RTLD_LOCAL);
    if (!lib) return;
    pack_compress = (compress_fn)dlsym(lib, "ZSTD_compress");
    if (!pack_compress) dlclose(lib);
}
static int pack_ready(void) {
    return !pthread_once(&zstd_once, pack_load) && pack_compress;
}

// Only plain, private artifacts can be targets. A complete mapping
// that's at least half encoded can instead supply read-only data.
enum pack_mapping { pack_private, pack_anonymous, pack_shared, pack_discover };
static int64_t pack_map(int fd, uint64_t start, uint64_t size, enum pack_mapping kind, uint64_t *pending) {
    enum { page = 64 };
    _Alignas(struct fiemap) unsigned char buf[sizeof(struct fiemap) + page * sizeof(struct fiemap_extent)];
    struct fiemap *map = (void *)buf;
    int64_t encoded = 0;
    int shared = 0;
    const uint64_t aligned = (size + pool_block - 1) & ~(uint64_t)(pool_block - 1);
    unsigned sync = kind == pack_anonymous ? FIEMAP_FLAG_SYNC : 0;
    while (start < aligned) {
        memset(buf, 0, sizeof buf);
        map->fm_start = start;
        map->fm_length = size - start;
        map->fm_flags = sync;
        sync = 0;
        map->fm_extent_count = page;
        if (ioctl(fd, FS_IOC_FIEMAP, map)) return -1;
        if (!map->fm_mapped_extents) return -2;
        for (unsigned i = 0; i < map->fm_mapped_extents; i++) {
            const struct fiemap_extent *e = &map->fm_extents[i];
            unsigned allowed = FIEMAP_EXTENT_LAST | FIEMAP_EXTENT_ENCODED;
            if (kind == pack_shared || kind == pack_discover || (kind == pack_anonymous && pending))
                allowed |= FIEMAP_EXTENT_SHARED;
            if (e->fe_logical != start || !e->fe_length || e->fe_length % pool_block ||
                e->fe_length > aligned - start || (e->fe_flags & ~allowed)) return -2;
            if (e->fe_flags & FIEMAP_EXTENT_SHARED) shared = 1;
            if (kind == pack_anonymous && pending && (e->fe_flags & FIEMAP_EXTENT_SHARED)) {
                if (e->fe_flags & FIEMAP_EXTENT_ENCODED) return -2;
                *pending = start;
                return encoded;
            }
            if (e->fe_flags & FIEMAP_EXTENT_ENCODED) encoded += e->fe_length;
            start += e->fe_length;
        }
    }
    if (kind == pack_discover && (encoded || shared))
        return (uint64_t)encoded >= size / 2 ? -3 : -2;
    return encoded;
}

static int pack_unchanged(int fd, const struct stat *before) {
    struct stat s;
    return !fstat(fd, &s) && s.st_dev == before->st_dev && s.st_ino == before->st_ino &&
        s.st_nlink == before->st_nlink && s.st_size == before->st_size &&
        s.st_mtim.tv_sec == before->st_mtim.tv_sec && s.st_mtim.tv_nsec == before->st_mtim.tv_nsec &&
        s.st_ctim.tv_sec == before->st_ctim.tv_sec && s.st_ctim.tv_nsec == before->st_ctim.tv_nsec;
}

struct pack_names { const char *path, *twin; uint64_t mount; };

static uint64_t pack_mount(int fd) {
#if defined(STATX_MNT_ID)
    struct statx s;
    if (!statx(fd, "", AT_EMPTY_PATH | AT_STATX_DONT_SYNC, STATX_MNT_ID, &s) &&
        (s.stx_mask & STATX_MNT_ID)) return s.stx_mnt_id;
#else
    (void)fd;
#endif
    return 0;
}

// The only exception to single-link ownership is an explicitly selected
// two-name group. Check the actual descriptor and both names against
// the mount captured under the registered checkout, not just each other.
static int pack_bound(struct pack_names names, int actual, const struct stat *st) {
    if (!*names.twin) return !names.mount && st->st_nlink == 1;
    if (!names.mount || st->st_nlink != 2 || !strcmp(names.path, names.twin) ||
        pack_mount(actual) != names.mount) return 0;
    const char *paths[] = { names.path, names.twin };
    for (int i = 0; i < 2; i++) {
        int fd = open_source(AT_FDCWD, paths[i], O_PATH | O_CLOEXEC);
        if (fd < 0) return 0;
        int ok = pack_unchanged(fd, st) && pack_mount(fd) == names.mount;
        if (close(fd) || !ok) return 0;
    }
    return 1;
}

static int pack_input(struct pack_names names, struct stat *st, int writable) {
    if (!names.path || !names.twin) return -1;
    int fd = pool_open_count(names.path, writable, st, *names.twin ? 2 : 1);
    if (fd >= 0 && !pack_bound(names, fd, st)) { close(fd); return -1; }
    return fd;
}

// Estimate with the kernel's maximum compression unit, rounded to sectors.
// Require a benefit across at least half the file, not just its header.
static int64_t pack_estimate(int fd, size_t size, unsigned char *buf, uint64_t *hint) {
    if (!pack_ready()) return -1;
    int64_t saved = 0;
    uint64_t hash = size;
    size_t eligible = 0;
    size_t unit = size < pack_unit ? size : pack_unit;
    for (size_t off = 0; off < size; off += pack_unit) {
        size_t len = size - off < pack_unit ? size - off : pack_unit;
        if (pread(fd, buf, len, off) != (ssize_t)len) return -1;
        hash = mix_bytes(hash, buf, len);
        size_t z = pack_compress(buf + unit, unit * 2, buf, len, 1);
        if (!z || z > unit * 2) return -1;
        size_t blocks = (len + pool_block - 1) / pool_block;
        size_t packed = (z + pool_block - 1) / pool_block;
        if (packed < blocks) {
            eligible += len;
            saved += (blocks - packed) * pool_block;
        }
    }
    *hint = hint_key(hash);
    return eligible >= size / 2 && (uint64_t)saved >= size / 8 ? saved : 0;
}

// Anonymous donors cannot acquire names. A previously packed sibling,
// by contrast, must still be the same file after every kernel request.
static int pack_remap(struct pack_names dest, const struct stat *before, int src,
                      const struct stat *peer, struct pack_names source) {
    int dst = open_source(AT_FDCWD, dest.path, O_RDWR | O_CLOEXEC | O_NONBLOCK | O_NOATIME);
    if (dst < 0) return -1;
    uint64_t size = before->st_size;
    int result = -1;
    for (uint64_t pos = 0; pos < size;) {
        uint64_t limit = 16 * 1024 * 1024;
        uint64_t n = size - pos < limit ? size - pos : limit;
        if (!pack_unchanged(dst, before) || pack_map(dst, pos, size, pack_private, NULL) != 0 ||
            !pack_bound(dest, dst, before) || (peer && (!pack_unchanged(src, peer) || !pack_bound(source, src, peer))) ||
            compare_range(src, dst, pos, n) != (int64_t)n) goto done;
        pos += n;
    }
    if (pack_unchanged(dst, before) && pack_bound(dest, dst, before) &&
        (!peer || (pack_unchanged(src, peer) && pack_bound(source, src, peer)))) result = 1;
done:
    return close(dst) ? -1 : result;
}

static int pack_defrag(int tmp, uint64_t start, uint64_t len) {
    // The defrag ABI uses 3 for zstd, unlike the encoded-I/O ABI.
    struct btrfs_ioctl_defrag_range_args range = {
        .start = start, .len = len, .extent_thresh = 1, .compress_type = 3,
        .flags = BTRFS_DEFRAG_RANGE_COMPRESS | BTRFS_DEFRAG_RANGE_START_IO
    };
#ifdef BTRFS_DEFRAG_RANGE_COMPRESS_LEVEL
    struct btrfs_ioctl_defrag_range_args tight = range;
    tight.flags |= BTRFS_DEFRAG_RANGE_COMPRESS_LEVEL;
    tight.compress.type = 3;
    tight.compress.level = 9;
    if (!ioctl(tmp, BTRFS_IOC_DEFRAG_RANGE, &tight)) return 0;
    if (errno != EINVAL && errno != EOPNOTSUPP && errno != ENOTTY) return -1;
#endif
    return ioctl(tmp, BTRFS_IOC_DEFRAG_RANGE, &range);
}

// Successful defrag can leave part of the clone pointing at the input.
// Resume at the first still-shared block, only while that offset advances.
// Recheck the entire donor after any short completion.
static int64_t pack_clone(int tmp, int input, const struct stat *before, uint64_t size) {
    uint64_t start = 0;
    for (;;) {
        struct stat s;
        if (fstat(tmp, &s) || s.st_nlink || s.st_size != before->st_size ||
            !pack_unchanged(input, before) || pack_defrag(tmp, start, size - start)) return -1;
        uint64_t next = size;
        int64_t encoded = pack_map(tmp, start, size, pack_anonymous, &next);
        if (encoded < 0 || next <= start) return -1;
        if (next == size) return start ? pack_map(tmp, 0, size, pack_anonymous, NULL) : encoded;
        start = next;
    }
}

// Never write, truncate or set properties on a user's file. Only the
// anonymous donor receives writes. The kernel must compare every byte
// again under lock before installing the compressed extents.
static int pack_apply(const char *root, struct pack_names dest, int input, const struct stat *before,
                      uint64_t size) {
    int tmp = -1, result = -1;
    int dir = open_source(AT_FDCWD, root, O_DIRECTORY | O_RDONLY | O_CLOEXEC);
    if (dir < 0) return -1;
    struct stat s;
    struct statvfs fs;
    if (fstat(dir, &s) || s.st_dev != before->st_dev || fstatvfs(dir, &fs) ||
        !fs.f_frsize || fs.f_bavail <= 2 * size / fs.f_frsize) goto done;
    tmp = openat(dir, ".", O_RDWR | O_TMPFILE | O_EXCL | O_CLOEXEC, 0600);
    if (tmp < 0 || fstat(tmp, &s) || s.st_nlink || s.st_dev != before->st_dev ||
        !S_ISREG(s.st_mode) || !pack_unchanged(input, before) || ioctl(tmp, FICLONE, input)) goto done;
    int64_t encoded = pack_clone(tmp, input, before, size);
    if (encoded < 0) goto done;
    if ((uint64_t)encoded < size / 2) { result = 0; goto done; }
    result = pack_remap(dest, before, tmp, NULL, (struct pack_names){0});
done:
    if (tmp >= 0 && close(tmp)) result = -1;
    return close(dir) ? -1 : result;
}
#endif

int bt_pack_available(void) {
#if defined(__linux__)
    return pack_ready();
#else
    return 0;
#endif
}

#if defined(__linux__)
// A nonnegative result owns an open descriptor. -2 is a routine skip
// during discovery, but a changed candidate when revisiting a plan.
static int pack_candidate(struct pack_names names, uint64_t dev, uint64_t inode, uint64_t size,
                          struct stat *st, int writable) {
    if (!inode || size < pack_min || size > pack_max) return -1;
    struct statfs fs;
    int fd = pack_input(names, st, writable);
    if (fd < 0) return -1;
    int result = -1;
    if (st->st_dev != dev || st->st_ino != inode || (uint64_t)st->st_size != size || fstatfs(fd, &fs) ||
        fs.f_type != BTRFS_SUPER_MAGIC || fs.f_bsize != pool_block) goto done;
    if (st->st_uid != geteuid() || !(st->st_mode & S_IWUSR)) { result = -2; goto done; }
    unsigned flags = 0;
    if (ioctl(fd, FS_IOC_GETFLAGS, &flags)) goto done;
    if (flags & (FS_NOCOW_FL | FS_IMMUTABLE_FL | FS_APPEND_FL | FS_NOCOMP_FL)) { result = -2; goto done; }
    return fd;
done:
    return close(fd) ? -1 : result;
}

// -3 identifies a compressed donor. The ordinary compression pass
// must never replace an existing compressed mapping.
static int pack_open(struct pack_names names, uint64_t dev, uint64_t inode, uint64_t size, struct stat *st, int discover) {
    int fd = pack_candidate(names, dev, inode, size, st, 0);
    if (fd < 0) return fd;
    int64_t mapped = pack_map(fd, 0, size, discover ? pack_discover : pack_private, NULL);
    if (!mapped) return fd;
    int result = mapped == -1 || mapped == -3 ? (int)mapped : -2;
    return close(fd) ? -1 : result;
}

static void pack_times(const struct stat *st, uint64_t out[4]) {
    out[0] = st->st_mtim.tv_sec; out[1] = st->st_mtim.tv_nsec;
    out[2] = st->st_ctim.tv_sec; out[3] = st->st_ctim.tv_nsec;
}

static int pack_equal_at(int source, int fd, off_t from, off_t to, off_t len) {
    unsigned char src[32768], dst[sizeof src];
    while (len > 0) {
        size_t n = len < (off_t)sizeof src ? (size_t)len : sizeof src;
        if (pread(source, src, n, from) != (ssize_t)n || pread(fd, dst, n, to) != (ssize_t)n) return -1;
        if (memcmp(src, dst, n)) return 0;
        from += n;
        to += n;
        len -= n;
    }
    return 1;
}

static int pack_equal(int source, int fd, off_t pos, off_t end) {
    return pack_equal_at(source, fd, pos, pos, end - pos);
}

// A size or hash match is just a hint. Probe both ends first: rebuilds
// often share long prefixes. A hit still reads every byte on both sides.
static int pack_peer(int fd, const struct stat *st, struct pack_names names, uint64_t inode,
                     const uint64_t *prior, const struct pack_names *apply_to) {
    struct stat s;
    int source = pack_input(names, &s, 0);
    if (source < 0) return -1;
    int result = -1;
    uint64_t times[4];
    pack_times(&s, times);
    if (s.st_dev != st->st_dev || s.st_ino != inode || s.st_ino == st->st_ino ||
        s.st_size != st->st_size || s.st_uid != st->st_uid || memcmp(times, prior + 1, sizeof times)) goto done;
    if (s.st_size < pack_min) goto done;
    if (s.st_size <= 32768) {
        result = pack_equal(source, fd, 0, s.st_size);
    } else {
        off_t tail = s.st_size - pool_block;
        result = pack_equal(source, fd, 0, pool_block);
        if (result == 1) result = pack_equal(source, fd, tail, s.st_size);
        if (result == 1) result = pack_equal(source, fd, pool_block, tail);
    }
    if (result != 1) goto done;
    if (apply_to && (pack_map(source, 0, s.st_size, pack_shared, NULL) < s.st_size / 2 ||
                     pack_remap(*apply_to, st, source, &s, names) != 1)) result = -1;
done:
    if (!pack_unchanged(source, &s) || !pack_bound(names, source, &s) || !pack_unchanged(fd, st)) result = -1;
    return close(source) ? -1 : result;
}
#endif

// Segments are *already* compressed. Match only whole, aligned 128 KiB
// extents at equal file offsets. Sharing a fragment could keep the old
// allocation alive while also introducing a reference to a second one.
uint64_t bt_segments_root(const char *root) {
#if defined(__linux__)
    int fd = open_source(AT_FDCWD, root, O_PATH | O_DIRECTORY | O_CLOEXEC);
    if (fd < 0) return 0;
    uint64_t mount = pack_mount(fd);
    return close(fd) ? 0 : mount;
#else
    (void)root;
    return 0;
#endif
}

#if defined(__linux__)
static int segment_bound(int fd, struct pack_names names, const struct stat *st, uint64_t mount) {
    if (!pack_unchanged(fd, st) || pack_mount(fd) != mount) return 0;
    if (*names.twin) return pack_bound(names, fd, st);
    int current = open_source(AT_FDCWD, names.path, O_PATH | O_CLOEXEC);
    if (current < 0) return 0;
    int ok = pack_unchanged(current, st) && pack_mount(current) == mount;
    return !close(current) && ok;
}

// FIEMAP can join adjacent mappings even for separate compressed units.
// Query just the first byte to see the underlying length, rather than
// assuming that a longer mapping is safely divisible at this boundary.
static int isolated_unit(int fd, uint64_t off, unsigned flags) {
    _Alignas(struct fiemap) unsigned char buf[sizeof(struct fiemap) + sizeof(struct fiemap_extent)] = {0};
    struct fiemap *map = (void *)buf;
    map->fm_start = off;
    map->fm_length = map->fm_extent_count = 1;
    if (ioctl(fd, FS_IOC_FIEMAP, map)) return -1;
    const struct fiemap_extent *e = map->fm_extents;
    return map->fm_mapped_extents == 1 && e->fe_logical == off && e->fe_length == pack_unit &&
        (e->fe_flags & ~FIEMAP_EXTENT_LAST) == (flags & ~FIEMAP_EXTENT_LAST);
}

// Hash four independent lanes so that one multiply doesn't stall
// the next. Every byte participates, even in mostly zero-filled data.
static uint64_t unit_hint(uint64_t seed, const unsigned char *data) {
    uint64_t lane[4] = { seed, seed + 1, seed + 2, seed + 3 };
    for (size_t i = 0; i < pack_unit; i += sizeof lane) {
        for (size_t j = 0; j < 4; j++) {
            uint64_t word;
            memcpy(&word, data + i + j * sizeof word, sizeof word);
            uint64_t v = lane[j] ^ word;
            lane[j] = ((v << 27) | (v >> 37)) * UINT64_C(11400714819323198485);
        }
    }
    return mix_bytes(seed, (const unsigned char *)lane, sizeof lane);
}

struct segment_probe {
    uint64_t *keys;
    uint64_t seed;
    int shifted;
    unsigned char block[pack_unit];
};

// Discovery fills a sparse hint vector (bit 0 = shared, zero = absent).
// Revalidation instead requires contiguous, full extents in [start,end).
// Never use a physical address or a fingerprint as proof of equality.
static int segments(int fd, uint64_t start, uint64_t end, uint64_t size, int target, struct segment_probe *probe) {
    enum { page = 64 };
    _Alignas(struct fiemap) unsigned char buf[sizeof(struct fiemap) + page * sizeof(struct fiemap_extent)];
    struct fiemap *map = (void *)buf;
    int found = 0;
    while (start < end) {
        memset(buf, 0, sizeof buf);
        map->fm_start = start;
        map->fm_length = end - start;
        map->fm_extent_count = page;
        if (ioctl(fd, FS_IOC_FIEMAP, map) || map->fm_mapped_extents > page) return -1;
        if (!map->fm_mapped_extents) break;
        for (unsigned i = 0; i < map->fm_mapped_extents && start < end; i++) {
            const struct fiemap_extent *e = &map->fm_extents[i];
            uint64_t off = e->fe_logical;
            if (off < start || !e->fe_length || e->fe_length > UINT64_MAX - off) return -1;
            // A build can reserve space beyond EOF with KEEP_SIZE.
            if (probe && (e->fe_flags & FIEMAP_EXTENT_UNWRITTEN)) {
                start = off + e->fe_length;
                continue;
            }
            if (off + e->fe_length > ((size + pool_block - 1) & ~(uint64_t)(pool_block - 1))) return -1;
            int shared = !!(e->fe_flags & FIEMAP_EXTENT_SHARED);
            unsigned flags = e->fe_flags & ~(FIEMAP_EXTENT_LAST | FIEMAP_EXTENT_SHARED);
            uint64_t length = e->fe_length;
            if (flags == FIEMAP_EXTENT_ENCODED && length > pack_unit &&
                !(off % pack_unit) && off + pack_unit <= end) {
                int full = isolated_unit(fd, off, e->fe_flags);
                if (full < 0) return -1;
                if (full) {
                    length = pack_unit;
                    map->fm_mapped_extents = i + 1;
                }
            }
            int full = flags == FIEMAP_EXTENT_ENCODED && length == pack_unit &&
                !(off % pack_unit) && off + length <= end;
            if (!probe) {
                if (!full || start != off || (target && shared)) return -1;
            } else if (full) {
                if (pread(fd, probe->block, pack_unit, off) != pack_unit) return -1;
                uint64_t h = unit_hint(probe->shifted ? probe->seed : probe->seed ^ off, probe->block);
                probe->keys[off / pack_unit] = (h & ~UINT64_C(1)) | 2 | shared;
                found++;
            }
            start = off + length;
        }
    }
    return probe ? found : start == end ? 1 : -1;
}

// Stamp: device, inode, size, checkout mount ID and both timestamps.
static int segment_open(struct pack_names names, const uint64_t *id, int writable,
                        struct stat *st, int revisit) {
    if (!id[3]) return -1;
    int fd = pack_candidate(names, id[0], id[1], id[2], st, writable);
    if (fd < 0) return fd;
    uint64_t times[4];
    pack_times(st, times);
    if (pack_mount(fd) != id[3] || (revisit && memcmp(times, id + 4, sizeof times))) {
        close(fd);
        return -1;
    }
    return fd;
}
#endif

int bt_segments_scan(const char *path, const char *twin, uint64_t *id, size_t n, uint64_t scope, int shifted,
                     uint64_t *keys, size_t count) {
#if defined(__linux__)
    if (!path || !twin || n != 8 || !id || !keys || count != id[2] / pack_unit || scope > 1 ||
        (shifted != 0 && shifted != 1)) return -1;
    struct pack_names names = {path, twin, *twin ? id[3] : 0};
    struct stat st;
    int fd = segment_open(names, id, 0, &st, 0);
    if (fd < 0) return fd == -2 ? 0 : -1;
    pack_times(&st, id + 4);
    struct segment_probe *probe = malloc(sizeof *probe);
    if (!probe) { close(fd); return -1; }
    probe->keys = keys;
    probe->seed = id[0] ^ (scope << 63);
    probe->shifted = shifted;
    int found = segments(fd, 0, id[2], id[2], 0, probe);
    free(probe);
    if (!segment_bound(fd, names, &st, id[3])) found = -1;
    return close(fd) ? -1 : found;
#else
    (void)path; (void)twin; (void)id; (void)n; (void)scope; (void)shifted; (void)keys; (void)count;
    return -1;
#endif
}

int bt_segments_match(const char *src, const char *a, const uint64_t *from, size_t n,
                      const char *dst, const char *b, const uint64_t *to, size_t m,
                      uint64_t first, uint64_t target, uint64_t count, int apply) {
#if defined(__linux__)
    if (!src || !dst || !a || !b || !from || !to || n != 8 || m != 8 || from[0] != to[0] ||
        from[1] == to[1] || first >= pack_max / pack_unit || target >= pack_max / pack_unit ||
        !count || count > 128 || (first + count) * pack_unit > from[2] || (target + count) * pack_unit > to[2] ||
        (apply != 0 && apply != 1)) return -1;
    struct pack_names source = {src, a, *a ? from[3] : 0}, dest = {dst, b, *b ? to[3] : 0};
    struct stat old, current;
    int input = segment_open(source, from, 0, &old, 1);
    if (input < 0) return -1;
    int out = segment_open(dest, to, apply, &current, 1);
    if (out < 0) { close(input); return -1; }
    uint64_t left = first * pack_unit, right = target * pack_unit, len = count * pack_unit;
    int result = pack_equal_at(input, out, left, right, len);
    if (result == 1) {
        if (segments(input, left, left + len, from[2], 0, NULL) != 1 ||
            segments(out, right, right + len, to[2], 1, NULL) != 1 ||
            !segment_bound(input, source, &old, from[3]) || !segment_bound(out, dest, &current, to[3]) ||
            (apply && compare_at(input, out, left, right, len) != (int64_t)len)) result = -1;
    }
    if (!segment_bound(input, source, &old, from[3]) || !segment_bound(out, dest, &current, to[3])) result = -1;
    if (close(out)) result = -1;
    return close(input) ? -1 : result;
#else
    (void)src; (void)a; (void)from; (void)n; (void)dst; (void)b; (void)to; (void)m;
    (void)first; (void)target; (void)count; (void)apply;
    return -1;
#endif
}

// Anchor one name to the registered checkout, including on Git recheck.
// pack_bound verifies that its twin resolves on this same mount.
uint64_t bt_pack_local(const char *root, const char *path, uint64_t dev, uint64_t inode) {
#if defined(__linux__)
    int dir = open_source(AT_FDCWD, root, O_PATH | O_DIRECTORY | O_CLOEXEC);
    if (dir < 0) return 0;
    struct open_how how = { .flags = O_PATH | O_CLOEXEC,
        .resolve = RESOLVE_BENEATH | RESOLVE_NO_SYMLINKS | RESOLVE_NO_XDEV };
    int fd = syscall(SYS_openat2, dir, path, &how, sizeof(how));
    int closed = !close(dir);
    if (fd < 0) return 0;
    struct stat st;
    int ok = closed && !fstat(fd, &st) && S_ISREG(st.st_mode) && st.st_nlink == 2 &&
        st.st_dev == dev && st.st_ino == inode;
    uint64_t mount = ok ? pack_mount(fd) : 0;
    return close(fd) ? 0 : mount;
#else
    (void)root; (void)path; (void)dev; (void)inode;
    return 0;
#endif
}

int64_t bt_pack_hint(const char *path, const char *twin, uint64_t mount, uint64_t dev, uint64_t inode) {
#if defined(__linux__)
    struct stat st;
    struct pack_names names = {path, twin, mount};
    int fd = pack_input(names, &st, 0);
    if (fd < 0) return -1;
    int64_t result = st.st_dev == dev && st.st_ino == inode ? read_hint(fd, st.st_size) : -1;
    if (!pack_unchanged(fd, &st) || !pack_bound(names, fd, &st)) result = -1;
    return close(fd) ? -1 : result;
#else
    (void)path; (void)twin; (void)mount; (void)dev; (void)inode;
    return -1;
#endif
}

// Discover donors before running the estimator: -3 is a read-only donor,
// -4 is a private file whose compression estimate can wait. Zero skips.
int64_t bt_pack_scan(const char *path, const char *twin, uint64_t mount, uint64_t dev, uint64_t inode, uint64_t size,
                     uint64_t *stamp, size_t count) {
#if defined(__linux__)
    if (!stamp || count != 5) return -1;
    struct stat st;
    int fd = pack_open((struct pack_names){path, twin, mount}, dev, inode, size, &st, 1);
    if (fd < 0 && fd != -3) return fd == -2 ? 0 : -1;
    stamp[0] = 0;
    pack_times(&st, stamp + 1);
    if (fd == -3) return -3;
    return close(fd) ? -1 : -4;
#else
    (void)path; (void)twin; (void)mount; (void)dev; (void)inode; (void)size; (void)stamp; (void)count;
    return -1;
#endif
}

// -2: exact match to a previously estimated product. No zstd work needed.
// -3: eligible as a read-only donor. Defer hashing until a size match.
int64_t bt_pack_probe(const char *path, const char *twin, uint64_t mount, uint64_t dev, uint64_t inode, uint64_t size,
                      uint64_t *stamp, size_t count, const char *peer, const char *second, uint64_t volume, uint64_t other,
                      const uint64_t *prior, size_t nprior) {
#if defined(__linux__)
    if (count != 5 || !stamp || nprior != 5 || !prior || !peer || !!*peer != !!other) return -1;
    struct stat st;
    struct pack_names dest = { path, twin, mount };
    int fd = pack_open(dest, dev, inode, size, &st, 1);
    if (fd == -3) { stamp[0] = 0; pack_times(&st, stamp + 1); return -3; }
    if (fd < 0) return fd == -2 ? 0 : -1;
    int64_t result = -1;
    pack_times(&st, stamp + 1);
    if (other) {
        int same = pack_peer(fd, &st, (struct pack_names){peer, second, volume}, other, prior, NULL);
        if (same < 0) goto done;
        if (same) { stamp[0] = prior[0]; result = -2; goto done; }
    }
    unsigned char *buf = malloc(3 * (size < pack_unit ? size : pack_unit));
    if (!buf) goto done;
    result = pack_estimate(fd, size, buf, stamp);
    free(buf);
done:
    if (!pack_unchanged(fd, &st) || !pack_bound(dest, fd, &st)) result = -1;
    return close(fd) ? -1 : result;
#else
    (void)path; (void)twin; (void)mount; (void)dev; (void)inode; (void)size; (void)stamp; (void)count;
    (void)peer; (void)second; (void)volume; (void)other; (void)prior; (void)nprior;
    return -1;
#endif
}

// Mode: 0 previews, 1 permits independent compression, 2 requires reuse
// (a direct match has no independent estimate). Result: 2 reused, 1
// individual, 0 insufficient compression, -1 error or changed candidate.
int bt_pack_finish(const char *root, const char *path, const char *twin, uint64_t mount,
                   const char *peer, const char *second, uint64_t volume, uint64_t dev,
                   uint64_t inode, uint64_t size, uint64_t other, const uint64_t *stamp, size_t count,
                   const uint64_t *prior, size_t nprior, int apply) {
#if defined(__linux__)
    if (count != 5 || !stamp || nprior != 5 || !prior || !peer || !!*peer != !!other || inode == other) return -1;
    if (apply < 0 || apply > 2 || (apply == 2 && !other)) return -1;
    struct stat st;
    struct pack_names dest = {path, twin, mount};
    int fd = pack_open(dest, dev, inode, size, &st, 0);
    if (fd < 0) return -1;
    int result = -1;
    uint64_t times[4];
    pack_times(&st, times);
    if (memcmp(times, stamp + 1, sizeof times)) goto done;
    if (other) {
        int same = pack_peer(fd, &st, (struct pack_names){peer, second, volume}, other, prior, apply ? &dest : NULL);
        if (same > 0) result = 2;
        if (same != 0 || apply == 2) goto done;
    }
    result = apply ? pack_apply(root, dest, fd, &st, size) : 1;
done:
    return close(fd) ? -1 : result;
#else
    (void)root; (void)path; (void)twin; (void)mount; (void)peer; (void)second; (void)volume;
    (void)dev; (void)inode; (void)size; (void)other;
    (void)stamp; (void)count; (void)prior; (void)nprior; (void)apply;
    return -1;
#endif
}

#if defined(__linux__)

enum { window_blocks = 4096, window_bytes = window_blocks * pool_block };
struct match { uint16_t start, blocks; };

static int longest_first(const void *a, const void *b) {
    return ((const struct match *)b)->blocks - ((const struct match *)a)->blocks;
}

// Record one possible source per destination sector. Prefer the same
// offset, then align the ends of files after an insertion or deletion.
// Only read full blocks when the files have different lengths.
static int mark_matches(int src, int dst, uint64_t off, uint64_t begin, uint64_t end,
                        int64_t shift, unsigned char *choice) {
    unsigned char a[8 * pool_block], b[sizeof a];
    for (uint64_t pos = begin; pos < end; pos += sizeof a) {
        size_t n = end - pos < sizeof a ? end - pos : sizeof a;
        if (pread(src, a, n, (off_t)pos + shift) != (ssize_t)n ||
            pread(dst, b, n, (off_t)pos) != (ssize_t)n) return -1;
        for (size_t i = 0; i < n; i += pool_block) {
            size_t size = n - i < pool_block ? n - i : pool_block;
            size_t block = (pos - off + i) / pool_block;
            if (!choice[block] && !memcmp(a + i, b + i, size)) choice[block] = shift ? 2 : 1;
        }
    }
    return 0;
}

// Try one kernel request for the whole window. A binary split can spend
// all its requests finding differences even at 98% similarity.
static int64_t share_window(int src, int dst, uint64_t off, uint64_t len, uint64_t direct, int64_t shift, int scan) {
    uint64_t end = off + len;
    if (!scan && end <= direct) {
        int64_t whole = compare_range(src, dst, off, len);
        if (whole || (!shift && len <= pool_block)) return whole;
    }
    unsigned char choice[window_blocks] = {0};
    if (mark_matches(src, dst, off, off, end < direct ? end : direct, 0, choice)) return -1;
    if (shift) {
        uint64_t begin = shift < 0 && off < (uint64_t)-shift ? (uint64_t)-shift : off;
        if (mark_matches(src, dst, off, begin, end, shift, choice)) return -1;
    }
    // In the worst case every sector alternates between the two offsets.
    struct match runs[window_blocks];
    unsigned count = 0;
    for (uint16_t i = 0; i * pool_block < len; i++) {
        if (!choice[i]) continue;
        if (i && choice[i - 1] == choice[i]) runs[count - 1].blocks++;
        else runs[count++] = (struct match){i, 1};
    }
    // Keep the existing 127-ioctl ceiling per 16 MiB. Prefer long runs
    // over isolated blocks. Only FIDEDUPERANGE can authorize the remap.
    if (count > 126) {
        qsort(runs, count, sizeof *runs, longest_first);
        count = 126;
    }
    int64_t total = 0;
    for (unsigned i = 0; i < count; i++) {
        uint64_t start = runs[i].start * pool_block;
        uint64_t size = runs[i].blocks * pool_block;
        if (size > len - start) size = len - start;
        uint64_t to = off + start;
        off_t from = (off_t)to + (choice[runs[i].start] == 2 ? shift : 0);
        int64_t n = compare_at(src, dst, from, to, size);
        if (n < 0) return -1;
        total += n;
    }
    return total;
}

int64_t bt_dedupe(const char *from, const char *to, uint64_t dev, uint64_t inode, uint64_t links, int scan) {
    int flags = O_NOFOLLOW | O_NONBLOCK | O_CLOEXEC;
    // A directory may have changed since the clone or inventory pass.
    int src = open_checked(from, O_RDONLY | flags);
    if (src < 0) return -1;
    int dst = open_checked(to, O_RDWR | flags);
    int64_t total = -1;
    struct stat a, b;
    if (dst >= 0 && !fstat(src, &a) && !fstat(dst, &b) &&
        S_ISREG(a.st_mode) && S_ISREG(b.st_mode) && a.st_size >= 0 && b.st_size >= 0 &&
        a.st_dev == b.st_dev && a.st_ino != b.st_ino && b.st_nlink == links &&
        (inode ? (b.st_dev == dev && b.st_ino == inode) : links == 1)) {
        uint64_t direct = a.st_size < b.st_size ? a.st_size : b.st_size;
        int64_t shift = a.st_size - b.st_size;
        if (shift) direct &= ~4095ULL;
        // Bound the extra scan to files within a factor of two. The
        // difference between two nonnegative lengths fits in int64_t.
        if (shift % pool_block || (uint64_t)llabs(shift) > direct) shift = 0;
        uint64_t size = shift ? (uint64_t)b.st_size & ~4095ULL : direct;
        total = 0;
        for (uint64_t off = 0; off < size; off += window_bytes) {
            int64_t n = share_window(src, dst, off, size - off < window_bytes ? size - off : window_bytes, direct, shift, scan);
            if (n < 0) {
                total = -1;
                break;
            }
            total += n;
        }
    }
    if (dst >= 0) close(dst);
    close(src);
    return total;
}
#else
int64_t bt_dedupe(const char *from, const char *to, uint64_t dev, uint64_t inode, uint64_t links, int scan) {
    (void)from;
    (void)to;
    (void)dev;
    (void)inode;
    (void)links;
    (void)scan;
    return -1;
}
#endif

// Conversion writes directly into a new checkout, not the checkout
// engine's private stage. Pin the parent and check the identity recorded
// by its creator. No fallback may replace or remove an occupied name.
enum { entry_file, entry_folder, entry_link, entry_folder_link };
#ifdef _WIN32
static int copy_windows(HANDLE in, HANDLE out) {
    LARGE_INTEGER zero = {0}, size;
    if (!GetFileSizeEx(in, &size) || !SetFilePointerEx(in, zero, NULL, FILE_BEGIN) ||
        !SetFilePointerEx(out, zero, NULL, FILE_BEGIN) || !SetEndOfFile(out)) return -1;
    BYTE buf[65536];
    for (LONGLONG left = size.QuadPart; left > 0; ) {
        DWORD n, written, want = left < (LONGLONG)sizeof buf ? (DWORD)left : (DWORD)sizeof buf;
        if (!ReadFile(in, buf, want, &n, NULL) || !n ||
            !WriteFile(out, buf, n, &written, NULL) || written != n) return -1;
        left -= n;
    }
    return 0;
}

static int create_windows(const wchar_t *from, const wchar_t *to, int kind, const uint64_t *original) {
    if (kind == entry_folder) return CreateDirectoryW(to, NULL) ? 0 : -1;
    if (kind != entry_file) {
        DWORD flags = kind == entry_folder_link ? SYMBOLIC_LINK_FLAG_DIRECTORY : 0;
        return (CreateSymbolicLinkW(to, from, flags | 2) || CreateSymbolicLinkW(to, from, flags)) ? 0 : -1;
    }
    return windows_file(from, to, original);
}

static int create_child(const char *src, const char *dst, size_t prefix, const uint64_t *id, int mode, int kind) {
    (void)mode;
    wchar_t from[32768], to[32768];
    int start = wide_path(dst, prefix, to);
    if (!start || !wide(src, from) || !wide(dst, to) || (to[start] != L'\\' && to[start] != L'/')) return -1;
    HANDLE *pins = HeapAlloc(GetProcessHeap(), 0, sizeof(HANDLE) * (wcslen(to) - start));
    if (!pins) return -1;
    int n = 0, result = -1;
    // OPEN_REPARSE_POINT protects only the last component. Hold every
    // parent from the new checkout down without FILE_SHARE_DELETE.
    for (int i = start; to[i]; i++) {
        if (to[i] != L'\\' && to[i] != L'/') continue;
        to[i] = 0;
        HANDLE dir = CreateFileW(to, FILE_READ_ATTRIBUTES, FILE_SHARE_READ, NULL,
            OPEN_EXISTING, FILE_FLAG_BACKUP_SEMANTICS | FILE_FLAG_OPEN_REPARSE_POINT, NULL);
        if (dir == INVALID_HANDLE_VALUE) goto done;
        pins[n++] = dir;
        BY_HANDLE_FILE_INFORMATION st;
        if (!GetFileInformationByHandle(dir, &st) || !(st.dwFileAttributes & FILE_ATTRIBUTE_DIRECTORY) ||
            st.dwFileAttributes & FILE_ATTRIBUTE_REPARSE_POINT) goto done;
        to[i] = L'\\';
    }
    if (n && windows_id(pins[n - 1], id)) result = create_windows(from, to, kind, id + 3);
done:
    while (n) if (!CloseHandle(pins[--n])) result = -1;
    HeapFree(GetProcessHeap(), 0, pins);
    return result;
}
#else
// Keep zero-filled pages sparse on the ordinary copy path. Bound the
// read by the original length even if a writer keeps appending.
static int copy_data(int in, int out, off_t size) {
    static const unsigned char zero[65536];
    unsigned char buf[sizeof zero];
    for (off_t at = 0; at < size; ) {
        size_t want = size - at < (off_t)sizeof buf ? (size_t)(size - at) : sizeof buf;
        ssize_t n = pread(in, buf, want, at);
        if (n <= 0) return -1;
        if (memcmp(buf, zero, (size_t)n)) {
            for (ssize_t done = 0; done < n; ) {
                ssize_t k = pwrite(out, buf + done, (size_t)(n - done), at + done);
                if (k <= 0) return -1;
                done += k;
            }
        }
        at += n;
    }
    return ftruncate(out, size) ? -1 : 0;
}

static int convert_file(int in, int dir, const char *leaf, int mode, const uint64_t *original) {
    struct stat st;
    if (fstat(in, &st) || !S_ISREG(st.st_mode) || (uint64_t)st.st_dev != original[0] ||
        st.st_ino != original[1] || original[2]) return -1;
#ifdef __APPLE__
    if (st.st_size) {
        if (!fclonefileat(in, dir, leaf, 0)) return 1;
        if (errno == EEXIST) return -1;
    }
#else
    // Publish a finished file, including for cross-volume copies.
    int temp = openat(dir, ".", O_TMPFILE | O_RDWR | O_CLOEXEC, mode & 0777);
    if (temp >= 0) {
        int result = st.st_size && !ioctl(temp, FICLONE, in) ? 1 : copy_data(in, temp, st.st_size);
        int fallback = 0;
        if (result >= 0 && linkat(temp, "", dir, leaf, AT_EMPTY_PATH)) {
            fallback = errno == EPERM || errno == ENOENT || errno == EOPNOTSUPP || errno == EINVAL;
            result = -1;
        }
        if (result == 1 && st.st_size >= 4096) (void)posix_fadvise(temp, 0, 1048576, POSIX_FADV_WILLNEED);
        if (close(temp)) return -1;
        if (!fallback) return result;
    }
#endif
    int out = openat(dir, leaf, O_CREAT | O_EXCL | O_NOFOLLOW | O_CLOEXEC | O_WRONLY, mode & 0777);
    if (out < 0) return -1;
    int result = copy_data(in, out, st.st_size);
    return close(out) ? -1 : result;
}

static int create_child(const char *src, const char *dst, size_t prefix, const uint64_t *id, int mode, int kind) {
    const char *leaf = strrchr(dst, '/');
    char path[4096];
    if (!leaf || !leaf[1] || (size_t)(leaf - dst) < prefix || (size_t)(leaf - dst) >= sizeof path) return -1;
    memcpy(path, dst, leaf - dst);
    path[leaf - dst] = 0;
    leaf++;
    int flags = O_NOFOLLOW | O_CLOEXEC;
#ifdef __APPLE__
    int dir = open_checked(path, flags | O_DIRECTORY | O_RDONLY);
#else
    int dir = open_checked(path, flags | O_DIRECTORY | O_PATH);
#endif
    if (dir < 0) return -1;
    int result = -1;
    struct stat st;
    if (!fstat(dir, &st) && (uint64_t)st.st_dev == id[0] && st.st_ino == id[1] && !id[2]) {
        if (kind == entry_folder) result = mkdirat(dir, leaf, 0700);
        else if (kind != entry_file) result = symlinkat(src, dir, leaf);
        else {
            int in = open_checked(src, flags | O_NONBLOCK | O_RDONLY);
            if (in >= 0) {
                result = convert_file(in, dir, leaf, mode, id + 3);
                if (close(in)) result = -1;
            }
        }
    }
    return close(dir) ? -1 : result;
}
#endif

// -1: incomplete, 0: ordinary copy/directory/symlink, 1: shared file.
int bt_create_entry(const char *src, const char *dst, uint64_t prefix, const uint64_t *id,
                    size_t count, int mode, int kind) {
    if (count != (kind == entry_file ? 6u : 3u) || !prefix || prefix >= strlen(dst) ||
        kind < entry_file || kind > entry_folder_link)
        return -1;
    return create_child(src, dst, prefix, id, mode, kind);
}

int bt_descriptor_limit(void) {
#ifndef _WIN32
    struct rlimit r;
    if (!getrlimit(RLIMIT_NOFILE, &r) && r.rlim_cur < 128) return (int)r.rlim_cur;
#endif
    return 128;
}
