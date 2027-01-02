/* Linux x86-64 benchmark child only. Count successful positioned writes
 * by SQLite file suffix, including writes to subsequently unlinked journals. */
#define _GNU_SOURCE
#include <stdatomic.h>
#include <stdint.h>
#include <stdio.h>
#include <string.h>
#include <sys/syscall.h>
#include <unistd.h>

static _Atomic uint64_t totals[3];

uint64_t written_bytes(int kind) {
    return totals[kind];
}

ssize_t pwrite64(int fd, const void *buf, size_t count, off64_t offset) {
    ssize_t n = syscall(SYS_pwrite64, fd, buf, count, offset);
    if (n > 0) {
        char link[64], path[4096];
        snprintf(link, sizeof link, "/proc/self/fd/%d", fd);
        ssize_t len = readlink(link, path, sizeof path - 1);
        if (len > 0) {
            path[len] = 0;
            const char *name = strrchr(path, '/');
            if (name && !strcmp(name, "/archive.db")) totals[0] += n;
            if (name && !strcmp(name, "/archive.db-journal")) totals[1] += n;
            if (name && !strcmp(name, "/archive.db-wal")) totals[2] += n;
        }
    }
    return n;
}
