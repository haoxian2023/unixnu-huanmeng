/* SPDX-License-Identifier: BSD-2-Clause-Patent */
#define _DARWIN_C_SOURCE 1

#include "DynamicIslandCore.h"

#include <CoreFoundation/CoreFoundation.h>
#include <IOKit/IOKitLib.h>
#include <ctype.h>
#include <dirent.h>
#include <dlfcn.h>
#include <errno.h>
#include <fcntl.h>
#include <libproc.h>
#include <limits.h>
#include <membership.h>
#include <os/log.h>
#include <poll.h>
#include <signal.h>
#include <spawn.h>
#include <stdarg.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <sys/file.h>
#include <sys/socket.h>
#include <sys/stat.h>
#include <sys/sysctl.h>
#include <sys/ucred.h>
#include <sys/un.h>
#include <sys/wait.h>
#include <time.h>
#include <unistd.h>
#include <uuid/uuid.h>

extern char **environ;

#define SHENG_DI_EINTR_MAX_RETRIES 64

static os_log_t di_log(void) {
    static os_log_t logger = NULL;
    if (logger == NULL) {
        logger = os_log_create("org.unixnu.dynamic-island", "core");
    }
    return logger;
}

uint64_t sheng_di_monotonic_ms(void) {
    struct timespec ts;
    if (clock_gettime(CLOCK_UPTIME_RAW, &ts) != 0) {
        if (clock_gettime(CLOCK_MONOTONIC, &ts) != 0) {
            return 0;
        }
    }
    return (uint64_t)ts.tv_sec * 1000ull + (uint64_t)(ts.tv_nsec / 1000000l);
}

#ifdef SHENG_DI_USERLAND_TEST
static const sheng_di_test_ops_t *g_test_ops = NULL;

void sheng_di_set_test_ops(const sheng_di_test_ops_t *ops) {
    g_test_ops = ops;
}
#endif

/* =========================================================================
 * Low-level syscall wrappers with bounded EINTR retry (NEVER retry close())
 * ========================================================================= */

static int di_openat(int dirfd, const char *path, int oflag, mode_t mode) {
    for (int i = 0; i < SHENG_DI_EINTR_MAX_RETRIES; i++) {
        int rc;
#ifdef SHENG_DI_USERLAND_TEST
        if (g_test_ops && g_test_ops->openat_fn) {
            rc = g_test_ops->openat_fn(dirfd, path, oflag, mode);
        } else {
            rc = openat(dirfd, path, oflag, mode);
        }
#else
        rc = openat(dirfd, path, oflag, mode);
#endif
        if (rc >= 0 || errno != EINTR) {
            return rc;
        }
    }
    errno = EINTR;
    return -1;
}

static int di_open(const char *path, int oflag, mode_t mode) {
    return di_openat(AT_FDCWD, path, oflag, mode);
}

static int di_fstat(int fd, struct stat *st) {
    for (int i = 0; i < SHENG_DI_EINTR_MAX_RETRIES; i++) {
        int rc;
#ifdef SHENG_DI_USERLAND_TEST
        if (g_test_ops && g_test_ops->fstat_fn) {
            rc = g_test_ops->fstat_fn(fd, st);
        } else {
            rc = fstat(fd, st);
        }
#else
        rc = fstat(fd, st);
#endif
        if (rc == 0 || errno != EINTR) {
            return rc;
        }
    }
    errno = EINTR;
    return -1;
}

static int di_fstatat(int dirfd, const char *path, struct stat *st, int flag) {
    for (int i = 0; i < SHENG_DI_EINTR_MAX_RETRIES; i++) {
        int rc;
#ifdef SHENG_DI_USERLAND_TEST
        if (g_test_ops && g_test_ops->fstatat_fn) {
            rc = g_test_ops->fstatat_fn(dirfd, path, st, flag);
        } else {
            rc = fstatat(dirfd, path, st, flag);
        }
#else
        rc = fstatat(dirfd, path, st, flag);
#endif
        if (rc == 0 || errno != EINTR) {
            return rc;
        }
    }
    errno = EINTR;
    return -1;
}

static int di_lstat(const char *path, struct stat *st) {
    return di_fstatat(AT_FDCWD, path, st, AT_SYMLINK_NOFOLLOW);
}

static ssize_t di_read(int fd, void *buf, size_t n) {
    for (int i = 0; i < SHENG_DI_EINTR_MAX_RETRIES; i++) {
        ssize_t rc;
#ifdef SHENG_DI_USERLAND_TEST
        if (g_test_ops && g_test_ops->read_fn) {
            rc = g_test_ops->read_fn(fd, buf, n);
        } else {
            rc = read(fd, buf, n);
        }
#else
        rc = read(fd, buf, n);
#endif
        if (rc >= 0 || errno != EINTR) {
            return rc;
        }
    }
    errno = EINTR;
    return -1;
}

static ssize_t di_write(int fd, const void *buf, size_t n) {
    for (int i = 0; i < SHENG_DI_EINTR_MAX_RETRIES; i++) {
        ssize_t rc;
#ifdef SHENG_DI_USERLAND_TEST
        if (g_test_ops && g_test_ops->write_fn) {
            rc = g_test_ops->write_fn(fd, buf, n);
        } else {
            rc = write(fd, buf, n);
        }
#else
        rc = write(fd, buf, n);
#endif
        if (rc >= 0 || errno != EINTR) {
            return rc;
        }
    }
    errno = EINTR;
    return -1;
}

/* M8: Deadline-aware socket read/write so EINTR retries never cross absolute deadlines. */
static ssize_t di_read_deadline(int fd, void *buf, size_t n, uint64_t deadline_ms) {
    for (int i = 0; i < SHENG_DI_EINTR_MAX_RETRIES; i++) {
        if (sheng_di_monotonic_ms() >= deadline_ms) {
            errno = ETIMEDOUT;
            return -1;
        }
        ssize_t rc;
#ifdef SHENG_DI_USERLAND_TEST
        if (g_test_ops && g_test_ops->read_fn) {
            rc = g_test_ops->read_fn(fd, buf, n);
        } else {
            rc = read(fd, buf, n);
        }
#else
        rc = read(fd, buf, n);
#endif
        if (rc >= 0 || errno != EINTR) {
            return rc;
        }
    }
    errno = EINTR;
    return -1;
}

static ssize_t di_write_deadline(int fd, const void *buf, size_t n, uint64_t deadline_ms) {
    for (int i = 0; i < SHENG_DI_EINTR_MAX_RETRIES; i++) {
        if (sheng_di_monotonic_ms() >= deadline_ms) {
            errno = ETIMEDOUT;
            return -1;
        }
        ssize_t rc;
#ifdef SHENG_DI_USERLAND_TEST
        if (g_test_ops && g_test_ops->write_fn) {
            rc = g_test_ops->write_fn(fd, buf, n);
        } else {
            rc = write(fd, buf, n);
        }
#else
        rc = write(fd, buf, n);
#endif
        if (rc >= 0 || errno != EINTR) {
            return rc;
        }
    }
    errno = EINTR;
    return -1;
}

static int di_fsync(int fd) {
    for (int i = 0; i < SHENG_DI_EINTR_MAX_RETRIES; i++) {
        int rc;
#ifdef SHENG_DI_USERLAND_TEST
        if (g_test_ops && g_test_ops->fsync_fn) {
            rc = g_test_ops->fsync_fn(fd);
        } else {
            rc = fsync(fd);
        }
#else
        rc = fsync(fd);
#endif
        if (rc == 0 || errno != EINTR) {
            return rc;
        }
    }
    errno = EINTR;
    return -1;
}

static int di_flock(int fd, int op) {
    for (int i = 0; i < SHENG_DI_EINTR_MAX_RETRIES; i++) {
        int rc;
#ifdef SHENG_DI_USERLAND_TEST
        if (g_test_ops && g_test_ops->flock_fn) {
            rc = g_test_ops->flock_fn(fd, op);
        } else {
            rc = flock(fd, op);
        }
#else
        rc = flock(fd, op);
#endif
        if (rc == 0 || errno != EINTR) {
            return rc;
        }
    }
    errno = EINTR;
    return -1;
}

/* NEVER retry close() on EINTR (XNU kern_descrip.c releases fd before returning error). */
static int di_close(int fd) {
#ifdef SHENG_DI_USERLAND_TEST
    if (g_test_ops && g_test_ops->close_fn) {
        return g_test_ops->close_fn(fd);
    }
#endif
    return close(fd);
}

static int di_renameat(int oldfd, const char *oldp, int newfd, const char *newp) {
#ifdef SHENG_DI_USERLAND_TEST
    if (g_test_ops && g_test_ops->renameat_fn) {
        return g_test_ops->renameat_fn(oldfd, oldp, newfd, newp);
    }
#endif
    return renameat(oldfd, oldp, newfd, newp);
}

static int di_renameatx_np(int oldfd, const char *oldp, int newfd, const char *newp, unsigned int flags) {
#ifdef SHENG_DI_USERLAND_TEST
    if (g_test_ops && g_test_ops->renameatx_fn) {
        return g_test_ops->renameatx_fn(oldfd, oldp, newfd, newp, flags);
    }
#endif
    return renameatx_np(oldfd, oldp, newfd, newp, flags);
}

static int di_fchmod(int fd, mode_t mode) {
    for (int i = 0; i < SHENG_DI_EINTR_MAX_RETRIES; i++) {
        int rc;
#ifdef SHENG_DI_USERLAND_TEST
        if (g_test_ops && g_test_ops->fchmod_fn) {
            rc = g_test_ops->fchmod_fn(fd, mode);
        } else {
            rc = fchmod(fd, mode);
        }
#else
        rc = fchmod(fd, mode);
#endif
        if (rc == 0 || errno != EINTR) {
            return rc;
        }
    }
    errno = EINTR;
    return -1;
}

static int di_fchown(int fd, uid_t owner, gid_t group) {
    for (int i = 0; i < SHENG_DI_EINTR_MAX_RETRIES; i++) {
        int rc;
#ifdef SHENG_DI_USERLAND_TEST
        if (g_test_ops && g_test_ops->fchown_fn) {
            rc = g_test_ops->fchown_fn(fd, owner, group);
        } else {
            rc = fchown(fd, owner, group);
        }
#else
        rc = fchown(fd, owner, group);
#endif
        if (rc == 0 || errno != EINTR) {
            return rc;
        }
    }
    errno = EINTR;
    return -1;
}

static int di_unlinkat(int dirfd, const char *path, int flag) {
#ifdef SHENG_DI_USERLAND_TEST
    if (g_test_ops && g_test_ops->unlinkat_fn) {
        return g_test_ops->unlinkat_fn(dirfd, path, flag);
    }
#endif
    return unlinkat(dirfd, path, flag);
}

static int di_setsockopt(int fd, int level, int optname, const void *val, socklen_t len) {
#ifdef SHENG_DI_USERLAND_TEST
    if (g_test_ops && g_test_ops->setsockopt_fn) {
        return g_test_ops->setsockopt_fn(fd, level, optname, val, len);
    }
#endif
    return setsockopt(fd, level, optname, val, len);
}

/* M11: Enforce strict absolute monotonic deadline BEFORE and AFTER poll(). */
static int di_poll_deadline(int fd, short events, uint64_t deadline_ms) {
    for (int i = 0; i < SHENG_DI_EINTR_MAX_RETRIES; i++) {
        uint64_t now = sheng_di_monotonic_ms();
        if (now >= deadline_ms) {
            errno = ETIMEDOUT;
            return 0;
        }
        uint64_t rem = deadline_ms - now;
        int timeout_ms = (rem > (uint64_t)INT_MAX) ? INT_MAX : (int)rem;
        struct pollfd pfd;
        pfd.fd = fd;
        pfd.events = events;
        pfd.revents = 0;
        int rc = poll(&pfd, 1, timeout_ms);
        if (rc > 0) {
            if (sheng_di_monotonic_ms() >= deadline_ms) {
                errno = ETIMEDOUT;
                return 0;
            }
            return rc;
        }
        if (rc == 0) {
            errno = ETIMEDOUT;
            return 0;
        }
        if (errno != EINTR) {
            return -1;
        }
    }
    errno = EINTR;
    return -1;
}

static bool di_expected_owner(const struct stat *st) {
#ifdef SHENG_DI_USERLAND_TEST
    if (g_test_ops && g_test_ops->relax_owner_check) {
        return st->st_uid == g_test_ops->expected_uid &&
               st->st_gid == g_test_ops->expected_gid;
    }
#endif
    return st->st_uid == 0 && st->st_gid == 0;
}

static bool same_inode(const struct stat *a, const struct stat *b) {
    return a->st_dev == b->st_dev && a->st_ino == b->st_ino;
}

static bool di_perms_trusted(const struct stat *st) {
    return di_expected_owner(st) && ((st->st_mode & 0022u) == 0u);
}

/* R4-M2: Consistent strict user-lock contract shared across C cleaner and Swift GUI. */
static bool di_user_lock_trusted(const struct stat *st, uid_t want_uid) {
    return S_ISREG(st->st_mode) &&
           st->st_uid == want_uid &&
           ((st->st_mode & 07777u) == 0600u) &&
           st->st_nlink == 1;
}

/* R5-M4: Narrowly accept root-owned 0600 nlink==1 unpublished .id.tmp.<16hex> with either wheel (0)
 * or macOS /Applications-inherited admin (80) group, while keeping strict 0:0:0600 for final .id! */
static bool di_quarantine_tmp_sidecar_trusted(const struct stat *st) {
    if (!S_ISREG(st->st_mode) || ((st->st_mode & 07777u) != 0600u) || st->st_nlink != 1) {
        return false;
    }
#ifdef SHENG_DI_USERLAND_TEST
    if (g_test_ops && g_test_ops->relax_owner_check) {
        return st->st_uid == g_test_ops->expected_uid &&
               (st->st_gid == g_test_ops->expected_gid || st->st_gid == SHENG_DI_ADMIN_GID);
    }
#endif
    return st->st_uid == 0 && (st->st_gid == 0 || st->st_gid == SHENG_DI_ADMIN_GID);
}

/* B1: Dedicated macOS /Applications directory validation (0:80 0775 or 0:0 0755, no world-write). */
static bool di_applications_dir_trusted(const struct stat *st) {
    if (!S_ISDIR(st->st_mode)) {
        return false;
    }
#ifdef SHENG_DI_USERLAND_TEST
    if (g_test_ops && g_test_ops->relax_owner_check) {
        return st->st_uid == g_test_ops->expected_uid && ((st->st_mode & 0002u) == 0u);
    }
#endif
    return st->st_uid == 0 &&
           (st->st_gid == SHENG_DI_ADMIN_GID || st->st_gid == 0) &&
           ((st->st_mode & 0002u) == 0u);
}

static bool di_sock_trusted(const struct stat *st) {
    uid_t exp_uid = 0;
    gid_t exp_gid = SHENG_DI_ADMIN_GID;
#ifdef SHENG_DI_USERLAND_TEST
    if (g_test_ops && g_test_ops->relax_owner_check) {
        exp_uid = g_test_ops->expected_uid;
        exp_gid = g_test_ops->expected_sock_gid;
    }
#endif
    return S_ISSOCK(st->st_mode) &&
           st->st_uid == exp_uid &&
           st->st_gid == exp_gid &&
           ((st->st_mode & 07777u) == 0660u);
}

static void di_get_private_root(char *buf, size_t cap) {
#ifdef SHENG_DI_USERLAND_TEST
    if (g_test_ops && g_test_ops->root_prefix) {
        snprintf(buf, cap, "%s/private", g_test_ops->root_prefix);
        return;
    }
#endif
    snprintf(buf, cap, "%s", SHENG_DI_BASE_PRIVATE);
}

static void di_get_sock_path(char *buf, size_t cap) {
#ifdef SHENG_DI_USERLAND_TEST
    if (g_test_ops && g_test_ops->sock_path_override) {
        snprintf(buf, cap, "%s", g_test_ops->sock_path_override);
        return;
    }
    if (g_test_ops && g_test_ops->root_prefix) {
        snprintf(buf, cap, "%s%s", g_test_ops->root_prefix, SHENG_DI_PATH_SOCK);
        return;
    }
#endif
    snprintf(buf, cap, "%s", SHENG_DI_PATH_SOCK);
}

/* =========================================================================
 * Pure parsers & formatters (strict canonical field ordering per m1)
 * ========================================================================= */

bool sheng_di_parse_state_bytes(const char *buf, size_t len, int *out_val) {
    if (!buf || !out_val) {
        return false;
    }
    if (len == 1) {
        if (buf[0] == '0') { *out_val = 0; return true; }
        if (buf[0] == '1') { *out_val = 1; return true; }
        return false;
    }
    if (len == 2) {
        if (buf[0] == '0' && buf[1] == '\n') { *out_val = 0; return true; }
        if (buf[0] == '1' && buf[1] == '\n') { *out_val = 1; return true; }
        return false;
    }
    if (len == 3) {
        if (buf[0] == '0' && buf[1] == '\r' && buf[2] == '\n') { *out_val = 0; return true; }
        if (buf[0] == '1' && buf[1] == '\r' && buf[2] == '\n') { *out_val = 1; return true; }
        return false;
    }
    return false;
}

static bool parse_u32_strict(const char *s, size_t len, uint32_t *out) {
    if (!s || len == 0 || len > 10) {
        return false;
    }
    if (len > 1 && s[0] == '0') {
        return false;
    }
    uint64_t acc = 0;
    for (size_t i = 0; i < len; i++) {
        if (s[i] < '0' || s[i] > '9') {
            return false;
        }
        acc = acc * 10ull + (uint64_t)(s[i] - '0');
        if (acc > UINT32_MAX) {
            return false;
        }
    }
    *out = (uint32_t)acc;
    return true;
}

static bool parse_i32_strict(const char *s, size_t len, int32_t *out) {
    if (!s || len == 0) {
        return false;
    }
    bool neg = false;
    size_t idx = 0;
    if (s[0] == '-') {
        neg = true;
        idx = 1;
        if (len == 1 || s[1] == '0') {
            return false;
        }
    } else if (len > 1 && s[0] == '0') {
        return false;
    }
    if (len - idx > 10) {
        return false;
    }
    uint64_t acc = 0;
    for (; idx < len; idx++) {
        if (s[idx] < '0' || s[idx] > '9') {
            return false;
        }
        acc = acc * 10ull + (uint64_t)(s[idx] - '0');
        if (!neg && acc > (uint64_t)INT32_MAX) {
            return false;
        }
        if (neg && acc > (uint64_t)INT32_MAX + 1ull) {
            return false;
        }
    }
    if (neg) {
        if (acc == (uint64_t)INT32_MAX + 1ull) {
            *out = INT32_MIN;
        } else {
            *out = -(int32_t)acc;
        }
    } else {
        *out = (int32_t)acc;
    }
    return true;
}

static bool parse_bin01(const char *s, size_t len, int *out) {
    if (len == 1 && s[0] == '0') { *out = 0; return true; }
    if (len == 1 && s[0] == '1') { *out = 1; return true; }
    return false;
}

static bool is_valid_diag_source(const char *s, size_t len) {
    static const char *const kSources[] = {
        "uninitialized",
        "default",
        "state_file",
        "boot_arg",
        "invalid_fallback",
        "unsupported"
    };
    for (size_t i = 0; i < sizeof(kSources) / sizeof(kSources[0]); i++) {
        if (strlen(kSources[i]) == len && memcmp(s, kSources[i], len) == 0) {
            return true;
        }
    }
    return false;
}

/* m1: Strict canonical 13-key order matching ShengDynamicIslandPolicy.h */
bool sheng_di_parse_diag(const char *buf, size_t len, sheng_di_diag_t *out) {
    if (!buf || !out || len < 2 || len > SHENG_DI_DIAG_MAX) {
        return false;
    }
    memset(out, 0, sizeof(*out));
    if (buf[len - 1] != '\n') {
        return false;
    }
    size_t body_len = len - 1;
    for (size_t i = 0; i < body_len; i++) {
        if (buf[i] == '\0' || buf[i] == '\n' || buf[i] == '\r') {
            return false;
        }
    }
    if (body_len == 0 || buf[0] == ' ' || buf[body_len - 1] == ' ') {
        return false;
    }

    static const char *const kCanonicalKeys[13] = {
        "initialized",
        "supported",
        "faulted",
        "boot_applied",
        "source",
        "reader_err",
        "apply_err",
        "orig_subtype",
        "orig_occluded",
        "reg_subtype",
        "reg_occluded",
        "reg_err",
        "gen"
    };

    size_t pos = 0;
    size_t field_idx = 0;
    while (pos < body_len) {
        if (field_idx >= 13) {
            return false;
        }
        size_t start = pos;
        while (pos < body_len && buf[pos] != ' ') {
            pos++;
        }
        size_t tok_len = pos - start;
        if (tok_len == 0) {
            return false;
        }
        const char *tok = buf + start;
        const char *eq = memchr(tok, '=', tok_len);
        if (!eq || eq == tok || (size_t)(eq - tok) + 1 >= tok_len) {
            return false;
        }
        size_t klen = (size_t)(eq - tok);
        const char *val = eq + 1;
        size_t vlen = tok_len - klen - 1;

        const char *expected_key = kCanonicalKeys[field_idx];
        if (strlen(expected_key) != klen || memcmp(tok, expected_key, klen) != 0) {
            return false;
        }

        switch (field_idx) {
            case 0:
                if (!parse_bin01(val, vlen, &out->initialized)) return false;
                break;
            case 1:
                if (!parse_bin01(val, vlen, &out->supported)) return false;
                break;
            case 2:
                if (!parse_bin01(val, vlen, &out->faulted)) return false;
                break;
            case 3: {
                int32_t v = 0;
                if (!parse_i32_strict(val, vlen, &v) || (v != -1 && v != 0 && v != 1)) return false;
                out->boot_applied = (int)v;
                break;
            }
            case 4:
                if (!is_valid_diag_source(val, vlen) || vlen >= sizeof(out->source)) return false;
                memcpy(out->source, val, vlen);
                out->source[vlen] = '\0';
                break;
            case 5:
                if (!parse_i32_strict(val, vlen, &out->reader_err)) return false;
                break;
            case 6:
                if (!parse_i32_strict(val, vlen, &out->apply_err)) return false;
                break;
            case 7:
                if (vlen == 6 && memcmp(val, "absent", 6) == 0) {
                    out->has_orig_subtype = false;
                    out->orig_subtype = 0;
                } else if (parse_u32_strict(val, vlen, &out->orig_subtype)) {
                    out->has_orig_subtype = true;
                } else {
                    return false;
                }
                break;
            case 8:
                if (vlen == 6 && memcmp(val, "absent", 6) == 0) {
                    out->has_orig_occluded = false;
                    out->orig_occluded = 0;
                } else if (parse_u32_strict(val, vlen, &out->orig_occluded)) {
                    out->has_orig_occluded = true;
                } else {
                    return false;
                }
                break;
            case 9:
                if (vlen == 6 && memcmp(val, "absent", 6) == 0) {
                    out->reg_subtype_state = SHENG_DI_DIAG_PROP_ABSENT;
                    out->reg_subtype = 0;
                } else if (vlen == 7 && memcmp(val, "unknown", 7) == 0) {
                    out->reg_subtype_state = SHENG_DI_DIAG_PROP_UNKNOWN;
                    out->reg_subtype = 0;
                } else if (parse_u32_strict(val, vlen, &out->reg_subtype)) {
                    out->reg_subtype_state = SHENG_DI_DIAG_PROP_VALUE;
                } else {
                    return false;
                }
                break;
            case 10:
                if (vlen == 6 && memcmp(val, "absent", 6) == 0) {
                    out->reg_occluded_state = SHENG_DI_DIAG_PROP_ABSENT;
                    out->reg_occluded = 0;
                } else if (vlen == 7 && memcmp(val, "unknown", 7) == 0) {
                    out->reg_occluded_state = SHENG_DI_DIAG_PROP_UNKNOWN;
                    out->reg_occluded = 0;
                } else if (parse_u32_strict(val, vlen, &out->reg_occluded)) {
                    out->reg_occluded_state = SHENG_DI_DIAG_PROP_VALUE;
                } else {
                    return false;
                }
                break;
            case 11:
                if (!parse_i32_strict(val, vlen, &out->reg_err)) return false;
                break;
            case 12:
                if (!parse_u32_strict(val, vlen, &out->gen)) return false;
                break;
            default:
                return false;
        }

        field_idx++;
        if (pos < body_len) {
            pos++; /* consume single space */
            if (pos == body_len) {
                return false;
            }
        }
    }

    if (field_idx != 13) {
        return false;
    }
    out->valid = true;
    return true;
}

bool sheng_di_parse_request_frame(const char *buf, size_t len, sheng_di_request_t *out) {
    if (!buf || !out || len < 2 || len > SHENG_DI_REQ_MAX) {
        return false;
    }
    if (buf[len - 1] != '\n') {
        return false;
    }
    for (size_t i = 0; i < len - 1; i++) {
        if (buf[i] == '\0' || buf[i] == '\n' || buf[i] == '\r') {
            return false;
        }
    }
    size_t body = len - 1;
    if (body == 8 && memcmp(buf, "V1 SET 0", 8) == 0) {
        out->verb = SHENG_DI_VERB_SET; out->arg = 0; return true;
    }
    if (body == 8 && memcmp(buf, "V1 SET 1", 8) == 0) {
        out->verb = SHENG_DI_VERB_SET; out->arg = 1; return true;
    }
    if (body == 11 && memcmp(buf, "V1 TOGGLE 0", 11) == 0) {
        out->verb = SHENG_DI_VERB_TOGGLE; out->arg = 0; return true;
    }
    if (body == 11 && memcmp(buf, "V1 TOGGLE 1", 11) == 0) {
        out->verb = SHENG_DI_VERB_TOGGLE; out->arg = 1; return true;
    }
    if (body == 10 && memcmp(buf, "V1 STAGE 0", 10) == 0) {
        out->verb = SHENG_DI_VERB_STAGE; out->arg = 0; return true;
    }
    if (body == 10 && memcmp(buf, "V1 STAGE 1", 10) == 0) {
        out->verb = SHENG_DI_VERB_STAGE; out->arg = 1; return true;
    }
    if (body == 8 && memcmp(buf, "V1 RESET", 8) == 0) {
        out->verb = SHENG_DI_VERB_RESET; out->arg = 0; return true;
    }
    return false;
}

bool sheng_di_format_request_frame(const sheng_di_request_t *req, char *buf, size_t cap, size_t *out_len) {
    if (!req || !buf || cap < 13) {
        return false;
    }
    int n = -1;
    switch (req->verb) {
        case SHENG_DI_VERB_SET:
            if (req->arg != 0 && req->arg != 1) return false;
            n = snprintf(buf, cap, "V1 SET %d\n", req->arg);
            break;
        case SHENG_DI_VERB_TOGGLE:
            if (req->arg != 0 && req->arg != 1) return false;
            n = snprintf(buf, cap, "V1 TOGGLE %d\n", req->arg);
            break;
        case SHENG_DI_VERB_STAGE:
            if (req->arg != 0 && req->arg != 1) return false;
            n = snprintf(buf, cap, "V1 STAGE %d\n", req->arg);
            break;
        case SHENG_DI_VERB_RESET:
            n = snprintf(buf, cap, "V1 RESET\n");
            break;
    }
    if (n <= 0 || (size_t)n >= cap || (size_t)n > SHENG_DI_REQ_MAX) {
        return false;
    }
    if (out_len) {
        *out_len = (size_t)n;
    }
    return true;
}

bool sheng_di_format_ok_response(const sheng_di_commit_result_t *res, char *buf, size_t cap, size_t *out_len) {
    if (!res || !buf) {
        return false;
    }
    if (strcmp(res->persisted, "0") != 0 &&
        strcmp(res->persisted, "1") != 0 &&
        strcmp(res->persisted, "default") != 0) {
        return false;
    }
    if ((res->desired != 0 && res->desired != 1) ||
        (res->boot_applied != -1 && res->boot_applied != 0 && res->boot_applied != 1) ||
        (res->pending_reboot != 0 && res->pending_reboot != 1)) {
        return false;
    }
    int n = snprintf(buf, cap,
        "V1 OK persisted=%s desired=%d boot_applied=%d pending_reboot=%d dir_sync=%s\n",
        res->persisted, res->desired, res->boot_applied, res->pending_reboot,
        res->dir_sync_warn ? "warn" : "ok");
    if (n <= 0 || (size_t)n >= cap || (size_t)n > SHENG_DI_RESP_MAX) {
        return false;
    }
    if (out_len) {
        *out_len = (size_t)n;
    }
    return true;
}

bool sheng_di_format_err_response(sheng_di_err_t err, char *buf, size_t cap, size_t *out_len) {
    if (!buf || err == SHENG_DI_ERR_OK) {
        return false;
    }
    int n = snprintf(buf, cap, "V1 ERR %s\n", sheng_di_err_code_str(err));
    if (n <= 0 || (size_t)n >= cap || (size_t)n > SHENG_DI_RESP_MAX) {
        return false;
    }
    if (out_len) {
        *out_len = (size_t)n;
    }
    return true;
}

static bool parse_err_code(const char *s, size_t len, sheng_di_err_t *out) {
    static const struct {
        const char *name;
        sheng_di_err_t code;
    } kTable[] = {
        { "EPROTO", SHENG_DI_ERR_EPROTO },
        { "EPERM", SHENG_DI_ERR_EPERM },
        { "EPERM_NOT_CONSOLE", SHENG_DI_ERR_EPERM_NOT_CONSOLE },
        { "EINTERNAL", SHENG_DI_ERR_EINTERNAL },
        { "ENOTINSTALLED", SHENG_DI_ERR_ENOTINSTALLED },
        { "EUNTRUSTED_PATH", SHENG_DI_ERR_EUNTRUSTED_PATH },
        { "EIO_PRECOMMIT", SHENG_DI_ERR_EIO_PRECOMMIT },
        { "UNSUPPORTED_KERNEL", SHENG_DI_ERR_UNSUPPORTED_KERNEL },
        { "EAMBIGUOUS_STATE", SHENG_DI_ERR_EAMBIGUOUS_STATE },
        { "EBUSY_CONFLICT", SHENG_DI_ERR_EBUSY_CONFLICT },
    };
    for (size_t i = 0; i < sizeof(kTable) / sizeof(kTable[0]); i++) {
        if (strlen(kTable[i].name) == len && memcmp(s, kTable[i].name, len) == 0) {
            *out = kTable[i].code;
            return true;
        }
    }
    return false;
}

/* m1: Strict canonical 5-field order for V1 OK response frames. */
bool sheng_di_parse_response_frame(const char *buf, size_t len, sheng_di_commit_result_t *out) {
    if (!buf || !out || len < 8 || len > SHENG_DI_RESP_MAX) {
        return false;
    }
    memset(out, 0, sizeof(*out));
    if (buf[len - 1] != '\n') {
        return false;
    }
    size_t body_len = len - 1;
    for (size_t i = 0; i < body_len; i++) {
        if (buf[i] == '\0' || buf[i] == '\n' || buf[i] == '\r') {
            return false;
        }
    }
    if (body_len > 7 && memcmp(buf, "V1 ERR ", 7) == 0) {
        sheng_di_err_t code = SHENG_DI_ERR_EPROTO;
        if (!parse_err_code(buf + 7, body_len - 7, &code)) {
            return false;
        }
        out->err = code;
        return true;
    }
    if (body_len > 6 && memcmp(buf, "V1 OK ", 6) == 0) {
        const char *p = buf + 6;
        size_t rem = body_len - 6;
        if (rem == 0 || p[0] == ' ' || p[rem - 1] == ' ') {
            return false;
        }
        static const char *const kOkKeys[5] = {
            "persisted", "desired", "boot_applied", "pending_reboot", "dir_sync"
        };
        size_t pos = 0;
        size_t fidx = 0;
        while (pos < rem) {
            if (fidx >= 5) return false;
            size_t start = pos;
            while (pos < rem && p[pos] != ' ') {
                pos++;
            }
            size_t tlen = pos - start;
            if (tlen == 0) return false;
            const char *tok = p + start;
            const char *eq = memchr(tok, '=', tlen);
            if (!eq || eq == tok || (size_t)(eq - tok) + 1 >= tlen) return false;
            size_t klen = (size_t)(eq - tok);
            const char *val = eq + 1;
            size_t vlen = tlen - klen - 1;

            if (strlen(kOkKeys[fidx]) != klen || memcmp(tok, kOkKeys[fidx], klen) != 0) {
                return false;
            }
            switch (fidx) {
                case 0:
                    if ((vlen == 1 && (val[0] == '0' || val[0] == '1')) ||
                        (vlen == 7 && memcmp(val, "default", 7) == 0)) {
                        memcpy(out->persisted, val, vlen);
                        out->persisted[vlen] = '\0';
                    } else {
                        return false;
                    }
                    break;
                case 1:
                    if (!parse_bin01(val, vlen, &out->desired)) return false;
                    break;
                case 2: {
                    int32_t v = 0;
                    if (!parse_i32_strict(val, vlen, &v) || (v != -1 && v != 0 && v != 1)) return false;
                    out->boot_applied = (int)v;
                    break;
                }
                case 3:
                    if (!parse_bin01(val, vlen, &out->pending_reboot)) return false;
                    break;
                case 4:
                    if (vlen == 2 && memcmp(val, "ok", 2) == 0) {
                        out->dir_sync_warn = false;
                    } else if (vlen == 4 && memcmp(val, "warn", 4) == 0) {
                        out->dir_sync_warn = true;
                    } else {
                        return false;
                    }
                    break;
                default:
                    return false;
            }
            fidx++;
            if (pos < rem) {
                pos++;
                if (pos == rem) return false;
            }
        }
        if (fidx != 5) {
            return false;
        }
        out->err = SHENG_DI_ERR_OK;
        return true;
    }
    return false;
}

