// The single OS-specific operation: create a NEW, independent file by
// sharing extents. A miss is ordinary: Git will check out the blob instead.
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

int bt_clone(const char *from, const char *to, int executable) {
    (void)executable;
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
#include <linux/fs.h>
#include <sys/ioctl.h>
#endif

int bt_clone(const char *from, const char *to, int executable) {
    int in = open(from, O_RDONLY | O_NOFOLLOW | O_NONBLOCK | O_CLOEXEC);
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
    int ok = created && chmod(to, executable ? 0700 : 0600) == 0;
#else
    int out = open(to, O_CREAT | O_EXCL | O_WRONLY | O_CLOEXEC, executable ? 0777 : 0666);
    int created = out >= 0;
    int ok = created && ioctl(out, FICLONE, in) == 0;
    if (created && close(out)) ok = 0;
#endif
    close(in);
    if (created && !ok && unlink(to)) return -1;
    return ok;
}
#endif
