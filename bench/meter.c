// A tiny parent avoids inheriting the Python fixture generator's RSS at fork.
#define _GNU_SOURCE
#include <errno.h>
#include <stdio.h>
#include <sys/resource.h>
#include <sys/wait.h>
#include <time.h>
#include <unistd.h>

int main(int argc, char **argv) {
    if (argc < 2) return 2;
    struct timespec start, end;
    if (clock_gettime(CLOCK_MONOTONIC, &start)) return 125;
    pid_t pid = fork();
    if (pid < 0) { perror("fork"); return 125; }
    if (!pid) {
        execvp(argv[1], argv + 1);
        perror(argv[1]);
        _exit(127);
    }
    struct rusage usage;
    int status;
    while (wait4(pid, &status, 0, &usage) < 0) {
        if (errno != EINTR) { perror("wait4"); return 125; }
    }
    if (clock_gettime(CLOCK_MONOTONIC, &end)) return 125;
    if (WIFSIGNALED(status)) return 128 + WTERMSIG(status);
    if (!WIFEXITED(status)) return 125;
    if (WEXITSTATUS(status)) return WEXITSTATUS(status);
    double ms = 1000.0 * (end.tv_sec - start.tv_sec) + 1e-6 * (end.tv_nsec - start.tv_nsec);
    // Linux maximum single-process RSS, including waited descendants, not a sum.
    printf("\n[%.3f, %ld, %ld]\n", ms, usage.ru_maxrss, usage.ru_oublock);
    return fflush(stdout) ? 125 : 0;
}