const char *sheng_di_kernel_health_str(sheng_di_kernel_health_t kh) {
    switch (kh) {
        case SHENG_DI_KH_OLD_KERNEL:        return "old_kernel";
        case SHENG_DI_KH_DIAG_INVALID:      return "diag_invalid";
        case SHENG_DI_KH_UNINITIALIZED:     return "uninitialized";
        case SHENG_DI_KH_UNSUPPORTED_DONOR: return "unsupported_donor";
        case SHENG_DI_KH_FAULT:             return "fault";
        case SHENG_DI_KH_READY:             return "ready";
    }
    return "diag_invalid";
}

const char *sheng_di_reg_status_str(sheng_di_reg_status_t rs) {
    switch (rs) {
        case SHENG_DI_REG_OK:         return "ok";
        case SHENG_DI_REG_MISMATCH:   return "mismatch";
        case SHENG_DI_REG_LOOKUP_ERR: return "lookup_err";
    }
    return "lookup_err";
}

const char *sheng_di_persisted_status_str(sheng_di_persisted_status_t ps) {
    switch (ps) {
        case SHENG_DI_PS_DEFAULT:            return "default";
        case SHENG_DI_PS_ON:                 return "on";
        case SHENG_DI_PS_OFF:                return "off";
        case SHENG_DI_PS_CORRUPT_LEAF:       return "corrupt_leaf";
        case SHENG_DI_PS_UNREADABLE:         return "unreadable";
        case SHENG_DI_PS_UNTRUSTED_ANCESTOR: return "untrusted_ancestor";
    }
    return "unreadable";
}

const char *sheng_di_persisted_short_str(sheng_di_persisted_status_t ps) {
    switch (ps) {
        case SHENG_DI_PS_DEFAULT:            return "default";
        case SHENG_DI_PS_ON:                 return "1";
        case SHENG_DI_PS_OFF:                return "0";
        case SHENG_DI_PS_CORRUPT_LEAF:       return "corrupt";
        case SHENG_DI_PS_UNREADABLE:         return "unreadable";
        case SHENG_DI_PS_UNTRUSTED_ANCESTOR: return "untrusted";
    }
    return "unreadable";
}

const char *sheng_di_unreadable_scope_str(sheng_di_unreadable_scope_t sc) {
    switch (sc) {
        case SHENG_DI_SCOPE_NONE:     return "none";
        case SHENG_DI_SCOPE_ANCESTOR: return "ancestor";
        case SHENG_DI_SCOPE_LEAF:     return "leaf";
    }
    return "none";
}

const char *sheng_di_state_summary_str(sheng_di_state_summary_t s) {
    switch (s) {
        case SHENG_DI_SUMMARY_UNTRUSTED_STATE_HIERARCHY:      return "untrusted_state_hierarchy";
        case SHENG_DI_SUMMARY_UNSUPPORTED_KERNEL_UNCONFIGURED:return "unsupported_kernel_unconfigured";
        case SHENG_DI_SUMMARY_UNSUPPORTED_KERNEL_STAGED_ON:   return "unsupported_kernel_staged_on";
        case SHENG_DI_SUMMARY_UNSUPPORTED_KERNEL_STAGED_OFF:  return "unsupported_kernel_staged_off";
        case SHENG_DI_SUMMARY_UNSUPPORTED_KERNEL_BAD_STATE:   return "unsupported_kernel_bad_state";
        case SHENG_DI_SUMMARY_KERNEL_DIAG_INVALID:            return "kernel_diag_invalid";
        case SHENG_DI_SUMMARY_KERNEL_UNINITIALIZED:           return "kernel_uninitialized";
        case SHENG_DI_SUMMARY_UNSUPPORTED_DONOR:              return "unsupported_donor";
        case SHENG_DI_SUMMARY_KERNEL_FAULT:                   return "kernel_fault";
        case SHENG_DI_SUMMARY_REGISTRY_ERROR_OR_MISMATCH:     return "registry_error_or_mismatch";
        case SHENG_DI_SUMMARY_BOOT_ARG_OVERRIDE_ON:           return "boot_arg_override_on";
        case SHENG_DI_SUMMARY_BOOT_ARG_OVERRIDE_OFF:          return "boot_arg_override_off";
        case SHENG_DI_SUMMARY_STATE_CORRUPT_OR_UNREADABLE:    return "state_corrupt_or_unreadable";
        case SHENG_DI_SUMMARY_ACTIVE_SYNCED:                  return "active_synced";
        case SHENG_DI_SUMMARY_PENDING_REBOOT_CHANGE:          return "pending_reboot_change";
    }
    return "kernel_diag_invalid";
}

const char *sheng_di_err_code_str(sheng_di_err_t err) {
    switch (err) {
        case SHENG_DI_ERR_OK:                  return "OK";
        case SHENG_DI_ERR_EPROTO:              return "EPROTO";
        case SHENG_DI_ERR_EPERM:               return "EPERM";
        case SHENG_DI_ERR_EPERM_NOT_CONSOLE:   return "EPERM_NOT_CONSOLE";
        case SHENG_DI_ERR_EINTERNAL:           return "EINTERNAL";
        case SHENG_DI_ERR_ENOTINSTALLED:       return "ENOTINSTALLED";
        case SHENG_DI_ERR_EUNTRUSTED_PATH:     return "EUNTRUSTED_PATH";
        case SHENG_DI_ERR_EIO_PRECOMMIT:       return "EIO_PRECOMMIT";
        case SHENG_DI_ERR_UNSUPPORTED_KERNEL:  return "UNSUPPORTED_KERNEL";
        case SHENG_DI_ERR_EAMBIGUOUS_STATE:    return "EAMBIGUOUS_STATE";
        case SHENG_DI_ERR_EBUSY_CONFLICT:      return "EBUSY_CONFLICT";
        case SHENG_DI_ERR_EDAEMON_UNAVAILABLE: return "EDAEMON_UNAVAILABLE";
        case SHENG_DI_ERR_OUTCOME_UNKNOWN:     return "OUTCOME_UNKNOWN";
    }
    return "EINTERNAL";
}

int sheng_di_err_to_exit_code(sheng_di_err_t err) {
    switch (err) {
        case SHENG_DI_ERR_OK:                 return SHENG_DI_EXIT_OK;
        case SHENG_DI_ERR_UNSUPPORTED_KERNEL: return SHENG_DI_EXIT_UNSUPPORTED;
        case SHENG_DI_ERR_EBUSY_CONFLICT:     return SHENG_DI_EXIT_BUSY_CONFLICT;
        case SHENG_DI_ERR_OUTCOME_UNKNOWN:    return SHENG_DI_EXIT_OUTCOME_UNKNOWN;
        default:                              return SHENG_DI_EXIT_ERR;
    }
}

/* =========================================================================
 * Layer-1 Readers (Sysctl, IORegistry, Protected FS Hierarchy)
 * ========================================================================= */

static void discard_diag_as_invalid(sheng_di_status_t *st) {
    memset(&st->diag, 0, sizeof(st->diag));
    st->boot_applied = -1;
    st->kernel_health = SHENG_DI_KH_DIAG_INVALID;
}

/* M10 + m1: Strict kernel-branch semantic consistency, mandatory terminal NUL, unified diag retention. */
static void read_kernel_health(sheng_di_status_t *st) {
    int int_val = -1;
    size_t int_len = sizeof(int_val);
    int int_rc = 0;
    int int_err = 0;

#ifdef SHENG_DI_USERLAND_TEST
    if (g_test_ops && g_test_ops->sysctl_int_fn) {
        int_rc = g_test_ops->sysctl_int_fn(&int_val, &int_len, &int_err);
    } else {
        int_rc = sysctlbyname(SHENG_DI_SYSCTL_INT, &int_val, &int_len, NULL, 0);
        int_err = errno;
    }
#else
    int_rc = sysctlbyname(SHENG_DI_SYSCTL_INT, &int_val, &int_len, NULL, 0);
    int_err = errno;
#endif

    if (int_rc != 0) {
        st->has_raw_sysctl = false;
        st->raw_sysctl = -1;
        st->boot_applied = -1;
        if (int_err == ENOENT || int_err == ENOTSUP) {
            st->kernel_health = SHENG_DI_KH_OLD_KERNEL;
        } else {
            st->kernel_health = SHENG_DI_KH_DIAG_INVALID;
        }
        return;
    }

    if (int_len != sizeof(int)) {
        st->has_raw_sysctl = false;
        st->raw_sysctl = -1;
        discard_diag_as_invalid(st);
        return;
    }

    st->has_raw_sysctl = true;
    st->raw_sysctl = int_val;

    if (int_val != -1 && int_val != 0 && int_val != 1) {
        discard_diag_as_invalid(st);
        return;
    }

    char diag_buf[SHENG_DI_DIAG_MAX + 2];
    size_t diag_len = sizeof(diag_buf);
    int diag_rc = 0;
    int diag_err = 0;

#ifdef SHENG_DI_USERLAND_TEST
    if (g_test_ops && g_test_ops->sysctl_diag_fn) {
        diag_rc = g_test_ops->sysctl_diag_fn(diag_buf, sizeof(diag_buf), &diag_len, &diag_err);
    } else {
        diag_rc = sysctlbyname(SHENG_DI_SYSCTL_DIAG, diag_buf, &diag_len, NULL, 0);
        diag_err = errno;
    }
#else
    diag_rc = sysctlbyname(SHENG_DI_SYSCTL_DIAG, diag_buf, &diag_len, NULL, 0);
    diag_err = errno;
#endif
    (void)diag_err;

    /* m1: Darwin CTLTYPE_STRING SYSCTL_OUT(req, text, len+1) MUST be NUL-terminated. */
    if (diag_rc != 0 || diag_len < 2 || diag_len > sizeof(diag_buf) || diag_buf[diag_len - 1] != '\0') {
        discard_diag_as_invalid(st);
        return;
    }

    sheng_di_diag_t parsed;
    if (!sheng_di_parse_diag(diag_buf, diag_len - 1, &parsed)) {
        discard_diag_as_invalid(st);
        return;
    }

    if (parsed.boot_applied != int_val) {
        discard_diag_as_invalid(st);
        return;
    }

    if (parsed.initialized == 0) {
        /* M10: Validate ALL canonical pre-init fields including live-registry fields. */
        bool canonical_uninit =
            (int_val == -1) &&
            (parsed.supported == 0) &&
            (parsed.faulted == 0) &&
            (parsed.boot_applied == -1) &&
            (strcmp(parsed.source, "uninitialized") == 0) &&
            (parsed.reader_err == 0) &&
            (parsed.apply_err == 0) &&
            (!parsed.has_orig_subtype) &&
            (!parsed.has_orig_occluded) &&
            (parsed.reg_subtype_state == SHENG_DI_DIAG_PROP_UNKNOWN) &&
            (parsed.reg_occluded_state == SHENG_DI_DIAG_PROP_UNKNOWN) &&
            (parsed.reg_err == 0) &&
            (parsed.gen == 0);
        if (!canonical_uninit) {
            discard_diag_as_invalid(st);
            return;
        }
        st->diag = parsed;
        st->boot_applied = -1;
        st->kernel_health = SHENG_DI_KH_UNINITIALIZED;
        return;
    }

    /* initialized == 1: enforce complete kernel producer invariant matrix (R2 M7). */
    if (strcmp(parsed.source, "uninitialized") == 0 || parsed.gen != 1u || parsed.reader_err < 0) {
        discard_diag_as_invalid(st);
        return;
    }

    bool src_default = (strcmp(parsed.source, "default") == 0);
    bool src_state_file = (strcmp(parsed.source, "state_file") == 0);
    bool src_boot_arg = (strcmp(parsed.source, "boot_arg") == 0);
    bool src_invalid_fb = (strcmp(parsed.source, "invalid_fallback") == 0);
    bool src_unsupported = (strcmp(parsed.source, "unsupported") == 0);

    if ((src_default || src_state_file) && parsed.reader_err != 0) {
        discard_diag_as_invalid(st);
        return;
    }
    if (src_invalid_fb && parsed.reader_err <= 0) {
        discard_diag_as_invalid(st);
        return;
    }

    bool reg_sub_unk = (parsed.reg_subtype_state == SHENG_DI_DIAG_PROP_UNKNOWN);
    bool reg_occ_unk = (parsed.reg_occluded_state == SHENG_DI_DIAG_PROP_UNKNOWN);

    if (parsed.supported == 0) {
        /* Supported==0 never stores gSymSubtype/gSymOccluded -> copy_diag ALWAYS emits unknown/unknown/ENODEV. */
        if (!reg_sub_unk || !reg_occ_unk || parsed.reg_err != ENODEV || int_val != -1) {
            discard_diag_as_invalid(st);
            return;
        }
        if (parsed.faulted == 0) {
            if (!src_unsupported ||
                parsed.apply_err != ENOTSUP ||
                (parsed.has_orig_subtype && parsed.has_orig_occluded)) {
                discard_diag_as_invalid(st);
                return;
            }
            st->diag = parsed;
            st->boot_applied = -1;
            st->kernel_health = SHENG_DI_KH_UNSUPPORTED_DONOR;
            return;
        }
        /* supported == 0 && faulted == 1: lockless/OSSymbol ENOMEM, /product ENODEV, or runPropertyAction EIO. */
        if (src_unsupported ||
            parsed.has_orig_subtype ||
            parsed.has_orig_occluded ||
            (parsed.apply_err != ENOMEM && parsed.apply_err != ENODEV && parsed.apply_err != EIO)) {
            discard_diag_as_invalid(st);
            return;
        }
        st->diag = parsed;
        st->boot_applied = -1;
        st->kernel_health = SHENG_DI_KH_FAULT;
        return;
    }

    /* supported == 1: live registry consistency with copy_diag / readLivePropertyAction. */
    if (parsed.reg_err == 0) {
        if (reg_sub_unk || reg_occ_unk) {
            discard_diag_as_invalid(st);
            return;
        }
    } else if (parsed.reg_err == ENODEV || parsed.reg_err == EIO) {
        if (!reg_sub_unk || !reg_occ_unk) {
            discard_diag_as_invalid(st);
            return;
        }
    } else if (parsed.reg_err == EFTYPE) {
        if (!reg_sub_unk && !reg_occ_unk) {
            discard_diag_as_invalid(st);
            return;
        }
    } else {
        discard_diag_as_invalid(st);
        return;
    }

    if (src_unsupported || !parsed.has_orig_subtype || !parsed.has_orig_occluded) {
        discard_diag_as_invalid(st);
        return;
    }

    if (parsed.faulted == 0) {
        if (parsed.apply_err != 0 || (int_val != 0 && int_val != 1)) {
            discard_diag_as_invalid(st);
            return;
        }
        /* Default and invalid_fallback policies ALWAYS target ON (1), never OFF (0). */
        if ((src_default || src_invalid_fb) && int_val != 1) {
            discard_diag_as_invalid(st);
            return;
        }
        st->diag = parsed;
        st->boot_applied = int_val;
        st->kernel_health = SHENG_DI_KH_READY;
        return;
    }

    /* supported == 1 && faulted == 1: only targetEnabled==0 removal failure (state_file or boot_arg, EIO/EFAULT). */
    if (int_val != -1 ||
        (!src_state_file && !src_boot_arg) ||
        (parsed.apply_err != EIO && parsed.apply_err != EFAULT)) {
        discard_diag_as_invalid(st);
        return;
    }
    st->diag = parsed;
    st->boot_applied = -1;
    st->kernel_health = SHENG_DI_KH_FAULT;
}

static bool extract_le_u32_cfdata(CFTypeRef val, bool *out_present, uint32_t *out_val, bool *out_bad_type) {
    if (val == NULL) {
        *out_present = false;
        *out_val = 0;
        *out_bad_type = false;
        return true;
    }
    if (CFGetTypeID(val) != CFDataGetTypeID()) {
        *out_present = false;
        *out_val = 0;
        *out_bad_type = true;
        return false;
    }
    CFDataRef data = (CFDataRef)val;
    if (CFDataGetLength(data) != 4) {
        *out_present = false;
        *out_val = 0;
        *out_bad_type = true;
        return false;
    }
    const uint8_t *bytes = CFDataGetBytePtr(data);
    if (!bytes) {
        *out_present = false;
        *out_val = 0;
        *out_bad_type = true;
        return false;
    }
    uint32_t v = (uint32_t)bytes[0] |
                 ((uint32_t)bytes[1] << 8) |
                 ((uint32_t)bytes[2] << 16) |
                 ((uint32_t)bytes[3] << 24);
    *out_present = true;
    *out_val = v;
    *out_bad_type = false;
    return true;
}

static void read_ioreg_status(sheng_di_status_t *st) {
    bool lookup_ok = false;
    bool has_sub = false, sub_bad = false;
    uint32_t sub_val = 0;
    bool has_occ = false, occ_bad = false;
    uint32_t occ_val = 0;

#ifdef SHENG_DI_USERLAND_TEST
    if (g_test_ops && g_test_ops->ioreg_fn) {
        (void)g_test_ops->ioreg_fn(&lookup_ok, &has_sub, &sub_val, &sub_bad,
                                   &has_occ, &occ_val, &occ_bad);
    } else
#endif
    {
        io_registry_entry_t prod = IORegistryEntryFromPath(kIOMainPortDefault, SHENG_DI_IODT_PRODUCT_PATH);
        if (prod != MACH_PORT_NULL) {
            CFMutableDictionaryRef props = NULL;
            kern_return_t kr = IORegistryEntryCreateCFProperties(prod, &props, kCFAllocatorDefault, kNilOptions);
            IOObjectRelease(prod);
            if (kr == KERN_SUCCESS && props != NULL) {
                lookup_ok = true;
                CFTypeRef sub_ref = CFDictionaryGetValue(props, CFSTR(SHENG_DI_PROP_SUBTYPE));
                CFTypeRef occ_ref = CFDictionaryGetValue(props, CFSTR(SHENG_DI_PROP_OCCLUDED));
                (void)extract_le_u32_cfdata(sub_ref, &has_sub, &sub_val, &sub_bad);
                (void)extract_le_u32_cfdata(occ_ref, &has_occ, &occ_val, &occ_bad);
                CFRelease(props);
            }
        }
    }

    st->reg_has_subtype = has_sub;
    st->reg_subtype = sub_val;
    st->reg_has_occluded = has_occ;
    st->reg_occluded = occ_val;

    if (!lookup_ok || sub_bad || occ_bad || (st->diag.valid && st->diag.reg_err != 0)) {
        st->reg_status = SHENG_DI_REG_LOOKUP_ERR;
        return;
    }

    if (st->kernel_health == SHENG_DI_KH_READY) {
        if (st->boot_applied == 1) {
            bool match = has_sub && has_occ &&
                         st->diag.has_orig_subtype && st->diag.has_orig_occluded &&
                         (sub_val == st->diag.orig_subtype) &&
                         (occ_val == st->diag.orig_occluded) &&
                         (st->diag.reg_subtype_state == SHENG_DI_DIAG_PROP_VALUE) &&
                         (st->diag.reg_occluded_state == SHENG_DI_DIAG_PROP_VALUE) &&
                         (st->diag.reg_subtype == st->diag.orig_subtype) &&
                         (st->diag.reg_occluded == st->diag.orig_occluded);
            st->reg_status = match ? SHENG_DI_REG_OK : SHENG_DI_REG_MISMATCH;
        } else {
            bool match = !has_sub && !has_occ &&
                         (st->diag.reg_subtype_state == SHENG_DI_DIAG_PROP_ABSENT) &&
                         (st->diag.reg_occluded_state == SHENG_DI_DIAG_PROP_ABSENT);
            st->reg_status = match ? SHENG_DI_REG_OK : SHENG_DI_REG_MISMATCH;
        }
        return;
    }

    st->reg_status = SHENG_DI_REG_OK;
}

/* Open a required or optional ancestor directory verifying O_NOFOLLOW + S_ISDIR + 0:0 + no 0022. */
static int open_trusted_dir_step(int parent_fd, const char *name, bool required, int *out_fd, int *out_errno) {
    struct stat st;
    int rc = di_fstatat(parent_fd, name, &st, AT_SYMLINK_NOFOLLOW);
    if (rc != 0) {
        int err = errno;
        if (err == ENOENT) {
            return required ? -1 : 0;
        }
        if (err == ELOOP || err == ENOTDIR) {
            return -1;
        }
        *out_errno = err;
        return -2;
    }

    if (!S_ISDIR(st.st_mode) || !di_perms_trusted(&st)) {
        return -1;
    }

    int fd = di_openat(parent_fd, name, O_RDONLY | O_DIRECTORY | O_NOFOLLOW | O_NONBLOCK | O_CLOEXEC, 0);
    if (fd < 0) {
        int err = errno;
        if (err == ENOENT) {
            return required ? -1 : 0;
        }
        if (err == ELOOP || err == ENOTDIR) {
            return -1;
        }
        *out_errno = err;
        return -2;
    }

    struct stat fst;
    if (di_fstat(fd, &fst) != 0) {
        int err = errno;
        (void)di_close(fd);
        *out_errno = err;
        return -2;
    }
    if (!S_ISDIR(fst.st_mode) || !di_perms_trusted(&fst)) {
        (void)di_close(fd);
        return -1;
    }

    *out_fd = fd;
    return 1;
}

static void read_persisted_leaf_in_dir(int di_fd, sheng_di_status_t *st) {
    st->ancestor_trusted = true;
    st->unreadable_scope = SHENG_DI_SCOPE_NONE;
    st->unreadable_errno = 0;

    struct stat lst;
    if (di_fstatat(di_fd, "state", &lst, AT_SYMLINK_NOFOLLOW) != 0) {
        int err = errno;
        if (err == ENOENT) {
            st->persisted_status = SHENG_DI_PS_DEFAULT;
            st->desired_next_boot = 1;
            return;
        }
        st->persisted_status = SHENG_DI_PS_UNREADABLE;
        st->unreadable_scope = SHENG_DI_SCOPE_LEAF;
        st->unreadable_errno = err;
        st->desired_next_boot = -1;
        return;
    }

    if (S_ISDIR(lst.st_mode)) {
        st->persisted_status = SHENG_DI_PS_UNTRUSTED_ANCESTOR;
        st->ancestor_trusted = false;
        st->desired_next_boot = 1;
        return;
    }

    if (!S_ISREG(lst.st_mode) || !di_perms_trusted(&lst) || lst.st_size < 1 || lst.st_size > 16) {
        st->persisted_status = SHENG_DI_PS_CORRUPT_LEAF;
        st->desired_next_boot = 1;
        return;
    }

    int leaf_fd = di_openat(di_fd, "state", O_RDONLY | O_NOFOLLOW | O_NONBLOCK | O_CLOEXEC, 0);
    if (leaf_fd < 0) {
        int err = errno;
        if (err == ENOENT) {
            st->persisted_status = SHENG_DI_PS_DEFAULT;
            st->desired_next_boot = 1;
            return;
        }
        if (err == EISDIR) {
            st->persisted_status = SHENG_DI_PS_UNTRUSTED_ANCESTOR;
            st->ancestor_trusted = false;
            st->desired_next_boot = 1;
            return;
        }
        if (err == ELOOP) {
            st->persisted_status = SHENG_DI_PS_CORRUPT_LEAF;
            st->desired_next_boot = 1;
            return;
        }
        st->persisted_status = SHENG_DI_PS_UNREADABLE;
        st->unreadable_scope = SHENG_DI_SCOPE_LEAF;
        st->unreadable_errno = err;
        st->desired_next_boot = -1;
        return;
    }

    struct stat fst;
    if (di_fstat(leaf_fd, &fst) != 0) {
        int err = errno;
        (void)di_close(leaf_fd);
        st->persisted_status = SHENG_DI_PS_UNREADABLE;
        st->unreadable_scope = SHENG_DI_SCOPE_LEAF;
        st->unreadable_errno = err;
        st->desired_next_boot = -1;
        return;
    }

    if (S_ISDIR(fst.st_mode)) {
        (void)di_close(leaf_fd);
        st->persisted_status = SHENG_DI_PS_UNTRUSTED_ANCESTOR;
        st->ancestor_trusted = false;
        st->desired_next_boot = 1;
        return;
    }
    if (!S_ISREG(fst.st_mode) || !di_perms_trusted(&fst) || fst.st_size < 1 || fst.st_size > 16) {
        (void)di_close(leaf_fd);
        st->persisted_status = SHENG_DI_PS_CORRUPT_LEAF;
        st->desired_next_boot = 1;
        return;
    }

    char buf[18];
    size_t total = 0;
    while (total < 17) {
        ssize_t r = di_read(leaf_fd, buf + total, 17 - total);
        if (r < 0) {
            int err = errno;
            (void)di_close(leaf_fd);
            st->persisted_status = SHENG_DI_PS_UNREADABLE;
            st->unreadable_scope = SHENG_DI_SCOPE_LEAF;
            st->unreadable_errno = err;
            st->desired_next_boot = -1;
            return;
        }
        if (r == 0) {
            break;
        }
        total += (size_t)r;
    }
    (void)di_close(leaf_fd);

    int val = 0;
    if (total != (size_t)fst.st_size || total > 16 || !sheng_di_parse_state_bytes(buf, total, &val)) {
        st->persisted_status = SHENG_DI_PS_CORRUPT_LEAF;
        st->desired_next_boot = 1;
        return;
    }

    st->persisted_status = (val == 1) ? SHENG_DI_PS_ON : SHENG_DI_PS_OFF;
    st->desired_next_boot = val;
}

static void read_persisted_status(sheng_di_status_t *st) {
    char priv_path[PATH_MAX];
    di_get_private_root(priv_path, sizeof(priv_path));

    static const struct {
        const char *comp;
        bool required;
    } kSteps[] = {
        { NULL, true },
        { "var", true },
        { "db", true },
        { "unixnu", false },
        { "dynamic-island", false }
    };

    int cur_fd = AT_FDCWD;
    for (size_t i = 0; i < sizeof(kSteps) / sizeof(kSteps[0]); i++) {
        const char *name = (i == 0) ? priv_path : kSteps[i].comp;
        int next_fd = -1;
        int step_err = 0;
        int rc = open_trusted_dir_step(cur_fd, name, kSteps[i].required, &next_fd, &step_err);
        if (cur_fd != AT_FDCWD) {
            (void)di_close(cur_fd);
        }
        if (rc == 0) {
            st->persisted_status = SHENG_DI_PS_DEFAULT;
            st->ancestor_trusted = true;
            st->unreadable_scope = SHENG_DI_SCOPE_NONE;
            st->unreadable_errno = 0;
            st->desired_next_boot = 1;
            return;
        }
        if (rc == -1) {
            st->persisted_status = SHENG_DI_PS_UNTRUSTED_ANCESTOR;
            st->ancestor_trusted = false;
            st->unreadable_scope = SHENG_DI_SCOPE_NONE;
            st->unreadable_errno = 0;
            st->desired_next_boot = 1;
            return;
        }
        if (rc == -2) {
            st->persisted_status = SHENG_DI_PS_UNREADABLE;
            st->ancestor_trusted = false;
            st->unreadable_scope = SHENG_DI_SCOPE_ANCESTOR;
            st->unreadable_errno = step_err;
            st->desired_next_boot = -1;
            return;
        }
        cur_fd = next_fd;
    }

    read_persisted_leaf_in_dir(cur_fd, st);
    (void)di_close(cur_fd);
}

/* =========================================================================
 * Layer-2 Evaluation (Exact 15-row table & single pending_reboot formula)
 * ========================================================================= */

void sheng_di_finalize_status(sheng_di_status_t *st) {
    st->boot_arg_override =
        (st->kernel_health == SHENG_DI_KH_READY) &&
        (st->diag.valid && strcmp(st->diag.source, "boot_arg") == 0);

    st->pending_reboot =
        (st->kernel_health == SHENG_DI_KH_READY &&
         st->reg_status == SHENG_DI_REG_OK &&
         !st->boot_arg_override &&
         st->persisted_status != SHENG_DI_PS_UNREADABLE &&
         st->desired_next_boot != st->boot_applied)
            ? 1
            : 0;

    if (st->persisted_status == SHENG_DI_PS_UNTRUSTED_ANCESTOR) {
        st->state_summary = SHENG_DI_SUMMARY_UNTRUSTED_STATE_HIERARCHY;
        st->status_exit_code = 1;
        return;
    }
    if (st->kernel_health == SHENG_DI_KH_OLD_KERNEL) {
        if (st->persisted_status == SHENG_DI_PS_DEFAULT) {
            st->state_summary = SHENG_DI_SUMMARY_UNSUPPORTED_KERNEL_UNCONFIGURED;
            st->status_exit_code = 0;
        } else if (st->persisted_status == SHENG_DI_PS_ON) {
            st->state_summary = SHENG_DI_SUMMARY_UNSUPPORTED_KERNEL_STAGED_ON;
            st->status_exit_code = 0;
        } else if (st->persisted_status == SHENG_DI_PS_OFF) {
            st->state_summary = SHENG_DI_SUMMARY_UNSUPPORTED_KERNEL_STAGED_OFF;
            st->status_exit_code = 0;
        } else {
            st->state_summary = SHENG_DI_SUMMARY_UNSUPPORTED_KERNEL_BAD_STATE;
            st->status_exit_code = 1;
        }
        return;
    }
    if (st->kernel_health == SHENG_DI_KH_DIAG_INVALID) {
        st->state_summary = SHENG_DI_SUMMARY_KERNEL_DIAG_INVALID;
        st->status_exit_code = 1;
        return;
    }
    if (st->kernel_health == SHENG_DI_KH_UNINITIALIZED) {
        st->state_summary = SHENG_DI_SUMMARY_KERNEL_UNINITIALIZED;
        st->status_exit_code = 1;
        return;
    }
    if (st->kernel_health == SHENG_DI_KH_UNSUPPORTED_DONOR) {
        st->state_summary = SHENG_DI_SUMMARY_UNSUPPORTED_DONOR;
        st->status_exit_code = 0;
        return;
    }
    if (st->kernel_health == SHENG_DI_KH_FAULT) {
        st->state_summary = SHENG_DI_SUMMARY_KERNEL_FAULT;
        st->status_exit_code = 1;
        return;
    }

    if (st->reg_status != SHENG_DI_REG_OK) {
        st->state_summary = SHENG_DI_SUMMARY_REGISTRY_ERROR_OR_MISMATCH;
        st->status_exit_code = 1;
        return;
    }
    if (st->boot_arg_override) {
        st->state_summary = (st->boot_applied == 1)
            ? SHENG_DI_SUMMARY_BOOT_ARG_OVERRIDE_ON
            : SHENG_DI_SUMMARY_BOOT_ARG_OVERRIDE_OFF;
        st->status_exit_code =
            (st->persisted_status == SHENG_DI_PS_CORRUPT_LEAF ||
             st->persisted_status == SHENG_DI_PS_UNREADABLE)
                ? 1
                : 0;
        return;
    }
    if (st->persisted_status == SHENG_DI_PS_CORRUPT_LEAF ||
        st->persisted_status == SHENG_DI_PS_UNREADABLE) {
        st->state_summary = SHENG_DI_SUMMARY_STATE_CORRUPT_OR_UNREADABLE;
        st->status_exit_code = 1;
        return;
    }
    if (st->desired_next_boot == st->boot_applied) {
        st->state_summary = SHENG_DI_SUMMARY_ACTIVE_SYNCED;
        st->status_exit_code = 0;
    } else {
        st->state_summary = SHENG_DI_SUMMARY_PENDING_REBOOT_CHANGE;
        st->status_exit_code = 0;
    }
}

void sheng_di_read_status(sheng_di_status_t *out) {
    memset(out, 0, sizeof(*out));
    out->raw_sysctl = -1;
    out->boot_applied = -1;
    out->desired_next_boot = -1;
    read_kernel_health(out);
    read_ioreg_status(out);
    read_persisted_status(out);
    sheng_di_finalize_status(out);
}

