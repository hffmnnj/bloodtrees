// Create a new, independent file by sharing extents. A miss is ordinary:
// Git will check out the blob instead.
#if defined(__linux__) && !defined(_GNU_SOURCE)
#define _GNU_SOURCE
#endif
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

int bt_clone(const char *from, const char *to, int mode, int verify) {
    (void)mode;
    (void)verify;
    wchar_t src[32768], dst[32768];
    if (!wide(from, src) || !wide(to, dst)) return 0;
    HANDLE in = CreateFileW(src, GENERIC_READ, FILE_SHARE_READ, NULL, OPEN_EXISTING,
                            FILE_FLAG_OPEN_REPARSE_POINT, NULL);
    if (in == INVALID_HANDLE_VALUE) return 0;
    BY_HANDLE_FILE_INFORMATION info;
    int ok = 0;
    if (GetFileInformationByHandle(in, &info) &&
        !(info.dwFileAttributes & (FILE_ATTRIBUTE_DIRECTORY | FILE_ATTRIBUTE_REPARSE_POINT))) {
        HANDLE out = CreateFileW(dst, GENERIC_READ | GENERIC_WRITE, 0, NULL, CREATE_NEW,
                                 FILE_ATTRIBUTE_NORMAL, NULL);
        if (out != INVALID_HANDLE_VALUE) {
            ok = duplicate(in, out, cluster_size(src));
            if (!CloseHandle(out)) ok = 0;
            if (!ok && !DeleteFileW(dst)) ok = -1;
        }
    }
    CloseHandle(in);
    return ok;
}
#else
#include <fcntl.h>
#include <sys/stat.h>
#include <unistd.h>
#ifdef __APPLE__
#include <sys/clonefile.h>
#else
#include <dirent.h>
#include <errno.h>
#include <linux/fs.h>
#include <linux/magic.h>
#include <stdio.h>
#include <string.h>
#include <sys/ioctl.h>
#include <sys/vfs.h>
#include <sys/xattr.h>
#endif

int bt_clone(const char *from, const char *to, int mode, int verify) {
    int in = open(from, O_RDONLY | O_NOFOLLOW | O_NONBLOCK | O_CLOEXEC);
    if (in < 0) return 0;
    struct stat st;
    if (fstat(in, &st) || !S_ISREG(st.st_mode) || !st.st_size) {
        close(in);
        return 0;
    }
#ifdef __APPLE__
    (void)verify;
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
    if (ok && verify && st.st_size >= 4096)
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

// Compare-and-share is deliberately different from a clone: the kernel
// must compare every byte before remapping an existing destination. Never
// emulate this with copy, truncate or rename on a live checkout.
#include <stdint.h>
#if defined(__linux__)
static int64_t compare_range(int src, int dst, uint64_t off, uint64_t len) {
    _Alignas(struct file_dedupe_range) unsigned char buf[
        sizeof(struct file_dedupe_range) + sizeof(struct file_dedupe_range_info)] = {0};
    struct file_dedupe_range *q = (void *)buf;
    q->src_offset = q->info[0].dest_offset = off;
    q->src_length = len;
    q->dest_count = 1;
    q->info[0].dest_fd = dst;
    if (ioctl(src, FIDEDUPERANGE, q) < 0 || q->info[0].status < 0)
        return -1;
    return q->info[0].status == FILE_DEDUPE_RANGE_SAME ? (int64_t)q->info[0].bytes_deduped : 0;
}

// Compare large regions first. A dense patch near the start must not spend
// the entire budget before we even try the rest of the file. Each window
// costs one request when identical and at most 127 when unrelated.
static int64_t share_window(int src, int dst, uint64_t off, uint64_t len) {
    enum { budget = 127 };
    struct range { uint64_t start, size; } queue[budget];
    queue[0] = (struct range){off, len};
    unsigned count = 1;
    int64_t total = 0;
    for (unsigned i = 0; i < count; i++) {
        struct range r = queue[i];
        int64_t n = compare_range(src, dst, r.start, r.size);
        if (n < 0) return -1;
        total += n;
        if (n || r.size <= 4096 || count + 2 > budget) continue;
        uint64_t mid = ((r.size / 2 + 4095) / 4096) * 4096;
        if (mid >= r.size) continue;
        queue[count++] = (struct range){r.start, mid};
        queue[count++] = (struct range){r.start + mid, r.size - mid};
    }
    return total;
}

int64_t bt_dedupe(const char *from, const char *to, uint64_t dev, uint64_t inode, uint64_t links) {
    int flags = O_NOFOLLOW | O_NONBLOCK | O_CLOEXEC;
    int src = open(from, O_RDONLY | flags);
    if (src < 0) return -1;
    int dst = open(to, O_RDWR | flags);
    int64_t total = -1;
    struct stat a, b;
    if (dst >= 0 && !fstat(src, &a) && !fstat(dst, &b) &&
        S_ISREG(a.st_mode) && S_ISREG(b.st_mode) &&
        a.st_dev == b.st_dev && a.st_ino != b.st_ino && b.st_nlink == links &&
        (inode ? (b.st_dev == dev && b.st_ino == inode) : links == 1)) {
        uint64_t size = a.st_size < b.st_size ? a.st_size : b.st_size;
        if (a.st_size != b.st_size) size &= ~4095ULL;
        total = 0;
        const uint64_t chunk = 16 * 1024 * 1024;
        for (uint64_t off = 0; off < size; off += chunk) {
            int64_t n = share_window(src, dst, off, size - off < chunk ? size - off : chunk);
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
int64_t bt_dedupe(const char *from, const char *to, uint64_t dev, uint64_t inode, uint64_t links) {
    (void)from;
    (void)to;
    (void)dev;
    (void)inode;
    (void)links;
    return -1;
}
#endif

int bt_symlink(const char *target, const char *to, int directory) {
#ifdef _WIN32
    wchar_t link[32768], dest[32768];
    if (!wide(target, link) || !wide(to, dest)) return 0;
    DWORD flags = directory ? SYMBOLIC_LINK_FLAG_DIRECTORY : 0;
    return CreateSymbolicLinkW(dest, link, flags | 2) || CreateSymbolicLinkW(dest, link, flags);
#else
    (void)directory;
    return symlink(target, to) == 0;
#endif
}
