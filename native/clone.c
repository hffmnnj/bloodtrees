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
#include <errno.h>
#include <linux/fs.h>
#include <linux/magic.h>
#include <sys/ioctl.h>
#include <sys/vfs.h>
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

// Probe once per checkout. Only a definitive "not supported" skips the
// per-file attempts. A denied probe or an unknown filesystem is not a miss.
int bt_volume(const char *dir) {
#if defined(__linux__)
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