sheng_di_err_t sheng_di_check_write_eligibility(
    sheng_di_verb_t verb,
    int toggle_expected,
    bool check_cas,
    const sheng_di_status_t *st)
{
    if (st->persisted_status == SHENG_DI_PS_UNTRUSTED_ANCESTOR) {
        return SHENG_DI_ERR_EUNTRUSTED_PATH;
    }
    if (st->persisted_status == SHENG_DI_PS_UNREADABLE && !st->ancestor_trusted) {
        if (st->unreadable_errno == EACCES || st->unreadable_errno == EPERM) {
            return SHENG_DI_ERR_EUNTRUSTED_PATH;
        }
        return SHENG_DI_ERR_EIO_PRECOMMIT;
    }

    if (verb == SHENG_DI_VERB_SET || verb == SHENG_DI_VERB_TOGGLE) {
        if (st->kernel_health == SHENG_DI_KH_OLD_KERNEL ||
            st->kernel_health == SHENG_DI_KH_UNSUPPORTED_DONOR) {
            return SHENG_DI_ERR_UNSUPPORTED_KERNEL;
        }
        if (st->kernel_health != SHENG_DI_KH_READY) {
            return SHENG_DI_ERR_EINTERNAL;
        }
    } else if (verb == SHENG_DI_VERB_STAGE) {
        if (st->kernel_health == SHENG_DI_KH_UNSUPPORTED_DONOR) {
            return SHENG_DI_ERR_UNSUPPORTED_KERNEL;
        }
        if (st->kernel_health != SHENG_DI_KH_OLD_KERNEL &&
            st->kernel_health != SHENG_DI_KH_READY) {
            return SHENG_DI_ERR_EINTERNAL;
        }
    }

    if (verb == SHENG_DI_VERB_TOGGLE) {
        if (st->persisted_status == SHENG_DI_PS_CORRUPT_LEAF ||
            st->persisted_status == SHENG_DI_PS_UNREADABLE) {
            return SHENG_DI_ERR_EAMBIGUOUS_STATE;
        }
    }
    if (verb == SHENG_DI_VERB_TOGGLE && check_cas) {
        if (st->desired_next_boot != toggle_expected) {
            return SHENG_DI_ERR_EBUSY_CONFLICT;
        }
    }

    return SHENG_DI_ERR_OK;
}

/* =========================================================================
 * Status Printing (Text & JSON)
 * ========================================================================= */

void sheng_di_print_status_text(const sheng_di_status_t *st) {
    printf("state_summary=%s\n", sheng_di_state_summary_str(st->state_summary));
    printf("kernel_health=%s\n", sheng_di_kernel_health_str(st->kernel_health));
    if (st->boot_applied == -1) {
        printf("boot_applied=null\n");
    } else {
        printf("boot_applied=%d\n", st->boot_applied);
    }
    printf("reg_status=%s\n", sheng_di_reg_status_str(st->reg_status));
    printf("persisted_status=%s\n", sheng_di_persisted_status_str(st->persisted_status));
    printf("persisted=%s\n", sheng_di_persisted_short_str(st->persisted_status));
    printf("ancestor_trusted=%s\n", st->ancestor_trusted ? "true" : "false");
    if (st->persisted_status == SHENG_DI_PS_UNREADABLE) {
        printf("unreadable_scope=%s\n", sheng_di_unreadable_scope_str(st->unreadable_scope));
        printf("unreadable_errno=%d\n", st->unreadable_errno);
    }
    if (st->desired_next_boot < 0) {
        printf("desired_next_boot=null\n");
    } else {
        printf("desired_next_boot=%d\n", st->desired_next_boot);
    }
    printf("boot_arg_override=%s\n", st->boot_arg_override ? "true" : "false");
    printf("pending_reboot=%d\n", st->pending_reboot);
}

void sheng_di_print_status_json(const sheng_di_status_t *st) {
    printf("{");
    printf("\"state_summary\":\"%s\",", sheng_di_state_summary_str(st->state_summary));
    printf("\"kernel_health\":\"%s\",", sheng_di_kernel_health_str(st->kernel_health));
    printf("\"kernel_ready\":%s,", (st->kernel_health == SHENG_DI_KH_READY) ? "true" : "false");
    if (st->boot_applied == -1) {
        printf("\"boot_applied\":null,");
    } else {
        printf("\"boot_applied\":%d,", st->boot_applied);
    }
    if (!st->has_raw_sysctl) {
        printf("\"raw_sysctl\":null,");
    } else {
        printf("\"raw_sysctl\":%d,", st->raw_sysctl);
    }
    printf("\"boot_arg_override\":%s,", st->boot_arg_override ? "true" : "false");
    printf("\"reg_status\":\"%s\",", sheng_di_reg_status_str(st->reg_status));
    if (st->reg_has_subtype) {
        printf("\"reg_subtype\":%u,", st->reg_subtype);
    } else {
        printf("\"reg_subtype\":null,");
    }
    if (st->reg_has_occluded) {
        printf("\"reg_occluded\":%u,", st->reg_occluded);
    } else {
        printf("\"reg_occluded\":null,");
    }
    printf("\"persisted_status\":\"%s\",", sheng_di_persisted_status_str(st->persisted_status));
    printf("\"persisted\":\"%s\",", sheng_di_persisted_short_str(st->persisted_status));
    printf("\"ancestor_trusted\":%s,", st->ancestor_trusted ? "true" : "false");
    printf("\"unreadable_scope\":\"%s\",", sheng_di_unreadable_scope_str(st->unreadable_scope));
    printf("\"unreadable_errno\":%d,", st->unreadable_errno);
    if (st->desired_next_boot < 0) {
        printf("\"desired_next_boot\":null,");
    } else {
        printf("\"desired_next_boot\":%d,", st->desired_next_boot);
    }
    printf("\"pending_reboot\":%d,", st->pending_reboot);
    if (st->diag.valid) {
        printf("\"diag\":{");
        printf("\"initialized\":%d,", st->diag.initialized);
        printf("\"supported\":%d,", st->diag.supported);
        printf("\"faulted\":%d,", st->diag.faulted);
        printf("\"boot_applied\":%d,", st->diag.boot_applied);
        printf("\"source\":\"%s\",", st->diag.source);
        printf("\"reader_err\":%d,", (int)st->diag.reader_err);
        printf("\"apply_err\":%d,", (int)st->diag.apply_err);
        if (st->diag.has_orig_subtype) {
            printf("\"orig_subtype\":%u,", st->diag.orig_subtype);
        } else {
            printf("\"orig_subtype\":null,");
        }
        if (st->diag.has_orig_occluded) {
            printf("\"orig_occluded\":%u,", st->diag.orig_occluded);
        } else {
            printf("\"orig_occluded\":null,");
        }
        printf("\"reg_err\":%d,", (int)st->diag.reg_err);
        printf("\"gen\":%u", st->diag.gen);
        printf("}");
    } else {
        printf("\"diag\":null");
    }
    printf("}\n");
}

/* =========================================================================
 * Console Check & Peer Authorization (Spec §4.3.2)
 * ========================================================================= */

static bool check_console_owner(uid_t expected_uid) {
#ifdef SHENG_DI_USERLAND_TEST
    if (g_test_ops && g_test_ops->console_uid_fn) {
        uid_t cuid = (uid_t)-1;
        bool is_chr = false;
        if (g_test_ops->console_uid_fn(&cuid, &is_chr) != 0) {
            return false;
        }
        return is_chr && (cuid == expected_uid);
    }
#endif
    struct stat cst;
    if (di_lstat(SHENG_DI_PATH_CONSOLE, &cst) != 0) {
        return false;
    }
    return S_ISCHR(cst.st_mode) && cst.st_uid == expected_uid;
}

static int check_admin_membership(uid_t uid, int *out_is_admin) {
#ifdef SHENG_DI_USERLAND_TEST
    if (g_test_ops && g_test_ops->admin_check_fn) {
        return g_test_ops->admin_check_fn(uid, out_is_admin);
    }
#endif
    uuid_t user_uuid;
    uuid_t admin_uuid;
    int rc = mbr_uid_to_uuid(uid, user_uuid);
    if (rc != 0) {
        return rc;
    }
    rc = mbr_gid_to_uuid(SHENG_DI_ADMIN_GID, admin_uuid);
    if (rc != 0) {
        return rc;
    }
    int is_member = 0;
    rc = mbr_check_membership(user_uuid, admin_uuid, &is_member);
    if (rc != 0) {
        return rc;
    }
    *out_is_admin = is_member;
    return 0;
}

static int get_peercred(int fd, struct xucred *cred, socklen_t *len) {
#ifdef SHENG_DI_USERLAND_TEST
    if (g_test_ops && g_test_ops->peercred_fn) {
        return g_test_ops->peercred_fn(fd, cred, len);
    }
#endif
    return getsockopt(fd, SOL_LOCAL, LOCAL_PEERCRED, cred, len);
}

sheng_di_err_t sheng_di_authorize_peer(int client_fd, uid_t *out_uid) {
    struct xucred cred;
    memset(&cred, 0, sizeof(cred));
    socklen_t cred_len = (socklen_t)sizeof(cred);

    if (get_peercred(client_fd, &cred, &cred_len) != 0 ||
        cred_len != (socklen_t)sizeof(struct xucred) ||
        cred.cr_version != XUCRED_VERSION) {
        return SHENG_DI_ERR_EPERM;
    }

    if (out_uid) {
        *out_uid = cred.cr_uid;
    }

    if (cred.cr_uid == 0) {
        return SHENG_DI_ERR_OK;
    }

    int is_admin = 0;
    int mbr_rc = check_admin_membership(cred.cr_uid, &is_admin);
    if (mbr_rc != 0) {
        os_log_error(di_log(), "mbr_check_membership failed for uid=%u rc=%d",
                     (unsigned)cred.cr_uid, mbr_rc);
        return SHENG_DI_ERR_EINTERNAL;
    }
    if (!is_admin) {
        return SHENG_DI_ERR_EPERM;
    }

    if (!check_console_owner(cred.cr_uid)) {
        return SHENG_DI_ERR_EPERM_NOT_CONSOLE;
    }

    return SHENG_DI_ERR_OK;
}

/* =========================================================================
 * 8-Step Durable Commit (Spec §4.3.2)
 * ========================================================================= */

static bool cleanup_stale_state_tmps(int di_fd) {
    int scan_fd = di_openat(di_fd, ".", O_RDONLY | O_DIRECTORY | O_NOFOLLOW | O_CLOEXEC, 0);
    if (scan_fd < 0) {
        return false;
    }
    DIR *dir = fdopendir(scan_fd);
    if (!dir) {
        (void)di_close(scan_fd);
        return false;
    }
    bool ok = true;
    struct dirent *ent;
    for (;;) {
        errno = 0;
        ent = readdir(dir);
        if (ent == NULL) {
            if (errno != 0) {
                ok = false;
            }
            break;
        }
        if (strncmp(ent->d_name, ".state.tmp.", 11) != 0) {
            continue;
        }
        struct stat tst;
        if (di_fstatat(di_fd, ent->d_name, &tst, AT_SYMLINK_NOFOLLOW) != 0) {
            if (errno != ENOENT) {
                ok = false;
            }
            continue;
        }
        if (S_ISREG(tst.st_mode)) {
            if (di_unlinkat(di_fd, ent->d_name, 0) != 0 && errno != ENOENT) {
                ok = false;
            }
        }
    }
    closedir(dir);
    return ok;
}

static bool write_all_fd(int fd, const char *buf, size_t len) {
    size_t done = 0;
    while (done < len) {
        ssize_t w = di_write(fd, buf + done, len - done);
        if (w <= 0) {
            return false;
        }
        done += (size_t)w;
    }
    return true;
}

static void format_hex16(const uint8_t raw[16], char out[33]) {
    static const char kHex[] = "0123456789abcdef";
    for (size_t i = 0; i < 16; i++) {
        out[i * 2] = kHex[(raw[i] >> 4) & 0x0fu];
        out[i * 2 + 1] = kHex[raw[i] & 0x0fu];
    }
    out[32] = '\0';
}

sheng_di_err_t sheng_di_commit_locked(
    sheng_di_verb_t verb,
    int arg,
    bool require_console_uid,
    uid_t client_uid,
    sheng_di_commit_result_t *out_res)
{
    memset(out_res, 0, sizeof(*out_res));
    out_res->err = SHENG_DI_ERR_EINTERNAL;

    /* Step 1: Verify /private -> var -> db -> unixnu -> dynamic-island and lock inode. */
    char priv_path[PATH_MAX];
    di_get_private_root(priv_path, sizeof(priv_path));

    static const struct {
        const char *comp;
        bool required;
    } kSteps[] = {
        { NULL, true },
        { "var", true },
        { "db", true },
        { "unixnu", false },
        { "dynamic-island", false }
    };

    int cur_fd = AT_FDCWD;
    for (size_t i = 0; i < sizeof(kSteps) / sizeof(kSteps[0]); i++) {
        const char *name = (i == 0) ? priv_path : kSteps[i].comp;
        int next_fd = -1;
        int step_err = 0;
        int rc = open_trusted_dir_step(cur_fd, name, kSteps[i].required, &next_fd, &step_err);
        if (cur_fd != AT_FDCWD) {
            (void)di_close(cur_fd);
        }
        if (rc == 0) {
            out_res->err = SHENG_DI_ERR_ENOTINSTALLED;
            return out_res->err;
        }
        if (rc == -1) {
            out_res->err = SHENG_DI_ERR_EUNTRUSTED_PATH;
            return out_res->err;
        }
        if (rc == -2) {
            out_res->err = (step_err == EACCES || step_err == EPERM)
                ? SHENG_DI_ERR_EUNTRUSTED_PATH
                : SHENG_DI_ERR_EIO_PRECOMMIT;
            return out_res->err;
        }
        cur_fd = next_fd;
    }
    int di_fd = cur_fd;
    struct stat di_st;
    if (di_fstat(di_fd, &di_st) != 0) {
        (void)di_close(di_fd);
        out_res->err = SHENG_DI_ERR_EIO_PRECOMMIT;
        return out_res->err;
    }

    struct stat pre_lock_st;
    if (di_fstatat(di_fd, "lock", &pre_lock_st, AT_SYMLINK_NOFOLLOW) != 0) {
        int err = errno;
        (void)di_close(di_fd);
        out_res->err = (err == ENOENT) ? SHENG_DI_ERR_ENOTINSTALLED : SHENG_DI_ERR_EIO_PRECOMMIT;
        return out_res->err;
    }
    if (!S_ISREG(pre_lock_st.st_mode) ||
        !di_expected_owner(&pre_lock_st) ||
        ((pre_lock_st.st_mode & 07777u) != 0600u) ||
        pre_lock_st.st_nlink != 1) {
        (void)di_close(di_fd);
        out_res->err = SHENG_DI_ERR_ENOTINSTALLED;
        return out_res->err;
    }

    int lock_fd = di_openat(di_fd, "lock", O_RDONLY | O_NOFOLLOW | O_NONBLOCK | O_CLOEXEC, 0);
    if (lock_fd < 0) {
        int err = errno;
        (void)di_close(di_fd);
        out_res->err = (err == ENOENT || err == ELOOP) ? SHENG_DI_ERR_ENOTINSTALLED : SHENG_DI_ERR_EIO_PRECOMMIT;
        return out_res->err;
    }

    if (di_flock(lock_fd, LOCK_EX) != 0) {
        (void)di_close(lock_fd);
        (void)di_close(di_fd);
        out_res->err = SHENG_DI_ERR_EIO_PRECOMMIT;
        return out_res->err;
    }

    struct stat held_st, cur_st;
    if (di_fstat(lock_fd, &held_st) != 0 ||
        di_fstatat(di_fd, "lock", &cur_st, AT_SYMLINK_NOFOLLOW) != 0 ||
        !S_ISREG(held_st.st_mode) ||
        !di_expected_owner(&held_st) ||
        ((held_st.st_mode & 07777u) != 0600u) ||
        held_st.st_nlink != 1 ||
        held_st.st_dev != cur_st.st_dev ||
        held_st.st_ino != cur_st.st_ino) {
        (void)di_close(lock_fd);
        (void)di_close(di_fd);
        out_res->err = SHENG_DI_ERR_ENOTINSTALLED;
        return out_res->err;
    }

    /* Step 2: Fast console pre-check under lock, stale tmp cleanup, authoritative status re-read. */
    if (require_console_uid && !check_console_owner(client_uid)) {
        (void)di_close(lock_fd);
        (void)di_close(di_fd);
        out_res->err = SHENG_DI_ERR_EPERM_NOT_CONSOLE;
        return out_res->err;
    }

    if (!cleanup_stale_state_tmps(di_fd)) {
        (void)di_close(lock_fd);
        (void)di_close(di_fd);
        out_res->err = SHENG_DI_ERR_EIO_PRECOMMIT;
        return out_res->err;
    }

    sheng_di_status_t st;
    memset(&st, 0, sizeof(st));
    st.raw_sysctl = -1;
    st.boot_applied = -1;
    st.desired_next_boot = -1;
    read_kernel_health(&st);
    read_ioreg_status(&st);
    read_persisted_leaf_in_dir(di_fd, &st);
    sheng_di_finalize_status(&st);

    /* Step 3: 6-level total-order eligibility & CAS check under lock. */
    sheng_di_err_t elig = sheng_di_check_write_eligibility(verb, arg, true, &st);
    if (elig != SHENG_DI_ERR_OK) {
        (void)di_close(lock_fd);
        (void)di_close(di_fd);
        out_res->err = elig;
        return out_res->err;
    }

    bool skip_dir_sync = false;
    bool dir_sync_warn = false;
    int committed_val = -1;

    if (verb == SHENG_DI_VERB_SET || verb == SHENG_DI_VERB_TOGGLE || verb == SHENG_DI_VERB_STAGE) {
        int new_val = (verb == SHENG_DI_VERB_TOGGLE) ? (1 - arg) : arg;
        committed_val = new_val;
        if (new_val != 0 && new_val != 1) {
            (void)di_close(lock_fd);
            (void)di_close(di_fd);
            out_res->err = SHENG_DI_ERR_EPROTO;
            return out_res->err;
        }

        /* Step 4: Exclusive random tmp file creation with single-owner tmp_fd tracking. */
        int tmp_fd = -1;
        bool tmp_created = false;
        char tmp_name[64];
        memset(tmp_name, 0, sizeof(tmp_name));

        for (int attempt = 0; attempt < 8; attempt++) {
            uint8_t rnd[16];
            char hex[33];
            arc4random_buf(rnd, sizeof(rnd));
            format_hex16(rnd, hex);
            snprintf(tmp_name, sizeof(tmp_name), ".state.tmp.%s", hex);
            tmp_fd = di_openat(di_fd, tmp_name, O_WRONLY | O_CREAT | O_EXCL | O_NOFOLLOW | O_CLOEXEC, 0600);
            if (tmp_fd >= 0) {
                tmp_created = true;
                break;
            }
            if (errno != EEXIST) {
                break;
            }
        }
        if (tmp_fd < 0) {
            (void)di_close(lock_fd);
            (void)di_close(di_fd);
            out_res->err = SHENG_DI_ERR_EIO_PRECOMMIT;
            return out_res->err;
        }

        bool prep_ok = true;
#ifdef SHENG_DI_USERLAND_TEST
        if (!(g_test_ops && g_test_ops->relax_owner_check)) {
            if (fchown(tmp_fd, 0, 0) != 0) prep_ok = false;
        }
#else
        if (fchown(tmp_fd, 0, 0) != 0) prep_ok = false;
#endif
        if (prep_ok && fchmod(tmp_fd, 0644) != 0) {
            prep_ok = false;
        }
        if (prep_ok && ((di_st.st_mode & 0005u) != 0005u)) {
            if (fchmod(di_fd, 0755) != 0) {
                prep_ok = false;
            }
        }

        /* Step 5: Write payload, fsync(tmp_fd), and single-close immediately setting tmp_fd = -1. */
        char payload[2] = { new_val ? '1' : '0', '\n' };
        if (prep_ok && !write_all_fd(tmp_fd, payload, sizeof(payload))) {
            prep_ok = false;
        }
        if (prep_ok && di_fsync(tmp_fd) != 0) {
            prep_ok = false;
        }

        if (prep_ok) {
            int fd_to_close = tmp_fd;
            tmp_fd = -1;
            int close_rc = di_close(fd_to_close);
            if (close_rc != 0) {
                prep_ok = false;
            }
        }

        if (!prep_ok) {
            if (tmp_fd >= 0) {
                int fd_to_close = tmp_fd;
                tmp_fd = -1;
                (void)di_close(fd_to_close);
            }
            if (tmp_created) {
                (void)di_unlinkat(di_fd, tmp_name, 0);
            }
            (void)di_close(lock_fd);
            (void)di_close(di_fd);
            out_res->err = SHENG_DI_ERR_EIO_PRECOMMIT;
            return out_res->err;
        }

#ifdef SHENG_DI_USERLAND_TEST
        if (g_test_ops && g_test_ops->post_fsync_tmp_hook) {
            g_test_ops->post_fsync_tmp_hook();
        }
#endif

        /* Step 6: Final authoritative /dev/console re-check AFTER fsync+close and RIGHT BEFORE renameat! */
        if (require_console_uid && !check_console_owner(client_uid)) {
            (void)di_unlinkat(di_fd, tmp_name, 0);
            (void)di_close(lock_fd);
            (void)di_close(di_fd);
            out_res->err = SHENG_DI_ERR_EPERM_NOT_CONSOLE;
            return out_res->err;
        }

        if (di_renameat(di_fd, tmp_name, di_fd, "state") != 0) {
            int rerr = errno;
            (void)di_unlinkat(di_fd, tmp_name, 0);
            (void)di_close(lock_fd);
            (void)di_close(di_fd);
            out_res->err = (rerr == EISDIR) ? SHENG_DI_ERR_EUNTRUSTED_PATH : SHENG_DI_ERR_EIO_PRECOMMIT;
            return out_res->err;
        }
    } else {
        /* SHENG_DI_VERB_RESET: Step 6 final console check right before unlinkat */
        if (require_console_uid && !check_console_owner(client_uid)) {
            (void)di_close(lock_fd);
            (void)di_close(di_fd);
            out_res->err = SHENG_DI_ERR_EPERM_NOT_CONSOLE;
            return out_res->err;
        }
        if (di_unlinkat(di_fd, "state", 0) != 0) {
            int uerr = errno;
            if (uerr == ENOENT) {
                skip_dir_sync = true;
            } else {
                bool is_dir_err = (uerr == EISDIR);
                if (!is_dir_err && uerr == EPERM) {
                    struct stat dst;
                    if (di_fstatat(di_fd, "state", &dst, AT_SYMLINK_NOFOLLOW) == 0 && S_ISDIR(dst.st_mode)) {
                        is_dir_err = true;
                    }
                }
                (void)di_close(lock_fd);
                (void)di_close(di_fd);
                out_res->err = is_dir_err ? SHENG_DI_ERR_EUNTRUSTED_PATH : SHENG_DI_ERR_EIO_PRECOMMIT;
                return out_res->err;
            }
        }
    }

    /* Step 7: Directory sync classification (dir_sync=ok|warn) */
    if (!skip_dir_sync) {
        if (di_fsync(di_fd) != 0) {
            int ferr = errno;
            os_log_error(di_log(), "fsync(dynamic-island dir) failed after commit: errno=%d", ferr);
            dir_sync_warn = true;
        }
    }

    /* Step 8: Summarize post-commit state under lock, then release lock. */
    sheng_di_status_t post;
    memset(&post, 0, sizeof(post));
    post.raw_sysctl = -1;
    post.boot_applied = -1;
    post.desired_next_boot = -1;
    read_kernel_health(&post);
    read_ioreg_status(&post);
    read_persisted_leaf_in_dir(di_fd, &post);
    sheng_di_finalize_status(&post);

    (void)di_close(lock_fd);
    (void)di_close(di_fd);

    out_res->err = SHENG_DI_ERR_OK;
    if (post.persisted_status == SHENG_DI_PS_ON) {
        snprintf(out_res->persisted, sizeof(out_res->persisted), "1");
        out_res->desired = 1;
    } else if (post.persisted_status == SHENG_DI_PS_OFF) {
        snprintf(out_res->persisted, sizeof(out_res->persisted), "0");
        out_res->desired = 0;
    } else if (post.persisted_status == SHENG_DI_PS_DEFAULT) {
        snprintf(out_res->persisted, sizeof(out_res->persisted), "default");
        out_res->desired = 1;
    } else if (committed_val == 0 || committed_val == 1) {
        snprintf(out_res->persisted, sizeof(out_res->persisted), "%d", committed_val);
        out_res->desired = committed_val;
    } else {
        snprintf(out_res->persisted, sizeof(out_res->persisted), "default");
        out_res->desired = 1;
    }
    out_res->boot_applied = post.boot_applied;
    out_res->pending_reboot = post.pending_reboot;
    out_res->dir_sync_warn = dir_sync_warn;
    return SHENG_DI_ERR_OK;
}

/* =========================================================================
 * Server Single-Connection Handler (Daemon & Host Tests, M11 strict deadline)
 * ========================================================================= */

static void write_response_best_effort(int client_fd, const char *buf, size_t len) {
    uint64_t deadline = sheng_di_monotonic_ms() + 2000ull;
    size_t sent = 0;
    while (sent < len) {
        if (sheng_di_monotonic_ms() >= deadline) {
            return;
        }
        ssize_t w = di_write_deadline(client_fd, buf + sent, len - sent, deadline);
        if (w > 0) {
            sent += (size_t)w;
            continue;
        }
        if (w < 0 && (errno == EAGAIN || errno == EWOULDBLOCK)) {
            int prc = di_poll_deadline(client_fd, POLLOUT, deadline);
            if (prc <= 0) {
                return;
            }
            continue;
        }
        return;
    }
}

void sheng_di_handle_client_fd(int client_fd) {
    int one = 1;
    if (di_setsockopt(client_fd, SOL_SOCKET, SO_NOSIGPIPE, &one, (socklen_t)sizeof(one)) != 0) {
        return;
    }

    uint64_t timeout_ms = 2000ull;
#ifdef SHENG_DI_USERLAND_TEST
    if (g_test_ops && g_test_ops->server_read_timeout_ms > 0) {
        timeout_ms = g_test_ops->server_read_timeout_ms;
    }
#endif

    char req_buf[SHENG_DI_REQ_MAX + 1];
    size_t total = 0;
    uint64_t deadline = sheng_di_monotonic_ms() + timeout_ms;
    bool got_eof = false;
    bool proto_err = false;

    while (true) {
        if (sheng_di_monotonic_ms() >= deadline) {
            proto_err = true;
            break;
        }
        if (total > SHENG_DI_REQ_MAX) {
            proto_err = true;
            break;
        }
        ssize_t r = di_read_deadline(client_fd, req_buf + total, sizeof(req_buf) - total, deadline);
        if (r > 0) {
            total += (size_t)r;
            if (total > SHENG_DI_REQ_MAX) {
                proto_err = true;
                break;
            }
            if (sheng_di_monotonic_ms() >= deadline) {
                proto_err = true;
                break;
            }
            continue;
        }
        if (r == 0) {
            if (sheng_di_monotonic_ms() >= deadline) {
                proto_err = true;
            } else {
                got_eof = true;
            }
            break;
        }
        if (errno == EAGAIN || errno == EWOULDBLOCK) {
            int prc = di_poll_deadline(client_fd, POLLIN, deadline);
            if (prc <= 0) {
                proto_err = true;
                break;
            }
            continue;
        }
        proto_err = true;
        break;
    }

    char resp_buf[SHENG_DI_RESP_MAX + 1];
    size_t resp_len = 0;

    sheng_di_request_t req;
    if (proto_err || !got_eof || !sheng_di_parse_request_frame(req_buf, total, &req)) {
        if (sheng_di_format_err_response(SHENG_DI_ERR_EPROTO, resp_buf, sizeof(resp_buf), &resp_len)) {
            write_response_best_effort(client_fd, resp_buf, resp_len);
        }
        return;
    }

    uid_t client_uid = (uid_t)-1;
    sheng_di_err_t auth_err = sheng_di_authorize_peer(client_fd, &client_uid);
    if (auth_err != SHENG_DI_ERR_OK) {
        if (sheng_di_format_err_response(auth_err, resp_buf, sizeof(resp_buf), &resp_len)) {
            write_response_best_effort(client_fd, resp_buf, resp_len);
        }
        return;
    }

    sheng_di_commit_result_t res;
    sheng_di_err_t cerr = sheng_di_commit_locked(
        req.verb, req.arg, (client_uid != 0), client_uid, &res);

    if (cerr == SHENG_DI_ERR_OK) {
        if (sheng_di_format_ok_response(&res, resp_buf, sizeof(resp_buf), &resp_len)) {
            write_response_best_effort(client_fd, resp_buf, resp_len);
        }
    } else {
        if (sheng_di_format_err_response(cerr, resp_buf, sizeof(resp_buf), &resp_len)) {
            write_response_best_effort(client_fd, resp_buf, resp_len);
        }
    }
}

/* =========================================================================
 * Client Socket Transaction (SO_NOSIGPIPE=1, SHUT_WR, M11 strict deadline)
 * ========================================================================= */

static sheng_di_err_t verify_client_socket_hierarchy(void) {
#ifdef SHENG_DI_USERLAND_TEST
    if (g_test_ops && g_test_ops->sock_path_override) {
        struct stat sst;
        if (di_lstat(g_test_ops->sock_path_override, &sst) != 0) {
            return (errno == ENOENT) ? SHENG_DI_ERR_ENOTINSTALLED : SHENG_DI_ERR_EIO_PRECOMMIT;
        }
        if (!di_sock_trusted(&sst)) {
            return SHENG_DI_ERR_EUNTRUSTED_PATH;
        }
        return SHENG_DI_ERR_OK;
    }
#endif
    char priv_path[PATH_MAX];
    di_get_private_root(priv_path, sizeof(priv_path));

    static const struct {
        const char *comp;
        bool required;
    } kSteps[] = {
        { NULL, true },
        { "var", true },
        { "db", true },
        { "unixnu", false },
        { "dynamic-island", false },
        { "sock", false }
    };

    int cur_fd = AT_FDCWD;
    for (size_t i = 0; i < sizeof(kSteps) / sizeof(kSteps[0]); i++) {
        const char *name = (i == 0) ? priv_path : kSteps[i].comp;
        int next_fd = -1;
        int step_err = 0;
        int rc = open_trusted_dir_step(cur_fd, name, kSteps[i].required, &next_fd, &step_err);
        if (cur_fd != AT_FDCWD) {
            (void)di_close(cur_fd);
        }
        if (rc == 0) {
            return SHENG_DI_ERR_ENOTINSTALLED;
        }
        if (rc == -1) {
            return SHENG_DI_ERR_EUNTRUSTED_PATH;
        }
        if (rc == -2) {
            return (step_err == EACCES || step_err == EPERM)
                ? SHENG_DI_ERR_EUNTRUSTED_PATH
                : SHENG_DI_ERR_EIO_PRECOMMIT;
        }
        cur_fd = next_fd;
    }

    struct stat sst;
    if (di_fstatat(cur_fd, "control.sock", &sst, AT_SYMLINK_NOFOLLOW) != 0) {
        int err = errno;
        (void)di_close(cur_fd);
        return (err == ENOENT) ? SHENG_DI_ERR_ENOTINSTALLED : SHENG_DI_ERR_EIO_PRECOMMIT;
    }
    (void)di_close(cur_fd);

    if (!di_sock_trusted(&sst)) {
        return SHENG_DI_ERR_EUNTRUSTED_PATH;
    }
    return SHENG_DI_ERR_OK;
}

sheng_di_err_t sheng_di_client_request(
    const sheng_di_request_t *req,
    sheng_di_commit_result_t *out_res)
{
    memset(out_res, 0, sizeof(*out_res));

    char req_buf[SHENG_DI_REQ_MAX + 1];
    size_t req_len = 0;
    if (!sheng_di_format_request_frame(req, req_buf, sizeof(req_buf), &req_len)) {
        out_res->err = SHENG_DI_ERR_EPROTO;
        return out_res->err;
    }

    sheng_di_err_t verr = verify_client_socket_hierarchy();
    if (verr != SHENG_DI_ERR_OK) {
        out_res->err = verr;
        return out_res->err;
    }

    char sock_path[PATH_MAX];
    di_get_sock_path(sock_path, sizeof(sock_path));

    struct sockaddr_un addr;
    memset(&addr, 0, sizeof(addr));
    addr.sun_family = AF_UNIX;
    if (strlen(sock_path) >= sizeof(addr.sun_path)) {
        out_res->err = SHENG_DI_ERR_EIO_PRECOMMIT;
        return out_res->err;
    }
    memcpy(addr.sun_path, sock_path, strlen(sock_path) + 1);

    int fd = socket(AF_UNIX, SOCK_STREAM, 0);
    if (fd < 0) {
        out_res->err = SHENG_DI_ERR_EIO_PRECOMMIT;
        return out_res->err;
    }

    int one = 1;
    if (di_setsockopt(fd, SOL_SOCKET, SO_NOSIGPIPE, &one, (socklen_t)sizeof(one)) != 0) {
        (void)di_close(fd);
        out_res->err = SHENG_DI_ERR_EIO_PRECOMMIT;
        return out_res->err;
    }

    int flags = fcntl(fd, F_GETFL, 0);
    if (flags < 0 || fcntl(fd, F_SETFL, flags | O_NONBLOCK) != 0 || fcntl(fd, F_SETFD, FD_CLOEXEC) != 0) {
        (void)di_close(fd);
        out_res->err = SHENG_DI_ERR_EIO_PRECOMMIT;
        return out_res->err;
    }

    uint64_t conn_deadline = sheng_di_monotonic_ms() + 2000ull;
    int crc = -1;
    for (int i = 0; i < SHENG_DI_EINTR_MAX_RETRIES; i++) {
        if (sheng_di_monotonic_ms() >= conn_deadline) {
            errno = ETIMEDOUT;
            crc = -1;
            break;
        }
        crc = connect(fd, (struct sockaddr *)&addr, (socklen_t)sizeof(addr));
        if (crc == 0 || errno != EINTR) {
            break;
        }
    }
    if (crc != 0) {
        if (errno == EINPROGRESS || errno == EAGAIN) {
            int prc = di_poll_deadline(fd, POLLOUT, conn_deadline);
            if (prc <= 0) {
                (void)di_close(fd);
                out_res->err = SHENG_DI_ERR_EDAEMON_UNAVAILABLE;
                return out_res->err;
            }
            int so_err = 0;
            socklen_t so_len = (socklen_t)sizeof(so_err);
            if (getsockopt(fd, SOL_SOCKET, SO_ERROR, &so_err, &so_len) != 0 || so_err != 0) {
                (void)di_close(fd);
                out_res->err = SHENG_DI_ERR_EDAEMON_UNAVAILABLE;
                return out_res->err;
            }
        } else {
            (void)di_close(fd);
            out_res->err = SHENG_DI_ERR_EDAEMON_UNAVAILABLE;
            return out_res->err;
        }
    }

    struct xucred cred;
    memset(&cred, 0, sizeof(cred));
    socklen_t cred_len = (socklen_t)sizeof(cred);
    uid_t expected_srv_uid = 0;
#ifdef SHENG_DI_USERLAND_TEST
    if (g_test_ops && g_test_ops->relax_owner_check) {
        expected_srv_uid = g_test_ops->expected_uid;
    }
#endif
    if (get_peercred(fd, &cred, &cred_len) != 0 ||
        cred_len != (socklen_t)sizeof(struct xucred) ||
        cred.cr_version != XUCRED_VERSION ||
        cred.cr_uid != expected_srv_uid) {
        (void)di_close(fd);
        out_res->err = SHENG_DI_ERR_EUNTRUSTED_PATH;
        return out_res->err;
    }

    /* Write full request frame under strict absolute deadline (M8 + M11). */
    uint64_t write_deadline = sheng_di_monotonic_ms() + 2000ull;
    size_t bytes_written = 0;
    while (bytes_written < req_len) {
        if (sheng_di_monotonic_ms() >= write_deadline) {
            (void)di_close(fd);
            out_res->err = SHENG_DI_ERR_EIO_PRECOMMIT;
            return out_res->err;
        }
        ssize_t w = di_write_deadline(fd, req_buf + bytes_written, req_len - bytes_written, write_deadline);
        if (w > 0) {
            bytes_written += (size_t)w;
            continue;
        }
        if (w < 0 && (errno == EAGAIN || errno == EWOULDBLOCK)) {
            int prc = di_poll_deadline(fd, POLLOUT, write_deadline);
            if (prc <= 0) {
                (void)di_close(fd);
                out_res->err = SHENG_DI_ERR_EIO_PRECOMMIT;
                return out_res->err;
            }
            continue;
        }
        (void)di_close(fd);
        out_res->err = SHENG_DI_ERR_EIO_PRECOMMIT;
        return out_res->err;
    }

    /* Full request line (bytes_written == req_len) sent -> all subsequent errors are OUTCOME_UNKNOWN! */
    if (shutdown(fd, SHUT_WR) != 0) {
        (void)di_close(fd);
        out_res->err = SHENG_DI_ERR_OUTCOME_UNKNOWN;
        return out_res->err;
    }

    uint64_t read_timeout_ms = 5000ull;
#ifdef SHENG_DI_USERLAND_TEST
    if (g_test_ops && g_test_ops->client_read_timeout_ms > 0) {
        read_timeout_ms = g_test_ops->client_read_timeout_ms;
    }
#endif

    char resp_buf[SHENG_DI_RESP_MAX + 1];
    size_t resp_len = 0;
    uint64_t read_deadline = sheng_di_monotonic_ms() + read_timeout_ms;
    while (true) {
        if (sheng_di_monotonic_ms() >= read_deadline) {
            (void)di_close(fd);
            out_res->err = SHENG_DI_ERR_OUTCOME_UNKNOWN;
            return out_res->err;
        }
        if (resp_len > SHENG_DI_RESP_MAX) {
            (void)di_close(fd);
            out_res->err = SHENG_DI_ERR_OUTCOME_UNKNOWN;
            return out_res->err;
        }
        ssize_t r = di_read_deadline(fd, resp_buf + resp_len, sizeof(resp_buf) - resp_len, read_deadline);
        if (r > 0) {
            resp_len += (size_t)r;
            if (resp_len > SHENG_DI_RESP_MAX || sheng_di_monotonic_ms() >= read_deadline) {
                (void)di_close(fd);
                out_res->err = SHENG_DI_ERR_OUTCOME_UNKNOWN;
                return out_res->err;
            }
            continue;
        }
        if (r == 0) {
            if (sheng_di_monotonic_ms() >= read_deadline) {
                (void)di_close(fd);
                out_res->err = SHENG_DI_ERR_OUTCOME_UNKNOWN;
                return out_res->err;
            }
            break;
        }
        if (errno == EAGAIN || errno == EWOULDBLOCK) {
            int prc = di_poll_deadline(fd, POLLIN, read_deadline);
            if (prc <= 0) {
                (void)di_close(fd);
                out_res->err = SHENG_DI_ERR_OUTCOME_UNKNOWN;
                return out_res->err;
            }
            continue;
        }
        (void)di_close(fd);
        out_res->err = SHENG_DI_ERR_OUTCOME_UNKNOWN;
        return out_res->err;
    }
    (void)di_close(fd);

    if (!sheng_di_parse_response_frame(resp_buf, resp_len, out_res)) {
        out_res->err = SHENG_DI_ERR_OUTCOME_UNKNOWN;
        return out_res->err;
    }
    return out_res->err;
}

/* =========================================================================
 * Native MobileGestalt Verification (--verify-gestalt, Spec §3.2)
 * ========================================================================= */

typedef CFTypeRef (*MGCopyAnswerFn)(CFStringRef question, CFDictionaryRef options);

int sheng_di_verify_gestalt(void) {
    sheng_di_status_t st;
    sheng_di_read_status(&st);

    void *handle = dlopen("/usr/lib/libMobileGestalt.dylib", RTLD_LAZY | RTLD_LOCAL);
    if (!handle) {
        fprintf(stderr, "error: dlopen(/usr/lib/libMobileGestalt.dylib) failed: %s\n", dlerror());
        return SHENG_DI_EXIT_ERR;
    }
    MGCopyAnswerFn mgCopy = (MGCopyAnswerFn)dlsym(handle, "MGCopyAnswer");
    if (!mgCopy) {
        fprintf(stderr, "error: dlsym(MGCopyAnswer) failed: %s\n", dlerror());
        dlclose(handle);
        return SHENG_DI_EXIT_ERR;
    }

    CFTypeRef occ = mgCopy(CFSTR("HasPartiallyOccludedDisplay"), NULL);
    CFTypeRef traits = mgCopy(CFSTR("oPeik/9e8lQWMszEjbPzng"), NULL);

    int rc = SHENG_DI_EXIT_ERR;
    if (occ == NULL || CFGetTypeID(occ) != CFBooleanGetTypeID()) {
        fprintf(stderr, "error: HasPartiallyOccludedDisplay returned NULL or non-CFBoolean\n");
        goto cleanup;
    }
    if (traits == NULL || CFGetTypeID(traits) != CFDictionaryGetTypeID()) {
        fprintf(stderr, "error: ArtworkTraits returned NULL or non-CFDictionary\n");
        goto cleanup;
    }

    bool occ_val = (occ == kCFBooleanTrue);
    if (occ != kCFBooleanTrue && occ != kCFBooleanFalse) {
        fprintf(stderr, "error: HasPartiallyOccludedDisplay not kCFBooleanTrue/kCFBooleanFalse\n");
        goto cleanup;
    }

    CFTypeRef sub = CFDictionaryGetValue((CFDictionaryRef)traits, CFSTR("ArtworkDeviceSubType"));
    bool has_sub = false;
    uint32_t sub_u32 = 0;
    if (sub != NULL) {
        if (CFGetTypeID(sub) != CFNumberGetTypeID()) {
            fprintf(stderr, "error: ArtworkDeviceSubType is not CFNumber\n");
            goto cleanup;
        }
        int32_t sub_s32 = 0;
        if (!CFNumberGetValue((CFNumberRef)sub, kCFNumberSInt32Type, &sub_s32)) {
            fprintf(stderr, "error: CFNumberGetValue(kCFNumberSInt32Type) failed\n");
            goto cleanup;
        }
        has_sub = true;
        sub_u32 = (uint32_t)sub_s32;
    }

    printf("gestalt_has_partially_occluded=%s\n", occ_val ? "true" : "false");
    if (has_sub) {
        printf("gestalt_artwork_device_subtype=%u\n", sub_u32);
    } else {
        printf("gestalt_artwork_device_subtype=absent\n");
    }
    printf("ioreg_status=%s\n", sheng_di_reg_status_str(st.reg_status));

    if (st.reg_status != SHENG_DI_REG_OK) {
        fprintf(stderr, "error: independent IORegistry check failed (%s)\n",
                sheng_di_reg_status_str(st.reg_status));
        goto cleanup;
    }

    if (st.kernel_health == SHENG_DI_KH_READY) {
        if (st.boot_applied == 1) {
            uint32_t expected_sub = st.diag.has_orig_subtype ? st.diag.orig_subtype : st.reg_subtype;
            if (occ == kCFBooleanTrue && has_sub && sub_u32 == expected_sub &&
                st.reg_has_subtype && st.reg_has_occluded) {
                rc = SHENG_DI_EXIT_OK;
            } else {
                fprintf(stderr, "error: MobileGestalt mismatch for ON mode (occ=%d has_sub=%d sub=%u expected=%u)\n",
                        occ_val ? 1 : 0, has_sub ? 1 : 0, sub_u32, expected_sub);
            }
        } else {
            if (occ == kCFBooleanFalse && !has_sub && !st.reg_has_subtype && !st.reg_has_occluded) {
                rc = SHENG_DI_EXIT_OK;
            } else {
                fprintf(stderr, "error: MobileGestalt mismatch for OFF mode (occ=%d has_sub=%d reg_sub=%d reg_occ=%d)\n",
                        occ_val ? 1 : 0, has_sub ? 1 : 0, st.reg_has_subtype ? 1 : 0, st.reg_has_occluded ? 1 : 0);
            }
        }
    } else {
        bool expected_occ = st.reg_has_occluded;
        bool ok = (occ_val == expected_occ) &&
                  (has_sub == st.reg_has_subtype) &&
                  (!has_sub || sub_u32 == st.reg_subtype);
        if (ok) {
            rc = SHENG_DI_EXIT_OK;
        } else {
            fprintf(stderr, "error: MobileGestalt disagrees with live IORegistry\n");
        }
    }

cleanup:
    if (occ != NULL) {
        CFRelease(occ);
    }
    if (traits != NULL) {
        CFRelease(traits);
    }
    dlclose(handle);
    return rc;
}

/* =========================================================================
 * Native Privileged Helpers (--internal-*)
 * ========================================================================= */

static bool is_safe_single_name(const char *name) {
    if (!name || name[0] == '\0') return false;
    if (strcmp(name, ".") == 0 || strcmp(name, "..") == 0) return false;
    return strchr(name, '/') == NULL;
}

/* Keep every edge from / pinned until the leaf checks and reverse walk have finished.
 * At most PATH_MAX/2 single-character components can fit in a canonical absolute path. */
typedef struct {
    char path[PATH_MAX];
    char *name[PATH_MAX / 2 + 1];
    int fd[PATH_MAX / 2 + 1];
    size_t depth;
} canonical_walk_t;

static bool dir_entry_matches(int parent, const char *name, int fd) {
    struct stat held, entry;
    if (fd < 0)
        return di_fstatat(parent, name, &entry, AT_SYMLINK_NOFOLLOW) < 0 && errno == ENOENT;
    return di_fstat(fd, &held) == 0 && S_ISDIR(held.st_mode) &&
           di_fstatat(parent, name, &entry, AT_SYMLINK_NOFOLLOW) == 0 &&
           S_ISDIR(entry.st_mode) && same_inode(&entry, &held);
}

static bool canonical_walk_bound(const canonical_walk_t *walk) {
    for (size_t i = walk->depth; i > 0; --i) {
        if (!dir_entry_matches(walk->fd[i-1], walk->name[i], walk->fd[i])) return false;
    }
    return true;
}

static void close_canonical_walk(canonical_walk_t *walk) {
    for (size_t i = 0; i <= walk->depth; ++i)
        if (walk->fd[i] >= 0) (void)di_close(walk->fd[i]);
}

/* Returns a borrowed leaf. On failure the walk is already closed. */
static int begin_canonical_walk(const char *path, canonical_walk_t *walk) {
    if (!path || path[0] != '/' || !path[1] || strlcpy(walk->path, path, PATH_MAX) >= PATH_MAX) {
        errno = EINVAL;
        return -1;
    }
    /* Validate the entire spelling even if an early component is absent. */
    char *rest = walk->path + 1;
    size_t count = 0;
    while (rest) {
        char *name = strsep(&rest, "/");
        if (!is_safe_single_name(name) || strlen(name) > NAME_MAX) {
            errno = EINVAL;
            return -1;
        }
        walk->name[++count] = name;
    }
    walk->depth = 0;
    walk->fd[0] = di_open("/", O_RDONLY | O_DIRECTORY | O_CLOEXEC, 0);
    if (walk->fd[0] < 0) return -1;
    int err = EINVAL;
    while (walk->depth < count) {
        const char *name = walk->name[walk->depth + 1];
        int parent = walk->fd[walk->depth];
        struct stat st;
        if (di_fstatat(parent, name, &st, AT_SYMLINK_NOFOLLOW) != 0) {
            err = errno;
            if (err == ENOENT && (!dir_entry_matches(parent, name, -1) ||
                                  !canonical_walk_bound(walk))) err = ESTALE;
            goto fail;
        }
        if (!S_ISDIR(st.st_mode)) {
            err = S_ISLNK(st.st_mode) ? ELOOP : ENOTDIR;
            goto fail;
        }
        int next = di_openat(parent, name, O_RDONLY | O_DIRECTORY | O_NOFOLLOW | O_CLOEXEC, 0);
        if (next < 0) {
            err = errno;
            if (err == ENOENT) err = ESTALE;
            goto fail;
        }
        walk->fd[++walk->depth] = next;
        struct stat opened;
        if (di_fstat(next, &opened) != 0 || !same_inode(&opened, &st)) {
            err = ESTALE;
            goto fail;
        }
    }
    return walk->fd[walk->depth];
fail:
    close_canonical_walk(walk);
    errno = err;
    return -1;
}

static int open_canonical_dir_nofollow(const char *abs_path, int *out_errno) {
    canonical_walk_t walk;
    int fd = begin_canonical_walk(abs_path, &walk);
    int err = fd < 0 ? errno : 0;
    if (fd >= 0) {
        if (canonical_walk_bound(&walk)) {
            walk.fd[walk.depth] = -1;
        } else {
            err = ESTALE;
            fd = -1;
        }
        close_canonical_walk(&walk);
    }
    if (out_errno) *out_errno = err;
    if (err) errno = err;
    return fd;
}

/* m6 + R4-B3: Capture errno immediately after failed openat BEFORE closing prior descriptor,
 * and verify S_ISDIR + trusted ownership/permissions at every traversed directory when requested. */
static int open_rel_path_nofollow(
    int root_fd,
    const char *const *comps,
    size_t ncomps,
    int leaf_flags,
    bool require_trusted_dirs)
{
    int cur = root_fd;
    for (size_t i = 0; i < ncomps; i++) {
        bool is_last = (i + 1 == ncomps);
        bool expect_dir = !is_last || ((leaf_flags & O_DIRECTORY) != 0);
        struct stat pre_st;
        if (expect_dir) {
            if (di_fstatat(cur, comps[i], &pre_st, AT_SYMLINK_NOFOLLOW) != 0) {
                int err = errno;
                if (cur != root_fd) (void)di_close(cur);
                errno = err;
                return -1;
            }
            if (!S_ISDIR(pre_st.st_mode)) {
                int err = S_ISLNK(pre_st.st_mode) ? ELOOP : ENOTDIR;
                if (cur != root_fd) (void)di_close(cur);
                errno = err;
                return -1;
            }
            if (require_trusted_dirs && !di_perms_trusted(&pre_st)) {
                if (cur != root_fd) (void)di_close(cur);
                errno = EPERM;
                return -1;
            }
        }
        int flags = is_last ? (leaf_flags | O_NOFOLLOW | O_CLOEXEC)
                            : (O_RDONLY | O_DIRECTORY | O_NOFOLLOW | O_CLOEXEC);
        int next = di_openat(cur, comps[i], flags, 0);
        int open_err = errno;
        if (cur != root_fd) {
            (void)di_close(cur);
        }
        if (next < 0) {
            errno = open_err;
            return -1;
        }
        if (expect_dir) {
            struct stat post_st;
            if (di_fstat(next, &post_st) != 0 ||
                !S_ISDIR(post_st.st_mode) ||
                post_st.st_dev != pre_st.st_dev ||
                post_st.st_ino != pre_st.st_ino ||
                (require_trusted_dirs && !di_perms_trusted(&post_st))) {
                (void)di_close(next);
                errno = EPERM;
                return -1;
            }
        }
        cur = next;
    }
    return cur;
}

/* Returns: 1 = exact match, 0 = mismatch/untrusted/unreadable, -1 = Info.plist ENOENT */
static int inspect_plist_bundle_id_at(
    int bundle_fd,
    const char *const *comps,
    size_t ncomps,
    const char *expected_id)
{
    int pfd = open_rel_path_nofollow(bundle_fd, comps, ncomps, O_RDONLY | O_NONBLOCK, true);
    if (pfd < 0) {
        int err = errno;
        return (err == ENOENT) ? -1 : 0;
    }
    struct stat pst;
    if (di_fstat(pfd, &pst) != 0 ||
        !S_ISREG(pst.st_mode) ||
        !di_perms_trusted(&pst) ||
        pst.st_nlink != 1 ||
        pst.st_size <= 0 ||
        pst.st_size > 65536) {
        (void)di_close(pfd);
        return 0;
    }
    size_t sz = (size_t)pst.st_size;
    char *buf = malloc(sz + 1);
    if (!buf) {
        (void)di_close(pfd);
        return 0;
    }
    size_t got = 0;
    while (got < sz) {
        ssize_t r = di_read(pfd, buf + got, sz - got);
        if (r <= 0) break;
        got += (size_t)r;
    }
    (void)di_close(pfd);
    if (got != sz) {
        free(buf);
        return 0;
    }

    CFDataRef data = CFDataCreate(kCFAllocatorDefault, (const UInt8 *)buf, (CFIndex)sz);
    free(buf);
    if (!data) {
        return 0;
    }
    CFPropertyListRef plist = CFPropertyListCreateWithData(
        kCFAllocatorDefault, data, kCFPropertyListImmutable, NULL, NULL);
    CFRelease(data);
    if (!plist) {
        return 0;
    }
    int match = 0;
    if (CFGetTypeID(plist) == CFDictionaryGetTypeID()) {
        CFTypeRef bid = CFDictionaryGetValue((CFDictionaryRef)plist, CFSTR("CFBundleIdentifier"));
        CFStringRef exp = CFStringCreateWithCString(kCFAllocatorDefault, expected_id, kCFStringEncodingUTF8);
        if (exp != NULL) {
            if (bid != NULL && CFGetTypeID(bid) == CFStringGetTypeID()) {
                match = CFEqual(bid, exp) ? 1 : 0;
            }
            CFRelease(exp);
        }
    }
    CFRelease(plist);
    return match;
}

static int inspect_bundle_info_plist_id(int bundle_fd) {
    static const char *const kOuterPlistComps[] = { "Contents", "Info.plist" };
    return inspect_plist_bundle_id_at(bundle_fd, kOuterPlistComps, 2, SHENG_DI_BUNDLE_ID_OUTER);
}

static int inspect_bundle_inner_plist_id(int bundle_fd) {
    static const char *const kInnerPlistComps[] = {
        "Contents", "Helpers", "DynamicIslandMenuBar.app", "Contents", "Info.plist"
    };
    return inspect_plist_bundle_id_at(bundle_fd, kInnerPlistComps, 5, SHENG_DI_BUNDLE_ID_INNER);
}

/* R5-B2: Descriptor-relative executable metadata validator enforcing S_ISREG, di_perms_trusted,
 * st_nlink == 1, st_size > 0, and (for strict canonical bundles) executable permission bit. */
static bool inspect_bundle_exec_trust(
    int bundle_fd,
    const char *const *comps,
    size_t ncomps,
    bool allow_absent,
    bool require_exec_bit)
{
    if (ncomps == 0) {
        return false;
    }
    int parent_fd = bundle_fd;
    if (ncomps > 1) {
        parent_fd = open_rel_path_nofollow(bundle_fd, comps, ncomps - 1, O_RDONLY | O_DIRECTORY, true);
        if (parent_fd < 0) {
            return allow_absent && (errno == ENOENT);
        }
    }
    const char *leaf = comps[ncomps - 1];
    struct stat st;
    int rc = di_fstatat(parent_fd, leaf, &st, AT_SYMLINK_NOFOLLOW);
    int err = errno;
    if (parent_fd != bundle_fd) {
        (void)di_close(parent_fd);
    }
    if (rc != 0) {
        return allow_absent && (err == ENOENT);
    }
    if (!S_ISREG(st.st_mode) || !di_perms_trusted(&st) || st.st_nlink != 1 || st.st_size <= 0) {
        return false;
    }
    if (require_exec_bit && ((st.st_mode & 0111u) == 0u)) {
        return false;
    }
    return true;
}

typedef enum {
    BUNDLE_TRUST_STRICT_FULL = 0,
    BUNDLE_TRUST_RECOVERY
} bundle_trust_mode_t;

static bool verify_quarantine_id_marker(int qfd);
static bool verify_quarantine_sidecar(int apps_fd, const char *quar_name, dev_t expected_dev, ino_t expected_ino);

/* R5-B2: Single mandatory trust-validation routine for ALL canonical, displaced, swapped, quiesced,
 * and recovered managed bundles (outer + inner plists AND outer + inner executables). */
static bool verify_bundle_trust(
    int parent_fd,
    const char *bundle_name,
    int bfd,
    bundle_trust_mode_t mode,
    dev_t expected_dev,
    ino_t expected_ino)
{
    static const char *const kOuterExecComps[] = {
        "Contents", "MacOS", "DynamicIsland"
    };
    static const char *const kInnerExecComps[] = {
        "Contents", "Helpers", "DynamicIslandMenuBar.app", "Contents", "MacOS", "DynamicIslandMenuBar"
    };

    struct stat bst;
    if (di_fstat(bfd, &bst) != 0 ||
        !S_ISDIR(bst.st_mode) ||
        !di_perms_trusted(&bst) ||
        bst.st_dev != expected_dev ||
        bst.st_ino != expected_ino) {
        return false;
    }

    int outer_id = inspect_bundle_info_plist_id(bfd);
    int inner_id = inspect_bundle_inner_plist_id(bfd);

    if (mode == BUNDLE_TRUST_STRICT_FULL) {
        if (outer_id != 1 || inner_id != 1) {
            return false;
        }
        if (!inspect_bundle_exec_trust(bfd, kOuterExecComps, 3, false, true)) {
            return false;
        }
        if (!inspect_bundle_exec_trust(bfd, kInnerExecComps, 6, false, true)) {
            return false;
        }
        return true;
    }

    /* BUNDLE_TRUST_RECOVERY: reject any remaining conflicting/untrusted outer or inner plist or executable;
     * allow already-removed components (ENOENT) ONLY when a valid positive recovery identity exists! */
    if (outer_id == 0 || inner_id == 0) {
        return false;
    }
    bool has_positive_id = (outer_id == 1) ||
                           (parent_fd >= 0 && bundle_name != NULL &&
                            verify_quarantine_sidecar(parent_fd, bundle_name, expected_dev, expected_ino)) ||
                           verify_quarantine_id_marker(bfd);
    if (!has_positive_id) {
        return false;
    }
    if (!inspect_bundle_exec_trust(bfd, kOuterExecComps, 3, true, false)) {
        return false;
    }
    if (!inspect_bundle_exec_trust(bfd, kInnerExecComps, 6, true, false)) {
        return false;
    }
    return true;
}

/* R2 B1 + R3-M4 + R4-B3 + R5-B2: Mandatory full trust verification (outer + inner plists & executables,
 * ownership/perms, single-link) from one open descriptor, optionally enforcing (expected_dev, expected_ino). */
int sheng_di_internal_verify_bundle_id(
    const char *apps_dir,
    const char *bundle_name,
    bool has_expected_id,
    dev_t expected_dev,
    ino_t expected_ino,
    bool verify_full_layout)
{
    (void)verify_full_layout; /* R5-B2: Full bundle trust validation is unconditionally mandatory! */
    if (!apps_dir || !is_safe_single_name(bundle_name)) {
        return SHENG_DI_EXIT_ERR;
    }
    int open_err = 0;
    int apps_fd = open_canonical_dir_nofollow(apps_dir, &open_err);
    if (apps_fd < 0) {
        return SHENG_DI_EXIT_ERR;
    }
    struct stat ast;
    if (di_fstat(apps_fd, &ast) != 0 || !di_applications_dir_trusted(&ast)) {
        (void)di_close(apps_fd);
        return SHENG_DI_EXIT_ERR;
    }
    int bfd = di_openat(apps_fd, bundle_name, O_RDONLY | O_DIRECTORY | O_NOFOLLOW | O_CLOEXEC, 0);
    if (bfd < 0) {
        (void)di_close(apps_fd);
        return SHENG_DI_EXIT_ERR;
    }
    struct stat bst;
    if (di_fstat(bfd, &bst) != 0 || !S_ISDIR(bst.st_mode) || !di_perms_trusted(&bst)) {
        (void)di_close(bfd);
        (void)di_close(apps_fd);
        return SHENG_DI_EXIT_ERR;
    }
    if (has_expected_id && (bst.st_dev != expected_dev || bst.st_ino != expected_ino)) {
        (void)di_close(bfd);
        (void)di_close(apps_fd);
        fprintf(stderr, "error: bundle identity mismatch for %s/%s\n", apps_dir, bundle_name);
        return SHENG_DI_EXIT_ERR;
    }
    if (!verify_bundle_trust(apps_fd, bundle_name, bfd, BUNDLE_TRUST_STRICT_FULL, bst.st_dev, bst.st_ino)) {
        (void)di_close(bfd);
        (void)di_close(apps_fd);
        fprintf(stderr, "error: bundle trust/CFBundleIdentifier verification failed for %s/%s\n",
                apps_dir, bundle_name);
        return SHENG_DI_EXIT_ERR;
    }
    (void)di_close(bfd);
    (void)di_close(apps_fd);
    printf("parent_dev=%lld parent_ino=%llu bundle_dev=%lld bundle_ino=%llu\n",
           (long long)ast.st_dev, (unsigned long long)ast.st_ino,
           (long long)bst.st_dev, (unsigned long long)bst.st_ino);
    return SHENG_DI_EXIT_OK;
}

/* R5-M1 + R5-B2: Native descriptor-relative stage directory verifier eliminating fragile shell find/read parsing!
 * Verifies stage_dir is canonical 0:0:0700 non-symlink dir, enumerates ALL direct entries with strict errno=0
 * readdir checking, and enforces either 0 entries (fresh) or exactly 1 entry passing full bundle trust + (dev, ino). */
int sheng_di_internal_verify_stage_dir(
    const char *stage_dir,
    bool expect_displaced,
    const char *bundle_name,
    dev_t expected_dev,
    ino_t expected_ino)
{
    if (!stage_dir) {
        return SHENG_DI_EXIT_ERR;
    }
    if (expect_displaced && (!is_safe_single_name(bundle_name) || expected_ino == 0)) {
        return SHENG_DI_EXIT_ERR;
    }
    int open_err = 0;
    int sfd = open_canonical_dir_nofollow(stage_dir, &open_err);
    if (sfd < 0) {
        fprintf(stderr, "error: stage dir missing or unsafe: %s\n", stage_dir);
        return SHENG_DI_EXIT_ERR;
    }
    struct stat sst;
    if (di_fstat(sfd, &sst) != 0 ||
        !S_ISDIR(sst.st_mode) ||
        !di_expected_owner(&sst) ||
        (sst.st_mode & 07777u) != 0700u) {
        (void)di_close(sfd);
        fprintf(stderr, "error: stage dir ownership/mode mismatch: %s\n", stage_dir);
        return SHENG_DI_EXIT_ERR;
    }
    int scan_fd = di_openat(sfd, ".", O_RDONLY | O_DIRECTORY | O_NOFOLLOW | O_CLOEXEC, 0);
    if (scan_fd < 0) {
        (void)di_close(sfd);
        return SHENG_DI_EXIT_ERR;
    }
    DIR *dir = fdopendir(scan_fd);
    if (!dir) {
        (void)di_close(scan_fd);
        (void)di_close(sfd);
        return SHENG_DI_EXIT_ERR;
    }
    size_t count = 0;
    bool matched_expected = false;
    bool unexpected = false;
    bool scan_ok = true;
    for (;;) {
        errno = 0;
        struct dirent *ent = readdir(dir);
        if (ent == NULL) {
            if (errno != 0) scan_ok = false;
            break;
        }
        if (strcmp(ent->d_name, ".") == 0 || strcmp(ent->d_name, "..") == 0) {
            continue;
        }
        count++;
        if (expect_displaced && !matched_expected && strcmp(ent->d_name, bundle_name) == 0) {
            matched_expected = true;
        } else {
            unexpected = true;
        }
    }
    closedir(dir);
    if (!scan_ok) {
        (void)di_close(sfd);
        fprintf(stderr, "error: stage dir enumeration failed: %s\n", stage_dir);
        return SHENG_DI_EXIT_ERR;
    }
    if (!expect_displaced) {
        (void)di_close(sfd);
        if (count != 0) {
            fprintf(stderr, "error: expected empty stage dir %s after fresh install, found %zu entries\n",
                    stage_dir, count);
            return SHENG_DI_EXIT_ERR;
        }
        return SHENG_DI_EXIT_OK;
    }
    if (count != 1 || !matched_expected || unexpected) {
        (void)di_close(sfd);
        fprintf(stderr, "error: unexpected contents in stage dir %s after upgrade (count=%zu)\n",
                stage_dir, count);
        return SHENG_DI_EXIT_ERR;
    }
    int bfd = di_openat(sfd, bundle_name, O_RDONLY | O_DIRECTORY | O_NOFOLLOW | O_CLOEXEC, 0);
    if (bfd < 0) {
        (void)di_close(sfd);
        fprintf(stderr, "error: displaced bundle unreadable in stage dir %s\n", stage_dir);
        return SHENG_DI_EXIT_ERR;
    }
    bool ok = verify_bundle_trust(sfd, bundle_name, bfd, BUNDLE_TRUST_STRICT_FULL, expected_dev, expected_ino);
    (void)di_close(bfd);
    (void)di_close(sfd);
    if (!ok) {
        fprintf(stderr, "error: displaced bundle in %s failed full trust/identity verification\n", stage_dir);
        return SHENG_DI_EXIT_ERR;
    }
    return SHENG_DI_EXIT_OK;
}

/* Tri-state exit: 0 (swapped), 10 (untouched), 20 (post_swap_verify_failed).
 * B4: NEVER allow expected_dst_dir_ino == 0 to skip destination dir validation! */
int sheng_di_internal_atomic_swap(
    const char *mode,
    const char *src_dir,
    const char *src_name,
    const char *dst_dir,
    const char *dst_name,
    dev_t expected_dst_dir_dev,
    ino_t expected_dst_dir_ino,
    dev_t expected_src_dev,
    ino_t expected_src_ino,
    bool has_expected_dst,
    dev_t expected_dst_dev,
    ino_t expected_dst_ino)
{
    bool is_swap = false;
    if (mode && strcmp(mode, "swap") == 0) {
        is_swap = true;
    } else if (mode && strcmp(mode, "excl") == 0) {
        is_swap = false;
    } else {
        return SHENG_DI_SWAP_EXIT_UNTOUCHED;
    }

    if (!src_dir || !dst_dir || !is_safe_single_name(src_name) || !is_safe_single_name(dst_name)) {
        return SHENG_DI_SWAP_EXIT_UNTOUCHED;
    }
    if (expected_dst_dir_ino == 0 || expected_src_ino == 0) {
        return SHENG_DI_SWAP_EXIT_UNTOUCHED;
    }
    if (is_swap && (!has_expected_dst || expected_dst_ino == 0)) {
        return SHENG_DI_SWAP_EXIT_UNTOUCHED;
    }

    int s_err = 0, d_err = 0;
    int src_dfd = open_canonical_dir_nofollow(src_dir, &s_err);
    if (src_dfd < 0) {
        return SHENG_DI_SWAP_EXIT_UNTOUCHED;
    }
    int dst_dfd = open_canonical_dir_nofollow(dst_dir, &d_err);
    if (dst_dfd < 0) {
        (void)di_close(src_dfd);
        return SHENG_DI_SWAP_EXIT_UNTOUCHED;
    }

    struct stat sdir_st, ddir_st;
    if (di_fstat(src_dfd, &sdir_st) != 0 || di_fstat(dst_dfd, &ddir_st) != 0 ||
        !S_ISDIR(sdir_st.st_mode) || !S_ISDIR(ddir_st.st_mode) ||
        sdir_st.st_dev != ddir_st.st_dev ||
        ddir_st.st_dev != expected_dst_dir_dev ||
        ddir_st.st_ino != expected_dst_dir_ino) {
        (void)di_close(dst_dfd);
        (void)di_close(src_dfd);
        return SHENG_DI_SWAP_EXIT_UNTOUCHED;
    }

    struct stat src_st;
    if (di_fstatat(src_dfd, src_name, &src_st, AT_SYMLINK_NOFOLLOW) != 0 ||
        !S_ISDIR(src_st.st_mode) ||
        !di_perms_trusted(&src_st) ||
        src_st.st_dev != expected_src_dev || src_st.st_ino != expected_src_ino) {
        (void)di_close(dst_dfd);
        (void)di_close(src_dfd);
        return SHENG_DI_SWAP_EXIT_UNTOUCHED;
    }
    int src_bfd = di_openat(src_dfd, src_name, O_RDONLY | O_DIRECTORY | O_NOFOLLOW | O_CLOEXEC, 0);
    if (src_bfd < 0 || !verify_bundle_trust(src_dfd, src_name, src_bfd, BUNDLE_TRUST_STRICT_FULL, expected_src_dev, expected_src_ino)) {
        if (src_bfd >= 0) (void)di_close(src_bfd);
        (void)di_close(dst_dfd);
        (void)di_close(src_dfd);
        return SHENG_DI_SWAP_EXIT_UNTOUCHED;
    }
    (void)di_close(src_bfd);

    struct stat dst_st;
    if (is_swap) {
        if (di_fstatat(dst_dfd, dst_name, &dst_st, AT_SYMLINK_NOFOLLOW) != 0 ||
            !S_ISDIR(dst_st.st_mode) ||
            !di_perms_trusted(&dst_st) ||
            dst_st.st_dev != expected_dst_dev || dst_st.st_ino != expected_dst_ino) {
            (void)di_close(dst_dfd);
            (void)di_close(src_dfd);
            return SHENG_DI_SWAP_EXIT_UNTOUCHED;
        }
        int dst_bfd = di_openat(dst_dfd, dst_name, O_RDONLY | O_DIRECTORY | O_NOFOLLOW | O_CLOEXEC, 0);
        if (dst_bfd < 0 || !verify_bundle_trust(dst_dfd, dst_name, dst_bfd, BUNDLE_TRUST_STRICT_FULL, expected_dst_dev, expected_dst_ino)) {
            if (dst_bfd >= 0) (void)di_close(dst_bfd);
            (void)di_close(dst_dfd);
            (void)di_close(src_dfd);
            return SHENG_DI_SWAP_EXIT_UNTOUCHED;
        }
        (void)di_close(dst_bfd);
    } else {
        if (di_fstatat(dst_dfd, dst_name, &dst_st, AT_SYMLINK_NOFOLLOW) == 0 || errno != ENOENT) {
            (void)di_close(dst_dfd);
            (void)di_close(src_dfd);
            return SHENG_DI_SWAP_EXIT_UNTOUCHED;
        }
    }

    unsigned int flags = is_swap ? RENAME_SWAP : RENAME_EXCL;
    int rrc = renameatx_np(src_dfd, src_name, dst_dfd, dst_name, flags);
    if (rrc != 0) {
        struct stat post_src, post_dst;
        bool src_unchanged =
            (di_fstatat(src_dfd, src_name, &post_src, AT_SYMLINK_NOFOLLOW) == 0) &&
            (post_src.st_dev == expected_src_dev) && (post_src.st_ino == expected_src_ino);
        bool dst_unchanged = false;
        if (is_swap) {
            dst_unchanged =
                (di_fstatat(dst_dfd, dst_name, &post_dst, AT_SYMLINK_NOFOLLOW) == 0) &&
                (post_dst.st_dev == expected_dst_dev) && (post_dst.st_ino == expected_dst_ino);
        } else {
            dst_unchanged =
                (di_fstatat(dst_dfd, dst_name, &post_dst, AT_SYMLINK_NOFOLLOW) != 0) &&
                (errno == ENOENT);
        }
        (void)di_close(dst_dfd);
        (void)di_close(src_dfd);
        return (src_unchanged && dst_unchanged)
            ? SHENG_DI_SWAP_EXIT_UNTOUCHED
            : SHENG_DI_SWAP_EXIT_VERIFY_FAILED;
    }

    struct stat post_ddir, post_src, post_dst;
    bool ddir_ok = (di_fstat(dst_dfd, &post_ddir) == 0) &&
                   (post_ddir.st_dev == ddir_st.st_dev) &&
                   (post_ddir.st_ino == ddir_st.st_ino);
    bool dst_ok = (di_fstatat(dst_dfd, dst_name, &post_dst, AT_SYMLINK_NOFOLLOW) == 0) &&
                  S_ISDIR(post_dst.st_mode) &&
                  (post_dst.st_dev == expected_src_dev) &&
                  (post_dst.st_ino == expected_src_ino);
    bool src_ok = false;
    if (is_swap) {
        src_ok = (di_fstatat(src_dfd, src_name, &post_src, AT_SYMLINK_NOFOLLOW) == 0) &&
                 S_ISDIR(post_src.st_mode) &&
                 (post_src.st_dev == expected_dst_dev) &&
                 (post_src.st_ino == expected_dst_ino);
    } else {
        src_ok = (di_fstatat(src_dfd, src_name, &post_src, AT_SYMLINK_NOFOLLOW) != 0) &&
                 (errno == ENOENT);
    }

    (void)di_close(dst_dfd);
    (void)di_close(src_dfd);
    return (ddir_ok && dst_ok && src_ok)
        ? SHENG_DI_SWAP_EXIT_SWAPPED
        : SHENG_DI_SWAP_EXIT_VERIFY_FAILED;
}

/* Forward declarations for quarantine identity validation shared with quiescence (R3-B3 + R3-M1). */
static bool verify_quarantine_id_marker(int qfd);
static bool verify_quarantine_sidecar(int apps_fd, const char *quar_name, dev_t expected_dev, ino_t expected_ino);

/* M2 + R3-B3 + R3-M13: Separate confirmed exit / identity change / inspection failure,
 * bind quiescence to verified bundle identity, and strictly require confirmed SIGTERM before SIGKILL. */
typedef enum {
    PROC_MATCH_ALIVE = 0,
    PROC_MATCH_GONE,
    PROC_MATCH_INSPECT_ERR
} proc_match_state_t;

typedef struct {
    pid_t pid;
    uint64_t start_sec;
    uint64_t start_usec;
    char exec_path[PROC_PIDPATHINFO_MAXSIZE];
    bool exited;
    bool term_sent;
    uint64_t term_sent_ms;
} tracked_proc_t;

static int di_proc_pidpath(pid_t pid, char *buf, size_t cap) {
#ifdef SHENG_DI_USERLAND_TEST
    if (g_test_ops && g_test_ops->quiesce_pidpath_hook) {
        int out_err = 0;
        int hrc = g_test_ops->quiesce_pidpath_hook(pid, buf, cap, &out_err);
        if (hrc >= 0) {
            return hrc;
        }
        if (hrc == -1) {
            errno = out_err;
            return -1;
        }
        /* hrc == -2 => fall through to real proc_pidpath */
    }
#endif
    return proc_pidpath(pid, buf, (uint32_t)cap);
}

static bool matches_bundle_execs(const char *path, const char *exec1, const char *exec2) {
    return (strcmp(path, exec1) == 0) || (strcmp(path, exec2) == 0);
}

static proc_match_state_t proc_check_identity(const tracked_proc_t *tp, int phase) {
#ifdef SHENG_DI_USERLAND_TEST
    if (g_test_ops && g_test_ops->quiesce_phase_inspect_err_hook) {
        int hrc = g_test_ops->quiesce_phase_inspect_err_hook(tp->pid, phase);
        if (hrc == 1) {
            return PROC_MATCH_INSPECT_ERR;
        }
    }
#else
    (void)phase;
#endif
    struct proc_bsdinfo bsd;
    memset(&bsd, 0, sizeof(bsd));
    errno = 0;
    int n = proc_pidinfo(tp->pid, PROC_PIDTBSDINFO, 0, &bsd, (int)sizeof(bsd));
    if (n != (int)sizeof(bsd)) {
        if (errno == ESRCH) {
            return PROC_MATCH_GONE;
        }
        /* Re-probe via kill(pid, 0) to confirm ESRCH when proc_pidinfo returned 0 */
        if (kill(tp->pid, 0) != 0 && errno == ESRCH) {
            return PROC_MATCH_GONE;
        }
        return PROC_MATCH_INSPECT_ERR;
    }
    if (bsd.pbi_start_tvsec != tp->start_sec || bsd.pbi_start_tvusec != tp->start_usec) {
        return PROC_MATCH_GONE; /* PID reused by a newer process */
    }
    char cur_path[PROC_PIDPATHINFO_MAXSIZE];
    memset(cur_path, 0, sizeof(cur_path));
    errno = 0;
    int plen = di_proc_pidpath(tp->pid, cur_path, sizeof(cur_path));
    if (plen <= 0) {
        if (errno == ESRCH || (kill(tp->pid, 0) != 0 && errno == ESRCH)) {
            return PROC_MATCH_GONE;
        }
        return PROC_MATCH_INSPECT_ERR;
    }
    return (strcmp(cur_path, tp->exec_path) == 0) ? PROC_MATCH_ALIVE : PROC_MATCH_GONE;
}

static bool collect_bundle_procs(
    const char *exec1,
    const char *exec2,
    tracked_proc_t **out_list,
    size_t *out_cnt,
    bool *out_inspect_err)
{
    *out_list = NULL;
    *out_cnt = 0;
    *out_inspect_err = false;

    pid_t *pids = NULL;
    size_t npids = 0;
    bool got_full_list = false;

    /* Retry with growing buffer if proc_listpids fills the buffer completely (R2 M1). */
    const size_t max_cap_pids = (size_t)INT_MAX / sizeof(pid_t);
    size_t cap_pids = 0;
    for (int attempt = 0; attempt < 4; attempt++) {
        if (attempt == 0) {
            int bytes = proc_listpids(PROC_ALL_PIDS, 0, NULL, 0);
            if (bytes <= 0) {
                return false;
            }
            cap_pids = (size_t)bytes / sizeof(pid_t) + 256;
        } else {
            if (cap_pids > max_cap_pids / 2) {
                free(pids);
                *out_inspect_err = true;
                return false;
            }
            cap_pids *= 2;
        }
        if (cap_pids == 0 || cap_pids > max_cap_pids) {
            free(pids);
            *out_inspect_err = true;
            return false;
        }
        pid_t *nbuf = calloc(cap_pids, sizeof(pid_t));
        if (!nbuf) {
            free(pids);
            return false;
        }
        free(pids);
        pids = nbuf;
        int buf_bytes = (int)(cap_pids * sizeof(pid_t));
        int actual = proc_listpids(PROC_ALL_PIDS, 0, pids, buf_bytes);
        if (actual <= 0) {
            free(pids);
            return false;
        }
        npids = (size_t)actual / sizeof(pid_t);
        if (npids < cap_pids) {
            got_full_list = true;
            break;
        }
    }
    if (!got_full_list) {
        free(pids);
        *out_inspect_err = true;
        return false;
    }

#ifdef SHENG_DI_USERLAND_TEST
    if (g_test_ops && g_test_ops->quiesce_inject_inspect_err_fn &&
        g_test_ops->quiesce_inject_inspect_err_fn()) {
        free(pids);
        *out_inspect_err = true;
        return true;
    }
#endif

    tracked_proc_t *list = NULL;
    size_t cnt = 0, cap = 0;
    pid_t self_pid = getpid();
    bool is_root = (geteuid() == 0);

    for (size_t i = 0; i < npids; i++) {
        pid_t pid = pids[i];
        if (pid <= 1 || pid == self_pid) {
            continue;
        }
        char pbuf[PROC_PIDPATHINFO_MAXSIZE];
        memset(pbuf, 0, sizeof(pbuf));
        errno = 0;
        if (di_proc_pidpath(pid, pbuf, sizeof(pbuf)) <= 0) {
            int err = errno;
            if (err == ESRCH) {
                continue;
            }
            if (!is_root && (err == EPERM || err == EACCES)) {
                continue;
            }
            /* R2 M1: Require positive departure or positive unrelated-process confirmation! */
            if (kill(pid, 0) != 0 && errno == ESRCH) {
                continue;
            }
            struct proc_bsdinfo bsd_chk;
            memset(&bsd_chk, 0, sizeof(bsd_chk));
            errno = 0;
            if (proc_pidinfo(pid, PROC_PIDTBSDINFO, 0, &bsd_chk, (int)sizeof(bsd_chk)) == (int)sizeof(bsd_chk)) {
                if (bsd_chk.pbi_status == SZOMB) {
                    continue;
                }
                if (err == ENOENT) {
                    /* Unlinked executable vnode (e.g. another app auto-updated): positively verify
                     * via pbi_name/pbi_comm that it cannot be our outer or inner bundle binary. */
                    bool maybe_ours =
                        (strcmp(bsd_chk.pbi_name, "DynamicIsland") == 0) ||
                        (strcmp(bsd_chk.pbi_name, "DynamicIslandMenuBar") == 0) ||
                        (strncmp(bsd_chk.pbi_comm, "DynamicIsland", 13) == 0);
                    if (!maybe_ours) {
                        continue;
                    }
                }
            } else if (errno == ESRCH || (!is_root && (errno == EPERM || errno == EACCES))) {
                continue;
            }
            *out_inspect_err = true;
            continue;
        }
        if (!matches_bundle_execs(pbuf, exec1, exec2)) {
            continue;
        }

        /* Path matched! Any non-ESRCH identity lookup error MUST be flagged as inspection error. */
        struct proc_bsdinfo bsd;
        memset(&bsd, 0, sizeof(bsd));
        errno = 0;
        if (proc_pidinfo(pid, PROC_PIDTBSDINFO, 0, &bsd, (int)sizeof(bsd)) != (int)sizeof(bsd)) {
            if (errno != ESRCH && !(kill(pid, 0) != 0 && errno == ESRCH)) {
                *out_inspect_err = true;
            }
            continue;
        }
        char pbuf2[PROC_PIDPATHINFO_MAXSIZE];
        memset(pbuf2, 0, sizeof(pbuf2));
        errno = 0;
        if (di_proc_pidpath(pid, pbuf2, sizeof(pbuf2)) <= 0) {
            if (errno != ESRCH && !(kill(pid, 0) != 0 && errno == ESRCH)) {
                *out_inspect_err = true;
            }
            continue;
        }
        if (strcmp(pbuf, pbuf2) != 0) {
            continue;
        }
        if (cnt == cap) {
            size_t ncap = (cap == 0) ? 8 : cap * 2;
            tracked_proc_t *nlist = realloc(list, ncap * sizeof(tracked_proc_t));
            if (!nlist) {
                free(list);
                free(pids);
                return false;
            }
            list = nlist;
            cap = ncap;
        }
        list[cnt].pid = pid;
        list[cnt].start_sec = bsd.pbi_start_tvsec;
        list[cnt].start_usec = bsd.pbi_start_tvusec;
        snprintf(list[cnt].exec_path, sizeof(list[cnt].exec_path), "%s", pbuf);
        list[cnt].exited = false;
        list[cnt].term_sent = false;
        list[cnt].term_sent_ms = 0;
        cnt++;
    }

    free(pids);
    *out_list = list;
    *out_cnt = cnt;
    return true;
}

static bool verify_quiesce_bundle_identity(
    int parent_fd,
    const char *bundle_name,
    int bfd,
    dev_t expected_dev,
    ino_t expected_ino,
    bundle_trust_mode_t mode)
{
    struct stat cur_slot;
    if (di_fstatat(parent_fd, bundle_name, &cur_slot, AT_SYMLINK_NOFOLLOW) != 0 ||
        !S_ISDIR(cur_slot.st_mode) ||
        !di_perms_trusted(&cur_slot) ||
        cur_slot.st_dev != expected_dev || cur_slot.st_ino != expected_ino) {
        return false;
    }
    return verify_bundle_trust(
        parent_fd, bundle_name, bfd,
        mode,
        expected_dev, expected_ino);
}

static bool is_valid_quarantine_name(const char *name);

static int quiesce_verified_bundle(
    const char *parent_dir,
    const char *bundle_name,
    bool has_expected_id,
    dev_t expected_dev,
    ino_t expected_ino,
    bundle_trust_mode_t mode)
{
    if (!parent_dir || !is_safe_single_name(bundle_name)) {
        return SHENG_DI_EXIT_ERR;
    }

    if (mode == BUNDLE_TRUST_RECOVERY &&
        (!has_expected_id || expected_ino == 0 || !is_valid_quarantine_name(bundle_name))) {
        return SHENG_DI_EXIT_ERR;
    }
    int p_err = 0;
    int parent_fd = open_canonical_dir_nofollow(parent_dir, &p_err);
    if (parent_fd < 0) {
        return SHENG_DI_EXIT_ERR;
    }
    struct stat pst;
    if (di_fstat(parent_fd, &pst) != 0 || !di_applications_dir_trusted(&pst)) {
        (void)di_close(parent_fd);
        return SHENG_DI_EXIT_ERR;
    }

    int bfd = di_openat(parent_fd, bundle_name, O_RDONLY | O_DIRECTORY | O_NOFOLLOW | O_CLOEXEC, 0);
    if (bfd < 0) {
        (void)di_close(parent_fd);
        return SHENG_DI_EXIT_ERR;
    }
    struct stat bst;
    if (di_fstat(bfd, &bst) != 0 || !S_ISDIR(bst.st_mode) || !di_perms_trusted(&bst)) {
        (void)di_close(bfd);
        (void)di_close(parent_fd);
        return SHENG_DI_EXIT_ERR;
    }
    if (has_expected_id && (bst.st_dev != expected_dev || bst.st_ino != expected_ino)) {
        fprintf(stderr, "error: quiesce bundle identity mismatch for %s/%s\n", parent_dir, bundle_name);
        (void)di_close(bfd);
        (void)di_close(parent_fd);
        return SHENG_DI_EXIT_ERR;
    }
    if (!verify_quiesce_bundle_identity(parent_fd, bundle_name, bfd, bst.st_dev, bst.st_ino, mode)) {
        fprintf(stderr, "error: quiesce bundle CFBundleIdentifier verification failed for %s/%s\n",
                parent_dir, bundle_name);
        (void)di_close(bfd);
        (void)di_close(parent_fd);
        return SHENG_DI_EXIT_ERR;
    }

    char exec1[PROC_PIDPATHINFO_MAXSIZE];
    char exec2[PROC_PIDPATHINFO_MAXSIZE];
    if (snprintf(exec1, sizeof(exec1), "%s/%s/%s", parent_dir, bundle_name, SHENG_DI_EXEC_REL_OUTER) >= (int)sizeof(exec1) ||
        snprintf(exec2, sizeof(exec2), "%s/%s/%s", parent_dir, bundle_name, SHENG_DI_EXEC_REL_INNER) >= (int)sizeof(exec2)) {
        (void)di_close(bfd);
        (void)di_close(parent_fd);
        return SHENG_DI_EXIT_ERR;
    }

    tracked_proc_t *list = NULL;
    size_t cnt = 0;
    bool inspect_err = false;
    bool collected = false;
    for (int attempt = 0; attempt < 5; attempt++) {
        if (!verify_quiesce_bundle_identity(parent_fd, bundle_name, bfd, bst.st_dev, bst.st_ino, mode)) {
            free(list);
            (void)di_close(bfd);
            (void)di_close(parent_fd);
            return SHENG_DI_EXIT_ERR;
        }
        free(list);
        list = NULL;
        cnt = 0;
        inspect_err = false;
        if (collect_bundle_procs(exec1, exec2, &list, &cnt, &inspect_err) && !inspect_err) {
            collected = true;
            break;
        }
        usleep(50000);
    }
    if (!collected) {
        free(list);
        (void)di_close(bfd);
        (void)di_close(parent_fd);
        return SHENG_DI_EXIT_ERR;
    }

    /* Phase 1 (R3-B3 + R3-M13 + R4-B1): Complete blocking bundle identity check FIRST, THEN perform
     * final proc_check_identity() immediately before each SIGTERM with ZERO blocking I/O in between! */
    for (size_t i = 0; i < cnt; i++) {
        bool resolved = false;
        for (int attempt = 0; attempt < 5; attempt++) {
            if (!verify_quiesce_bundle_identity(parent_fd, bundle_name, bfd, bst.st_dev, bst.st_ino, mode)) {
                free(list);
                (void)di_close(bfd);
                (void)di_close(parent_fd);
                return SHENG_DI_EXIT_ERR;
            }
            proc_match_state_t ms = proc_check_identity(&list[i], 1);
            if (ms == PROC_MATCH_GONE) {
                list[i].exited = true;
                resolved = true;
                break;
            }
            if (ms == PROC_MATCH_ALIVE) {
                if (kill(list[i].pid, SIGTERM) == 0) {
                    list[i].term_sent = true;
                    list[i].term_sent_ms = sheng_di_monotonic_ms();
                    resolved = true;
                    break;
                }
                if (errno == ESRCH) {
                    list[i].exited = true;
                    resolved = true;
                    break;
                }
                free(list);
                (void)di_close(bfd);
                (void)di_close(parent_fd);
                return SHENG_DI_EXIT_ERR;
            }
            usleep(20000);
        }
        if (!resolved) {
            /* Fail closed rather than escalating an un-SIGTERM'd process to SIGKILL! */
            free(list);
            (void)di_close(bfd);
            (void)di_close(parent_fd);
            return SHENG_DI_EXIT_ERR;
        }
    }

    /* Grace-period poll: wait at least 2000ms after EACH target's confirmed SIGTERM timestamp. */
    while (cnt > 0) {
        bool any_waiting = false;
        uint64_t now = sheng_di_monotonic_ms();
        for (size_t i = 0; i < cnt; i++) {
            if (list[i].exited) continue;
            proc_match_state_t ms = proc_check_identity(&list[i], 2);
            if (ms == PROC_MATCH_GONE) {
                list[i].exited = true;
                continue;
            }
            if (list[i].term_sent && now < list[i].term_sent_ms + 2000ull) {
                any_waiting = true;
            }
        }
        if (!any_waiting) {
            break;
        }
        usleep(50000);
    }

    /* Phase 2 (R3-B3 + R3-M13): Revalidate bundle + process identity right before delayed SIGKILL,
     * escalating ONLY targets whose SIGTERM was confirmed AND whose grace period has elapsed! */
    bool sent_kill = false;
    bool kill_err = false;
    for (size_t i = 0; i < cnt; i++) {
        if (list[i].exited) continue;
        if (!list[i].term_sent) {
            kill_err = true;
            continue;
        }
        if (!verify_quiesce_bundle_identity(parent_fd, bundle_name, bfd, bst.st_dev, bst.st_ino, mode)) {
            free(list);
            (void)di_close(bfd);
            (void)di_close(parent_fd);
            return SHENG_DI_EXIT_ERR;
        }
        proc_match_state_t ms = proc_check_identity(&list[i], 3);
        if (ms == PROC_MATCH_GONE) {
            list[i].exited = true;
            continue;
        }
        if (ms == PROC_MATCH_ALIVE) {
            sent_kill = true;
            if (kill(list[i].pid, SIGKILL) != 0) {
                if (errno == ESRCH) {
                    list[i].exited = true;
                } else {
                    kill_err = true;
                }
            }
        } else {
            kill_err = true;
        }
    }

    bool all_confirmed_gone = !kill_err;
    if (sent_kill) {
        uint64_t kill_deadline = sheng_di_monotonic_ms() + 2000ull;
        while (true) {
            bool any_unresolved = false;
            for (size_t i = 0; i < cnt; i++) {
                if (list[i].exited) continue;
                proc_match_state_t ms = proc_check_identity(&list[i], 4);
                if (ms == PROC_MATCH_GONE) {
                    list[i].exited = true;
                } else {
                    any_unresolved = true;
                }
            }
            if (!any_unresolved || sheng_di_monotonic_ms() >= kill_deadline) {
                if (any_unresolved) all_confirmed_gone = false;
                break;
            }
            usleep(50000);
        }
    } else {
        for (size_t i = 0; i < cnt; i++) {
            if (!list[i].exited) {
                all_confirmed_gone = false;
                break;
            }
        }
    }
    free(list);
    if (!all_confirmed_gone) {
        (void)di_close(bfd);
        (void)di_close(parent_fd);
        return SHENG_DI_EXIT_ERR;
    }

    /* Final confirmation scan + final bundle identity check. */
    for (int attempt = 0; attempt < 5; attempt++) {
        if (!verify_quiesce_bundle_identity(parent_fd, bundle_name, bfd, bst.st_dev, bst.st_ino, mode)) {
            (void)di_close(bfd);
            (void)di_close(parent_fd);
            return SHENG_DI_EXIT_ERR;
        }
        tracked_proc_t *rem = NULL;
        size_t rem_cnt = 0;
        bool rem_err = false;
        bool ok = collect_bundle_procs(exec1, exec2, &rem, &rem_cnt, &rem_err);
        free(rem);
        if (ok && !rem_err) {
            (void)di_close(bfd);
            (void)di_close(parent_fd);
            return (rem_cnt == 0) ? SHENG_DI_EXIT_OK : SHENG_DI_EXIT_ERR;
        }
        usleep(50000);
    }
    (void)di_close(bfd);
    (void)di_close(parent_fd);
    return SHENG_DI_EXIT_ERR;
}

int sheng_di_internal_quiesce_procs(
    const char *parent_dir, const char *bundle_name, bool has_expected_id,
    dev_t expected_dev, ino_t expected_ino)
{
    return quiesce_verified_bundle(parent_dir, bundle_name, has_expected_id,
                                   expected_dev, expected_ino, BUNDLE_TRUST_STRICT_FULL);
}

/* R2 B3 + M11: Recursive O_NOFOLLOW cleanup operating directly on an already-verified open dir_fd
 * (never closing and reopening top-level quarantine by name), with strict errno=0 readdir checking. */
static bool unlink_recursive_nofollow_fd(int dir_fd, const char *skip_top_entry, int depth) {
    if (depth > 32) {
        return false;
    }
    (void)fchmod(dir_fd, 0700);
    int scan_fd = di_openat(dir_fd, ".", O_RDONLY | O_DIRECTORY | O_NOFOLLOW | O_CLOEXEC, 0);
    if (scan_fd < 0) {
        return false;
    }
    DIR *dir = fdopendir(scan_fd);
    if (!dir) {
        (void)di_close(scan_fd);
        return false;
    }

    bool ok = true;
    for (;;) {
        errno = 0;
        struct dirent *ent = readdir(dir);
        if (ent == NULL) {
            if (errno != 0) {
                ok = false;
            }
            break;
        }
        if (strcmp(ent->d_name, ".") == 0 || strcmp(ent->d_name, "..") == 0) {
            continue;
        }
        if (depth == 0 && skip_top_entry != NULL && strcmp(ent->d_name, skip_top_entry) == 0) {
            continue;
        }
        struct stat st;
        if (di_fstatat(dir_fd, ent->d_name, &st, AT_SYMLINK_NOFOLLOW) != 0) {
            if (errno != ENOENT) {
                ok = false;
            }
            continue;
        }
        if (!S_ISDIR(st.st_mode)) {
            if (di_unlinkat(dir_fd, ent->d_name, 0) != 0 && errno != ENOENT) {
                ok = false;
            }
            continue;
        }
        int sub_fd = di_openat(dir_fd, ent->d_name, O_RDONLY | O_DIRECTORY | O_NOFOLLOW | O_CLOEXEC, 0);
        if (sub_fd < 0) {
            if (errno != ENOENT) {
                ok = false;
            }
            continue;
        }
        struct stat sub_st;
        if (di_fstat(sub_fd, &sub_st) != 0 || sub_st.st_dev != st.st_dev || sub_st.st_ino != st.st_ino) {
            (void)di_close(sub_fd);
            ok = false;
            continue;
        }
        bool sub_ok = unlink_recursive_nofollow_fd(sub_fd, NULL, depth + 1);
        (void)di_close(sub_fd);
        if (!sub_ok) {
            ok = false;
            continue;
        }
        if (di_unlinkat(dir_fd, ent->d_name, AT_REMOVEDIR) != 0 && errno != ENOENT) {
            ok = false;
        }
    }
    closedir(dir);
    return ok;
}

static bool bundle_dir_mode(const struct stat *st, mode_t mode) {
    return S_ISDIR(st->st_mode) && di_expected_owner(st) && (st->st_mode & 07777u) == mode;
}

/* The path is used only to classify the two executables. All lookups stay relative to held FDs. */
static bool verify_bundle_tree(int fd, const struct stat *expected, char path[PATH_MAX],
                               size_t offset, unsigned depth, unsigned *exec_mask) {
    struct stat opened;
    if (depth > 32 || di_fstat(fd, &opened) != 0 || !same_inode(&opened, expected) ||
        !bundle_dir_mode(&opened, 0755)) return false;
    int scan = dup(fd);
    if (scan < 0) return false;
    DIR *dir = fdopendir(scan);
    if (!dir) {
        (void)di_close(scan);
        return false;
    }
    bool ok = false;
    for (;;) {
        errno = 0;
#ifdef SHENG_DI_USERLAND_TEST
        struct dirent *ent = g_test_ops && g_test_ops->bundle_readdir_fn
            ? g_test_ops->bundle_readdir_fn(dir) : readdir(dir);
#else
        struct dirent *ent = readdir(dir);
#endif
        if (!ent) {
            ok = errno == 0;
            break;
        }
        const char *name = ent->d_name;
        if (!strcmp(name, ".") || !strcmp(name, "..")) continue;
        int n = snprintf(path + offset, PATH_MAX - offset, "%s%s", offset ? "/" : "", name);
        if (n <= 0 || (size_t)n >= PATH_MAX - offset) break;
        struct stat st;
        if (di_fstatat(fd, name, &st, AT_SYMLINK_NOFOLLOW) != 0 ||
            st.st_dev != opened.st_dev || !di_expected_owner(&st)) break;
        if (S_ISDIR(st.st_mode)) {
            int child = di_openat(fd, name, O_RDONLY | O_DIRECTORY | O_NOFOLLOW | O_CLOEXEC, 0);
            if (child < 0) break;
            bool valid = verify_bundle_tree(child, &st, path, offset + (size_t)n, depth + 1, exec_mask);
            (void)di_close(child);
            struct stat cur;
            if (!valid || di_fstatat(fd, name, &cur, AT_SYMLINK_NOFOLLOW) != 0 ||
                !same_inode(&cur, &st) || !bundle_dir_mode(&cur, 0755)) break;
        } else {
            unsigned bit = !strcmp(path, SHENG_DI_EXEC_REL_OUTER) ? 1u :
                           !strcmp(path, SHENG_DI_EXEC_REL_INNER) ? 2u : 0u;
            if (!S_ISREG(st.st_mode) || st.st_nlink != 1 ||
                (st.st_mode & 07777u) != (bit ? 0755u : 0644u)) break;
            *exec_mask |= bit;
        }
    }
    return closedir(dir) == 0 && ok;
}

static bool bundle_slot_matches(int parent, const char *name, const struct stat *expected) {
    struct stat cur;
    return di_fstatat(parent, name, &cur, AT_SYMLINK_NOFOLLOW) == 0 &&
           S_ISDIR(cur.st_mode) && same_inode(&cur, expected);
}

int sheng_di_internal_verify_bundle_perms(
    const char *parent_dir, const char *bundle_name, bool has_expected_id,
    dev_t expected_dev, ino_t expected_ino)
{
    if (!is_safe_single_name(bundle_name)) return SHENG_DI_EXIT_ERR;
    int parent = open_canonical_dir_nofollow(parent_dir, NULL);
    if (parent < 0) return SHENG_DI_EXIT_ERR;
    struct stat pst, bst;
    int fd = -1;
    int result = SHENG_DI_EXIT_ERR;
    if (di_fstat(parent, &pst) != 0) goto out;
    bool apps = strcmp(parent_dir, SHENG_DI_PATH_APPLICATIONS) == 0;
#ifdef SHENG_DI_USERLAND_TEST
    if (g_test_ops && g_test_ops->relax_owner_check) {
        apps = strcmp(strrchr(parent_dir, '/') + 1, "Applications") == 0;
    }
#endif
    if (apps) {
        mode_t mode = pst.st_mode & 07777u;
        bool admin_group = pst.st_gid == SHENG_DI_ADMIN_GID;
#ifdef SHENG_DI_USERLAND_TEST
        if (g_test_ops && g_test_ops->relax_owner_check)
            admin_group = pst.st_gid == g_test_ops->expected_gid;
#endif
        if (!di_applications_dir_trusted(&pst) ||
            (mode != 0755u && !(mode == 0775u && admin_group))) goto out;
    } else if (!bundle_dir_mode(&pst, 0700)) goto out;
    fd = di_openat(parent, bundle_name, O_RDONLY | O_DIRECTORY | O_NOFOLLOW | O_CLOEXEC, 0);
    if (fd < 0 || di_fstat(fd, &bst) != 0 ||
        (has_expected_id && (bst.st_dev != expected_dev || bst.st_ino != expected_ino)) ||
        !verify_bundle_trust(parent, bundle_name, fd, BUNDLE_TRUST_STRICT_FULL, bst.st_dev, bst.st_ino)) goto out;
    char path[PATH_MAX];
    unsigned exec_mask = 0;
    if (verify_bundle_tree(fd, &bst, path, 0, 0, &exec_mask) && exec_mask == 3 &&
        bundle_slot_matches(parent, bundle_name, &bst)) result = SHENG_DI_EXIT_OK;
out:
    if (fd >= 0) (void)di_close(fd);
    (void)di_close(parent);
    return result;
}

/* Remove only the identified child. The caller must rmdir the private stage separately. */
int sheng_di_internal_remove_staged_bundle(
    const char *stage_dir, const char *bundle_name, dev_t expected_dev, ino_t expected_ino)
{
    if (!is_safe_single_name(bundle_name) || !expected_ino) return SHENG_DI_EXIT_ERR;
    int parent = open_canonical_dir_nofollow(stage_dir, NULL);
    if (parent < 0) return SHENG_DI_EXIT_ERR;
    struct stat pst, bst;
    int result = SHENG_DI_EXIT_ERR;
    if (di_fstat(parent, &pst) == 0 && bundle_dir_mode(&pst, 0700)) {
        int fd = di_openat(parent, bundle_name, O_RDONLY | O_DIRECTORY | O_NOFOLLOW | O_CLOEXEC, 0);
        if (fd >= 0) {
            if (di_fstat(fd, &bst) == 0 && bst.st_dev == expected_dev && bst.st_ino == expected_ino &&
                verify_bundle_trust(parent, bundle_name, fd, BUNDLE_TRUST_STRICT_FULL, expected_dev, expected_ino) &&
                bundle_slot_matches(parent, bundle_name, &bst) &&
                unlink_recursive_nofollow_fd(fd, NULL, 0) &&
                bundle_slot_matches(parent, bundle_name, &bst) &&
                di_unlinkat(parent, bundle_name, AT_REMOVEDIR) == 0) result = SHENG_DI_EXIT_OK;
            (void)di_close(fd);
        }
    }
    (void)di_close(parent);
    return result;
}

static bool parse_u64_strict_len(const char *s, size_t len, uint64_t *out) {
    if (!s || len == 0) return false;
    if (len > 1 && s[0] == '0') return false;
    uint64_t acc = 0;
    for (size_t i = 0; i < len; i++) {
        if (s[i] < '0' || s[i] > '9') return false;
        uint64_t d = (uint64_t)(s[i] - '0');
        if (acc > (UINT64_MAX - d) / 10ull) return false;
        acc = acc * 10ull + d;
    }
    *out = acc;
    return true;
}

static const char kQuarantineMarkerName[] = ".sheng-di-quarantine-id";
static const char kQuarantineMarkerBody[] = SHENG_DI_BUNDLE_ID_OUTER "\n";

static bool verify_quarantine_id_marker(int qfd) {
    int mfd = di_openat(qfd, kQuarantineMarkerName, O_RDONLY | O_NOFOLLOW | O_NONBLOCK | O_CLOEXEC, 0);
    if (mfd < 0) {
        return false;
    }
    struct stat mst;
    if (di_fstat(mfd, &mst) != 0 ||
        !S_ISREG(mst.st_mode) ||
        !di_expected_owner(&mst) ||
        (mst.st_mode & 07777u) != 0600u ||
        mst.st_nlink != 1 ||
        mst.st_size != (off_t)(sizeof(kQuarantineMarkerBody) - 1)) {
        (void)di_close(mfd);
        return false;
    }
    char buf[64];
    size_t want = sizeof(kQuarantineMarkerBody) - 1;
    ssize_t n = di_read(mfd, buf, want + 1);
    (void)di_close(mfd);
    return (n == (ssize_t)want) && (memcmp(buf, kQuarantineMarkerBody, want) == 0);
}

/* R3-M1: Durable root-owned 0600 sidecar in apps_fd bound to exact (dev, ino) until AFTER AT_REMOVEDIR. */
static bool format_sidecar_name(const char *quar_name, char *out, size_t cap) {
    int n = snprintf(out, cap, "%s.id", quar_name);
    return n > 0 && (size_t)n < cap;
}

static bool parse_quarantine_sidecar_content(
    const char *buf,
    size_t len,
    dev_t *out_dev,
    ino_t *out_ino)
{
    static const char kDevPfx[] = "dev=";
    static const char kInoPfx[] = " ino=";
    static const char kIdTail[] = " id=" SHENG_DI_BUNDLE_ID_OUTER "\n";
    if (len < sizeof(kDevPfx) - 1 + sizeof(kInoPfx) - 1 + sizeof(kIdTail) - 1) {
        return false;
    }
    if (memcmp(buf, kDevPfx, sizeof(kDevPfx) - 1) != 0) {
        return false;
    }
    const char *p = buf + (sizeof(kDevPfx) - 1);
    const char *end = buf + len;
    const char *sp = memchr(p, ' ', (size_t)(end - p));
    if (!sp || sp == p) {
        return false;
    }
    int32_t dev_i32 = 0;
    if (!parse_i32_strict(p, (size_t)(sp - p), &dev_i32)) {
        return false;
    }
    if ((size_t)(end - sp) < sizeof(kInoPfx) - 1 || memcmp(sp, kInoPfx, sizeof(kInoPfx) - 1) != 0) {
        return false;
    }
    const char *ip = sp + (sizeof(kInoPfx) - 1);
    const char *sp2 = memchr(ip, ' ', (size_t)(end - ip));
    if (!sp2 || sp2 == ip) {
        return false;
    }
    uint64_t ino_u64 = 0;
    if (!parse_u64_strict_len(ip, (size_t)(sp2 - ip), &ino_u64) || ino_u64 == 0) {
        return false;
    }
    if ((size_t)(end - sp2) != sizeof(kIdTail) - 1 || memcmp(sp2, kIdTail, sizeof(kIdTail) - 1) != 0) {
        return false;
    }
    *out_dev = (dev_t)dev_i32;
    *out_ino = (ino_t)ino_u64;
    return true;
}

static bool inspect_quarantine_sidecar_file(
    int apps_fd,
    const char *sidecar_name,
    dev_t *out_dev,
    ino_t *out_ino)
{
    int sfd = di_openat(apps_fd, sidecar_name, O_RDONLY | O_NOFOLLOW | O_NONBLOCK | O_CLOEXEC, 0);
    if (sfd < 0) {
        return false;
    }
    struct stat sst;
    if (di_fstat(sfd, &sst) != 0 ||
        !S_ISREG(sst.st_mode) ||
        !di_expected_owner(&sst) ||
        (sst.st_mode & 07777u) != 0600u ||
        sst.st_nlink != 1 ||
        sst.st_size <= 0 || sst.st_size > 128) {
        (void)di_close(sfd);
        return false;
    }
    char buf[129];
    ssize_t n = di_read(sfd, buf, sizeof(buf) - 1);
    (void)di_close(sfd);
    if (n <= 0 || (off_t)n != sst.st_size) {
        return false;
    }
    return parse_quarantine_sidecar_content(buf, (size_t)n, out_dev, out_ino);
}

static bool verify_quarantine_sidecar(
    int apps_fd,
    const char *quar_name,
    dev_t expected_dev,
    ino_t expected_ino)
{
    char sidecar_name[160];
    if (!format_sidecar_name(quar_name, sidecar_name, sizeof(sidecar_name))) {
        return false;
    }
    dev_t got_dev = 0;
    ino_t got_ino = 0;
    if (!inspect_quarantine_sidecar_file(apps_fd, sidecar_name, &got_dev, &got_ino)) {
        return false;
    }
    return got_dev == expected_dev && got_ino == expected_ino;
}

static bool write_quarantine_sidecar(
    int apps_fd,
    const char *quar_name,
    dev_t expected_dev,
    ino_t expected_ino)
{
    if (verify_quarantine_sidecar(apps_fd, quar_name, expected_dev, expected_ino)) {
        /* R4-M3: Even when reusing a valid sidecar, ensure parent directory synchronization! */
        return di_fsync(apps_fd) == 0;
    }
    char sidecar_name[160];
    if (!format_sidecar_name(quar_name, sidecar_name, sizeof(sidecar_name))) {
        return false;
    }
    struct stat existing;
    if (di_fstatat(apps_fd, sidecar_name, &existing, AT_SYMLINK_NOFOLLOW) == 0) {
        /* Existing non-matching or corrupted final sidecar -> preserve conflicting evidence & fail closed. */
        return false;
    }
    if (errno != ENOENT) {
        return false;
    }
    char body[128];
    int blen = snprintf(body, sizeof(body), "dev=%lld ino=%llu id=%s\n",
                        (long long)expected_dev, (unsigned long long)expected_ino,
                        SHENG_DI_BUNDLE_ID_OUTER);
    if (blen <= 0 || (size_t)blen >= sizeof(body)) {
        return false;
    }

    /* R4-M3: Create a private temporary sidecar, fsync + close, atomically publish via RENAME_EXCL,
     * and check parent di_fsync(apps_fd) so crash during write NEVER bricks retry convergence! */
    char tmp_name[192];
    int sfd = -1;
    for (int attempt = 0; attempt < 8; attempt++) {
        uint8_t rnd[8];
        char hex[17];
        arc4random_buf(rnd, sizeof(rnd));
        static const char kHex[] = "0123456789abcdef";
        for (size_t i = 0; i < 8; i++) {
            hex[i * 2] = kHex[(rnd[i] >> 4) & 0x0fu];
            hex[i * 2 + 1] = kHex[rnd[i] & 0x0fu];
        }
        hex[16] = '\0';
        int tn = snprintf(tmp_name, sizeof(tmp_name), "%s.id.tmp.%s", quar_name, hex);
        if (tn <= 0 || (size_t)tn >= sizeof(tmp_name)) {
            return false;
        }
        sfd = di_openat(apps_fd, tmp_name,
                        O_WRONLY | O_CREAT | O_EXCL | O_NOFOLLOW | O_CLOEXEC, 0600);
        if (sfd >= 0) {
            break;
        }
        if (errno != EEXIST) {
            return false;
        }
    }
    if (sfd < 0) {
        return false;
    }

    struct stat tmp_st;
    memset(&tmp_st, 0, sizeof(tmp_st));
    bool ok = (di_fstat(sfd, &tmp_st) == 0 && S_ISREG(tmp_st.st_mode));
#ifdef SHENG_DI_USERLAND_TEST
    if (ok && !(g_test_ops && g_test_ops->relax_owner_check)) {
        if (di_fchown(sfd, 0, 0) != 0) ok = false;
    } else if (ok && g_test_ops && g_test_ops->fchown_fn) {
        if (di_fchown(sfd, 0, 0) != 0) ok = false;
    }
#else
    if (ok && di_fchown(sfd, 0, 0) != 0) ok = false;
#endif
    if (ok && di_fchmod(sfd, 0600) != 0) ok = false;
    if (ok && !write_all_fd(sfd, body, (size_t)blen)) ok = false;
    if (ok && di_fsync(sfd) != 0) ok = false;
    if (!ok && tmp_st.st_ino == 0) {
        /* R5-M4: Re-attempt fstat once before closing on transient initial fstat failure. */
        struct stat retry_st;
        if (di_fstat(sfd, &retry_st) == 0 && S_ISREG(retry_st.st_mode)) {
            tmp_st = retry_st;
        }
    }
    int cfd = sfd;
    sfd = -1;
    if (di_close(cfd) != 0) {
        ok = false;
    }
    if (!ok) {
        if (tmp_st.st_ino != 0) {
            struct stat cur_tst;
            if (di_fstatat(apps_fd, tmp_name, &cur_tst, AT_SYMLINK_NOFOLLOW) == 0 &&
                cur_tst.st_dev == tmp_st.st_dev && cur_tst.st_ino == tmp_st.st_ino) {
                (void)di_unlinkat(apps_fd, tmp_name, 0);
            }
        }
        return false;
    }
    if (di_renameatx_np(apps_fd, tmp_name, apps_fd, sidecar_name, RENAME_EXCL) != 0) {
        if (tmp_st.st_ino != 0) {
            struct stat cur_tst;
            if (di_fstatat(apps_fd, tmp_name, &cur_tst, AT_SYMLINK_NOFOLLOW) == 0 &&
                cur_tst.st_dev == tmp_st.st_dev && cur_tst.st_ino == tmp_st.st_ino) {
                (void)di_unlinkat(apps_fd, tmp_name, 0);
            }
        }
        return false;
    }
    if (di_fsync(apps_fd) != 0) {
        return false;
    }
    return verify_quarantine_sidecar(apps_fd, quar_name, expected_dev, expected_ino);
}

static bool strip_exec_perm_nofollow(int quar_fd, const char *const *comps, size_t ncomps) {
    if (ncomps == 0) {
        return false;
    }
    int parent_fd = quar_fd;
    if (ncomps > 1) {
        parent_fd = open_rel_path_nofollow(quar_fd, comps, ncomps - 1, O_RDONLY | O_DIRECTORY, true);
        if (parent_fd < 0) {
            return errno == ENOENT;
        }
    }
    const char *leaf = comps[ncomps - 1];
    struct stat lst;
    if (di_fstatat(parent_fd, leaf, &lst, AT_SYMLINK_NOFOLLOW) != 0) {
        int err = errno;
        if (parent_fd != quar_fd) (void)di_close(parent_fd);
        return err == ENOENT;
    }
    /* R4-B3: Enforce trusted ownership/perms and st_nlink == 1 BEFORE even the 0000 retry short-circuit! */
    if (!S_ISREG(lst.st_mode) || !di_perms_trusted(&lst) || lst.st_nlink != 1) {
        if (parent_fd != quar_fd) (void)di_close(parent_fd);
        return false;
    }
    if ((lst.st_mode & 07777u) == 0000u) {
        if (parent_fd != quar_fd) (void)di_close(parent_fd);
        return true;
    }
    int fd = di_openat(parent_fd, leaf, O_RDONLY | O_NOFOLLOW | O_NONBLOCK | O_CLOEXEC, 0);
    int open_err = errno;
    if (parent_fd != quar_fd) (void)di_close(parent_fd);
    if (fd < 0) {
        return open_err == ENOENT;
    }
    struct stat st;
    if (di_fstat(fd, &st) != 0 ||
        !S_ISREG(st.st_mode) ||
        !di_perms_trusted(&st) ||
        st.st_nlink != 1 ||
        st.st_dev != lst.st_dev ||
        st.st_ino != lst.st_ino) {
        (void)di_close(fd);
        return false;
    }
    bool ok = (di_fchmod(fd, 0000) == 0);
    (void)di_close(fd);
    return ok;
}

static bool strip_both_bundle_execs(int qfd) {
    static const char *const kOuterExec[] = { "Contents", "MacOS", "DynamicIsland" };
    static const char *const kInnerExec[] = {
        "Contents", "Helpers", "DynamicIslandMenuBar.app", "Contents", "MacOS", "DynamicIslandMenuBar"
    };
    bool stripped_outer = strip_exec_perm_nofollow(qfd, kOuterExec, 3);
    bool stripped_inner = strip_exec_perm_nofollow(qfd, kInnerExec, 6);
    return stripped_outer && stripped_inner;
}

/* R4-m4: Validate strict .DynamicIsland.removing.<pid>.<16hex> quarantine naming with canonical
 * positive Darwin PID range (1..99999, no leading zeros) and exact max basename length 46. */
#define SHENG_DI_MACOS_PID_MAX 99999u
#define SHENG_DI_QUAR_NAME_MAX 46u

static bool is_valid_quarantine_name(const char *name) {
    static const char kPrefix[] = ".DynamicIsland.removing.";
    size_t plen = sizeof(kPrefix) - 1;
    if (!name) {
        return false;
    }
    size_t nlen = strlen(name);
    if (nlen < plen + 1u + 1u + 16u || nlen > SHENG_DI_QUAR_NAME_MAX) {
        return false;
    }
    if (strncmp(name, kPrefix, plen) != 0) {
        return false;
    }
    const char *p = name + plen;
    const char *dot = strchr(p, '.');
    if (!dot || dot == p) {
        return false;
    }
    uint32_t pid_u = 0;
    if (!parse_u32_strict(p, (size_t)(dot - p), &pid_u) ||
        pid_u < 1u || pid_u > SHENG_DI_MACOS_PID_MAX) {
        return false;
    }
    const char *hex = dot + 1;
    if (strlen(hex) != 16) {
        return false;
    }
    for (size_t i = 0; i < 16; i++) {
        char ch = hex[i];
        if (!((ch >= '0' && ch <= '9') || (ch >= 'a' && ch <= 'f'))) {
            return false;
        }
    }
    return true;
}

static bool is_valid_quarantine_sidecar_name(const char *name, char *out_base, size_t base_cap) {
    size_t nlen = strlen(name);
    if (nlen <= 3 || strcmp(name + nlen - 3, ".id") != 0) {
        return false;
    }
    size_t blen = nlen - 3;
    if (blen >= base_cap) {
        return false;
    }
    memcpy(out_base, name, blen);
    out_base[blen] = '\0';
    return is_valid_quarantine_name(out_base);
}

static bool is_valid_quarantine_tmp_sidecar_name(const char *name, char *out_base, size_t base_cap) {
    size_t nlen = strlen(name);
    if (nlen <= 24) {
        return false;
    }
    const char *marker = name + (nlen - 24);
    if (memcmp(marker, ".id.tmp.", 8) != 0) {
        return false;
    }
    const char *hex = marker + 8;
    for (size_t i = 0; i < 16; i++) {
        char ch = hex[i];
        if (!((ch >= '0' && ch <= '9') || (ch >= 'a' && ch <= 'f'))) {
            return false;
        }
    }
    size_t blen = nlen - 24;
    if (blen >= base_cap) {
        return false;
    }
    memcpy(out_base, name, blen);
    out_base[blen] = '\0';
    return is_valid_quarantine_name(out_base);
}

/* R2 B3 + R3-M1 + R4-B3 + R4-M3: Verify quarantine trust & identity, strip executables FIRST,
 * atomically publish & parent-fsync root-owned sidecar, and unlink sidecar + fsync ONLY AFTER AT_REMOVEDIR! */
static bool finish_quarantined_bundle(
    int apps_fd,
    const char *apps_dir,
    const char *quar_name,
    int qfd_in,
    bool has_expected_id,
    dev_t expected_dev,
    ino_t expected_ino)
{
    int qfd = qfd_in;
    if (qfd < 0) {
        qfd = di_openat(apps_fd, quar_name, O_RDONLY | O_DIRECTORY | O_NOFOLLOW | O_CLOEXEC, 0);
        if (qfd < 0) {
            return errno == ENOENT;
        }
    }
    struct stat qst;
    if (di_fstat(qfd, &qst) != 0 || !S_ISDIR(qst.st_mode) || !di_perms_trusted(&qst)) {
        (void)di_close(qfd);
        return false;
    }
    if (has_expected_id && (qst.st_dev != expected_dev || qst.st_ino != expected_ino)) {
        (void)di_close(qfd);
        return false;
    }

    /* R5-B2: Unified mandatory recovery trust check — requires positive identity (outer plist, sidecar, or
     * legacy marker) AND rejects any remaining conflicting/untrusted outer or inner plist or executable! */
    if (!verify_bundle_trust(apps_fd, quar_name, qfd, BUNDLE_TRUST_RECOVERY, qst.st_dev, qst.st_ino)) {
        (void)di_close(qfd);
        fprintf(stderr, "error: quarantined entry %s failed recovery trust/identity verification\n", quar_name);
        return false;
    }

    /* R3-M1 + R4-B3: Apply trusted single-link executable stripping FIRST (before sidecar creation). */
    if (!strip_both_bundle_execs(qfd)) {
        (void)di_close(qfd);
        return false;
    }

    /* R4-M3: Unconditionally ensure durable atomic sidecar AND parent di_fsync(apps_fd) BEFORE any deletion! */
    if (!write_quarantine_sidecar(apps_fd, quar_name, qst.st_dev, qst.st_ino)) {
        (void)di_close(qfd);
        return false;
    }

    char quar_full[PATH_MAX];
    if (snprintf(quar_full, sizeof(quar_full), "%s/%s", apps_dir, quar_name) >= (int)sizeof(quar_full)) {
        (void)di_close(qfd);
        return false;
    }

#ifdef SHENG_DI_USERLAND_TEST
    if (g_test_ops && g_test_ops->post_quarantine_chmod_hook) {
        g_test_ops->post_quarantine_chmod_hook(quar_full);
    }
#endif

    if (quiesce_verified_bundle(apps_dir, quar_name, true, qst.st_dev, qst.st_ino, BUNDLE_TRUST_RECOVERY) != SHENG_DI_EXIT_OK) {
        (void)di_close(qfd);
        return false;
    }

    /* Delete all bundle contents through verified open qfd while root-owned sidecar remains intact in apps_fd. */
    if (!unlink_recursive_nofollow_fd(qfd, NULL, 0)) {
        (void)di_close(qfd);
        return false;
    }

    /* Revalidate directory entry trust & identity right before AT_REMOVEDIR. */
    struct stat cur_qst;
    bool same_entry = (di_fstatat(apps_fd, quar_name, &cur_qst, AT_SYMLINK_NOFOLLOW) == 0) &&
                      S_ISDIR(cur_qst.st_mode) &&
                      di_perms_trusted(&cur_qst) &&
                      cur_qst.st_dev == qst.st_dev &&
                      cur_qst.st_ino == qst.st_ino;
    (void)di_close(qfd);
    if (!same_entry) {
        return false;
    }

#ifdef SHENG_DI_USERLAND_TEST
    if (g_test_ops && g_test_ops->pre_quarantine_rmdir_hook) {
        g_test_ops->pre_quarantine_rmdir_hook(quar_full);
    }
#endif

    if (di_unlinkat(apps_fd, quar_name, AT_REMOVEDIR) != 0 && errno != ENOENT) {
        /* Keep sidecar intact so retry positively identifies and finishes removing the empty directory! */
        return false;
    }

    /* ONLY AFTER AT_REMOVEDIR succeeded, unlink the verified sidecar file and check parent fsync! */
    char sidecar_name[160];
    if (format_sidecar_name(quar_name, sidecar_name, sizeof(sidecar_name))) {
        if (verify_quarantine_sidecar(apps_fd, quar_name, qst.st_dev, qst.st_ino)) {
            if (di_unlinkat(apps_fd, sidecar_name, 0) != 0 && errno != ENOENT) {
                return false;
            }
            if (di_fsync(apps_fd) != 0) {
                return false;
            }
        } else {
            struct stat sst;
            if (di_fstatat(apps_fd, sidecar_name, &sst, AT_SYMLINK_NOFOLLOW) == 0 || errno != ENOENT) {
                return false;
            }
        }
    }
    return true;
}

/* M1 + B1 + B3 + M11 + R3-M1 + R4-B3 + R4-M3: Reconcile interrupted temp sidecars, verified orphaned quarantines,
 * and orphan sidecars, AND remove canonical managed bundle with full ownership/permission trust checks. */
int sheng_di_internal_remove_bundle(const char *apps_dir, const char *bundle_name) {
    if (!apps_dir || !is_safe_single_name(bundle_name)) {
        return SHENG_DI_EXIT_ERR;
    }
    int open_err = 0;
    int apps_fd = open_canonical_dir_nofollow(apps_dir, &open_err);
    if (apps_fd < 0) {
        return SHENG_DI_EXIT_ERR;
    }
    struct stat ast;
    if (di_fstat(apps_fd, &ast) != 0 || !di_applications_dir_trusted(&ast)) {
        (void)di_close(apps_fd);
        return SHENG_DI_EXIT_ERR;
    }

    /* Phase A.0 (R4-M3): Recover/unlink any interrupted private .id.tmp.<16hex> temp sidecars
     * (ONLY trusted root-owned 0600 nlink==1 regular files; fail closed & preserve untrusted entries!). */
    {
        int tscan = di_openat(apps_fd, ".", O_RDONLY | O_DIRECTORY | O_NOFOLLOW | O_CLOEXEC, 0);
        if (tscan < 0) {
            (void)di_close(apps_fd);
            return SHENG_DI_EXIT_ERR;
        }
        DIR *tdir = fdopendir(tscan);
        if (!tdir) {
            (void)di_close(tscan);
            (void)di_close(apps_fd);
            return SHENG_DI_EXIT_ERR;
        }
        bool tmp_ok = true;
        bool unlinked_any_tmp = false;
        for (;;) {
            errno = 0;
            struct dirent *ent = readdir(tdir);
            if (ent == NULL) {
                if (errno != 0) tmp_ok = false;
                break;
            }
            char base_name[128];
            if (!is_valid_quarantine_tmp_sidecar_name(ent->d_name, base_name, sizeof(base_name))) {
                continue;
            }
            struct stat tst;
            if (di_fstatat(apps_fd, ent->d_name, &tst, AT_SYMLINK_NOFOLLOW) != 0) {
                if (errno != ENOENT) tmp_ok = false;
                continue;
            }
            if (!di_quarantine_tmp_sidecar_trusted(&tst)) {
                tmp_ok = false;
                continue;
            }
            if (di_unlinkat(apps_fd, ent->d_name, 0) != 0) {
                if (errno != ENOENT) tmp_ok = false;
            } else {
                unlinked_any_tmp = true;
            }
        }
        closedir(tdir);
        if (tmp_ok && unlinked_any_tmp && di_fsync(apps_fd) != 0) {
            tmp_ok = false;
        }
        if (!tmp_ok) {
            (void)di_close(apps_fd);
            return SHENG_DI_EXIT_ERR;
        }
    }

    /* Phase A.1: Reconcile verified incomplete quarantine directories with strict readdir error check. */
    int scan_fd = di_openat(apps_fd, ".", O_RDONLY | O_DIRECTORY | O_NOFOLLOW | O_CLOEXEC, 0);
    if (scan_fd < 0) {
        (void)di_close(apps_fd);
        return SHENG_DI_EXIT_ERR;
    }
    DIR *dir = fdopendir(scan_fd);
    if (!dir) {
        (void)di_close(scan_fd);
        (void)di_close(apps_fd);
        return SHENG_DI_EXIT_ERR;
    }
    bool quar_ok = true;
    for (;;) {
        errno = 0;
        struct dirent *ent = readdir(dir);
        if (ent == NULL) {
            if (errno != 0) {
                quar_ok = false;
            }
            break;
        }
        if (!is_valid_quarantine_name(ent->d_name)) {
            continue;
        }
        struct stat qst;
        if (di_fstatat(apps_fd, ent->d_name, &qst, AT_SYMLINK_NOFOLLOW) != 0) {
            if (errno != ENOENT) quar_ok = false;
            continue;
        }
        if (!S_ISDIR(qst.st_mode) || !di_perms_trusted(&qst)) {
            quar_ok = false;
            continue;
        }
        if (!finish_quarantined_bundle(apps_fd, apps_dir, ent->d_name, -1, true, qst.st_dev, qst.st_ino)) {
            quar_ok = false;
        }
    }
    closedir(dir);
    if (!quar_ok) {
        (void)di_close(apps_fd);
        return SHENG_DI_EXIT_ERR;
    }

    /* Phase A.2: Clean any trusted orphan quarantine sidecars whose directory is already ENOENT. */
    {
        int sscan = di_openat(apps_fd, ".", O_RDONLY | O_DIRECTORY | O_NOFOLLOW | O_CLOEXEC, 0);
        if (sscan < 0) {
            (void)di_close(apps_fd);
            return SHENG_DI_EXIT_ERR;
        }
        DIR *sdir = fdopendir(sscan);
        if (!sdir) {
            (void)di_close(sscan);
            (void)di_close(apps_fd);
            return SHENG_DI_EXIT_ERR;
        }
        bool sidecar_ok = true;
        bool unlinked_any_sidecar = false;
        for (;;) {
            errno = 0;
            struct dirent *ent = readdir(sdir);
            if (ent == NULL) {
                if (errno != 0) sidecar_ok = false;
                break;
            }
            char base_name[128];
            if (!is_valid_quarantine_sidecar_name(ent->d_name, base_name, sizeof(base_name))) {
                continue;
            }
            struct stat bst_chk;
            if (di_fstatat(apps_fd, base_name, &bst_chk, AT_SYMLINK_NOFOLLOW) == 0 || errno != ENOENT) {
                sidecar_ok = false;
                continue;
            }
            dev_t sdev = 0;
            ino_t sino = 0;
            if (!inspect_quarantine_sidecar_file(apps_fd, ent->d_name, &sdev, &sino)) {
                sidecar_ok = false;
                continue;
            }
            if (di_unlinkat(apps_fd, ent->d_name, 0) != 0) {
                if (errno != ENOENT) sidecar_ok = false;
            } else {
                unlinked_any_sidecar = true;
            }
        }
        closedir(sdir);
        if (sidecar_ok && unlinked_any_sidecar && di_fsync(apps_fd) != 0) {
            sidecar_ok = false;
        }
        if (!sidecar_ok) {
            (void)di_close(apps_fd);
            return SHENG_DI_EXIT_ERR;
        }
    }

    /* Phase B: Open canonical bundle, verify ownership/perms & ID, keep descriptor bound across RENAME_EXCL -> strip -> sidecar -> cleanup. */
    struct stat bst_pre;
    if (di_fstatat(apps_fd, bundle_name, &bst_pre, AT_SYMLINK_NOFOLLOW) != 0) {
        int err = errno;
        if (err != ENOENT) {
            (void)di_close(apps_fd);
            return SHENG_DI_EXIT_ERR;
        }
        goto verify_converged;
    }
    if (!S_ISDIR(bst_pre.st_mode) || !di_perms_trusted(&bst_pre)) {
        (void)di_close(apps_fd);
        return SHENG_DI_EXIT_ERR;
    }

    int bfd = di_openat(apps_fd, bundle_name, O_RDONLY | O_DIRECTORY | O_NOFOLLOW | O_CLOEXEC, 0);
    if (bfd < 0) {
        (void)di_close(apps_fd);
        return SHENG_DI_EXIT_ERR;
    }
    struct stat bst;
    if (di_fstat(bfd, &bst) != 0 || !S_ISDIR(bst.st_mode) || !di_perms_trusted(&bst) ||
        !verify_bundle_trust(apps_fd, bundle_name, bfd, BUNDLE_TRUST_STRICT_FULL, bst.st_dev, bst.st_ino)) {
        fprintf(stderr, "error: bundle ownership/CFBundleIdentifier verification failed\n");
        (void)di_close(bfd);
        (void)di_close(apps_fd);
        return SHENG_DI_EXIT_ERR;
    }

    pid_t self_pid = getpid();
    if (self_pid < 1 || (uint32_t)self_pid > SHENG_DI_MACOS_PID_MAX) {
        (void)di_close(bfd);
        (void)di_close(apps_fd);
        return SHENG_DI_EXIT_ERR;
    }

    char quar_name[128];
    bool quarantined = false;
    for (int attempt = 0; attempt < 8; attempt++) {
        uint8_t rnd[8];
        char hex[17];
        arc4random_buf(rnd, sizeof(rnd));
        static const char kHex[] = "0123456789abcdef";
        for (size_t i = 0; i < 8; i++) {
            hex[i * 2] = kHex[(rnd[i] >> 4) & 0x0fu];
            hex[i * 2 + 1] = kHex[rnd[i] & 0x0fu];
        }
        hex[16] = '\0';
        snprintf(quar_name, sizeof(quar_name), ".DynamicIsland.removing.%d.%s", (int)self_pid, hex);
        if (!is_valid_quarantine_name(quar_name)) {
            break;
        }
        if (di_renameatx_np(apps_fd, bundle_name, apps_fd, quar_name, RENAME_EXCL) == 0) {
            quarantined = true;
            break;
        }
        if (errno != EEXIST) {
            break;
        }
    }
    if (!quarantined) {
        (void)di_close(bfd);
        (void)di_close(apps_fd);
        return SHENG_DI_EXIT_ERR;
    }

    /* Confirm renamed entry matches verified open bfd, strip BOTH executables IMMEDIATELY, THEN write atomic sidecar! */
    struct stat post_qst;
    if (di_fstatat(apps_fd, quar_name, &post_qst, AT_SYMLINK_NOFOLLOW) != 0 ||
        !S_ISDIR(post_qst.st_mode) ||
        !di_perms_trusted(&post_qst) ||
        post_qst.st_dev != bst.st_dev || post_qst.st_ino != bst.st_ino) {
        (void)di_close(bfd);
        (void)di_close(apps_fd);
        return SHENG_DI_EXIT_ERR;
    }
    if (!strip_both_bundle_execs(bfd)) {
        (void)di_close(bfd);
        (void)di_close(apps_fd);
        return SHENG_DI_EXIT_ERR;
    }
    if (!write_quarantine_sidecar(apps_fd, quar_name, bst.st_dev, bst.st_ino)) {
        (void)di_close(bfd);
        (void)di_close(apps_fd);
        return SHENG_DI_EXIT_ERR;
    }

    /* finish_quarantined_bundle takes ownership of bfd and closes it. */
    if (!finish_quarantined_bundle(apps_fd, apps_dir, quar_name, bfd, true, bst.st_dev, bst.st_ino)) {
        (void)di_close(apps_fd);
        return SHENG_DI_EXIT_ERR;
    }

verify_converged:
    /* M11 + R3-M1 + R4-M3: Final convergence verification confirming bundle, quarantines, sidecars & temp sidecars are gone. */
    {
        struct stat chk;
        if (di_fstatat(apps_fd, bundle_name, &chk, AT_SYMLINK_NOFOLLOW) == 0 || errno != ENOENT) {
            (void)di_close(apps_fd);
            return SHENG_DI_EXIT_ERR;
        }
        int fscan = di_openat(apps_fd, ".", O_RDONLY | O_DIRECTORY | O_NOFOLLOW | O_CLOEXEC, 0);
        if (fscan < 0) {
            (void)di_close(apps_fd);
            return SHENG_DI_EXIT_ERR;
        }
        DIR *fdir = fdopendir(fscan);
        if (!fdir) {
            (void)di_close(fscan);
            (void)di_close(apps_fd);
            return SHENG_DI_EXIT_ERR;
        }
        bool clean = true;
        for (;;) {
            errno = 0;
            struct dirent *ent = readdir(fdir);
            if (ent == NULL) {
                if (errno != 0) clean = false;
                break;
            }
            char dummy_base[128];
            if (is_valid_quarantine_name(ent->d_name) ||
                is_valid_quarantine_sidecar_name(ent->d_name, dummy_base, sizeof(dummy_base)) ||
                is_valid_quarantine_tmp_sidecar_name(ent->d_name, dummy_base, sizeof(dummy_base))) {
                clean = false;
                break;
            }
        }
        closedir(fdir);
        (void)di_close(apps_fd);
        return clean ? SHENG_DI_EXIT_OK : SHENG_DI_EXIT_ERR;
    }
}

/* R3-B4: Native FD-relative managed binary removal walking /private -> var -> ngpu -> bin with O_NOFOLLOW
 * and trusted 0:0 non-writable directory checks; removes ONLY managed regular files and preserves bin dir. */
int sheng_di_internal_remove_managed_bins(void) {
    char priv_path[PATH_MAX];
    di_get_private_root(priv_path, sizeof(priv_path));

    static const struct {
        const char *comp;
        bool required;
    } kSteps[] = {
        { NULL, true },
        { "var", true },
        { "ngpu", false },
        { "bin", false }
    };

    int cur_fd = AT_FDCWD;
    for (size_t i = 0; i < sizeof(kSteps) / sizeof(kSteps[0]); i++) {
        const char *name = (i == 0) ? priv_path : kSteps[i].comp;
        int next_fd = -1;
        int step_err = 0;
        int rc = open_trusted_dir_step(cur_fd, name, kSteps[i].required, &next_fd, &step_err);
        if (cur_fd != AT_FDCWD) {
            (void)di_close(cur_fd);
        }
        if (rc == 0) {
            return SHENG_DI_EXIT_OK;
        }
        if (rc < 0) {
            return SHENG_DI_EXIT_ERR;
        }
        cur_fd = next_fd;
    }
    int bin_fd = cur_fd;

    static const char *const kBins[] = { "sheng-dynamic-island", "sheng-dynamic-islandd" };
    for (size_t i = 0; i < sizeof(kBins) / sizeof(kBins[0]); i++) {
        struct stat st;
        if (di_fstatat(bin_fd, kBins[i], &st, AT_SYMLINK_NOFOLLOW) != 0) {
            if (errno == ENOENT) {
                continue;
            }
            (void)di_close(bin_fd);
            return SHENG_DI_EXIT_ERR;
        }
        if (!S_ISREG(st.st_mode)) {
            (void)di_close(bin_fd);
            return SHENG_DI_EXIT_ERR;
        }
        if (di_unlinkat(bin_fd, kBins[i], 0) != 0 && errno != ENOENT) {
            (void)di_close(bin_fd);
            return SHENG_DI_EXIT_ERR;
        }
        if (di_fstatat(bin_fd, kBins[i], &st, AT_SYMLINK_NOFOLLOW) == 0 || errno != ENOENT) {
            (void)di_close(bin_fd);
            return SHENG_DI_EXIT_ERR;
        }
    }
    (void)di_close(bin_fd);
    return SHENG_DI_EXIT_OK;
}

static bool is_hex_lower_len(const char *s, size_t want_len) {
    if (!s || strlen(s) != want_len) {
        return false;
    }
    for (size_t i = 0; i < want_len; i++) {
        char ch = s[i];
        if (!((ch >= '0' && ch <= '9') || (ch >= 'a' && ch <= 'f'))) {
            return false;
        }
    }
    return true;
}

static bool is_valid_temp_lock_name(const char *name, const char *prefix) {
    size_t plen = strlen(prefix);
    return name && strncmp(name, prefix, plen) == 0 && is_hex_lower_len(name + plen, 16);
}

static bool is_recognized_user_support_entry(const char *name) {
    if (!name) return false;
    if (strcmp(name, "menubar.ready") == 0 || strcmp(name, "menubar.lock") == 0) {
        return true;
    }
    if (strncmp(name, ".menubar.ready.tmp.", 19) == 0 && is_hex_lower_len(name + 19, 32)) {
        return true;
    }
    if (is_valid_temp_lock_name(name, ".menubar.lock.tmp.")) {
        return true;
    }
    return false;
}

static bool lock_entry_matches(int dir_fd, const char *name, const struct stat *created,
                               bool require_trust, bool user_lock, uid_t uid) {
    struct stat cur;
    if (di_fstatat(dir_fd, name, &cur, AT_SYMLINK_NOFOLLOW) != 0 ||
        !same_inode(&cur, created) || !S_ISREG(cur.st_mode) || cur.st_nlink != 1) return false;
    if (!require_trust) return true;
    return user_lock ? di_user_lock_trusted(&cur, uid)
                     : di_expected_owner(&cur) && (cur.st_mode & 07777u) == 0600u;
}

/* R5-M3: Create & initialize a uniquely named private temporary lock with final ownership/mode BEFORE
 * exclusive atomic publication via RENAME_EXCL so canonical lock path NEVER appears with wrong owner/mode!
 * Returns opened published FD on success, -1 on error (sets *out_retry=true on EEXIST race). */
static int create_and_publish_lock_atomic(
    int dir_fd,
    const char *final_name,
    const char *tmp_prefix,
    bool is_user_lock,
    uid_t target_uid,
    gid_t target_gid,
    bool *out_retry)
{
    *out_retry = false;
    char tmp_name[96];
    int tfd = -1;
    for (int a = 0; a < 8; a++) {
        uint8_t rnd[8];
        char hex[17];
        arc4random_buf(rnd, sizeof(rnd));
        static const char kHex[] = "0123456789abcdef";
        for (size_t i = 0; i < 8; i++) {
            hex[i * 2] = kHex[(rnd[i] >> 4) & 0x0fu];
            hex[i * 2 + 1] = kHex[rnd[i] & 0x0fu];
        }
        hex[16] = '\0';
        int tn = snprintf(tmp_name, sizeof(tmp_name), "%s%s", tmp_prefix, hex);
        if (tn <= 0 || (size_t)tn >= sizeof(tmp_name)) {
            return -1;
        }
        tfd = di_openat(dir_fd, tmp_name, O_RDWR | O_CREAT | O_EXCL | O_NOFOLLOW | O_CLOEXEC, 0600);
        if (tfd >= 0) {
            break;
        }
        if (errno != EEXIST) {
            return -1;
        }
    }
    if (tfd < 0) {
        return -1;
    }

    struct stat tst;
    memset(&tst, 0, sizeof(tst));
    bool captured = di_fstat(tfd, &tst) == 0;
    bool init_ok = captured && S_ISREG(tst.st_mode) && tst.st_nlink == 1;
    if (init_ok && di_fchmod(tfd, 0600) != 0) {
        init_ok = false;
    }
#ifdef SHENG_DI_USERLAND_TEST
    if (init_ok) {
        bool do_chown = is_user_lock
            ? (geteuid() == 0 && !(g_test_ops && g_test_ops->relax_owner_check))
            : !(g_test_ops && g_test_ops->relax_owner_check);
        if (do_chown || (g_test_ops && g_test_ops->fchown_fn)) {
            if (di_fchown(tfd, target_uid, target_gid) != 0) {
                init_ok = false;
            }
        }
    }
#else
    if (init_ok && (!is_user_lock || geteuid() == 0)) {
        if (di_fchown(tfd, target_uid, target_gid) != 0) {
            init_ok = false;
        }
    }
#endif
    if (init_ok) {
        struct stat post_st;
        if (di_fstat(tfd, &post_st) != 0) {
            init_ok = false;
        } else {
            if (!same_inode(&post_st, &tst)) init_ok = false;
            bool meta_ok = is_user_lock
                ? di_user_lock_trusted(&post_st, target_uid)
                : (S_ISREG(post_st.st_mode) && di_expected_owner(&post_st) &&
                   ((post_st.st_mode & 07777u) == 0600u) && post_st.st_nlink == 1);
            if (!meta_ok) {
                init_ok = false;
            }
        }
    }

    if (init_ok && lock_entry_matches(dir_fd, tmp_name, &tst, true, is_user_lock, target_uid)) {
        if (di_renameatx_np(dir_fd, tmp_name, dir_fd, final_name, RENAME_EXCL) == 0) {
            if (lock_entry_matches(dir_fd, final_name, &tst, true, is_user_lock, target_uid)) return tfd;
            (void)di_close(tfd);
            return -1;
        }
        *out_retry = errno == EEXIST;
    }
    /* A failed first fstat may be transient. The still-open descriptor is authoritative. */
    if (!captured) captured = di_fstat(tfd, &tst) == 0;
    if (captured && lock_entry_matches(dir_fd, tmp_name, &tst, false, is_user_lock, target_uid))
        (void)di_unlinkat(dir_fd, tmp_name, 0);
    (void)di_close(tfd);
    return -1;
}

static bool cleanup_temp_locks_in_dir(int dir_fd, const char *tmp_prefix) {
    int scan_fd = di_openat(dir_fd, ".", O_RDONLY | O_DIRECTORY | O_NOFOLLOW | O_CLOEXEC, 0);
    if (scan_fd < 0) return false;
    DIR *dir = fdopendir(scan_fd);
    if (!dir) {
        (void)di_close(scan_fd);
        return false;
    }
    bool ok = true;
    for (;;) {
        errno = 0;
        struct dirent *ent = readdir(dir);
        if (ent == NULL) {
            if (errno != 0) ok = false;
            break;
        }
        if (!is_valid_temp_lock_name(ent->d_name, tmp_prefix)) continue;
        struct stat tst;
        if (di_fstatat(dir_fd, ent->d_name, &tst, AT_SYMLINK_NOFOLLOW) != 0) {
            if (errno != ENOENT) ok = false;
            continue;
        }
        if (S_ISREG(tst.st_mode) && tst.st_nlink == 1) {
            if (di_unlinkat(dir_fd, ent->d_name, 0) != 0 && errno != ENOENT) {
                ok = false;
            }
        } else {
            ok = false;
        }
    }
    closedir(dir);
    return ok;
}

/* R2 B2 + M11: Step 4 of --uninstall — MANDATORY exclusive lock acquisition & inode revalidation before ANY unlink! */
int sheng_di_internal_remove_data_dir(void) {
    char priv_path[PATH_MAX];
    di_get_private_root(priv_path, sizeof(priv_path));

    static const struct {
        const char *comp;
        bool required;
    } kSteps[] = {
        { NULL, true },
        { "var", true },
        { "db", true },
        { "unixnu", false }
    };

    int cur_fd = AT_FDCWD;
    for (size_t i = 0; i < sizeof(kSteps) / sizeof(kSteps[0]); i++) {
        const char *name = (i == 0) ? priv_path : kSteps[i].comp;
        int next_fd = -1;
        int step_err = 0;
        int rc = open_trusted_dir_step(cur_fd, name, kSteps[i].required, &next_fd, &step_err);
        if (cur_fd != AT_FDCWD) {
            (void)di_close(cur_fd);
        }
        if (rc == 0) {
            return SHENG_DI_EXIT_OK;
        }
        if (rc < 0) {
            return SHENG_DI_EXIT_ERR;
        }
        cur_fd = next_fd;
    }
    int unixnu_fd = cur_fd;

    int di_fd = -1;
    int step_err = 0;
    int drc = open_trusted_dir_step(unixnu_fd, "dynamic-island", false, &di_fd, &step_err);
    if (drc == 0) {
        (void)di_close(unixnu_fd);
        return SHENG_DI_EXIT_OK;
    }
    if (drc < 0) {
        (void)di_close(unixnu_fd);
        return SHENG_DI_EXIT_ERR;
    }

    /* Acquire & revalidate runtime lock matching writer's strict exact 0:0 0600 nlink==1 policy (R3-B2 + R4-M2 + R5-M3). */
    int lock_fd = -1;
    struct stat held_st;
    memset(&held_st, 0, sizeof(held_st));
    bool lock_acquired = false;
    for (int attempt = 0; attempt < 8; attempt++) {
        struct stat lst;
        int lrc = di_fstatat(di_fd, "lock", &lst, AT_SYMLINK_NOFOLLOW);
        if (lrc == 0) {
            if (!S_ISREG(lst.st_mode) ||
                !di_expected_owner(&lst) ||
                ((lst.st_mode & 07777u) != 0600u) ||
                lst.st_nlink != 1) {
                (void)di_close(di_fd);
                (void)di_close(unixnu_fd);
                return SHENG_DI_EXIT_ERR;
            }
            lock_fd = di_openat(di_fd, "lock", O_RDONLY | O_NOFOLLOW | O_NONBLOCK | O_CLOEXEC, 0);
            if (lock_fd < 0 && errno == ENOENT) {
                continue;
            }
        } else if (errno == ENOENT) {
            bool retry_eexist = false;
            lock_fd = create_and_publish_lock_atomic(
                di_fd, "lock", ".lock.tmp.", false, 0, 0, &retry_eexist);
            if (lock_fd < 0) {
                if (retry_eexist) {
                    continue;
                }
                (void)di_close(di_fd);
                (void)di_close(unixnu_fd);
                return SHENG_DI_EXIT_ERR;
            }
        } else {
            (void)di_close(di_fd);
            (void)di_close(unixnu_fd);
            return SHENG_DI_EXIT_ERR;
        }
        if (lock_fd < 0) {
            (void)di_close(di_fd);
            (void)di_close(unixnu_fd);
            return SHENG_DI_EXIT_ERR;
        }
        if (di_flock(lock_fd, LOCK_EX) != 0) {
            (void)di_close(lock_fd);
            (void)di_close(di_fd);
            (void)di_close(unixnu_fd);
            return SHENG_DI_EXIT_ERR;
        }
        struct stat cur_st;
        if (di_fstat(lock_fd, &held_st) == 0 &&
            S_ISREG(held_st.st_mode) &&
            di_expected_owner(&held_st) &&
            ((held_st.st_mode & 07777u) == 0600u) &&
            held_st.st_nlink == 1 &&
            di_fstatat(di_fd, "lock", &cur_st, AT_SYMLINK_NOFOLLOW) == 0 &&
            held_st.st_dev == cur_st.st_dev &&
            held_st.st_ino == cur_st.st_ino) {
            lock_acquired = true;
            break;
        }
        (void)di_close(lock_fd);
        lock_fd = -1;
    }
    if (!lock_acquired) {
        (void)di_close(di_fd);
        (void)di_close(unixnu_fd);
        return SHENG_DI_EXIT_ERR;
    }

    /* Now holding verified runtime lock inode: unlink managed items cleanly. */
    int sock_fd = di_openat(di_fd, "sock", O_RDONLY | O_DIRECTORY | O_NOFOLLOW | O_CLOEXEC, 0);
    if (sock_fd >= 0) {
        (void)di_unlinkat(sock_fd, "control.sock", 0);
        (void)di_close(sock_fd);
        (void)di_unlinkat(di_fd, "sock", AT_REMOVEDIR);
    } else if (errno != ENOENT) {
        (void)di_close(lock_fd);
        (void)di_close(di_fd);
        (void)di_close(unixnu_fd);
        return SHENG_DI_EXIT_ERR;
    }

    if (!cleanup_stale_state_tmps(di_fd) || !cleanup_temp_locks_in_dir(di_fd, ".lock.tmp.")) {
        (void)di_close(lock_fd);
        (void)di_close(di_fd);
        (void)di_close(unixnu_fd);
        return SHENG_DI_EXIT_ERR;
    }
    (void)di_unlinkat(di_fd, ".maintenance", 0);
    (void)di_unlinkat(di_fd, "state", 0);
    struct stat pre_ul;
    if (di_fstatat(di_fd, "lock", &pre_ul, AT_SYMLINK_NOFOLLOW) == 0 &&
        pre_ul.st_dev == held_st.st_dev && pre_ul.st_ino == held_st.st_ino) {
        (void)di_unlinkat(di_fd, "lock", 0);
    }

    (void)di_close(lock_fd);
    (void)di_close(di_fd);

    bool ok = (di_unlinkat(unixnu_fd, "dynamic-island", AT_REMOVEDIR) == 0 || errno == ENOENT);
    (void)di_close(unixnu_fd);
    return ok ? SHENG_DI_EXIT_OK : SHENG_DI_EXIT_ERR;
}

/* Validate the held leaf first, then each parent entry up to the freshly opened root.
 * A missing optional directory must still be absent in its pinned parent. */
static bool revalidate_user_home_chain(
    const char *home_dir, uid_t uid, int home, int lib, int support, int user,
    int prefs, int lock, const struct stat *expected_lock)
{
    canonical_walk_t walk;
    int fresh = begin_canonical_walk(home_dir, &walk);
    if (fresh < 0) return false;
    struct stat held, cur;
    bool ok = di_fstat(home, &held) == 0 && di_fstat(fresh, &cur) == 0 &&
              same_inode(&cur, &held) && cur.st_uid == uid;
    if (ok && expected_lock) {
        ok = di_fstat(lock, &held) == 0 && same_inode(&held, expected_lock) &&
             di_user_lock_trusted(&held, uid) &&
             di_fstatat(user, "menubar.lock", &cur, AT_SYMLINK_NOFOLLOW) == 0 &&
             same_inode(&cur, expected_lock) && di_user_lock_trusted(&cur, uid);
    }
    if (ok && user >= 0)
        ok = di_fstat(user, &cur) == 0 && cur.st_uid == uid;
    if (ok && support >= 0)
        ok = dir_entry_matches(support, "org.unixnu.dynamic-island", user);
    if (ok && lib >= 0)
        ok = dir_entry_matches(lib, "Application Support", support) &&
             (prefs < 0 || dir_entry_matches(lib, "Preferences", prefs));
    ok = ok && dir_entry_matches(home, "Library", lib) && canonical_walk_bound(&walk);
    close_canonical_walk(&walk);
    return ok;
}

/* R2 B2 + M4 + M11 + R4-B2 + R5-B1 + R5-M3: Step 5 of --uninstall — full canonical chain validation from
 * home -> Library -> Application Support -> org.unixnu.dynamic-island, crash-safe atomic temp-lock creation,
 * per-entry lock/chain revalidation, recognized-artifact-only removal, and lock held through AT_REMOVEDIR! */
int sheng_di_internal_clean_user_home(const char *home_dir, uid_t expected_uid) {
    if (!home_dir || expected_uid < 1u || expected_uid > (uid_t)UID_MAX) {
        return SHENG_DI_EXIT_ERR;
    }
    uid_t want_uid = expected_uid;
#ifdef SHENG_DI_USERLAND_TEST
    if (g_test_ops && g_test_ops->relax_owner_check) {
        want_uid = g_test_ops->expected_uid;
    }
#endif

    int home_fd = -1, lib_fd = -1, app_sup_fd = -1, di_user_fd = -1, lock_fd = -1;
    struct stat hst, lib_st, app_sup_st, di_user_st, held_lst;
    memset(&hst, 0, sizeof(hst));
    memset(&lib_st, 0, sizeof(lib_st));
    memset(&app_sup_st, 0, sizeof(app_sup_st));
    memset(&di_user_st, 0, sizeof(di_user_st));
    memset(&held_lst, 0, sizeof(held_lst));
    int pref_fd = -1;
    bool have_support_dir = false;
    bool chain_ready = false;

    /* Phase 1 (R5-B1 + R5-M3): Acquire full canonical chain + exclusive user lock with bounded retry. */
    for (int attempt = 0; attempt < 8; attempt++) {
        if (lock_fd >= 0) { (void)di_close(lock_fd); lock_fd = -1; }
        if (di_user_fd >= 0) { (void)di_close(di_user_fd); di_user_fd = -1; }
        if (app_sup_fd >= 0) { (void)di_close(app_sup_fd); app_sup_fd = -1; }
        if (lib_fd >= 0) { (void)di_close(lib_fd); lib_fd = -1; }
        if (home_fd >= 0) { (void)di_close(home_fd); home_fd = -1; }
        have_support_dir = false;

        int open_err = 0;
        home_fd = open_canonical_dir_nofollow(home_dir, &open_err);
        if (home_fd < 0) {
            return open_err == ENOENT ? sheng_di_internal_verify_user_cleaned(home_dir, expected_uid) : SHENG_DI_EXIT_ERR;
        }
        if (di_fstat(home_fd, &hst) != 0 || !S_ISDIR(hst.st_mode) || hst.st_uid != want_uid) {
            (void)di_close(home_fd);
            return SHENG_DI_EXIT_ERR;
        }

        lib_fd = di_openat(home_fd, "Library", O_RDONLY | O_DIRECTORY | O_NOFOLLOW | O_CLOEXEC, 0);
        if (lib_fd < 0) {
            int err = errno;
            (void)di_close(home_fd);
            return err == ENOENT ? sheng_di_internal_verify_user_cleaned(home_dir, expected_uid) : SHENG_DI_EXIT_ERR;
        }
        if (di_fstat(lib_fd, &lib_st) != 0 || !S_ISDIR(lib_st.st_mode)) {
            (void)di_close(lib_fd);
            (void)di_close(home_fd);
            return SHENG_DI_EXIT_ERR;
        }

        app_sup_fd = di_openat(lib_fd, "Application Support", O_RDONLY | O_DIRECTORY | O_NOFOLLOW | O_CLOEXEC, 0);
        if (app_sup_fd < 0) {
            if (errno == ENOENT) {
                have_support_dir = false;
                chain_ready = true;
                break;
            }
            (void)di_close(lib_fd);
            (void)di_close(home_fd);
            return SHENG_DI_EXIT_ERR;
        }
        if (di_fstat(app_sup_fd, &app_sup_st) != 0 || !S_ISDIR(app_sup_st.st_mode)) {
            break;
        }

        struct stat dst;
        if (di_fstatat(app_sup_fd, "org.unixnu.dynamic-island", &dst, AT_SYMLINK_NOFOLLOW) != 0) {
            if (errno == ENOENT) {
                have_support_dir = false;
                chain_ready = true;
                break;
            }
            break;
        }
        if (!S_ISDIR(dst.st_mode) || dst.st_uid != want_uid) {
            break;
        }
        di_user_fd = di_openat(app_sup_fd, "org.unixnu.dynamic-island",
                               O_RDONLY | O_DIRECTORY | O_NOFOLLOW | O_CLOEXEC, 0);
        if (di_user_fd < 0) {
            if (errno == ENOENT) continue;
            break;
        }
        if (di_fstat(di_user_fd, &di_user_st) != 0 ||
            !S_ISDIR(di_user_st.st_mode) ||
            di_user_st.st_uid != want_uid ||
            di_user_st.st_dev != dst.st_dev ||
            di_user_st.st_ino != dst.st_ino) {
            continue;
        }

        struct stat lst;
        int lrc = di_fstatat(di_user_fd, "menubar.lock", &lst, AT_SYMLINK_NOFOLLOW);
        if (lrc == 0) {
            if (!di_user_lock_trusted(&lst, want_uid)) {
                break;
            }
            lock_fd = di_openat(di_user_fd, "menubar.lock",
                                O_RDONLY | O_NOFOLLOW | O_NONBLOCK | O_CLOEXEC, 0);
            if (lock_fd < 0) {
                if (errno == ENOENT) continue;
                break;
            }
        } else if (errno == ENOENT) {
            /* R5-M3: Initialize private .menubar.lock.tmp.<16hex> with final user UID + 0600 BEFORE RENAME_EXCL! */
            bool retry_eexist = false;
            lock_fd = create_and_publish_lock_atomic(
                di_user_fd, "menubar.lock", ".menubar.lock.tmp.", true, want_uid, hst.st_gid, &retry_eexist);
            if (lock_fd < 0) {
                if (retry_eexist) continue;
                break;
            }
        } else {
            break;
        }

        if (di_flock(lock_fd, LOCK_EX) != 0) {
            break;
        }
        if (di_fstat(lock_fd, &held_lst) != 0 || !di_user_lock_trusted(&held_lst, want_uid)) {
            continue;
        }

        /* R5-B1: Revalidate FULL canonical chain home -> Library -> Application Support -> di_user -> lock AFTER flock! */
        if (revalidate_user_home_chain(home_dir, want_uid, home_fd, lib_fd, app_sup_fd,
                                       di_user_fd, pref_fd, lock_fd, &held_lst)) {
            have_support_dir = true;
            chain_ready = true;
            break;
        }
    }

    if (!chain_ready) {
        if (lock_fd >= 0) (void)di_close(lock_fd);
        if (di_user_fd >= 0) (void)di_close(di_user_fd);
        if (app_sup_fd >= 0) (void)di_close(app_sup_fd);
        if (lib_fd >= 0) (void)di_close(lib_fd);
        if (home_fd >= 0) (void)di_close(home_fd);
        return SHENG_DI_EXIT_ERR;
    }

    int ret = SHENG_DI_EXIT_ERR;

    /* Preflight every support entry while holding the validated lock, before deleting preferences. */
    if (have_support_dir && di_user_fd >= 0 && lock_fd >= 0) {
        if (!revalidate_user_home_chain(home_dir, want_uid, home_fd, lib_fd, app_sup_fd,
                                        di_user_fd, pref_fd, lock_fd, &held_lst)) {
            goto cleanup;
        }

        /* R5-B1: Read-only pre-validation pass — verify ALL entries are recognized regular single-link
         * artifacts BEFORE unlinking a single file (fail closed with ZERO partial deletion on unexpected files!). */
        {
            int vscan_fd = di_openat(di_user_fd, ".", O_RDONLY | O_DIRECTORY | O_NOFOLLOW | O_CLOEXEC, 0);
            if (vscan_fd < 0) {
                goto cleanup;
            }
            DIR *vdir = fdopendir(vscan_fd);
            if (!vdir) {
                (void)di_close(vscan_fd);
                goto cleanup;
            }
            bool all_recognized = true;
            for (;;) {
                errno = 0;
                struct dirent *vent = readdir(vdir);
                if (vent == NULL) {
                    if (errno != 0) all_recognized = false;
                    break;
                }
                if (strcmp(vent->d_name, ".") == 0 || strcmp(vent->d_name, "..") == 0) continue;
                if (!revalidate_user_home_chain(home_dir, want_uid, home_fd, lib_fd, app_sup_fd,
                                                di_user_fd, pref_fd, lock_fd, &held_lst) ||
                    !is_recognized_user_support_entry(vent->d_name)) {
                    all_recognized = false;
                    break;
                }
                struct stat vest;
                if (di_fstatat(di_user_fd, vent->d_name, &vest, AT_SYMLINK_NOFOLLOW) != 0) {
                    if (errno != ENOENT) {
                        all_recognized = false;
                        break;
                    }
                    continue;
                }
                if (!S_ISREG(vest.st_mode) || vest.st_nlink != 1) {
                    all_recognized = false;
                    break;
                }
            }
            if (closedir(vdir) != 0 || !all_recognized) {
                goto cleanup;
            }
        }
    }

    /* Phase 2 (R5-B1): Revalidate FULL canonical chain (including Preferences dir) IMMEDIATELY BEFORE Preferences deletion! */
    pref_fd = di_openat(lib_fd, "Preferences", O_RDONLY | O_DIRECTORY | O_NOFOLLOW | O_CLOEXEC, 0);
    int pref_err = errno;
    if (pref_fd >= 0) {
        struct stat pref_dir_st, pst;
        if (di_fstat(pref_fd, &pref_dir_st) != 0 || !S_ISDIR(pref_dir_st.st_mode)) {
            goto cleanup;
        }
        if (di_fstatat(pref_fd, "org.unixnu.dynamic-island.ui.plist", &pst, AT_SYMLINK_NOFOLLOW) == 0) {
            if (!S_ISREG(pst.st_mode)) {
                goto cleanup;
            }
            if (!revalidate_user_home_chain(home_dir, want_uid, home_fd, lib_fd, app_sup_fd,
                                            di_user_fd, pref_fd, lock_fd, have_support_dir ? &held_lst : NULL)) {
                goto cleanup;
            }
            if (di_unlinkat(pref_fd, "org.unixnu.dynamic-island.ui.plist", 0) != 0 && errno != ENOENT) {
                goto cleanup;
            }
        } else if (errno != ENOENT) {
            goto cleanup;
        }
        if (di_fstatat(pref_fd, "org.unixnu.dynamic-island.ui.plist", &pst, AT_SYMLINK_NOFOLLOW) == 0 ||
            errno != ENOENT) {
            goto cleanup;
        }
    } else if (pref_err != ENOENT) {
        goto cleanup;
    }

    /* Phase 3 keeps both branches pinned across enumeration and removal. */
    if (have_support_dir) {
        if (!revalidate_user_home_chain(home_dir, want_uid, home_fd, lib_fd, app_sup_fd,
                                        di_user_fd, pref_fd, lock_fd, &held_lst)) goto cleanup;
        int scan_fd = di_openat(di_user_fd, ".", O_RDONLY | O_DIRECTORY | O_NOFOLLOW | O_CLOEXEC, 0);
        if (scan_fd < 0) {
            goto cleanup;
        }
        DIR *dir = fdopendir(scan_fd);
        if (!dir) {
            (void)di_close(scan_fd);
            goto cleanup;
        }
        bool scan_ok = true;
        for (;;) {
            errno = 0;
            struct dirent *ent = readdir(dir);
            if (ent == NULL) {
                if (errno != 0) scan_ok = false;
                break;
            }
            if (strcmp(ent->d_name, ".") == 0 || strcmp(ent->d_name, "..") == 0) continue;
            if (!revalidate_user_home_chain(home_dir, want_uid, home_fd, lib_fd, app_sup_fd,
                                            di_user_fd, pref_fd, lock_fd, &held_lst)) {
                scan_ok = false;
                break;
            }
            if (strcmp(ent->d_name, "menubar.lock") == 0) continue;
            if (!is_recognized_user_support_entry(ent->d_name)) {
                /* R5-B1: NEVER delete unexpected entries; fail closed & preserve them untouched! */
                scan_ok = false;
                break;
            }
            struct stat est;
            if (di_fstatat(di_user_fd, ent->d_name, &est, AT_SYMLINK_NOFOLLOW) != 0) {
                if (errno != ENOENT) {
                    scan_ok = false;
                    break;
                }
                continue;
            }
            if (!S_ISREG(est.st_mode) || est.st_nlink != 1) {
                scan_ok = false;
                break;
            }
            if (!revalidate_user_home_chain(home_dir, want_uid, home_fd, lib_fd, app_sup_fd,
                                            di_user_fd, pref_fd, lock_fd, &held_lst)) {
                scan_ok = false;
                break;
            }
            if (di_unlinkat(di_user_fd, ent->d_name, 0) != 0 && errno != ENOENT) {
                scan_ok = false;
                break;
            }
        }
        if (closedir(dir) != 0 || !scan_ok) {
            goto cleanup;
        }

        /* The scan already removed ready. Never blindly unlink a late replacement. */
        struct stat vst;
        if (di_fstatat(di_user_fd, "menubar.ready", &vst, AT_SYMLINK_NOFOLLOW) == 0 ||
            errno != ENOENT ||
            !revalidate_user_home_chain(home_dir, want_uid, home_fd, lib_fd, app_sup_fd,
                                        di_user_fd, pref_fd, lock_fd, &held_lst)) goto cleanup;
        if (di_unlinkat(di_user_fd, "menubar.lock", 0) != 0 && errno != ENOENT) {
            goto cleanup;
        }

        bool ready_gone = (di_fstatat(di_user_fd, "menubar.ready", &vst, AT_SYMLINK_NOFOLLOW) != 0 && errno == ENOENT);
        bool lock_gone  = (di_fstatat(di_user_fd, "menubar.lock", &vst, AT_SYMLINK_NOFOLLOW) != 0 && errno == ENOENT);
        bool chain_still_ok = revalidate_user_home_chain(home_dir, want_uid, home_fd, lib_fd, app_sup_fd,
                                                         di_user_fd, pref_fd, lock_fd, NULL);
        if (!ready_gone || !lock_gone || !chain_still_ok) {
            goto cleanup;
        }

        /* Retain BOTH lock_fd AND di_user_fd open across AT_REMOVEDIR, closing ONLY AFTER removal! */
        int rmdir_rc = di_unlinkat(app_sup_fd, "org.unixnu.dynamic-island", AT_REMOVEDIR);
        int rmdir_err = errno;
        if (rmdir_rc != 0 && rmdir_err != ENOENT) goto cleanup;
        if (!revalidate_user_home_chain(home_dir, want_uid, home_fd, lib_fd, app_sup_fd,
                                        -1, pref_fd, -1, NULL)) goto cleanup;
    }

    ret = sheng_di_internal_verify_user_cleaned(home_dir, expected_uid);

cleanup:
    if (pref_fd >= 0) (void)di_close(pref_fd);
    if (lock_fd >= 0) (void)di_close(lock_fd);
    if (di_user_fd >= 0) (void)di_close(di_user_fd);
    if (app_sup_fd >= 0) (void)di_close(app_sup_fd);
    if (lib_fd >= 0) (void)di_close(lib_fd);
    if (home_fd >= 0) (void)di_close(home_fd);
    return ret;
}

/* A directory lost between lookup and open is absent only if its own slot is
 * still empty. Its siblings must always be checked independently. */
static bool open_optional_dir(int parent, const char *name, int *out) {
    struct stat st, opened;
    *out = -1;
    if (di_fstatat(parent, name, &st, AT_SYMLINK_NOFOLLOW) != 0) return errno == ENOENT;
    if (!S_ISDIR(st.st_mode)) return false;
    *out = di_openat(parent, name, O_RDONLY | O_DIRECTORY | O_NOFOLLOW | O_CLOEXEC, 0);
    if (*out < 0) {
        int err = errno;
        return err == ENOENT && dir_entry_matches(parent, name, -1);
    }
    return di_fstat(*out, &opened) == 0 && same_inode(&opened, &st);
}

/* R5-M5: Read-only native canonical walk verifying explicit ENOENT on all 4 user paths after defaults operations!
 * Distinguishes genuine ENOENT from ENOTDIR, ELOOP, EACCES, or residual entries. */
int sheng_di_internal_verify_user_cleaned(const char *home_dir, uid_t expected_uid) {
    if (!home_dir || expected_uid < 1u || expected_uid > (uid_t)UID_MAX) {
        return SHENG_DI_EXIT_ERR;
    }
    uid_t want_uid = expected_uid;
#ifdef SHENG_DI_USERLAND_TEST
    if (g_test_ops && g_test_ops->relax_owner_check) {
        want_uid = g_test_ops->expected_uid;
    }
#endif

    canonical_walk_t walk;
    int home = begin_canonical_walk(home_dir, &walk);
    if (home < 0) return errno == ENOENT ? SHENG_DI_EXIT_OK : SHENG_DI_EXIT_ERR;
    int lib = -1, prefs = -1, support = -1;
    struct stat st;
    bool ok = di_fstat(home, &st) == 0 && st.st_uid == want_uid &&
              open_optional_dir(home, "Library", &lib);
    if (ok && lib >= 0) {
        ok = open_optional_dir(lib, "Preferences", &prefs) &&
             open_optional_dir(lib, "Application Support", &support) &&
             (prefs < 0 || (di_fstatat(prefs, "org.unixnu.dynamic-island.ui.plist", &st,
                                       AT_SYMLINK_NOFOLLOW) < 0 && errno == ENOENT)) &&
             (support < 0 || dir_entry_matches(support, "org.unixnu.dynamic-island", -1)) &&
             dir_entry_matches(lib, "Preferences", prefs) &&
             dir_entry_matches(lib, "Application Support", support);
    }
    ok = ok && dir_entry_matches(home, "Library", lib) && canonical_walk_bound(&walk);
    if (support >= 0) (void)di_close(support);
    if (prefs >= 0) (void)di_close(prefs);
    if (lib >= 0) (void)di_close(lib);
    close_canonical_walk(&walk);
    return ok ? SHENG_DI_EXIT_OK : SHENG_DI_EXIT_ERR;
}

/* R2 M4 + m6: Canonical no-symlink component traversal + atomic lock-held absence verification. */
typedef enum {
    MENUBAR_PROBE_ABSENT = 0,
    MENUBAR_PROBE_READY,
    MENUBAR_PROBE_BUSY_NOT_READY,
    MENUBAR_PROBE_INSPECT_ERR
} menubar_probe_t;

static bool ready_record_matches(int dir, int lfd, const struct stat *lock, int rfd,
                                 const struct stat *before, uid_t uid, const char *expected_path) {
    struct stat ready, published;
    char buf[32];
    if (di_fstat(rfd, &ready) != 0 || !same_inode(&ready, before) || !di_user_lock_trusted(&ready, uid) ||
        ready.st_size <= 5 || ready.st_size >= (off_t)sizeof(buf)) return false;
    size_t n = 0;
    for (;;) {
        ssize_t got = di_read(rfd, buf + n, sizeof(buf) - n);
        if (got < 0) return false;
        if (got == 0) break;
        n += (size_t)got;
        if (n > (size_t)ready.st_size) return false;
    }
    uint32_t pid;
    char path[PROC_PIDPATHINFO_MAXSIZE] = {0};
    if (n != (size_t)ready.st_size || memcmp(buf, "pid=", 4) || buf[n-1] != '\n' ||
        !parse_u32_strict(buf + 4, n - 5, &pid) || pid <= 1 || pid > INT32_MAX ||
        di_proc_pidpath((pid_t)pid, path, sizeof(path)) <= 0 || strcmp(path, expected_path)) return false;
    if (di_fstatat(dir, "menubar.ready", &published, AT_SYMLINK_NOFOLLOW) != 0 ||
        !same_inode(&published, &ready) || published.st_size != ready.st_size ||
        !di_user_lock_trusted(&published, uid) ||
        !lock_entry_matches(dir, "menubar.lock", lock, true, true, uid)) return false;
    if (di_flock(lfd, LOCK_EX | LOCK_NB) == 0) {
        (void)di_flock(lfd, LOCK_UN);
        return false;
    }
    return errno == EWOULDBLOCK || errno == EAGAIN;
}

static menubar_probe_t probe_menubar_once(const char *home_dir, const char *expected_exec_path, bool check_exec) {
    /* Reject trailing slashes, empty components, ".", "..", and ANY symlink component (e.g. /tmp/, /var/). */
    int h_err = 0;
    int home_fd = open_canonical_dir_nofollow(home_dir, &h_err);
    if (home_fd < 0) {
        return MENUBAR_PROBE_INSPECT_ERR;
    }
    struct stat hst;
    if (di_fstat(home_fd, &hst) != 0 || !S_ISDIR(hst.st_mode)) {
        (void)di_close(home_fd);
        return MENUBAR_PROBE_INSPECT_ERR;
    }
    uid_t home_uid = hst.st_uid;

    static const char *const kComps[3] = { "Library", "Application Support", "org.unixnu.dynamic-island" };
    int cur = home_fd;
    for (size_t i = 0; i < 3; i++) {
        struct stat cst;
        if (di_fstatat(cur, kComps[i], &cst, AT_SYMLINK_NOFOLLOW) != 0) {
            int err = errno;
            (void)di_close(cur);
            return (err == ENOENT) ? MENUBAR_PROBE_ABSENT : MENUBAR_PROBE_INSPECT_ERR;
        }
        if (!S_ISDIR(cst.st_mode)) {
            (void)di_close(cur);
            return MENUBAR_PROBE_INSPECT_ERR;
        }
        int next = di_openat(cur, kComps[i], O_RDONLY | O_DIRECTORY | O_NOFOLLOW | O_CLOEXEC, 0);
        int open_err = errno;
        (void)di_close(cur);
        if (next < 0) {
            return (open_err == ENOENT) ? MENUBAR_PROBE_ABSENT : MENUBAR_PROBE_INSPECT_ERR;
        }
        cur = next;
    }
    int di_user_fd = cur;

    /* Probe menubar.lock and keep held lock descriptor across menubar.ready absence verification! */
    struct stat lst;
    if (di_fstatat(di_user_fd, "menubar.lock", &lst, AT_SYMLINK_NOFOLLOW) != 0) {
        int err = errno;
        if (err != ENOENT) {
            (void)di_close(di_user_fd);
            return MENUBAR_PROBE_INSPECT_ERR;
        }
        /* Lock absent: verify menubar.ready is ALSO absent, then confirm menubar.lock is still absent. */
        struct stat rst;
        if (di_fstatat(di_user_fd, "menubar.ready", &rst, AT_SYMLINK_NOFOLLOW) == 0) {
            (void)di_close(di_user_fd);
            return MENUBAR_PROBE_BUSY_NOT_READY;
        }
        if (errno != ENOENT) {
            (void)di_close(di_user_fd);
            return MENUBAR_PROBE_INSPECT_ERR;
        }
        if (di_fstatat(di_user_fd, "menubar.lock", &lst, AT_SYMLINK_NOFOLLOW) != 0 && errno == ENOENT) {
            (void)di_close(di_user_fd);
            return MENUBAR_PROBE_ABSENT;
        }
        (void)di_close(di_user_fd);
        return MENUBAR_PROBE_BUSY_NOT_READY;
    }

    if (!di_user_lock_trusted(&lst, home_uid)) {
        (void)di_close(di_user_fd);
        return MENUBAR_PROBE_INSPECT_ERR;
    }

    int lfd = di_openat(di_user_fd, "menubar.lock", O_RDONLY | O_NOFOLLOW | O_NONBLOCK | O_CLOEXEC, 0);
    if (lfd < 0) {
        int err = errno;
        (void)di_close(di_user_fd);
        /* Lock disappeared mid-probe: retry rather than assuming absent! */
        return (err == ENOENT) ? MENUBAR_PROBE_BUSY_NOT_READY : MENUBAR_PROBE_INSPECT_ERR;
    }

    if (di_flock(lfd, LOCK_EX | LOCK_NB) == 0) {
        /* Revalidate held lock matches current directory entry & trusted contract BEFORE declaring absence. */
        struct stat held_st, cur_st;
        if (di_fstat(lfd, &held_st) != 0 ||
            !di_user_lock_trusted(&held_st, home_uid) ||
            di_fstatat(di_user_fd, "menubar.lock", &cur_st, AT_SYMLINK_NOFOLLOW) != 0 ||
            held_st.st_dev != cur_st.st_dev || held_st.st_ino != cur_st.st_ino) {
            (void)di_close(lfd);
            (void)di_close(di_user_fd);
            return MENUBAR_PROBE_BUSY_NOT_READY;
        }
        /* WHILE STILL HOLDING LOCK_EX, check menubar.ready absence! */
        struct stat rst;
        menubar_probe_t out;
        if (di_fstatat(di_user_fd, "menubar.ready", &rst, AT_SYMLINK_NOFOLLOW) != 0) {
            out = (errno == ENOENT) ? MENUBAR_PROBE_ABSENT : MENUBAR_PROBE_INSPECT_ERR;
        } else {
            out = MENUBAR_PROBE_BUSY_NOT_READY;
        }
        (void)di_close(lfd);
        (void)di_close(di_user_fd);
        return out;
    }

    int flock_err = errno;
    if (flock_err != EWOULDBLOCK && flock_err != EAGAIN) {
        (void)di_close(lfd);
        (void)di_close(di_user_fd);
        return MENUBAR_PROBE_INSPECT_ERR;
    }

    /* Pin the contended lock through EOF, PID lookup and the final contention check. */
    menubar_probe_t result = MENUBAR_PROBE_BUSY_NOT_READY;
    struct stat held, before_ready;
    if (di_fstat(lfd, &held) != 0 || !di_user_lock_trusted(&held, home_uid) ||
        !same_inode(&held, &lst) ||
        !lock_entry_matches(di_user_fd, "menubar.lock", &held, true, true, home_uid)) {
        result = MENUBAR_PROBE_INSPECT_ERR;
    } else if (check_exec && di_fstatat(di_user_fd, "menubar.ready", &before_ready, AT_SYMLINK_NOFOLLOW) == 0 &&
               di_user_lock_trusted(&before_ready, home_uid)) {
        int rfd = di_openat(di_user_fd, "menubar.ready", O_RDONLY | O_NOFOLLOW | O_NONBLOCK | O_CLOEXEC, 0);
        if (rfd >= 0) {
            if (ready_record_matches(di_user_fd, lfd, &held, rfd, &before_ready, home_uid, expected_exec_path))
                result = MENUBAR_PROBE_READY;
            (void)di_close(rfd);
        } else if (errno != ENOENT) {
            result = MENUBAR_PROBE_INSPECT_ERR;
        }
    }
    (void)di_close(lfd);
    (void)di_close(di_user_fd);
    return result;
}

int sheng_di_internal_check_menubar_ready(
    const char *mode,
    const char *home_dir,
    const char *expected_exec_path,
    int timeout_ms)
{
    if (!mode || !home_dir || home_dir[0] != '/') {
        return SHENG_DI_EXIT_ERR;
    }
    bool expect_ready = false;
    if (strcmp(mode, "expect-ready") == 0) {
        expect_ready = true;
        if (!expected_exec_path || expected_exec_path[0] == '\0') {
            return SHENG_DI_EXIT_ERR;
        }
    } else if (strcmp(mode, "expect-absent") == 0) {
        expect_ready = false;
    } else {
        return SHENG_DI_EXIT_ERR;
    }

    if (timeout_ms < 0) timeout_ms = 0;
    uint64_t start = sheng_di_monotonic_ms();
    uint64_t deadline = start + (uint64_t)timeout_ms;

    for (uint64_t iter = 0; ; iter++) {
        if (iter > 0 && sheng_di_monotonic_ms() >= deadline) {
            break;
        }
        menubar_probe_t p = probe_menubar_once(home_dir, expected_exec_path, expect_ready);
        uint64_t after_probe = sheng_di_monotonic_ms();
        /* R4-m3: Reject a match observed AFTER deadline expiry (for timeout_ms > 0) and clamp sleep to remaining budget. */
        if (timeout_ms > 0 && after_probe >= deadline) {
            break;
        }
        if (expect_ready) {
            if (p == MENUBAR_PROBE_READY) {
                return SHENG_DI_EXIT_OK;
            }
        } else {
            if (p == MENUBAR_PROBE_ABSENT) {
                return SHENG_DI_EXIT_OK;
            }
        }
        if (after_probe >= deadline) {
            break;
        }
        uint64_t rem = deadline - after_probe;
        uint64_t sleep_ms = (rem > 50ull) ? 50ull : rem;
        usleep((useconds_t)(sleep_ms * 1000ull));
    }
    return SHENG_DI_EXIT_ERR;
}

/* R2 m1 + R3-m1: Validate non-root platform UID/GID limits and enforce the exact same
 * complete single-group credential postcondition on BOTH root and non-root paths. */
static bool drop_to_user_privs(bool drop_privs, uid_t uid, gid_t gid) {
    if (!drop_privs) {
        return true;
    }
    if (uid < 1u || uid > (uid_t)UID_MAX || gid > (gid_t)GID_MAX) {
        return false;
    }
    if (geteuid() == 0) {
        if (setgroups(1, &gid) != 0) {
            return false;
        }
        if (setgid(gid) != 0) {
            return false;
        }
        if (setuid(uid) != 0) {
            return false;
        }
    }
    if (geteuid() != uid || getuid() != uid || getegid() != gid || getgid() != gid) {
        return false;
    }
    gid_t cur_groups[16];
    int ng = getgroups(16, cur_groups);
    if (ng != 1 || cur_groups[0] != gid) {
        return false;
    }
    return true;
}

/* M4: Typed CFPreferences helpers with exact Swift CFBoolean semantics. */
int sheng_di_internal_read_menubar_pref(bool drop_privs, uid_t uid, gid_t gid) {
    if (!drop_to_user_privs(drop_privs, uid, gid)) {
        fprintf(stderr, "error: failed to drop privileges to %u:%u\n", (unsigned)uid, (unsigned)gid);
        return SHENG_DI_EXIT_ERR;
    }
    CFStringRef domain = CFSTR(SHENG_DI_PREF_DOMAIN);
    CFStringRef key = CFSTR(SHENG_DI_PREF_SHOW_MENUBAR);
    if (!CFPreferencesAppSynchronize(domain)) {
        puts("sync_failed");
        return SHENG_DI_EXIT_OK;
    }
    CFPropertyListRef val = CFPreferencesCopyAppValue(key, domain);
    if (val == NULL) {
        puts("true");
        return SHENG_DI_EXIT_OK;
    }
    bool enabled = true;
    if (CFGetTypeID(val) == CFBooleanGetTypeID()) {
        enabled = CFBooleanGetValue((CFBooleanRef)val);
    }
    CFRelease(val);
    puts(enabled ? "true" : "false");
    return SHENG_DI_EXIT_OK;
}

/* Returns 0 ONLY if CFPreferencesAppSynchronize succeeds AND domain has zero keys;
 * returns 1 if keys remain; returns 2 if CFPreferencesAppSynchronize or privilege drop failed. */
int sheng_di_internal_check_pref_absent(bool drop_privs, uid_t uid, gid_t gid) {
    if (!drop_to_user_privs(drop_privs, uid, gid)) {
        fprintf(stderr, "error: failed to drop privileges to %u:%u\n", (unsigned)uid, (unsigned)gid);
        return 2;
    }
    CFStringRef domain = CFSTR(SHENG_DI_PREF_DOMAIN);
    if (!CFPreferencesAppSynchronize(domain)) {
        fprintf(stderr, "error: CFPreferencesAppSynchronize failed while verifying pref deletion\n");
        return 2;
    }
    CFArrayRef keys = CFPreferencesCopyKeyList(domain, kCFPreferencesCurrentUser, kCFPreferencesAnyHost);
    if (keys == NULL) {
        return SHENG_DI_EXIT_OK;
    }
    CFIndex count = CFArrayGetCount(keys);
    CFRelease(keys);
    return (count == 0) ? SHENG_DI_EXIT_OK : SHENG_DI_EXIT_ERR;
}

/* R2 M10 + R3-M9 + R4-M10 + R4-m2: Monotonic-deadline bounded subprocess runner using posix_spawn
 * (POSIX_SPAWN_SETPGROUP | POSIX_SPAWN_CLOEXEC_DEFAULT | POSIX_SPAWN_SETSIGDEF), deadline-aware
 * POLLOUT/PIPE_BUF stdout forwarding (zero mutation of caller STDOUT_FILENO flags), explicit
 * EPIPE/write-error surfacing, and explicit child-ownership state (zero signaling after ECHILD). */
typedef enum {
    RUN_CHILD_RUNNING = 0,
    RUN_CHILD_EXITED_UNREAPED,
    RUN_CHILD_LOST
} run_child_state_t;

typedef enum {
    STDOUT_MODE_POLLABLE = 0,  /* pipe / socket / FIFO / pollable device */
    STDOUT_MODE_DIRECT,        /* confirmed writable /dev/null, regular file, or valid non-pollable Darwin device */
    STDOUT_MODE_INVALID        /* closed/EBADF or read-only STDOUT_FILENO */
} stdout_forward_mode_t;

static stdout_forward_mode_t classify_stdout_mode(void) {
    struct stat st;
    if (fstat(STDOUT_FILENO, &st) != 0) {
        return STDOUT_MODE_INVALID;
    }
    int fl = fcntl(STDOUT_FILENO, F_GETFL, 0);
    if (fl < 0) {
        return STDOUT_MODE_INVALID;
    }
    int acc = fl & O_ACCMODE;
    if (acc != O_WRONLY && acc != O_RDWR) {
        return STDOUT_MODE_INVALID;
    }
    /* R5-M7: Darwin poll(2) returns POLLNVAL on valid /dev/null and some character devices;
     * handle /dev/null, regular files, and valid non-pollable character devices directly! */
    if (S_ISREG(st.st_mode)) {
        return STDOUT_MODE_DIRECT;
    }
    if (S_ISCHR(st.st_mode)) {
        struct stat dn_st;
        if (stat("/dev/null", &dn_st) == 0 && S_ISCHR(dn_st.st_mode) && st.st_rdev == dn_st.st_rdev) {
            return STDOUT_MODE_DIRECT;
        }
        struct pollfd ptest;
        ptest.fd = STDOUT_FILENO;
        ptest.events = POLLOUT;
        ptest.revents = 0;
        int pt = poll(&ptest, 1, 0);
        if (pt > 0 && (ptest.revents & POLLNVAL) != 0) {
            return STDOUT_MODE_DIRECT;
        }
    }
    return STDOUT_MODE_POLLABLE;
}

static void flush_stdout_bounded(
    stdout_forward_mode_t stdout_mode,
    const char *out_buf,
    size_t *out_pos,
    size_t *out_len,
    bool *stdout_failed,
    uint64_t stop_ms)
{
    while (*out_pos < *out_len && !*stdout_failed) {
        if (sheng_di_monotonic_ms() >= stop_ms) {
            return;
        }
        if (stdout_mode == STDOUT_MODE_INVALID) {
            *stdout_failed = true;
            *out_pos = 0;
            *out_len = 0;
            return;
        }
        if (stdout_mode == STDOUT_MODE_POLLABLE) {
            struct pollfd wpfd;
            wpfd.fd = STDOUT_FILENO;
            wpfd.events = POLLOUT;
            wpfd.revents = 0;
            int prc = poll(&wpfd, 1, 0);
            if (prc < 0) {
                if (errno == EINTR) continue;
                *stdout_failed = true;
                *out_pos = 0;
                *out_len = 0;
                return;
            }
            if (prc == 0) {
                return;
            }
            if ((wpfd.revents & (POLLERR | POLLHUP | POLLNVAL)) != 0) {
                *stdout_failed = true;
                *out_pos = 0;
                *out_len = 0;
                return;
            }
            if ((wpfd.revents & POLLOUT) == 0) {
                return;
            }
        }
        size_t rem = *out_len - *out_pos;
        size_t chunk = (stdout_mode == STDOUT_MODE_POLLABLE && rem > (size_t)PIPE_BUF) ? (size_t)PIPE_BUF : rem;
        ssize_t w = write(STDOUT_FILENO, out_buf + *out_pos, chunk);
        if (w > 0) {
            *out_pos += (size_t)w;
            if (*out_pos == *out_len) {
                *out_pos = 0;
                *out_len = 0;
            }
            continue;
        }
        if (w < 0 && errno == EINTR) {
            continue;
        }
        *stdout_failed = true;
        *out_pos = 0;
        *out_len = 0;
        return;
    }
}

static void pump_child_pipe_bounded(
    stdout_forward_mode_t stdout_mode,
    int *rfd,
    bool *eof_seen,
    bool *pipe_read_failed,
    char *out_buf,
    size_t out_cap,
    size_t *out_pos,
    size_t *out_len,
    bool *stdout_failed,
    bool discard_only,
    uint64_t stop_ms)
{
    while (sheng_di_monotonic_ms() < stop_ms) {
        if (!discard_only && *out_pos < *out_len && !*stdout_failed) {
            flush_stdout_bounded(stdout_mode, out_buf, out_pos, out_len, stdout_failed, stop_ms);
            if (*out_pos < *out_len && !*stdout_failed) {
                return;
            }
        }
        if (*rfd < 0 || *eof_seen || *pipe_read_failed) {
            return;
        }
        ssize_t r = di_read(*rfd, out_buf, out_cap);
        if (r > 0) {
            if (discard_only || *stdout_failed) {
                *out_pos = 0;
                *out_len = 0;
                continue;
            }
            *out_pos = 0;
            *out_len = (size_t)r;
            flush_stdout_bounded(stdout_mode, out_buf, out_pos, out_len, stdout_failed, stop_ms);
            if (*out_pos < *out_len && !*stdout_failed) {
                return;
            }
            continue;
        }
        if (r == 0) {
            *eof_seen = true;
            (void)close(*rfd);
            *rfd = -1;
            return;
        }
        if (errno == EINTR) {
            continue;
        }
        if (errno == EAGAIN || errno == EWOULDBLOCK) {
            return;
        }
        /* R5-M8: Record unexpected pipe read error separately from clean EOF! */
        *pipe_read_failed = true;
        (void)close(*rfd);
        *rfd = -1;
        return;
    }
}

static void poll_child_exit_nowait(pid_t pid, run_child_state_t *child_state) {
    if (*child_state != RUN_CHILD_RUNNING) {
        return;
    }
    siginfo_t si;
    memset(&si, 0, sizeof(si));
    int wrc = waitid(P_PID, (id_t)pid, &si, WEXITED | WNOHANG | WNOWAIT);
    if (wrc == 0) {
        if (si.si_pid == pid) {
            *child_state = RUN_CHILD_EXITED_UNREAPED;
        }
        return;
    }
    if (errno == EINTR) {
        return;
    }
    *child_state = RUN_CHILD_LOST;
}

int sheng_di_internal_run_bounded(uint64_t timeout_ms, char *const argv[]) {
    if (!argv || !argv[0] || argv[0][0] == '\0') {
        return SHENG_DI_EXIT_USAGE;
    }
    if (timeout_ms == 0) {
        return 124;
    }
    uint64_t start = sheng_di_monotonic_ms();
    uint64_t deadline = start + timeout_ms;
    uint64_t grace = (timeout_ms >= 50ull) ? (timeout_ms / 5ull) : 0ull;
    if (grace > 120ull) {
        grace = 120ull;
    }
    uint64_t soft_deadline = deadline - grace;

    stdout_forward_mode_t stdout_mode = classify_stdout_mode();

    struct sigaction ign_pipe, old_pipe;
    memset(&ign_pipe, 0, sizeof(ign_pipe));
    memset(&old_pipe, 0, sizeof(old_pipe));
    ign_pipe.sa_handler = SIG_IGN;
    sigemptyset(&ign_pipe.sa_mask);
    bool restored_sigpipe = (sigaction(SIGPIPE, &ign_pipe, &old_pipe) == 0);

    int out_pipe[2] = { -1, -1 };
    int rc = 126;
    int rfd = -1;
    bool fa_init = false;
    bool attr_init = false;
    posix_spawn_file_actions_t fa;
    posix_spawnattr_t attr;

    if (pipe(out_pipe) != 0) {
        goto done;
    }
    int rfl = fcntl(out_pipe[0], F_GETFL, 0);
    if (fcntl(out_pipe[0], F_SETFD, FD_CLOEXEC) != 0 ||
        fcntl(out_pipe[1], F_SETFD, FD_CLOEXEC) != 0 ||
        rfl < 0 ||
        fcntl(out_pipe[0], F_SETFL, rfl | O_NONBLOCK) != 0) {
        goto done;
    }

    if (posix_spawn_file_actions_init(&fa) != 0) {
        goto done;
    }
    fa_init = true;
    if (posix_spawn_file_actions_addopen(&fa, STDIN_FILENO, "/dev/null", O_RDONLY, 0) != 0 ||
        posix_spawn_file_actions_adddup2(&fa, out_pipe[1], STDOUT_FILENO) != 0 ||
        posix_spawn_file_actions_adddup2(&fa, out_pipe[1], STDERR_FILENO) != 0) {
        goto done;
    }

    if (posix_spawnattr_init(&attr) != 0) {
        goto done;
    }
    attr_init = true;
    sigset_t sigdef_set;
    sigemptyset(&sigdef_set);
    sigaddset(&sigdef_set, SIGPIPE);
    short sp_flags = POSIX_SPAWN_SETPGROUP | POSIX_SPAWN_CLOEXEC_DEFAULT | POSIX_SPAWN_SETSIGDEF;
    if (posix_spawnattr_setflags(&attr, sp_flags) != 0 ||
        posix_spawnattr_setpgroup(&attr, 0) != 0 ||
        posix_spawnattr_setsigdefault(&attr, &sigdef_set) != 0) {
        goto done;
    }

    pid_t pid = -1;
    int sp_err = posix_spawn(&pid, argv[0], &fa, &attr, argv, environ);
    posix_spawn_file_actions_destroy(&fa);
    fa_init = false;
    posix_spawnattr_destroy(&attr);
    attr_init = false;

    if (sp_err != 0 || pid <= 0) {
        rc = (sp_err == ENOENT || sp_err == ENOTDIR || sp_err == EACCES || sp_err == ENOEXEC) ? 127 : 126;
        goto done;
    }

    (void)close(out_pipe[1]);
    out_pipe[1] = -1;
    rfd = out_pipe[0];
    out_pipe[0] = -1;

    run_child_state_t child_state = RUN_CHILD_RUNNING;
    bool eof_seen = false;
    bool pipe_read_failed = false;
    bool stdout_failed = false;
    char out_buf[4096];
    size_t out_pos = 0;
    size_t out_len = 0;
    int status = 0;

    while (true) {
        pump_child_pipe_bounded(
            stdout_mode, &rfd, &eof_seen, &pipe_read_failed,
            out_buf, sizeof(out_buf), &out_pos, &out_len,
            &stdout_failed, false, soft_deadline);

        poll_child_exit_nowait(pid, &child_state);
        if (child_state == RUN_CHILD_LOST) {
            rc = SHENG_DI_EXIT_ERR;
            goto done;
        }

        if (child_state == RUN_CHILD_EXITED_UNREAPED &&
            (eof_seen || pipe_read_failed) &&
            (out_pos == out_len || stdout_failed || pipe_read_failed)) {
            pid_t wr = -1;
            for (int tries = 0; tries < SHENG_DI_EINTR_MAX_RETRIES; tries++) {
                wr = waitpid(pid, &status, 0);
                if (wr >= 0 || errno != EINTR) {
                    break;
                }
            }
            if (sheng_di_monotonic_ms() >= deadline) {
                rc = 124;
                goto done;
            }
            if (wr != pid || stdout_failed || pipe_read_failed) {
                rc = SHENG_DI_EXIT_ERR;
                goto done;
            }
            if (WIFEXITED(status)) {
                rc = WEXITSTATUS(status);
            } else if (WIFSIGNALED(status)) {
                rc = 128 + WTERMSIG(status);
            } else {
                rc = SHENG_DI_EXIT_ERR;
            }
            goto done;
        }

        uint64_t now = sheng_di_monotonic_ms();
        if (now >= soft_deadline) {
            break;
        }
        uint64_t rem = soft_deadline - now;
        int wait_ms = (int)(rem > 10ull ? 10ull : rem);
        if (!stdout_failed && out_pos < out_len && stdout_mode == STDOUT_MODE_POLLABLE) {
            struct pollfd wpfd;
            wpfd.fd = STDOUT_FILENO;
            wpfd.events = POLLOUT;
            wpfd.revents = 0;
            int prc = poll(&wpfd, 1, wait_ms);
            if (prc > 0 && (wpfd.revents & (POLLERR | POLLHUP | POLLNVAL)) != 0) {
                stdout_failed = true;
                out_pos = 0;
                out_len = 0;
            } else if (prc < 0 && errno != EINTR) {
                stdout_failed = true;
                out_pos = 0;
                out_len = 0;
            }
        } else if (!eof_seen && !pipe_read_failed && rfd >= 0) {
            struct pollfd pfd;
            pfd.fd = rfd;
            pfd.events = POLLIN;
            pfd.revents = 0;
            (void)poll(&pfd, 1, wait_ms);
        } else {
            usleep((useconds_t)((wait_ms > 5 ? 5 : wait_ms) * 1000));
        }
    }

    /* Timed out (child alive, descendant holding pipe, or caller stdout stalled past budget!):
     * pid is STILL UNREAPED (RUN_CHILD_RUNNING or RUN_CHILD_EXITED_UNREAPED) so PGID -pid is strictly reserved. */
    if (kill(-pid, SIGTERM) != 0) {
        (void)kill(pid, SIGTERM);
    }
    uint64_t term_end = sheng_di_monotonic_ms() + (grace / 2ull);
    if (term_end > deadline) term_end = deadline;
    while (true) {
        pump_child_pipe_bounded(
            stdout_mode, &rfd, &eof_seen, &pipe_read_failed,
            out_buf, sizeof(out_buf), &out_pos, &out_len,
            &stdout_failed, true, term_end);
        poll_child_exit_nowait(pid, &child_state);
        if (child_state == RUN_CHILD_LOST) {
            rc = SHENG_DI_EXIT_ERR;
            goto done;
        }
        if (child_state == RUN_CHILD_EXITED_UNREAPED && (eof_seen || pipe_read_failed)) {
            break;
        }
        uint64_t now = sheng_di_monotonic_ms();
        if (now >= term_end) {
            break;
        }
        uint64_t rem = term_end - now;
        int wait_ms = (int)(rem > 5ull ? 5ull : rem);
        if (!eof_seen && !pipe_read_failed && rfd >= 0) {
            struct pollfd pfd;
            pfd.fd = rfd;
            pfd.events = POLLIN;
            pfd.revents = 0;
            (void)poll(&pfd, 1, wait_ms);
        } else {
            usleep((useconds_t)(wait_ms * 1000));
        }
    }

    poll_child_exit_nowait(pid, &child_state);
    if (child_state == RUN_CHILD_LOST) {
        rc = SHENG_DI_EXIT_ERR;
        goto done;
    }
    if (kill(-pid, SIGKILL) != 0) {
        (void)kill(pid, SIGKILL);
    }
    if (rfd >= 0) {
        (void)close(rfd);
        rfd = -1;
    }
    while (true) {
        pid_t w = waitpid(pid, &status, WNOHANG);
        if (w == pid || (w < 0 && errno != EINTR)) {
            rc = 124;
            goto done;
        }
        uint64_t now = sheng_di_monotonic_ms();
        if (now >= deadline) {
            break;
        }
        uint64_t rem = deadline - now;
        usleep((useconds_t)((rem > 5ull ? 5ull : rem) * 1000ull));
    }
    rc = 124;

done:
    if (fa_init) posix_spawn_file_actions_destroy(&fa);
    if (attr_init) posix_spawnattr_destroy(&attr);
    if (out_pipe[0] >= 0) (void)close(out_pipe[0]);
    if (out_pipe[1] >= 0) (void)close(out_pipe[1]);
    if (rfd >= 0) (void)close(rfd);
    if (restored_sigpipe) (void)sigaction(SIGPIPE, &old_pipe, NULL);
    return rc;
}
