#!/usr/bin/env python3
# SPDX-License-Identifier: BSD-2-Clause-Patent
"""Comprehensive host test suite for macOS 27.3 Dynamic Island userland components.

Covers Spec §6.2.C Row 15 and all R1 + R2 review regressions (B1-B5, M1-M14, m1-m6)
under both Homebrew Python 3.x and macOS system /usr/bin/python3 (3.9.6).
"""

from __future__ import annotations

import fcntl
import json
import os
import plistlib
import re
import select
import shutil
import stat
import subprocess
import sys
import tempfile
import textwrap
import time
from pathlib import Path
from typing import Optional

HERE = Path(__file__).resolve().parent
REPO_ROOT = HERE.parent.parent
KERNEL_POLICY_H = REPO_ROOT / "UniXNU-sheng-pr-dynamic-island" / "package" / "ShengDynamicIslandPolicy.h"


C_HARNESS = r'''
#define _DARWIN_C_SOURCE 1

#include "DynamicIslandCore.h"

#include <assert.h>
#include <dirent.h>
#include <errno.h>
#include <fcntl.h>
#include <poll.h>
#include <pthread.h>
#include <signal.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <sys/file.h>
#include <sys/socket.h>
#include <sys/stat.h>
#include <sys/ucred.h>
#include <sys/un.h>
#include <sys/wait.h>
#include <unistd.h>

static char g_root[PATH_MAX];
static char g_sock_override[PATH_MAX];
static int g_sysctl_int_rc = 0;
static int g_sysctl_int_val = 1;
static size_t g_sysctl_int_len = sizeof(int);
static int g_sysctl_int_errno = 0;
static int g_sysctl_diag_rc = 0;
static char g_sysctl_diag_str[512];
static bool g_sysctl_diag_omit_nul = false;
static int g_sysctl_diag_errno = 0;

static bool g_ioreg_ok = true;
static bool g_ioreg_has_sub = true;
static uint32_t g_ioreg_sub = 1986;
static bool g_ioreg_sub_bad = false;
static bool g_ioreg_has_occ = true;
static uint32_t g_ioreg_occ = 1;
static bool g_ioreg_occ_bad = false;

static uid_t g_console_uid = 501;
static bool g_console_is_chr = true;
static int g_admin_rc = 0;
static int g_admin_member = 1;

static bool g_peercred_custom = false;
static struct xucred g_peercred_val;
static socklen_t g_peercred_len = sizeof(struct xucred);
static int g_peercred_rc = 0;

static int g_eintr_openat_left = 0;
static int g_eintr_fstat_left = 0;
static int g_eintr_fstatat_left = 0;
static int g_eintr_read_left = 0;
static int g_eintr_write_left = 0;
static int g_eintr_fsync_left = 0;
static int g_eintr_flock_left = 0;
static int g_eintr_read_delay_ms = 0;

static const char *g_fail_openat_name = NULL;
static int g_fail_openat_errno = 0;
static bool g_fail_flock = false;

static bool g_fail_tmp_close = false;
static int g_tracked_tmp_fd = -1;
static int g_tracked_tmp_close_calls = 0;

static bool g_fail_dir_fsync = false;
static int g_fsync_count = 0;

static bool g_switch_console_post_fsync = false;
static uid_t g_switch_console_new_uid = 502;

static bool g_fail_setsockopt = false;
static int g_partial_write_bytes = -1;

static bool g_observed_quar_0000 = false;
static bool g_observed_pre_rmdir = false;
static int g_fail_rmdir_once = 0;
static const char *g_fail_openat_suffix = NULL;
static int g_fail_openat_suffix_errno = 0;
static int g_flock_notify_fd = -1;
static int g_quiesce_inject_err_skip = 0;
static int g_quiesce_inject_err_count = 0;
static pid_t g_pidpath_hook_pid = -1;
static int g_pidpath_hook_errno = 0;
static pid_t g_phase_err_pid = -1;
static int g_phase_err_phase = 0;
static int g_phase_err_count = 0;

/* Round 4 + Round 5 deterministic fault/observation hooks */
static const char *g_fail_fstatat_name = NULL;
static int g_fail_fstatat_errno = 0;
static const char *g_fail_unlinkat_name = NULL;
static int g_fail_unlinkat_errno = 0;
static int g_fail_fchown_once = 0;
static int g_fail_temp_lock_fstat_once = 0;
static int g_tracked_temp_lock_fd = -1;
static int g_fail_fsync_once_fd = -1;
static int g_fail_renameatx_once = 0;
static pid_t g_plist_open_mutate_pid = -1;
static int g_plist_open_skip = 0;
static bool g_plist_open_mutated = false;
static bool g_plist_open_returned_unrelated = false;
static const char *g_spoof_uid_name = NULL;
static int g_spoof_uid_skip = 0;
static uid_t g_spoof_uid_val = 0;
static int g_spoof_uid_fd = -1;
static const char *g_spoof_gid_prefix = NULL;
static gid_t g_spoof_gid_val = 0;
static int g_spoof_gid_fd = -1;
static const char *g_rebind_parent_dir = NULL;
static const char *g_rebind_backup_dir = NULL;
static bool g_rebind_triggered = false;
static const char *g_rebind_appsup_lib = NULL;
static const char *g_rebind_appsup_backup = NULL;
static bool g_rebind_appsup_triggered = false;
static const char *g_rebind_phase3_appsup = NULL;
static const char *g_rebind_phase3_backup = NULL;
static int g_rebind_phase3_skip = 0;
static bool g_rebind_phase3_triggered = false;
static const char *g_contend_hook_lock_path = NULL;
static const char *g_contend_hook_hl_path = NULL;
static int g_contend_hook_action = 0; /* 1=chmod 0666, 2=hardlink, 3=spoof uid=0, 4=rebind inode */
static int g_read_eio_after_bytes = -1;
static int g_tracked_user_lock_fd = -1;
static bool g_track_user_lock_open = false;
static bool g_observed_lock_held_on_rmdir = false;
static int g_user_flock_calls = 0;

static int mock_sysctl_int(int *out_val, size_t *out_len, int *out_errno) {
    *out_val = g_sysctl_int_val;
    *out_len = g_sysctl_int_len;
    *out_errno = g_sysctl_int_errno;
    return g_sysctl_int_rc;
}

static int mock_sysctl_diag(char *out_buf, size_t cap, size_t *out_len, int *out_errno) {
    *out_errno = g_sysctl_diag_errno;
    if (g_sysctl_diag_rc != 0) {
        *out_len = 0;
        return g_sysctl_diag_rc;
    }
    size_t n = strlen(g_sysctl_diag_str);
    if (g_sysctl_diag_omit_nul) {
        if (n > cap) { *out_errno = ENOMEM; return -1; }
        memcpy(out_buf, g_sysctl_diag_str, n);
        *out_len = n;
        return 0;
    }
    if (n + 1 > cap) { *out_errno = ENOMEM; return -1; }
    memcpy(out_buf, g_sysctl_diag_str, n + 1);
    *out_len = n + 1;
    return 0;
}

static int mock_ioreg(bool *out_lookup_ok,
                      bool *out_has_sub, uint32_t *out_sub, bool *out_sub_bad_type,
                      bool *out_has_occ, uint32_t *out_occ, bool *out_occ_bad_type) {
    *out_lookup_ok = g_ioreg_ok;
    *out_has_sub = g_ioreg_has_sub;
    *out_sub = g_ioreg_sub;
    *out_sub_bad_type = g_ioreg_sub_bad;
    *out_has_occ = g_ioreg_has_occ;
    *out_occ = g_ioreg_occ;
    *out_occ_bad_type = g_ioreg_occ_bad;
    return 0;
}

static int mock_console_uid(uid_t *out_uid, bool *out_is_chr) {
    *out_uid = g_console_uid;
    *out_is_chr = g_console_is_chr;
    return 0;
}

static int mock_admin_check(uid_t uid, int *out_is_admin) {
    (void)uid;
    *out_is_admin = g_admin_member;
    return g_admin_rc;
}

static int mock_peercred(int fd, struct xucred *cred, socklen_t *len) {
    if (g_peercred_custom) {
        *cred = g_peercred_val;
        *len = g_peercred_len;
        return g_peercred_rc;
    }
    return getsockopt(fd, SOL_LOCAL, LOCAL_PEERCRED, cred, len);
}

static bool g_drop_prefs;
static const char *g_swap_support, *g_moved_support;
static int g_swap_window, g_support_scans, g_detached_unlinks;
static bool g_lock_removed, g_parent_swapped;
static int g_replace_temp;
static char g_conflict[NAME_MAX + 1];
static int g_short_ready, g_release_lock = -1;
static const char *g_withdraw_ready;
static bool g_pid_checked;

static void replace_entry(int dir, const char *name) {
    assert(unlinkat(dir, name, 0) == 0);
    int fd = openat(dir, name, O_WRONLY | O_CREAT | O_EXCL, 0600);
    assert(fd >= 0 && write(fd, "foreign", 7) == 7 && close(fd) == 0);
    strlcpy(g_conflict, name, sizeof(g_conflict));
}

static void replace_support(void) {
    assert(rename(g_swap_support, g_moved_support) == 0);
    assert(mkdir(g_swap_support, 0755) == 0);
    g_parent_swapped = true;
}

static int mock_openat(int dirfd, const char *path, int oflag, mode_t mode) {
    if (g_drop_prefs && !strcmp(path, "Preferences")) {
        assert(renameat(dirfd, path, dirfd, "Prefs.moved") == 0);
        g_drop_prefs = false;
    }
    if ((g_swap_window || g_rebind_phase3_appsup) && !strcmp(path, ".")) ++g_support_scans;
    if (g_eintr_openat_left > 0) {
        g_eintr_openat_left--;
        errno = EINTR;
        return -1;
    }
    if (g_plist_open_mutate_pid > 0 && path && strcmp(path, "Info.plist") == 0) {
        if (g_plist_open_skip > 0) {
            g_plist_open_skip--;
        } else {
            /* R4-B1: Simulate process identity changing during blocking Phase-1 Info.plist open! */
            g_plist_open_mutated = true;
        }
    }
    if (g_fail_openat_name && strcmp(path, g_fail_openat_name) == 0) {
        errno = g_fail_openat_errno;
        return -1;
    }
    if (g_fail_openat_suffix && path) {
        size_t plen = strlen(path), slen = strlen(g_fail_openat_suffix);
        if (plen >= slen && strcmp(path + plen - slen, g_fail_openat_suffix) == 0) {
            errno = g_fail_openat_suffix_errno;
            return -1;
        }
    }
    int fd = openat(dirfd, path, oflag, mode);
    if (fd >= 0 && g_fail_tmp_close && strncmp(path, ".state.tmp.", 11) == 0) {
        g_tracked_tmp_fd = fd;
        g_tracked_tmp_close_calls = 0;
    }
    if (fd >= 0 && g_spoof_uid_name && path && strcmp(path, g_spoof_uid_name) == 0) {
        if (g_spoof_uid_skip > 0) {
            g_spoof_uid_skip--;
        } else {
            g_spoof_uid_fd = fd;
        }
    }
    if (fd >= 0 && g_spoof_gid_prefix && path && strncmp(path, g_spoof_gid_prefix, strlen(g_spoof_gid_prefix)) == 0) {
        g_spoof_gid_fd = fd;
    }
    if (fd >= 0 && g_track_user_lock_open && path && strcmp(path, "menubar.lock") == 0) {
        g_tracked_user_lock_fd = fd;
    }
    if (fd >= 0 && g_fail_temp_lock_fstat_once > 0 && path && strncmp(path, ".menubar.lock.tmp.", 18) == 0) {
        g_tracked_temp_lock_fd = fd;
    }
    return fd;
}

static int mock_fstat(int fd, struct stat *st) {
    if (g_eintr_fstat_left > 0) {
        g_eintr_fstat_left--;
        errno = EINTR;
        return -1;
    }
    if (g_fail_temp_lock_fstat_once > 0 && fd == g_tracked_temp_lock_fd) {
        g_fail_temp_lock_fstat_once--;
        errno = EIO;
        return -1;
    }
    int rc = fstat(fd, st);
    if (rc == 0 && g_spoof_uid_fd >= 0 && fd == g_spoof_uid_fd) {
        st->st_uid = g_spoof_uid_val;
    }
    if (rc == 0 && g_spoof_gid_fd >= 0 && fd == g_spoof_gid_fd) {
        st->st_gid = g_spoof_gid_val;
    }
    return rc;
}

static int mock_fstatat(int dirfd, const char *path, struct stat *st, int flag) {
    if (g_swap_window && !g_parent_swapped && !strcmp(path, "org.unixnu.dynamic-island") &&
        ((g_swap_window == 1 && g_support_scans == 2) || (g_swap_window == 2 && g_lock_removed)))
        replace_support();
    if ((g_replace_temp == 1 || g_replace_temp == 2) && !strncmp(path, ".menubar.lock.tmp.", 18)) {
        replace_entry(dirfd, path);
        g_replace_temp = 0;
    }
    if (g_eintr_fstatat_left > 0) {
        g_eintr_fstatat_left--;
        errno = EINTR;
        return -1;
    }
    if (g_support_scans == 2 && g_rebind_phase3_appsup && g_rebind_phase3_backup && !g_rebind_phase3_triggered &&
        path && strcmp(path, "org.unixnu.dynamic-island") == 0) {
        if (g_rebind_phase3_skip > 0) {
            g_rebind_phase3_skip--;
        } else {
            char orig_p[PATH_MAX];
            snprintf(orig_p, sizeof(orig_p), "%s/org.unixnu.dynamic-island", g_rebind_phase3_appsup);
            if (rename(orig_p, g_rebind_phase3_backup) == 0) {
                assert(mkdir(orig_p, 0700) == 0);
                g_rebind_phase3_triggered = true;
            }
        }
    }
    if (g_fail_fstatat_name && path && strcmp(path, g_fail_fstatat_name) == 0) {
        errno = g_fail_fstatat_errno;
        return -1;
    }
    int rc = fstatat(dirfd, path, st, flag);
    if (rc == 0 && g_spoof_uid_name && g_spoof_uid_skip == 0 && path && strcmp(path, g_spoof_uid_name) == 0) {
        st->st_uid = g_spoof_uid_val;
    }
    if (rc == 0 && g_spoof_gid_prefix && path && strncmp(path, g_spoof_gid_prefix, strlen(g_spoof_gid_prefix)) == 0) {
        st->st_gid = g_spoof_gid_val;
    }
    return rc;
}

static ssize_t mock_read(int fd, void *buf, size_t n) {
    if (g_short_ready) {
        ++g_short_ready;
        return read(fd, buf, n > 8 ? 8 : n);
    }
    if (g_eintr_read_left > 0) {
        g_eintr_read_left--;
        if (g_eintr_read_delay_ms > 0) {
            usleep((useconds_t)g_eintr_read_delay_ms * 1000u);
        }
        errno = EINTR;
        return -1;
    }
    if (g_read_eio_after_bytes >= 0) {
        if (g_read_eio_after_bytes == 0) {
            errno = EIO;
            return -1;
        }
        size_t cap = (size_t)g_read_eio_after_bytes;
        if (cap > n) cap = n;
        ssize_t r = read(fd, buf, cap);
        if (r > 0) {
            g_read_eio_after_bytes -= (int)r;
            if (g_read_eio_after_bytes < 0) g_read_eio_after_bytes = 0;
        }
        return r;
    }
    return read(fd, buf, n);
}

static ssize_t mock_write(int fd, const void *buf, size_t n) {
    if (g_eintr_write_left > 0) {
        g_eintr_write_left--;
        errno = EINTR;
        return -1;
    }
    if (g_partial_write_bytes >= 0) {
        if (g_partial_write_bytes == 0) {
            errno = EPIPE;
            return -1;
        }
        size_t chunk = (size_t)g_partial_write_bytes;
        if (chunk > n) chunk = n;
        ssize_t w = write(fd, buf, chunk);
        g_partial_write_bytes = 0;
        return w;
    }
    return write(fd, buf, n);
}

static int mock_fsync(int fd) {
    if (g_eintr_fsync_left > 0) {
        g_eintr_fsync_left--;
        errno = EINTR;
        return -1;
    }
    g_fsync_count++;
    if (g_fail_fsync_once_fd > 0) {
        struct stat fst;
        if (fstat(fd, &fst) == 0 && S_ISDIR(fst.st_mode)) {
            g_fail_fsync_once_fd--;
            errno = EIO;
            return -1;
        }
    }
    if (g_fail_dir_fsync && g_fsync_count >= 2) {
        errno = EIO;
        return -1;
    }
    return fsync(fd);
}

static int mock_flock(int fd, int op) {
    if (g_eintr_flock_left > 0) {
        g_eintr_flock_left--;
        errno = EINTR;
        return -1;
    }
    g_user_flock_calls++;
    if (g_rebind_parent_dir && g_rebind_backup_dir && !g_rebind_triggered) {
        /* R4-B2: Replace support directory WHILE cleaner is acquiring flock on the old directory's lock! */
        char orig_p[PATH_MAX], moved_p[PATH_MAX], new_lock[PATH_MAX];
        snprintf(orig_p, sizeof(orig_p), "%s/org.unixnu.dynamic-island", g_rebind_parent_dir);
        snprintf(moved_p, sizeof(moved_p), "%s", g_rebind_backup_dir);
        if (rename(orig_p, moved_p) == 0) {
            assert(mkdir(orig_p, 0700) == 0);
            snprintf(new_lock, sizeof(new_lock), "%s/menubar.lock", orig_p);
            int nfd = open(new_lock, O_WRONLY | O_CREAT | O_EXCL, 0666);
            assert(nfd >= 0);
            assert(fchmod(nfd, 0666) == 0); /* untrusted mode on replacement dir forces fail-closed on retry! */
            close(nfd);
            g_rebind_triggered = true;
        }
    }
    if (g_rebind_appsup_lib && g_rebind_appsup_backup && !g_rebind_appsup_triggered) {
        /* R5-B1: Replace Application Support ancestor directory WHILE cleaner acquires flock! */
        char orig_as[PATH_MAX], new_udi[PATH_MAX], new_lk[PATH_MAX];
        snprintf(orig_as, sizeof(orig_as), "%s/Application Support", g_rebind_appsup_lib);
        if (rename(orig_as, g_rebind_appsup_backup) == 0) {
            assert(mkdir(orig_as, 0755) == 0);
            snprintf(new_udi, sizeof(new_udi), "%s/org.unixnu.dynamic-island", orig_as);
            assert(mkdir(new_udi, 0700) == 0);
            snprintf(new_lk, sizeof(new_lk), "%s/menubar.lock", new_udi);
            int nfd = open(new_lk, O_WRONLY | O_CREAT | O_EXCL, 0666);
            assert(nfd >= 0 && fchmod(nfd, 0666) == 0);
            close(nfd);
            g_rebind_appsup_triggered = true;
        }
    }
    if (g_contend_hook_action > 0 && (op & LOCK_NB) != 0) {
        assert(flock(fd, op) < 0 && (errno == EWOULDBLOCK || errno == EAGAIN));
        /* Inject only after real contention, before the caller rechecks the lock. */
        int act = g_contend_hook_action;
        g_contend_hook_action = 0;
        if (act == 1 && g_contend_hook_lock_path) {
            assert(chmod(g_contend_hook_lock_path, 0666) == 0);
        } else if (act == 2 && g_contend_hook_lock_path && g_contend_hook_hl_path) {
            assert(link(g_contend_hook_lock_path, g_contend_hook_hl_path) == 0);
        } else if (act == 3) {
            g_spoof_uid_fd = fd;
            g_spoof_uid_val = 0;
        } else if (act == 4 && g_contend_hook_lock_path) {
            assert(unlink(g_contend_hook_lock_path) == 0);
            int nfd = open(g_contend_hook_lock_path, O_RDWR | O_CREAT | O_EXCL, 0600);
            assert(nfd >= 0 && fchmod(nfd, 0600) == 0);
            close(nfd);
        }
        errno = EWOULDBLOCK;
        return -1;
    }
    if (g_flock_notify_fd >= 0) {
        char ch = 'W';
        (void)write(g_flock_notify_fd, &ch, 1);
        g_flock_notify_fd = -1;
    }
    if (g_fail_flock) {
        errno = EIO;
        return -1;
    }
    return flock(fd, op);
}

static int mock_fchown(int fd, uid_t owner, gid_t group) {
    if (g_fail_fchown_once > 0) {
        g_fail_fchown_once--;
        errno = EIO;
        return -1;
    }
    (void)fd; (void)owner; (void)group;
    return 0;
}

static int mock_renameatx(int oldfd, const char *oldp, int newfd, const char *newp, unsigned int flags) {
    if (g_replace_temp == 3 && !strcmp(newp, "menubar.lock")) {
        assert(renameatx_np(oldfd, oldp, newfd, newp, flags) == 0);
        replace_entry(newfd, newp);
        g_replace_temp = 0;
        return 0;
    }
    if (g_fail_renameatx_once > 0 && newp && strlen(newp) > 3 && strcmp(newp + strlen(newp) - 3, ".id") == 0) {
        g_fail_renameatx_once--;
        errno = EIO;
        return -1;
    }
    return renameatx_np(oldfd, oldp, newfd, newp, flags);
}

static int mock_unlinkat(int dirfd, const char *path, int flag) {
    if (g_parent_swapped) ++g_detached_unlinks;
    if (g_swap_window && !strcmp(path, "menubar.lock")) g_lock_removed = true;
    if (g_swap_window == 3 && (flag & AT_REMOVEDIR) && !strcmp(path, "org.unixnu.dynamic-island")) {
        assert(unlinkat(dirfd, path, flag) == 0);
        replace_support();
        char fresh[PATH_MAX];
        snprintf(fresh, sizeof(fresh), "%s/%s", g_swap_support, path);
        assert(mkdir(fresh, 0700) == 0);
        return 0;
    }
    if (g_fail_unlinkat_name && path && strcmp(path, g_fail_unlinkat_name) == 0) {
        errno = g_fail_unlinkat_errno;
        return -1;
    }
    if (g_track_user_lock_open && (flag & AT_REMOVEDIR) != 0 &&
        path && strcmp(path, "org.unixnu.dynamic-island") == 0) {
        /* R4-B2: Observe that user lock_fd is STILL OPEN at the exact moment AT_REMOVEDIR runs! */
        if (g_tracked_user_lock_fd >= 0) {
            g_observed_lock_held_on_rmdir = true;
        }
    }
    if (g_fail_rmdir_once > 0 && (flag & AT_REMOVEDIR) != 0 &&
        strncmp(path, ".DynamicIsland.removing.", 24) == 0) {
        g_fail_rmdir_once--;
        errno = EBUSY;
        return -1;
    }
    return unlinkat(dirfd, path, flag);
}

static bool mock_quiesce_inject_err(void) {
    if (g_quiesce_inject_err_skip > 0) {
        g_quiesce_inject_err_skip--;
        return false;
    }
    if (g_quiesce_inject_err_count > 0) {
        g_quiesce_inject_err_count--;
        return true;
    }
    return false;
}

static int mock_quiesce_pidpath(pid_t pid, char *buf, size_t cap, int *out_errno) {
    if (pid == 333 && (g_short_ready || g_release_lock >= 0 || g_withdraw_ready)) {
        g_pid_checked = true;
        if (g_withdraw_ready) assert(unlink(g_withdraw_ready) == 0);
        if (g_release_lock >= 0) assert(flock(g_release_lock, LOCK_UN) == 0);
        return snprintf(buf, cap, "/holder");
    }
    if (g_plist_open_mutate_pid > 0 && pid == g_plist_open_mutate_pid && g_plist_open_mutated) {
        /* R4-B1: Process identity changed to an unrelated executable during blocking Info.plist open! */
        g_plist_open_returned_unrelated = true;
        int n = snprintf(buf, cap, "/unrelated/replaced-process");
        *out_errno = 0;
        return (n > 0 && (size_t)n < cap) ? n : 0;
    }
    if (g_pidpath_hook_pid > 0 && pid == g_pidpath_hook_pid) {
        *out_errno = g_pidpath_hook_errno;
        return -1;
    }
    return -2; /* fall through to real proc_pidpath */
}

static int mock_quiesce_phase_err(pid_t pid, int phase) {
    if (g_phase_err_pid > 0 && pid == g_phase_err_pid && phase == g_phase_err_phase && g_phase_err_count > 0) {
        g_phase_err_count--;
        return 1;
    }
    return 0;
}

static void mock_pre_quar_rmdir(const char *quar_full_path) {
    (void)quar_full_path;
    g_observed_pre_rmdir = true;
}

static int mock_close(int fd) {
    if (fd == g_spoof_uid_fd) {
        g_spoof_uid_fd = -1;
    }
    if (fd == g_spoof_gid_fd) {
        g_spoof_gid_fd = -1;
    }
    if (fd == g_tracked_user_lock_fd) {
        g_tracked_user_lock_fd = -1;
    }
    if (fd == g_tracked_temp_lock_fd) {
        g_tracked_temp_lock_fd = -1;
    }
    if (g_fail_tmp_close && fd == g_tracked_tmp_fd) {
        g_tracked_tmp_close_calls++;
        (void)close(fd);
        errno = EIO;
        return -1;
    }
    return close(fd);
}

static int mock_setsockopt(int fd, int level, int optname, const void *val, socklen_t len) {
    if (g_fail_setsockopt && optname == SO_NOSIGPIPE) {
        errno = EINVAL;
        return -1;
    }
    return setsockopt(fd, level, optname, val, len);
}

static void mock_post_fsync_tmp(void) {
    if (g_switch_console_post_fsync) {
        g_console_uid = g_switch_console_new_uid;
    }
}

/* M14: Directly observe intermediate 0000 modes on BOTH quarantined executables BEFORE unlink! */
static void mock_post_quar_chmod(const char *quar_full_path) {
    char ex1[PATH_MAX], ex2[PATH_MAX];
    snprintf(ex1, sizeof(ex1), "%s/%s", quar_full_path, SHENG_DI_EXEC_REL_OUTER);
    snprintf(ex2, sizeof(ex2), "%s/%s", quar_full_path, SHENG_DI_EXEC_REL_INNER);
    struct stat s1, s2;
    assert(lstat(ex1, &s1) == 0 && (s1.st_mode & 07777u) == 0000u);
    assert(lstat(ex2, &s2) == 0 && (s2.st_mode & 07777u) == 0000u);
    g_observed_quar_0000 = true;
}

static sheng_di_test_ops_t g_ops;

static void reset_mocks(void) {
    g_sysctl_int_rc = 0;
    g_sysctl_int_val = 1;
    g_sysctl_int_len = sizeof(int);
    g_sysctl_int_errno = 0;
    g_sysctl_diag_rc = 0;
    g_sysctl_diag_omit_nul = false;
    snprintf(g_sysctl_diag_str, sizeof(g_sysctl_diag_str),
        "initialized=1 supported=1 faulted=0 boot_applied=1 source=default reader_err=0 apply_err=0 "
        "orig_subtype=1986 orig_occluded=1 reg_subtype=1986 reg_occluded=1 reg_err=0 gen=1\n");
    g_sysctl_diag_errno = 0;

    g_ioreg_ok = true;
    g_ioreg_has_sub = true;
    g_ioreg_sub = 1986;
    g_ioreg_sub_bad = false;
    g_ioreg_has_occ = true;
    g_ioreg_occ = 1;
    g_ioreg_occ_bad = false;

    g_console_uid = geteuid();
    g_console_is_chr = true;
    g_admin_rc = 0;
    g_admin_member = 1;
    g_peercred_custom = false;

    g_eintr_openat_left = 0;
    g_eintr_fstat_left = 0;
    g_eintr_fstatat_left = 0;
    g_eintr_read_left = 0;
    g_eintr_write_left = 0;
    g_eintr_fsync_left = 0;
    g_eintr_flock_left = 0;
    g_eintr_read_delay_ms = 0;
    g_fail_openat_name = NULL;
    g_fail_openat_errno = 0;
    g_fail_flock = false;
    g_fail_tmp_close = false;
    g_tracked_tmp_fd = -1;
    g_tracked_tmp_close_calls = 0;
    g_fail_dir_fsync = false;
    g_fsync_count = 0;
    g_switch_console_post_fsync = false;
    g_fail_setsockopt = false;
    g_partial_write_bytes = -1;
    g_observed_quar_0000 = false;
    g_observed_pre_rmdir = false;
    g_fail_rmdir_once = 0;
    g_fail_openat_suffix = NULL;
    g_fail_openat_suffix_errno = 0;
    g_flock_notify_fd = -1;
    g_quiesce_inject_err_skip = 0;
    g_quiesce_inject_err_count = 0;
    g_pidpath_hook_pid = -1;
    g_pidpath_hook_errno = 0;
    g_phase_err_pid = -1;
    g_phase_err_phase = 0;
    g_phase_err_count = 0;
    g_fail_fstatat_name = NULL;
    g_fail_fstatat_errno = 0;
    g_fail_unlinkat_name = NULL;
    g_fail_unlinkat_errno = 0;
    g_fail_fchown_once = 0;
    g_fail_temp_lock_fstat_once = 0;
    g_tracked_temp_lock_fd = -1;
    g_fail_fsync_once_fd = 0;
    g_fail_renameatx_once = 0;
    g_plist_open_mutate_pid = -1;
    g_plist_open_skip = 0;
    g_plist_open_mutated = false;
    g_plist_open_returned_unrelated = false;
    g_spoof_uid_name = NULL;
    g_spoof_uid_skip = 0;
    g_spoof_uid_val = 0;
    g_spoof_uid_fd = -1;
    g_spoof_gid_prefix = NULL;
    g_spoof_gid_val = 0;
    g_spoof_gid_fd = -1;
    g_rebind_parent_dir = NULL;
    g_rebind_backup_dir = NULL;
    g_rebind_triggered = false;
    g_rebind_appsup_lib = NULL;
    g_rebind_appsup_backup = NULL;
    g_rebind_appsup_triggered = false;
    g_rebind_phase3_appsup = NULL;
    g_rebind_phase3_backup = NULL;
    g_rebind_phase3_skip = 0;
    g_rebind_phase3_triggered = false;
    g_contend_hook_lock_path = NULL;
    g_contend_hook_hl_path = NULL;
    g_contend_hook_action = 0;
    g_read_eio_after_bytes = -1;
    g_tracked_user_lock_fd = -1;
    g_track_user_lock_open = false;
    g_observed_lock_held_on_rmdir = false;
    g_user_flock_calls = 0;
    g_sock_override[0] = '\0';

    struct stat root_st;
    assert(stat(g_root, &root_st) == 0);
    memset(&g_ops, 0, sizeof(g_ops));
    g_ops.root_prefix = g_root;
    g_ops.relax_owner_check = true;
    g_ops.expected_uid = root_st.st_uid;
    g_ops.expected_gid = root_st.st_gid;
    g_ops.expected_sock_gid = root_st.st_gid;
    g_ops.sysctl_int_fn = mock_sysctl_int;
    g_ops.sysctl_diag_fn = mock_sysctl_diag;
    g_ops.ioreg_fn = mock_ioreg;
    g_ops.console_uid_fn = mock_console_uid;
    g_ops.admin_check_fn = mock_admin_check;
    g_ops.peercred_fn = mock_peercred;
    g_ops.openat_fn = mock_openat;
    g_ops.fstat_fn = mock_fstat;
    g_ops.fstatat_fn = mock_fstatat;
    g_ops.read_fn = mock_read;
    g_ops.write_fn = mock_write;
    g_ops.fsync_fn = mock_fsync;
    g_ops.flock_fn = mock_flock;
    g_ops.fchown_fn = mock_fchown;
    g_ops.renameatx_fn = mock_renameatx;
    g_ops.unlinkat_fn = mock_unlinkat;
    g_ops.close_fn = mock_close;
    g_ops.setsockopt_fn = mock_setsockopt;
    g_ops.post_fsync_tmp_hook = mock_post_fsync_tmp;
    g_ops.post_quarantine_chmod_hook = mock_post_quar_chmod;
    g_ops.pre_quarantine_rmdir_hook = mock_pre_quar_rmdir;
    g_ops.quiesce_inject_inspect_err_fn = mock_quiesce_inject_err;
    g_ops.quiesce_pidpath_hook = mock_quiesce_pidpath;
    g_ops.quiesce_phase_inspect_err_hook = mock_quiesce_phase_err;
    sheng_di_set_test_ops(&g_ops);
}

static void mk_dir(const char *p, mode_t m) {
    assert(mkdir(p, m) == 0 || errno == EEXIST);
    assert(chmod(p, m) == 0);
}

static void write_file_str(const char *p, const char *s, mode_t m) {
    unlink(p);
    int fd = open(p, O_WRONLY | O_CREAT | O_EXCL, m);
    assert(fd >= 0);
    size_t n = strlen(s);
    if (n > 0) {
        assert(write(fd, s, n) == (ssize_t)n);
    }
    assert(chmod(p, m) == 0);
    close(fd);
}

static void setup_tree(void) {
    char p[PATH_MAX];
    snprintf(p, sizeof(p), "%s/private", g_root); mk_dir(p, 0755);
    snprintf(p, sizeof(p), "%s/private/var", g_root); mk_dir(p, 0755);
    snprintf(p, sizeof(p), "%s/private/var/db", g_root); mk_dir(p, 0755);
    snprintf(p, sizeof(p), "%s/private/var/db/unixnu", g_root); mk_dir(p, 0755);
    snprintf(p, sizeof(p), "%s/private/var/db/unixnu/dynamic-island", g_root); mk_dir(p, 0755);
    snprintf(p, sizeof(p), "%s/private/var/db/unixnu/dynamic-island/sock", g_root); mk_dir(p, 0755);
    snprintf(p, sizeof(p), "%s/private/var/db/unixnu/dynamic-island/lock", g_root);
    write_file_str(p, "", 0600);
    snprintf(p, sizeof(p), "%s/private/var/db/unixnu/dynamic-island/state", g_root);
    unlink(p);
}

static void test_parsers_and_wire_frames(void) {
    int v = -1;
    assert(sheng_di_parse_state_bytes("0", 1, &v) && v == 0);
    assert(sheng_di_parse_state_bytes("0\n", 2, &v) && v == 0);
    assert(sheng_di_parse_state_bytes("0\r\n", 3, &v) && v == 0);
    assert(sheng_di_parse_state_bytes("1", 1, &v) && v == 1);
    assert(sheng_di_parse_state_bytes("1\n", 2, &v) && v == 1);
    assert(sheng_di_parse_state_bytes("1\r\n", 3, &v) && v == 1);
    assert(!sheng_di_parse_state_bytes("", 0, &v));
    assert(!sheng_di_parse_state_bytes("00", 2, &v));
    assert(!sheng_di_parse_state_bytes("1\n\n", 3, &v));
    assert(!sheng_di_parse_state_bytes(" 1\n", 3, &v));
    assert(!sheng_di_parse_state_bytes("2\n", 2, &v));
    assert(!sheng_di_parse_state_bytes("1\0\n", 3, &v));

    /* All 72 valid V1 OK combinations must be 72..81 bytes and round-trip cleanly. */
    const char *persisted_vals[] = { "0", "1", "default" };
    int combos = 0;
    for (int a = 0; a < 3; a++)
    for (int b = 0; b < 2; b++)
    for (int c = -1; c <= 1; c++)
    for (int d = 0; d < 2; d++)
    for (int e = 0; e < 2; e++) {
        sheng_di_commit_result_t res;
        memset(&res, 0, sizeof(res));
        snprintf(res.persisted, sizeof(res.persisted), "%s", persisted_vals[a]);
        res.desired = b; res.boot_applied = c; res.pending_reboot = d; res.dir_sync_warn = (e != 0);
        char buf[SHENG_DI_RESP_MAX + 1];
        size_t len = 0;
        assert(sheng_di_format_ok_response(&res, buf, sizeof(buf), &len));
        assert(len >= 72 && len <= 81);
        sheng_di_commit_result_t parsed;
        assert(sheng_di_parse_response_frame(buf, len, &parsed));
        assert(parsed.err == SHENG_DI_ERR_OK && strcmp(parsed.persisted, res.persisted) == 0 &&
               parsed.desired == res.desired && parsed.boot_applied == res.boot_applied &&
               parsed.pending_reboot == res.pending_reboot && parsed.dir_sync_warn == res.dir_sync_warn);
        combos++;
    }
    assert(combos == 72);

    /* m1: Reject reordered V1 OK fields and reordered diag keys! */
    sheng_di_commit_result_t bad_r;
    const char *reordered_ok = "V1 OK desired=1 persisted=1 boot_applied=1 pending_reboot=0 dir_sync=ok\n";
    assert(!sheng_di_parse_response_frame(reordered_ok, strlen(reordered_ok), &bad_r));

    sheng_di_diag_t bad_d;
    const char *reordered_diag =
        "supported=1 initialized=1 faulted=0 boot_applied=1 source=default reader_err=0 apply_err=0 "
        "orig_subtype=1986 orig_occluded=1 reg_subtype=1986 reg_occluded=1 reg_err=0 gen=1\n";
    assert(!sheng_di_parse_diag(reordered_diag, strlen(reordered_diag), &bad_d));

    sheng_di_request_t req;
    assert(sheng_di_parse_request_frame("V1 SET 0\n", 9, &req) && req.verb == SHENG_DI_VERB_SET && req.arg == 0);
    assert(sheng_di_parse_request_frame("V1 TOGGLE 1\n", 12, &req) && req.verb == SHENG_DI_VERB_TOGGLE && req.arg == 1);
    assert(!sheng_di_parse_request_frame("V1 SET 0\nEXTRA", 14, &req));
    assert(!sheng_di_parse_request_frame("V1 SET 0\r\n", 10, &req));
}

static void test_m10_semantic_and_15_states(const char *kernel_preinit, const char *kernel_unsupported) {
    reset_mocks();
    setup_tree();
    char state_p[PATH_MAX];
    snprintf(state_p, sizeof(state_p), "%s/private/var/db/unixnu/dynamic-island/state", g_root);

    /* 1. Real kernel-formatted pre-init string -> KH_UNINITIALIZED */
    g_sysctl_int_val = -1;
    snprintf(g_sysctl_diag_str, sizeof(g_sysctl_diag_str), "%s", kernel_preinit);
    sheng_di_status_t st;
    sheng_di_read_status(&st);
    assert(st.kernel_health == SHENG_DI_KH_UNINITIALIZED);
    assert(st.state_summary == SHENG_DI_SUMMARY_KERNEL_UNINITIALIZED && st.status_exit_code == 1);

    /* m1: Missing terminal NUL on diag sysctl -> KH_DIAG_INVALID */
    g_sysctl_diag_omit_nul = true;
    sheng_di_read_status(&st);
    assert(st.kernel_health == SHENG_DI_KH_DIAG_INVALID && !st.diag.valid);
    g_sysctl_diag_omit_nul = false;

    /* M10: Pre-init with non-unknown reg_subtype=absent or reg_err!=0 -> KH_DIAG_INVALID */
    snprintf(g_sysctl_diag_str, sizeof(g_sysctl_diag_str),
        "initialized=0 supported=0 faulted=0 boot_applied=-1 source=uninitialized reader_err=0 apply_err=0 "
        "orig_subtype=absent orig_occluded=absent reg_subtype=absent reg_occluded=unknown reg_err=0 gen=0\n");
    sheng_di_read_status(&st);
    assert(st.kernel_health == SHENG_DI_KH_DIAG_INVALID && !st.diag.valid);

    snprintf(g_sysctl_diag_str, sizeof(g_sysctl_diag_str),
        "initialized=0 supported=0 faulted=0 boot_applied=-1 source=uninitialized reader_err=0 apply_err=0 "
        "orig_subtype=absent orig_occluded=absent reg_subtype=unknown reg_occluded=unknown reg_err=19 gen=0\n");
    sheng_di_read_status(&st);
    assert(st.kernel_health == SHENG_DI_KH_DIAG_INVALID && !st.diag.valid);

    /* M10: Contradictory supported=1 source=unsupported -> KH_DIAG_INVALID (NOT KH_READY!) */
    g_sysctl_int_val = 1;
    snprintf(g_sysctl_diag_str, sizeof(g_sysctl_diag_str),
        "initialized=1 supported=1 faulted=0 boot_applied=1 source=unsupported reader_err=0 apply_err=0 "
        "orig_subtype=1986 orig_occluded=1 reg_subtype=1986 reg_occluded=1 reg_err=0 gen=1\n");
    sheng_di_read_status(&st);
    assert(st.kernel_health == SHENG_DI_KH_DIAG_INVALID && !st.diag.valid);

    /* M10: boot_applied != int_sysctl -> KH_DIAG_INVALID AND diag discarded (reg_err does NOT pollute reg_status!) */
    g_sysctl_int_val = 0;
    snprintf(g_sysctl_diag_str, sizeof(g_sysctl_diag_str),
        "initialized=1 supported=1 faulted=0 boot_applied=1 source=default reader_err=0 apply_err=0 "
        "orig_subtype=1986 orig_occluded=1 reg_subtype=unknown reg_occluded=unknown reg_err=19 gen=1\n");
    sheng_di_read_status(&st);
    assert(st.kernel_health == SHENG_DI_KH_DIAG_INVALID && !st.diag.valid);
    assert(st.reg_status == SHENG_DI_REG_OK); /* diag discarded, so live IORegistry stays REG_OK */

    /* R2 M7: Complete kernel producer invariant negative & positive matrix */
    {
        static const struct { int iv; const char *diag; } kM7Bad[] = {
            /* boot_applied=0 with source=default (default always targets 1!) */
            {  0, "initialized=1 supported=1 faulted=0 boot_applied=0 source=default reader_err=0 apply_err=0 orig_subtype=1986 orig_occluded=1 reg_subtype=absent reg_occluded=absent reg_err=0 gen=1\n" },
            /* boot_applied=0 with source=invalid_fallback (always targets 1!) */
            {  0, "initialized=1 supported=1 faulted=0 boot_applied=0 source=invalid_fallback reader_err=13 apply_err=0 orig_subtype=1986 orig_occluded=1 reg_subtype=absent reg_occluded=absent reg_err=0 gen=1\n" },
            /* gen > 1 */
            {  1, "initialized=1 supported=1 faulted=0 boot_applied=1 source=default reader_err=0 apply_err=0 orig_subtype=1986 orig_occluded=1 reg_subtype=1986 reg_occluded=1 reg_err=0 gen=2\n" },
            /* initialized supported=1 unknown live prop with reg_err=0 */
            {  1, "initialized=1 supported=1 faulted=0 boot_applied=1 source=default reader_err=0 apply_err=0 orig_subtype=1986 orig_occluded=1 reg_subtype=unknown reg_occluded=1 reg_err=0 gen=1\n" },
            /* unsupported donor without unavailable-registry unknown/ENODEV */
            { -1, "initialized=1 supported=0 faulted=0 boot_applied=-1 source=unsupported reader_err=0 apply_err=45 orig_subtype=absent orig_occluded=absent reg_subtype=absent reg_occluded=absent reg_err=0 gen=1\n" },
            /* supported=1 faulted=1 with source=default (only state_file/boot_arg can target 0 and fault!) */
            { -1, "initialized=1 supported=1 faulted=1 boot_applied=-1 source=default reader_err=0 apply_err=5 orig_subtype=1986 orig_occluded=1 reg_subtype=1986 reg_occluded=1 reg_err=0 gen=1\n" },
            /* supported=0 faulted=1 with orig present */
            { -1, "initialized=1 supported=0 faulted=1 boot_applied=-1 source=default reader_err=0 apply_err=12 orig_subtype=1986 orig_occluded=absent reg_subtype=unknown reg_occluded=unknown reg_err=19 gen=1\n" },
            /* source=default with nonzero reader_err */
            {  1, "initialized=1 supported=1 faulted=0 boot_applied=1 source=default reader_err=5 apply_err=0 orig_subtype=1986 orig_occluded=1 reg_subtype=1986 reg_occluded=1 reg_err=0 gen=1\n" },
            /* source=invalid_fallback with zero reader_err */
            {  1, "initialized=1 supported=1 faulted=0 boot_applied=1 source=invalid_fallback reader_err=0 apply_err=0 orig_subtype=1986 orig_occluded=1 reg_subtype=1986 reg_occluded=1 reg_err=0 gen=1\n" },
            /* supported=1 with impossible reg_err=45 */
            {  1, "initialized=1 supported=1 faulted=0 boot_applied=1 source=default reader_err=0 apply_err=0 orig_subtype=1986 orig_occluded=1 reg_subtype=unknown reg_occluded=unknown reg_err=45 gen=1\n" },
        };
        for (size_t i = 0; i < sizeof(kM7Bad) / sizeof(kM7Bad[0]); i++) {
            reset_mocks();
            g_sysctl_int_val = kM7Bad[i].iv;
            snprintf(g_sysctl_diag_str, sizeof(g_sysctl_diag_str), "%s", kM7Bad[i].diag);
            sheng_di_read_status(&st);
            assert(st.kernel_health == SHENG_DI_KH_DIAG_INVALID && !st.diag.valid);
        }
        /* Valid post-boot registry change stays KH_READY with REG_MISMATCH (NOT DIAG_INVALID)! */
        reset_mocks();
        g_sysctl_int_val = 1;
        g_ioreg_has_occ = false;
        snprintf(g_sysctl_diag_str, sizeof(g_sysctl_diag_str),
            "initialized=1 supported=1 faulted=0 boot_applied=1 source=default reader_err=0 apply_err=0 "
            "orig_subtype=1986 orig_occluded=1 reg_subtype=1986 reg_occluded=absent reg_err=0 gen=1\n");
        sheng_di_read_status(&st);
        assert(st.kernel_health == SHENG_DI_KH_READY && st.reg_status == SHENG_DI_REG_MISMATCH);
        /* Valid live EFTYPE stays KH_READY with REG_LOOKUP_ERR! */
        reset_mocks();
        g_sysctl_int_val = 0;
        g_ioreg_has_sub = false; g_ioreg_has_occ = false;
        snprintf(g_sysctl_diag_str, sizeof(g_sysctl_diag_str),
            "initialized=1 supported=1 faulted=0 boot_applied=0 source=state_file reader_err=0 apply_err=0 "
            "orig_subtype=1986 orig_occluded=1 reg_subtype=unknown reg_occluded=absent reg_err=79 gen=1\n");
        sheng_di_read_status(&st);
        assert(st.kernel_health == SHENG_DI_KH_READY && st.reg_status == SHENG_DI_REG_LOOKUP_ERR);
    }

    /* M14: Real kernel unsupported-donor output (unknown/ENODEV + half-present orig_subtype) -> KH_UNSUPPORTED_DONOR */
    reset_mocks();
    g_sysctl_int_val = -1;
    snprintf(g_sysctl_diag_str, sizeof(g_sysctl_diag_str), "%s", kernel_unsupported);
    sheng_di_read_status(&st);
    assert(st.kernel_health == SHENG_DI_KH_UNSUPPORTED_DONOR);
    assert(st.state_summary == SHENG_DI_SUMMARY_UNSUPPORTED_DONOR && st.status_exit_code == 0);
    assert(st.reg_status == SHENG_DI_REG_LOOKUP_ERR); /* reg_err=19 (ENODEV) reflected */

    /* Rows 2-5: KH_OLD_KERNEL */
    reset_mocks();
    g_sysctl_int_rc = -1; g_sysctl_int_errno = ENOENT;
    sheng_di_read_status(&st);
    assert(st.state_summary == SHENG_DI_SUMMARY_UNSUPPORTED_KERNEL_UNCONFIGURED && st.status_exit_code == 0);
    write_file_str(state_p, "1\n", 0644);
    sheng_di_read_status(&st);
    assert(st.state_summary == SHENG_DI_SUMMARY_UNSUPPORTED_KERNEL_STAGED_ON && st.status_exit_code == 0);
    write_file_str(state_p, "0\n", 0644);
    sheng_di_read_status(&st);
    assert(st.state_summary == SHENG_DI_SUMMARY_UNSUPPORTED_KERNEL_STAGED_OFF && st.status_exit_code == 0);
    write_file_str(state_p, "bad\n", 0644);
    sheng_di_read_status(&st);
    assert(st.state_summary == SHENG_DI_SUMMARY_UNSUPPORTED_KERNEL_BAD_STATE && st.status_exit_code == 1);
    unlink(state_p);

    /* Row 9: kernel_fault */
    reset_mocks();
    g_sysctl_int_val = -1;
    snprintf(g_sysctl_diag_str, sizeof(g_sysctl_diag_str),
        "initialized=1 supported=1 faulted=1 boot_applied=-1 source=state_file reader_err=0 apply_err=5 "
        "orig_subtype=1986 orig_occluded=1 reg_subtype=1986 reg_occluded=1 reg_err=0 gen=1\n");
    sheng_di_read_status(&st);
    assert(st.kernel_health == SHENG_DI_KH_FAULT && st.state_summary == SHENG_DI_SUMMARY_KERNEL_FAULT);

    /* Row 10-15 + Row 1 (S_ISDIR) + FIFO */
    reset_mocks();
    g_ioreg_ok = false;
    sheng_di_read_status(&st);
    assert(st.state_summary == SHENG_DI_SUMMARY_REGISTRY_ERROR_OR_MISMATCH && st.pending_reboot == 0);

    reset_mocks();
    snprintf(g_sysctl_diag_str, sizeof(g_sysctl_diag_str),
        "initialized=1 supported=1 faulted=0 boot_applied=1 source=boot_arg reader_err=0 apply_err=0 "
        "orig_subtype=1986 orig_occluded=1 reg_subtype=1986 reg_occluded=1 reg_err=0 gen=1\n");
    write_file_str(state_p, "0\n", 0644);
    sheng_di_read_status(&st);
    assert(st.state_summary == SHENG_DI_SUMMARY_BOOT_ARG_OVERRIDE_ON && st.pending_reboot == 0);

    g_sysctl_int_val = 0; g_ioreg_has_sub = false; g_ioreg_has_occ = false;
    snprintf(g_sysctl_diag_str, sizeof(g_sysctl_diag_str),
        "initialized=1 supported=1 faulted=0 boot_applied=0 source=boot_arg reader_err=0 apply_err=0 "
        "orig_subtype=1986 orig_occluded=1 reg_subtype=absent reg_occluded=absent reg_err=0 gen=1\n");
    write_file_str(state_p, "corrupt", 0644);
    sheng_di_read_status(&st);
    assert(st.state_summary == SHENG_DI_SUMMARY_BOOT_ARG_OVERRIDE_OFF && st.status_exit_code == 1);

    reset_mocks();
    g_sysctl_int_val = 0; g_ioreg_has_sub = false; g_ioreg_has_occ = false;
    snprintf(g_sysctl_diag_str, sizeof(g_sysctl_diag_str),
        "initialized=1 supported=1 faulted=0 boot_applied=0 source=state_file reader_err=0 apply_err=0 "
        "orig_subtype=1986 orig_occluded=1 reg_subtype=absent reg_occluded=absent reg_err=0 gen=1\n");
    write_file_str(state_p, "corrupt", 0644);
    sheng_di_read_status(&st);
    assert(st.state_summary == SHENG_DI_SUMMARY_STATE_CORRUPT_OR_UNREADABLE && st.pending_reboot == 1);

    reset_mocks();
    unlink(state_p);
    sheng_di_read_status(&st);
    assert(st.state_summary == SHENG_DI_SUMMARY_ACTIVE_SYNCED && st.pending_reboot == 0);
    write_file_str(state_p, "0\n", 0644);
    sheng_di_read_status(&st);
    assert(st.state_summary == SHENG_DI_SUMMARY_PENDING_REBOOT_CHANGE && st.pending_reboot == 1);

    unlink(state_p); mk_dir(state_p, 0755);
    sheng_di_read_status(&st);
    assert(st.state_summary == SHENG_DI_SUMMARY_UNTRUSTED_STATE_HIERARCHY && !st.ancestor_trusted);
    rmdir(state_p);

    assert(mkfifo(state_p, 0644) == 0);
    sheng_di_read_status(&st);
    assert(st.persisted_status == SHENG_DI_PS_CORRUPT_LEAF && st.ancestor_trusted);
    unlink(state_p);
}

static void test_commit_cas_close_fus_and_deadlines(void) {
    reset_mocks();
    setup_tree();
    char state_p[PATH_MAX], lock_p[PATH_MAX], lock_hl[PATH_MAX];
    snprintf(state_p, sizeof(state_p), "%s/private/var/db/unixnu/dynamic-island/state", g_root);
    snprintf(lock_p, sizeof(lock_p), "%s/private/var/db/unixnu/dynamic-island/lock", g_root);
    snprintf(lock_hl, sizeof(lock_hl), "%s/private/var/db/unixnu/dynamic-island/lock.hl", g_root);

    /* R2 M14: Full peer authorization matrix (peercred fail/version, non-admin EPERM, mbr API EINTERNAL,
     * non-console EPERM_NOT_CONSOLE, non-chr /dev/console EPERM_NOT_CONSOLE, root OK). */
    {
        uid_t out_u = 9999;
        reset_mocks();
        g_peercred_custom = true; g_peercred_rc = -1;
        assert(sheng_di_authorize_peer(0, &out_u) == SHENG_DI_ERR_EPERM);

        reset_mocks();
        g_peercred_custom = true; g_peercred_rc = 0;
        g_peercred_val.cr_version = XUCRED_VERSION + 1;
        g_peercred_val.cr_uid = 501;
        g_peercred_len = sizeof(struct xucred);
        assert(sheng_di_authorize_peer(0, &out_u) == SHENG_DI_ERR_EPERM);

        reset_mocks();
        g_peercred_custom = true; g_peercred_rc = 0;
        g_peercred_val.cr_version = XUCRED_VERSION;
        g_peercred_val.cr_uid = 501;
        g_peercred_len = sizeof(struct xucred);
        g_admin_rc = 0; g_admin_member = 0;
        assert(sheng_di_authorize_peer(0, &out_u) == SHENG_DI_ERR_EPERM);

        g_admin_rc = EIO; g_admin_member = 1;
        assert(sheng_di_authorize_peer(0, &out_u) == SHENG_DI_ERR_EINTERNAL);

        g_admin_rc = 0; g_admin_member = 1; g_console_uid = 502; g_console_is_chr = true;
        assert(sheng_di_authorize_peer(0, &out_u) == SHENG_DI_ERR_EPERM_NOT_CONSOLE);

        g_console_uid = 501; g_console_is_chr = false;
        assert(sheng_di_authorize_peer(0, &out_u) == SHENG_DI_ERR_EPERM_NOT_CONSOLE);

        g_console_uid = 501; g_console_is_chr = true;
        assert(sheng_di_authorize_peer(0, &out_u) == SHENG_DI_ERR_OK && out_u == 501);

        g_peercred_val.cr_uid = 0; g_admin_member = 0; g_console_uid = 502;
        assert(sheng_di_authorize_peer(0, &out_u) == SHENG_DI_ERR_OK && out_u == 0);
    }

    /* R2 M14: Compound 6-level error-priority matrix (P1 > P2 > P3 > P4 > P5). */
    {
        sheng_di_status_t cst;
        memset(&cst, 0, sizeof(cst));
        /* P1 (untrusted_ancestor) beats P3 (old_kernel) and P4 (corrupt) */
        cst.persisted_status = SHENG_DI_PS_UNTRUSTED_ANCESTOR;
        cst.ancestor_trusted = false;
        cst.kernel_health = SHENG_DI_KH_OLD_KERNEL;
        assert(sheng_di_check_write_eligibility(SHENG_DI_VERB_TOGGLE, 1, true, &cst) == SHENG_DI_ERR_EUNTRUSTED_PATH);
        /* P2 (ancestor unreadable) beats P3 (old_kernel) */
        cst.persisted_status = SHENG_DI_PS_UNREADABLE;
        cst.unreadable_scope = SHENG_DI_SCOPE_ANCESTOR;
        cst.ancestor_trusted = false;
        assert(sheng_di_check_write_eligibility(SHENG_DI_VERB_RESET, 0, false, &cst) == SHENG_DI_ERR_EIO_PRECOMMIT);
        /* P3 (old_kernel) beats P4 (corrupt leaf) on TOGGLE */
        cst.persisted_status = SHENG_DI_PS_CORRUPT_LEAF;
        cst.ancestor_trusted = true;
        cst.kernel_health = SHENG_DI_KH_OLD_KERNEL;
        assert(sheng_di_check_write_eligibility(SHENG_DI_VERB_TOGGLE, 1, true, &cst) == SHENG_DI_ERR_UNSUPPORTED_KERNEL);
        /* P4 (corrupt leaf) beats P5 (CAS conflict) on ready kernel TOGGLE */
        cst.kernel_health = SHENG_DI_KH_READY;
        cst.desired_next_boot = 1;
        assert(sheng_di_check_write_eligibility(SHENG_DI_VERB_TOGGLE, 0, true, &cst) == SHENG_DI_ERR_EAMBIGUOUS_STATE);
        /* P5 (CAS mismatch) fires on valid persisted leaf when expected disagrees */
        cst.persisted_status = SHENG_DI_PS_OFF;
        cst.desired_next_boot = 0;
        assert(sheng_di_check_write_eligibility(SHENG_DI_VERB_TOGGLE, 1, true, &cst) == SHENG_DI_ERR_EBUSY_CONFLICT);
    }

    /* R2 M14 + R4-M12: Arm ALL 7 EINTR retry hooks (with existing state file so di_read actually runs!)
     * and assert ALL 7 counters reached 0! */
    reset_mocks();
    write_file_str(state_p, "1\n", 0644);
    g_eintr_openat_left = 3;
    g_eintr_fstat_left = 3;
    g_eintr_fstatat_left = 3;
    g_eintr_read_left = 3;
    g_eintr_write_left = 3;
    g_eintr_fsync_left = 3;
    g_eintr_flock_left = 3;
    sheng_di_commit_result_t eintr_res;
    assert(sheng_di_commit_locked(SHENG_DI_VERB_SET, 0, false, 0, &eintr_res) == SHENG_DI_ERR_OK);
    assert(g_eintr_openat_left == 0 && g_eintr_fstat_left == 0 && g_eintr_fstatat_left == 0 &&
           g_eintr_read_left == 0 && g_eintr_write_left == 0 && g_eintr_fsync_left == 0 && g_eintr_flock_left == 0);
    g_eintr_openat_left = 70; /* exceeds SHENG_DI_EINTR_MAX_RETRIES (64) */
    assert(sheng_di_commit_locked(SHENG_DI_VERB_SET, 1, false, 0, &eintr_res) == SHENG_DI_ERR_EIO_PRECOMMIT);
    unlink(state_p);

    /* Residual EMFILE at ancestor blocks ALL verbs at P2 */
    g_fail_openat_name = "unixnu";
    g_fail_openat_errno = EMFILE;
    sheng_di_status_t st;
    sheng_di_read_status(&st);
    assert(st.persisted_status == SHENG_DI_PS_UNREADABLE && !st.ancestor_trusted);
    assert(sheng_di_check_write_eligibility(SHENG_DI_VERB_RESET, 0, false, &st) == SHENG_DI_ERR_EIO_PRECOMMIT);

    /* Failed close() on tmp_fd: exact 1 close call, zero double-close */
    reset_mocks();
    g_fail_tmp_close = true;
    sheng_di_commit_result_t res;
    assert(sheng_di_commit_locked(SHENG_DI_VERB_SET, 0, false, 0, &res) == SHENG_DI_ERR_EIO_PRECOMMIT);
    assert(g_tracked_tmp_fd >= 0 && g_tracked_tmp_close_calls == 1);
    assert(access(state_p, F_OK) != 0);

    /* Step-6 post-fsync FUS console switch -> EPERM_NOT_CONSOLE + temp unlinked */
    reset_mocks();
    g_console_uid = 501;
    g_switch_console_post_fsync = true;
    g_switch_console_new_uid = 502;
    assert(sheng_di_commit_locked(SHENG_DI_VERB_SET, 0, true, 501, &res) == SHENG_DI_ERR_EPERM_NOT_CONSOLE);
    assert(access(state_p, F_OK) != 0);

    /* Step-7 dir fsync failure -> OK with dir_sync_warn=true */
    reset_mocks();
    g_fail_dir_fsync = true;
    assert(sheng_di_commit_locked(SHENG_DI_VERB_SET, 0, false, 0, &res) == SHENG_DI_ERR_OK);
    assert(res.dir_sync_warn && strcmp(res.persisted, "0") == 0);

    /* M14: Real CAS conflict through commit_locked (state is 0, caller expects 1 -> EBUSY_CONFLICT exit 4!) */
    reset_mocks();
    sheng_di_err_t cas_err = sheng_di_commit_locked(SHENG_DI_VERB_TOGGLE, 1, false, 0, &res);
    assert(cas_err == SHENG_DI_ERR_EBUSY_CONFLICT && sheng_di_err_to_exit_code(cas_err) == 4);
    assert(sheng_di_commit_locked(SHENG_DI_VERB_TOGGLE, 0, false, 0, &res) == SHENG_DI_ERR_OK);
    assert(strcmp(res.persisted, "1") == 0);

    /* Hardlinked lock OR non-0600 (e.g. 0700) runtime lock -> ENOTINSTALLED (R4-M2) */
    assert(link(lock_p, lock_hl) == 0);
    assert(sheng_di_commit_locked(SHENG_DI_VERB_SET, 0, false, 0, &res) == SHENG_DI_ERR_ENOTINSTALLED);
    unlink(lock_hl);
    assert(chmod(lock_p, 0700) == 0);
    assert(sheng_di_commit_locked(SHENG_DI_VERB_SET, 0, false, 0, &res) == SHENG_DI_ERR_ENOTINSTALLED);
    assert(chmod(lock_p, 0600) == 0);

    /* R3-M10 + R4-M11: Failed stale-tmp scan (dir open, per-entry fstatat EIO, per-entry unlinkat EIO)
     * MUST ALL return EIO_PRECOMMIT with committed state UNCHANGED, while preserving non-regular entries! */
    reset_mocks();
    write_file_str(state_p, "1\n", 0644);
    char stale_reg[PATH_MAX], stale_dir[PATH_MAX];
    snprintf(stale_reg, sizeof(stale_reg), "%s/private/var/db/unixnu/dynamic-island/.state.tmp.00112233445566778899aabbccddeeff", g_root);
    snprintf(stale_dir, sizeof(stale_dir), "%s/private/var/db/unixnu/dynamic-island/.state.tmp.nonregdir", g_root);
    write_file_str(stale_reg, "stale", 0600);
    mk_dir(stale_dir, 0700);

    g_fail_openat_name = ".";
    g_fail_openat_errno = EIO;
    assert(sheng_di_commit_locked(SHENG_DI_VERB_SET, 0, false, 0, &res) == SHENG_DI_ERR_EIO_PRECOMMIT);
    g_fail_openat_name = NULL;
    g_fail_openat_errno = 0;

    g_fail_fstatat_name = ".state.tmp.00112233445566778899aabbccddeeff";
    g_fail_fstatat_errno = EIO;
    assert(sheng_di_commit_locked(SHENG_DI_VERB_SET, 0, false, 0, &res) == SHENG_DI_ERR_EIO_PRECOMMIT);
    g_fail_fstatat_name = NULL;
    g_fail_fstatat_errno = 0;
    {
        char sbuf[8] = {0};
        int sfd = open(state_p, O_RDONLY);
        assert(sfd >= 0 && read(sfd, sbuf, sizeof(sbuf) - 1) == 2 && strcmp(sbuf, "1\n") == 0);
        close(sfd);
    }

    g_fail_unlinkat_name = ".state.tmp.00112233445566778899aabbccddeeff";
    g_fail_unlinkat_errno = EIO;
    assert(sheng_di_commit_locked(SHENG_DI_VERB_SET, 0, false, 0, &res) == SHENG_DI_ERR_EIO_PRECOMMIT);
    g_fail_unlinkat_name = NULL;
    g_fail_unlinkat_errno = 0;
    {
        char sbuf[8] = {0};
        int sfd = open(state_p, O_RDONLY);
        assert(sfd >= 0 && read(sfd, sbuf, sizeof(sbuf) - 1) == 2 && strcmp(sbuf, "1\n") == 0);
        close(sfd);
    }

    /* Clean control: removes regular stale tmp, preserves non-regular entry, commits new state! */
    assert(sheng_di_commit_locked(SHENG_DI_VERB_SET, 0, false, 0, &res) == SHENG_DI_ERR_OK);
    assert(access(stale_reg, F_OK) != 0 && access(stale_dir, F_OK) == 0);
    assert(rmdir(stale_dir) == 0);

    /* M11: Real trickle-server absolute deadline test (server sends 1 byte every 60ms over 250ms client deadline -> OUTCOME_UNKNOWN!) */
    reset_mocks();
    snprintf(g_sock_override, sizeof(g_sock_override), "%s/t.sock", g_root);
    unlink(g_sock_override);
    int srv = socket(AF_UNIX, SOCK_STREAM, 0);
    assert(srv >= 0);
    struct sockaddr_un sa;
    memset(&sa, 0, sizeof(sa));
    sa.sun_family = AF_UNIX;
    snprintf(sa.sun_path, sizeof(sa.sun_path), "%s", g_sock_override);
    assert(bind(srv, (struct sockaddr *)&sa, sizeof(sa)) == 0);
    assert(chmod(g_sock_override, 0660) == 0);
    assert(listen(srv, 4) == 0);
    g_ops.sock_path_override = g_sock_override;
    g_ops.client_read_timeout_ms = 250;

    pid_t pid = fork();
    assert(pid >= 0);
    if (pid == 0) {
        int cfd = accept(srv, NULL, NULL);
        if (cfd >= 0) {
            char tmp[64];
            while (read(cfd, tmp, sizeof(tmp)) > 0) {}
            const char *slow = "V1 OK persisted=0 desired=0 boot_applied=1 pending_reboot=1 dir_sync=ok\n";
            for (size_t i = 0; i < strlen(slow); i++) {
                if (write(cfd, slow + i, 1) <= 0) break;
                usleep(60000);
            }
            close(cfd);
        }
        _exit(0);
    }
    uint64_t t0 = sheng_di_monotonic_ms();
    sheng_di_request_t creq = { SHENG_DI_VERB_SET, 0 };
    sheng_di_commit_result_t cres;
    sheng_di_err_t terr = sheng_di_client_request(&creq, &cres);
    uint64_t elapsed = sheng_di_monotonic_ms() - t0;
    kill(pid, SIGKILL);
    int ws = 0; waitpid(pid, &ws, 0);
    assert(terr == SHENG_DI_ERR_OUTCOME_UNKNOWN && elapsed < 1000ull);

    /* Partial write before EPIPE -> pre-commit EIO_PRECOMMIT (exit 1) */
    g_partial_write_bytes = 3;
    assert(sheng_di_client_request(&creq, &cres) == SHENG_DI_ERR_EIO_PRECOMMIT);
    g_partial_write_bytes = -1;
    int dfd = accept(srv, NULL, NULL);
    if (dfd >= 0) close(dfd);

    /* SO_NOSIGPIPE failure -> EIO_PRECOMMIT */
    g_fail_setsockopt = true;
    assert(sheng_di_client_request(&creq, &cres) == SHENG_DI_ERR_EIO_PRECOMMIT);
    g_fail_setsockopt = false;

    close(srv);
    unlink(g_sock_override);

    /* R2 M8: Delayed EINTR loop crossing absolute socket deadline MUST abort cleanly within budget! */
    {
        int sp[2];
        assert(socketpair(AF_UNIX, SOCK_STREAM, 0, sp) == 0);
        int fl = fcntl(sp[0], F_GETFL, 0);
        assert(fl >= 0 && fcntl(sp[0], F_SETFL, fl | O_NONBLOCK) == 0);
        reset_mocks();
        g_ops.server_read_timeout_ms = 120;
        g_eintr_read_left = 20;
        g_eintr_read_delay_ms = 25;
        uint64_t ts0 = sheng_di_monotonic_ms();
        sheng_di_handle_client_fd(sp[0]);
        uint64_t dt = sheng_di_monotonic_ms() - ts0;
        assert(dt < 450ull); /* Stopped at ~120ms deadline, NOT 20*25=500ms! */
        char ebuf[64] = {0};
        ssize_t en = read(sp[1], ebuf, sizeof(ebuf) - 1);
        assert(en > 0 && strcmp(ebuf, "V1 ERR EPROTO\n") == 0);
        close(sp[0]); close(sp[1]);
    }
}

static void copy_exec_file(const char *src, const char *dst) {
    unlink(dst);
    int in_fd = open(src, O_RDONLY);
    assert(in_fd >= 0);
    int out_fd = open(dst, O_WRONLY | O_CREAT | O_EXCL, 0755);
    assert(out_fd >= 0);
    char buf[8192];
    ssize_t r;
    while ((r = read(in_fd, buf, sizeof(buf))) > 0) {
        ssize_t w = write(out_fd, buf, (size_t)r);
        assert(w == r);
    }
    assert(r == 0);
    assert(fchmod(out_fd, 0755) == 0);
    close(in_fd);
    close(out_fd);
}

static void assert_no_bytes_ready(int fd, int wait_ms) {
    struct pollfd pfd = { .fd = fd, .events = POLLIN, .revents = 0 };
    int prc = poll(&pfd, 1, wait_ms);
    assert(prc == 0);
}

static bool read_line_timeout(int fd, char *out, size_t cap, int timeout_ms) {
    size_t pos = 0;
    uint64_t dl = sheng_di_monotonic_ms() + (uint64_t)timeout_ms;
    while (pos + 1 < cap) {
        uint64_t now = sheng_di_monotonic_ms();
        if (now >= dl) return false;
        struct pollfd pfd = { .fd = fd, .events = POLLIN, .revents = 0 };
        int prc = poll(&pfd, 1, (int)(dl - now));
        if (prc <= 0) return false;
        char c = 0;
        ssize_t r = read(fd, &c, 1);
        if (r <= 0) return false;
        if (c == '\n') {
            out[pos] = '\0';
            return true;
        }
        out[pos++] = c;
    }
    out[pos] = '\0';
    return true;
}

static void make_full_bundle_c(const char *bundle_dir, const char *outer_id, const char *inner_id, const char *exec_src) {
    char contents[PATH_MAX], macos[PATH_MAX], helpers[PATH_MAX], inner[PATH_MAX], inner_c[PATH_MAX], inner_m[PATH_MAX];
    char ex1[PATH_MAX], ex2[PATH_MAX], plist[PATH_MAX], inner_plist[PATH_MAX], body[256];
    mk_dir(bundle_dir, 0755);
    snprintf(contents, sizeof(contents), "%s/Contents", bundle_dir); mk_dir(contents, 0755);
    snprintf(macos, sizeof(macos), "%s/MacOS", contents); mk_dir(macos, 0755);
    snprintf(helpers, sizeof(helpers), "%s/Helpers", contents); mk_dir(helpers, 0755);
    snprintf(inner, sizeof(inner), "%s/DynamicIslandMenuBar.app", helpers); mk_dir(inner, 0755);
    snprintf(inner_c, sizeof(inner_c), "%s/Contents", inner); mk_dir(inner_c, 0755);
    snprintf(inner_m, sizeof(inner_m), "%s/MacOS", inner_c); mk_dir(inner_m, 0755);
    snprintf(ex1, sizeof(ex1), "%s/DynamicIsland", macos);
    if (exec_src) copy_exec_file(exec_src, ex1);
    else write_file_str(ex1, "bin1", 0755);
    snprintf(ex2, sizeof(ex2), "%s/DynamicIslandMenuBar", inner_m);
    write_file_str(ex2, "bin2", 0755);
    snprintf(plist, sizeof(plist), "%s/Info.plist", contents);
    snprintf(body, sizeof(body),
             "<?xml version=\"1.0\" encoding=\"UTF-8\"?><plist version=\"1.0\"><dict>"
             "<key>CFBundleIdentifier</key><string>%s</string></dict></plist>", outer_id);
    write_file_str(plist, body, 0644);
    snprintf(inner_plist, sizeof(inner_plist), "%s/Info.plist", inner_c);
    snprintf(body, sizeof(body),
             "<?xml version=\"1.0\" encoding=\"UTF-8\"?><plist version=\"1.0\"><dict>"
             "<key>CFBundleIdentifier</key><string>%s</string></dict></plist>", inner_id);
    write_file_str(inner_plist, body, 0644);
}

static bool g_dir_error;
static struct dirent *fail_at_eof(DIR *dir) {
    struct dirent *ent = readdir(dir);
    if (!ent) {
        g_dir_error = true;
        errno = EIO;
    }
    return ent;
}

static int fd_count(void) {
    DIR *dir = opendir("/dev/fd");
    assert(dir);
    int n = 0;
    while (readdir(dir)) ++n;
    assert(closedir(dir) == 0);
    return n;
}

static void test_tree_perms(const char *stage, const char *bundle, struct stat identity) {
    char res[PATH_MAX], file[PATH_MAX], other[PATH_MAX], deep[PATH_MAX];
    snprintf(res, sizeof(res), "%s/Contents/Resources", bundle);
    mk_dir(res, 0755);
    snprintf(file, sizeof(file), "%s/Icon", res);
    snprintf(other, sizeof(other), "%s/other", res);
    write_file_str(file, "resource", 0644);
#define VERIFY_TREE() sheng_di_internal_verify_bundle_perms(stage, "Dynamic Island.app", true, identity.st_dev, identity.st_ino)
    assert(VERIFY_TREE() == 0);
    int before = fd_count();
    ++identity.st_ino;
    assert(VERIFY_TREE() != 0);
    assert(sheng_di_internal_remove_staged_bundle(stage, "Dynamic Island.app", identity.st_dev, identity.st_ino) != 0);
    --identity.st_ino;
    assert(chmod(stage, 0755) == 0 && VERIFY_TREE() != 0 && chmod(stage, 0700) == 0);
    assert(chmod(res, 0700) == 0 && VERIFY_TREE() != 0 && chmod(res, 0755) == 0);
    assert(chmod(file, 0755) == 0 && VERIFY_TREE() != 0 && chmod(file, 0644) == 0);
    g_spoof_uid_name = "Icon";
    g_spoof_uid_val = g_ops.expected_uid + 1;
    assert(VERIFY_TREE() != 0);
    g_spoof_uid_name = NULL;
    assert(link(file, other) == 0 && VERIFY_TREE() != 0 && unlink(other) == 0);
    assert(symlink(file, other) == 0 && VERIFY_TREE() != 0 && unlink(other) == 0);
    assert(mkfifo(other, 0644) == 0 && VERIFY_TREE() != 0 && unlink(other) == 0);
    g_ops.bundle_readdir_fn = fail_at_eof;
    assert(VERIFY_TREE() != 0 && g_dir_error);
    g_ops.bundle_readdir_fn = NULL;
    strlcpy(deep, res, sizeof(deep));
    for (int i = 0; i < 33; ++i) {
        assert(strlcat(deep, "/x", sizeof(deep)) < sizeof(deep));
        mk_dir(deep, 0755);
    }
    assert(VERIFY_TREE() != 0);
    for (int i = 0; i < 33; ++i) {
        assert(rmdir(deep) == 0);
        *strrchr(deep, '/') = '\0';
    }
    assert(VERIFY_TREE() == 0 && fd_count() == before);
    assert(unlink(file) == 0 && rmdir(res) == 0);
#undef VERIFY_TREE
}

static void test_b2_b3_b4_m1_m5_helpers(const char *term_recorder_bin) {
    reset_mocks();
    char apps[PATH_MAX], stg[PATH_MAX], app_new[PATH_MAX], app_old[PATH_MAX];
    snprintf(apps, sizeof(apps), "%s/Apps", g_root); mk_dir(apps, 0775); /* B1 realistic mode */
    snprintf(stg, sizeof(stg), "%s/Apps/.stage", g_root); mk_dir(stg, 0700);
    snprintf(app_new, sizeof(app_new), "%s/Dynamic Island.app", stg); mk_dir(app_new, 0755);

    struct stat st_apps, st_new;
    assert(stat(apps, &st_apps) == 0);
    assert(stat(app_new, &st_new) == 0);

    /* R5-B2: Empty/unverified bundle MUST be rejected by atomic_swap (exit 10 untouched)! */
    assert(sheng_di_internal_atomic_swap(
        "excl", stg, "Dynamic Island.app", apps, "Dynamic Island.app",
        st_apps.st_dev, st_apps.st_ino, st_new.st_dev, st_new.st_ino, false, 0, 0) == SHENG_DI_SWAP_EXIT_UNTOUCHED);

    /* Populate complete trusted nested bundle inside app_new before swapping */
    make_full_bundle_c(app_new, "org.unixnu.dynamic-island", "org.unixnu.dynamic-island.menubar", NULL);
    assert(stat(app_new, &st_new) == 0);

    test_tree_perms(stg, app_new, st_new);

    /* B4: expected_dst_dir_ino == 0 MUST be rejected (exit 10 untouched)! */
    assert(sheng_di_internal_atomic_swap(
        "excl", stg, "Dynamic Island.app", apps, "Dynamic Island.app",
        st_apps.st_dev, 0, st_new.st_dev, st_new.st_ino, false, 0, 0) == SHENG_DI_SWAP_EXIT_UNTOUCHED);

    /* Valid excl install -> exit 0 */
    assert(sheng_di_internal_atomic_swap(
        "excl", stg, "Dynamic Island.app", apps, "Dynamic Island.app",
        st_apps.st_dev, st_apps.st_ino, st_new.st_dev, st_new.st_ino, false, 0, 0) == SHENG_DI_SWAP_EXIT_SWAPPED);

    /* Paths inside swapped apps/Dynamic Island.app */
    snprintf(app_old, sizeof(app_old), "%s/Dynamic Island.app", apps);
    char contents[PATH_MAX], plist[PATH_MAX], macos[PATH_MAX], helpers[PATH_MAX], inner[PATH_MAX], inner_c[PATH_MAX], inner_m[PATH_MAX], inner_plist[PATH_MAX];
    snprintf(contents, sizeof(contents), "%s/Contents", app_old);
    snprintf(macos, sizeof(macos), "%s/MacOS", contents);
    snprintf(helpers, sizeof(helpers), "%s/Helpers", contents);
    snprintf(inner, sizeof(inner), "%s/DynamicIslandMenuBar.app", helpers);
    snprintf(inner_c, sizeof(inner_c), "%s/Contents", inner);
    snprintf(inner_m, sizeof(inner_m), "%s/MacOS", inner_c);
    char ex1[PATH_MAX], ex2[PATH_MAX];
    snprintf(ex1, sizeof(ex1), "%s/DynamicIsland", macos);
    snprintf(ex2, sizeof(ex2), "%s/DynamicIslandMenuBar", inner_m);
    snprintf(plist, sizeof(plist), "%s/Info.plist", contents);
    snprintf(inner_plist, sizeof(inner_plist), "%s/Info.plist", inner_c);

    /* R2 B1 + R3-M4 + R5-B2: --internal-verify-bundle-id ALWAYS enforces full outer+inner plist AND exec trust! */
    struct stat st_old;
    assert(stat(app_old, &st_old) == 0);
    write_file_str(plist,
        "<?xml version=\"1.0\" encoding=\"UTF-8\"?><plist version=\"1.0\"><dict>"
        "<key>CFBundleIdentifier</key><string>com.other.unrelated</string></dict></plist>", 0644);
    assert(sheng_di_internal_verify_bundle_id(apps, "Dynamic Island.app", false, 0, 0, false) == SHENG_DI_EXIT_ERR);
    assert(sheng_di_internal_remove_bundle(apps, "Dynamic Island.app") == SHENG_DI_EXIT_ERR);
    assert(access(app_old, F_OK) == 0);

    write_file_str(plist,
        "<?xml version=\"1.0\" encoding=\"UTF-8\"?><plist version=\"1.0\"><dict>"
        "<key>CFBundleIdentifier</key><string>org.unixnu.dynamic-island</string></dict></plist>", 0644);
    assert(sheng_di_internal_verify_bundle_id(apps, "Dynamic Island.app", true, st_old.st_dev, st_old.st_ino, false) == SHENG_DI_EXIT_OK);
    assert(sheng_di_internal_verify_bundle_id(apps, "Dynamic Island.app", true, st_old.st_dev, st_old.st_ino + 1, false) == SHENG_DI_EXIT_ERR);

    /* R5-B2: Missing/wrong inner Info.plist MUST fail EVEN with verify_layout=false! */
    unlink(inner_plist);
    assert(sheng_di_internal_verify_bundle_id(apps, "Dynamic Island.app", false, 0, 0, false) == SHENG_DI_EXIT_ERR);
    assert(sheng_di_internal_verify_bundle_id(apps, "Dynamic Island.app", false, 0, 0, true) == SHENG_DI_EXIT_ERR);
    write_file_str(inner_plist,
        "<?xml version=\"1.0\" encoding=\"UTF-8\"?><plist version=\"1.0\"><dict>"
        "<key>CFBundleIdentifier</key><string>com.wrong.inner</string></dict></plist>", 0644);
    assert(sheng_di_internal_verify_bundle_id(apps, "Dynamic Island.app", false, 0, 0, false) == SHENG_DI_EXIT_ERR);
    assert(sheng_di_internal_verify_bundle_id(apps, "Dynamic Island.app", false, 0, 0, true) == SHENG_DI_EXIT_ERR);
    write_file_str(inner_plist,
        "<?xml version=\"1.0\" encoding=\"UTF-8\"?><plist version=\"1.0\"><dict>"
        "<key>CFBundleIdentifier</key><string>org.unixnu.dynamic-island.menubar</string></dict></plist>", 0644);
    assert(sheng_di_internal_verify_bundle_id(apps, "Dynamic Island.app", true, st_old.st_dev, st_old.st_ino, true) == SHENG_DI_EXIT_OK);

    /* R5-B2: User-owned inner executable & user-owned inner plist rejected EVEN on ordinary verify_bundle_id! */
    g_spoof_uid_name = "DynamicIslandMenuBar";
    g_spoof_uid_skip = 0;
    g_spoof_uid_val = g_ops.expected_uid + 100u;
    assert(sheng_di_internal_verify_bundle_id(apps, "Dynamic Island.app", false, 0, 0, false) == SHENG_DI_EXIT_ERR);
    g_spoof_uid_name = NULL;
    g_spoof_uid_fd = -1;

    g_spoof_uid_name = "Info.plist";
    g_spoof_uid_skip = 1; /* outer Info.plist passes; inner Info.plist spoofed! */
    g_spoof_uid_val = g_ops.expected_uid + 100u;
    assert(sheng_di_internal_verify_bundle_id(apps, "Dynamic Island.app", false, 0, 0, false) == SHENG_DI_EXIT_ERR);
    g_spoof_uid_name = NULL;
    g_spoof_uid_skip = 0;
    g_spoof_uid_fd = -1;

    /* R4-B3: Untrusted bundle/plist/dir ownership or group-write AND hard-linked executable MUST be rejected! */
    assert(chmod(app_old, 0775) == 0);
    assert(sheng_di_internal_verify_bundle_id(apps, "Dynamic Island.app", false, 0, 0, false) == SHENG_DI_EXIT_ERR);
    assert(sheng_di_internal_remove_bundle(apps, "Dynamic Island.app") == SHENG_DI_EXIT_ERR);
    assert(chmod(app_old, 0755) == 0);

    assert(chmod(contents, 0775) == 0);
    assert(sheng_di_internal_verify_bundle_id(apps, "Dynamic Island.app", false, 0, 0, false) == SHENG_DI_EXIT_ERR);
    assert(chmod(contents, 0755) == 0);

    assert(chmod(plist, 0664) == 0);
    assert(sheng_di_internal_verify_bundle_id(apps, "Dynamic Island.app", false, 0, 0, false) == SHENG_DI_EXIT_ERR);
    assert(chmod(plist, 0644) == 0);

    g_spoof_uid_name = "Dynamic Island.app";
    g_spoof_uid_val = g_ops.expected_uid + 100u;
    assert(sheng_di_internal_verify_bundle_id(apps, "Dynamic Island.app", false, 0, 0, false) == SHENG_DI_EXIT_ERR);
    assert(sheng_di_internal_remove_bundle(apps, "Dynamic Island.app") == SHENG_DI_EXIT_ERR);
    g_spoof_uid_name = NULL;
    g_spoof_uid_fd = -1;

    /* R4-B3 + R5-B2: Hard-linked executable (nlink==2, both 0755 and 0000) rejected by ordinary AND full verify,
     * AND NEVER quarantined or chmodded to 0000 by remove_bundle! */
    char ex1_hl[PATH_MAX];
    snprintf(ex1_hl, sizeof(ex1_hl), "%s/outside_exec_link", g_root);
    assert(link(ex1, ex1_hl) == 0);
    assert(sheng_di_internal_verify_bundle_id(apps, "Dynamic Island.app", false, 0, 0, false) == SHENG_DI_EXIT_ERR);
    assert(sheng_di_internal_verify_bundle_id(apps, "Dynamic Island.app", false, 0, 0, true) == SHENG_DI_EXIT_ERR);
    assert(sheng_di_internal_remove_bundle(apps, "Dynamic Island.app") == SHENG_DI_EXIT_ERR);
    struct stat hl_st;
    assert(lstat(ex1_hl, &hl_st) == 0 && (hl_st.st_mode & 07777u) == 0755u); /* NEVER stripped to 0000! */
    assert(access(app_old, F_OK) == 0); /* R5-B2: Rejected BEFORE quarantine rename! */
    assert(chmod(ex1_hl, 0000) == 0);
    assert(sheng_di_internal_verify_bundle_id(apps, "Dynamic Island.app", false, 0, 0, false) == SHENG_DI_EXIT_ERR);
    assert(sheng_di_internal_remove_bundle(apps, "Dynamic Island.app") == SHENG_DI_EXIT_ERR);
    assert(chmod(ex1_hl, 0755) == 0);
    assert(unlink(ex1_hl) == 0);

    /* R4-m4: Quarantine names with zero/leading-zero or out-of-range PIDs MUST NOT be treated as managed quarantines! */
    char bad_pid_q1[PATH_MAX], bad_pid_q2[PATH_MAX];
    snprintf(bad_pid_q1, sizeof(bad_pid_q1), "%s/.DynamicIsland.removing.000.0123456789abcdef", apps);
    snprintf(bad_pid_q2, sizeof(bad_pid_q2), "%s/.DynamicIsland.removing.100000.0123456789abcdef", apps);
    mk_dir(bad_pid_q1, 0755);
    mk_dir(bad_pid_q2, 0755);

    /* R3-M1 + R4-M3: Simulate interrupted temp sidecar creation (renameatx EIO) + leftover partial .id.tmp.* files
     * AND parent fsync EIO -> verify executables are 0000, retry cleans partial temps, syncs parent, and converges! */
    /* First, restore canonical bundle (already quarantined by the nlink==2 test above) -> finish removing via R4-M3 test! */
    g_fail_renameatx_once = 1;
    assert(sheng_di_internal_remove_bundle(apps, "Dynamic Island.app") == SHENG_DI_EXIT_ERR);
    assert(access(bad_pid_q1, F_OK) == 0 && access(bad_pid_q2, F_OK) == 0); /* R4-m4 untouched! */
    /* Find the quarantined dir, verify BOTH executables are ALREADY 0000, and drop 0-byte & 12-byte partial .id.tmp.*! */
    {
        DIR *ad = opendir(apps);
        assert(ad != NULL);
        bool checked_q = false;
        struct dirent *de;
        while ((de = readdir(ad)) != NULL) {
            if (strncmp(de->d_name, ".DynamicIsland.removing.", 24) == 0 &&
                strcmp(de->d_name, ".DynamicIsland.removing.000.0123456789abcdef") != 0 &&
                strcmp(de->d_name, ".DynamicIsland.removing.100000.0123456789abcdef") != 0 &&
                strstr(de->d_name, ".id") == NULL) {
                char qex1[PATH_MAX], qex2[PATH_MAX], ptmp0[PATH_MAX], ptmp12[PATH_MAX];
                snprintf(qex1, sizeof(qex1), "%s/%s/%s", apps, de->d_name, SHENG_DI_EXEC_REL_OUTER);
                snprintf(qex2, sizeof(qex2), "%s/%s/%s", apps, de->d_name, SHENG_DI_EXEC_REL_INNER);
                struct stat qs1, qs2;
                assert(lstat(qex1, &qs1) == 0 && (qs1.st_mode & 07777u) == 0000u);
                assert(lstat(qex2, &qs2) == 0 && (qs2.st_mode & 07777u) == 0000u);
                snprintf(ptmp0, sizeof(ptmp0), "%s/%s.id.tmp.0000000000000000", apps, de->d_name);
                snprintf(ptmp12, sizeof(ptmp12), "%s/%s.id.tmp.0123456789abcdef", apps, de->d_name);
                write_file_str(ptmp0, "", 0600);
                write_file_str(ptmp12, "dev=1 ino=2 ", 0600);
                checked_q = true;
            }
        }
        closedir(ad);
        assert(checked_q);
    }
    /* R4-M3: Parent fsync EIO during sidecar publication MUST fail closed BEFORE recursive deletion! */
    g_fail_fsync_once_fd = 1;
    g_observed_pre_rmdir = false;
    assert(sheng_di_internal_remove_bundle(apps, "Dynamic Island.app") == SHENG_DI_EXIT_ERR);
    assert(!g_observed_pre_rmdir);
    /* Now inject AT_REMOVEDIR EBUSY once (interruption AFTER emptying qfd, BEFORE AT_REMOVEDIR):
     * sidecar MUST persist, leaving empty dir + root-owned sidecar, and retry MUST converge cleanly! */
    g_observed_quar_0000 = false;
    g_observed_pre_rmdir = false;
    g_fail_rmdir_once = 1;
    assert(sheng_di_internal_remove_bundle(apps, "Dynamic Island.app") == SHENG_DI_EXIT_ERR);
    assert(g_observed_quar_0000 && g_observed_pre_rmdir);
    /* Retry on now-empty quarantine dir -> sidecar positively identifies empty dir -> BOTH dir and sidecar removed! */
    g_ops.post_quarantine_chmod_hook = NULL;
    assert(sheng_di_internal_remove_bundle(apps, "Dynamic Island.app") == SHENG_DI_EXIT_OK);
    /* Confirm invalid-PID dirs from R4-m4 were NEVER touched, then clean them up */
    assert(access(bad_pid_q1, F_OK) == 0 && access(bad_pid_q2, F_OK) == 0);
    assert(rmdir(bad_pid_q1) == 0 && rmdir(bad_pid_q2) == 0);

    /* R2 B3 + R3-M1: Unverified quarantine remnant (no Info.plist, no sidecar, no marker) MUST BE PRESERVED! */
    g_ops.post_quarantine_chmod_hook = NULL;
    char unverified_q[PATH_MAX], uq_c[PATH_MAX], uq_m[PATH_MAX], uq_e[PATH_MAX];
    snprintf(unverified_q, sizeof(unverified_q), "%s/.DynamicIsland.removing.99999.0123456789abcdef", apps);
    mk_dir(unverified_q, 0755);
    snprintf(uq_c, sizeof(uq_c), "%s/Contents", unverified_q); mk_dir(uq_c, 0755);
    snprintf(uq_m, sizeof(uq_m), "%s/MacOS", uq_c); mk_dir(uq_m, 0755);
    snprintf(uq_e, sizeof(uq_e), "%s/DynamicIsland", uq_m); write_file_str(uq_e, "keep", 0755);
    assert(sheng_di_internal_remove_bundle(apps, "Dynamic Island.app") == SHENG_DI_EXIT_ERR);
    assert(access(uq_e, F_OK) == 0); /* Preserved untouched! */
    /* Conflicting Info.plist + valid sidecar MUST STILL be rejected and preserved! */
    char uq_plist[PATH_MAX], uq_sidecar[PATH_MAX];
    struct stat uq_st;
    assert(stat(unverified_q, &uq_st) == 0);
    snprintf(uq_plist, sizeof(uq_plist), "%s/Info.plist", uq_c);
    write_file_str(uq_plist,
        "<?xml version=\"1.0\" encoding=\"UTF-8\"?><plist version=\"1.0\"><dict>"
        "<key>CFBundleIdentifier</key><string>com.conflicting.app</string></dict></plist>", 0644);
    snprintf(uq_sidecar, sizeof(uq_sidecar), "%s.id", unverified_q);
    char sc_body[128];
    snprintf(sc_body, sizeof(sc_body), "dev=%lld ino=%llu id=org.unixnu.dynamic-island\n",
             (long long)uq_st.st_dev, (unsigned long long)uq_st.st_ino);
    write_file_str(uq_sidecar, sc_body, 0600);
    assert(sheng_di_internal_remove_bundle(apps, "Dynamic Island.app") == SHENG_DI_EXIT_ERR);
    assert(access(uq_e, F_OK) == 0);
    /* R5-B2: Valid outer sidecar + remaining conflicting OR untrusted inner Info.plist MUST STILL fail closed! */
    unlink(uq_plist);
    char uq_h[PATH_MAX], uq_in[PATH_MAX], uq_inc[PATH_MAX], uq_inp[PATH_MAX];
    snprintf(uq_h, sizeof(uq_h), "%s/Helpers", uq_c); mk_dir(uq_h, 0755);
    snprintf(uq_in, sizeof(uq_in), "%s/DynamicIslandMenuBar.app", uq_h); mk_dir(uq_in, 0755);
    snprintf(uq_inc, sizeof(uq_inc), "%s/Contents", uq_in); mk_dir(uq_inc, 0755);
    snprintf(uq_inp, sizeof(uq_inp), "%s/Info.plist", uq_inc);
    write_file_str(uq_inp,
        "<?xml version=\"1.0\" encoding=\"UTF-8\"?><plist version=\"1.0\"><dict>"
        "<key>CFBundleIdentifier</key><string>com.conflicting.inner</string></dict></plist>", 0644);
    assert(sheng_di_internal_remove_bundle(apps, "Dynamic Island.app") == SHENG_DI_EXIT_ERR);
    assert(access(uq_e, F_OK) == 0);
    write_file_str(uq_inp,
        "<?xml version=\"1.0\" encoding=\"UTF-8\"?><plist version=\"1.0\"><dict>"
        "<key>CFBundleIdentifier</key><string>org.unixnu.dynamic-island.menubar</string></dict></plist>", 0644);
    assert(chmod(uq_inp, 0664) == 0);
    assert(sheng_di_internal_remove_bundle(apps, "Dynamic Island.app") == SHENG_DI_EXIT_ERR);
    assert(access(uq_e, F_OK) == 0);
    assert(chmod(uq_inp, 0644) == 0);
    /* R5-M4: Final .id sidecar with spoofed inherited admin GID (80) MUST STILL be rejected! */
    g_spoof_gid_prefix = ".DynamicIsland.removing.99999.0123456789abcdef.id";
    g_spoof_gid_val = 80;
    assert(sheng_di_internal_remove_bundle(apps, "Dynamic Island.app") == SHENG_DI_EXIT_ERR);
    assert(access(uq_e, F_OK) == 0);
    g_spoof_gid_prefix = NULL;
    g_spoof_gid_fd = -1;
    /* Clean valid (dev, ino) sidecar + trusted inner plist converges cleanly! */
    assert(sheng_di_internal_remove_bundle(apps, "Dynamic Island.app") == SHENG_DI_EXIT_OK);
    assert(access(unverified_q, F_OK) != 0 && access(uq_sidecar, F_OK) != 0);

    /* R5-M4: Unpublished .id.tmp.<16hex> with inherited /Applications admin group (GID 80) MUST recover cleanly! */
    {
        char inh_tmp[PATH_MAX];
        snprintf(inh_tmp, sizeof(inh_tmp), "%s/.DynamicIsland.removing.1234.0123456789abcdef.id.tmp.abcdef0123456789", apps);
        write_file_str(inh_tmp, "dev=1 ino=2 ", 0600);
        g_spoof_gid_prefix = ".DynamicIsland.removing.1234.0123456789abcdef.id.tmp.";
        g_spoof_gid_val = 80;
        assert(sheng_di_internal_remove_bundle(apps, "Dynamic Island.app") == SHENG_DI_EXIT_OK);
        assert(access(inh_tmp, F_OK) != 0);
        g_spoof_gid_prefix = NULL;
        g_spoof_gid_fd = -1;
    }

    /* R3-B4: Native FD-relative managed binary removal rejects symlinked /private/var/ngpu & symlink leaf! */
    setup_tree();
    char ngpu_dir[PATH_MAX], bin_dir[PATH_MAX], bin_cli[PATH_MAX], bin_dmn[PATH_MAX], bin_keep[PATH_MAX], outside[PATH_MAX], out_cli[PATH_MAX];
    snprintf(ngpu_dir, sizeof(ngpu_dir), "%s/private/var/ngpu", g_root);
    snprintf(bin_dir, sizeof(bin_dir), "%s/bin", ngpu_dir);
    snprintf(outside, sizeof(outside), "%s/outside_ngpu", g_root);
    mk_dir(outside, 0755);
    char out_bin[PATH_MAX];
    snprintf(out_bin, sizeof(out_bin), "%s/bin", outside); mk_dir(out_bin, 0755);
    snprintf(out_cli, sizeof(out_cli), "%s/sheng-dynamic-island", out_bin); write_file_str(out_cli, "keep-outside", 0755);
    assert(symlink(outside, ngpu_dir) == 0);
    assert(sheng_di_internal_remove_managed_bins() == SHENG_DI_EXIT_ERR);
    assert(access(out_cli, F_OK) == 0);
    unlink(ngpu_dir);
    mk_dir(ngpu_dir, 0755);
    mk_dir(bin_dir, 0755);
    snprintf(bin_cli, sizeof(bin_cli), "%s/sheng-dynamic-island", bin_dir);
    snprintf(bin_dmn, sizeof(bin_dmn), "%s/sheng-dynamic-islandd", bin_dir);
    snprintf(bin_keep, sizeof(bin_keep), "%s/other-tool", bin_dir);
    write_file_str(bin_keep, "keep-sibling", 0755);
    assert(symlink(out_cli, bin_cli) == 0);
    assert(sheng_di_internal_remove_managed_bins() == SHENG_DI_EXIT_ERR);
    assert(access(out_cli, F_OK) == 0);
    unlink(bin_cli);
    write_file_str(bin_cli, "cli", 0755);
    write_file_str(bin_dmn, "dmn", 0755);
    assert(sheng_di_internal_remove_managed_bins() == SHENG_DI_EXIT_OK);
    assert(access(bin_cli, F_OK) != 0 && access(bin_dmn, F_OK) != 0);
    assert(access(bin_dir, F_OK) == 0 && access(bin_keep, F_OK) == 0);

    /* R3-B3 + R3-M12 + R3-M13 + R5-B2: Real live process quiescence with MANDATORY full bundle trust,
     * per-PID proc_pidpath classification, Phase-1 inspect-err NO-SIGKILL guard, and GOT_TERM -> delayed SIGKILL (-9)! */
    {
        char qapp[PATH_MAX], qp[PATH_MAX], qex[PATH_MAX];
        snprintf(qapp, sizeof(qapp), "%s/QuiesceTarget.app", apps);
        make_full_bundle_c(qapp, "org.unixnu.dynamic-island", "org.unixnu.dynamic-island.menubar", term_recorder_bin);
        snprintf(qp, sizeof(qp), "%s/Contents/Info.plist", qapp);
        snprintf(qex, sizeof(qex), "%s/Contents/MacOS/DynamicIsland", qapp);
        struct stat qapp_st;
        assert(stat(qapp, &qapp_st) == 0);

        int p_out[2];
        assert(pipe(p_out) == 0);
        pid_t tpid = fork();
        assert(tpid >= 0);
        if (tpid == 0) {
            close(p_out[0]);
            dup2(p_out[1], STDOUT_FILENO);
            close(p_out[1]);
            execl(qex, "DynamicIsland", (char *)NULL);
            _exit(127);
        }
        close(p_out[1]);
        char line[64];
        assert(read_line_timeout(p_out[0], line, sizeof(line), 3000) && strcmp(line, "READY") == 0);

        /* (a) R3-B3 + R4-M13: Wrong expected inode -> fails closed, process STILL ALIVE & ZERO SIGTERM bytes! */
        assert(sheng_di_internal_quiesce_procs(apps, "QuiesceTarget.app", true, qapp_st.st_dev, qapp_st.st_ino + 1) == SHENG_DI_EXIT_ERR);
        int st_live = 0;
        assert(waitpid(tpid, &st_live, WNOHANG) == 0);
        assert_no_bytes_ready(p_out[0], 40);

        /* An ordinary bundle with only a positive outer ID cannot select recovery. */
        const char *inner_paths[] = {
            "Contents/Helpers/DynamicIslandMenuBar.app/Contents/Info.plist", SHENG_DI_EXEC_REL_INNER
        };
        for (size_t i = 0; i < 2; ++i) {
            char missing[PATH_MAX], moved[PATH_MAX];
            snprintf(missing, sizeof(missing), "%s/%s", qapp, inner_paths[i]);
            snprintf(moved, sizeof(moved), "%s.saved", missing);
            assert(rename(missing, moved) == 0);
            assert(sheng_di_internal_quiesce_procs(apps, "QuiesceTarget.app", false, 0, 0) == SHENG_DI_EXIT_ERR);
            assert(waitpid(tpid, &st_live, WNOHANG) == 0);
            assert_no_bytes_ready(p_out[0], 40);
            assert(rename(moved, missing) == 0);
        }

        /* (b) R3-B3 + R4-B3 + R5-B2: Wrong CFBundleIdentifier, spoofed outer owner, hard-linked outer exec (0755 & 0000),
         * user-owned inner exec, and user-owned inner plist -> ALL fail closed with ZERO SIGTERM! */
        write_file_str(qp,
            "<?xml version=\"1.0\" encoding=\"UTF-8\"?><plist version=\"1.0\"><dict>"
            "<key>CFBundleIdentifier</key><string>com.unrelated.live</string></dict></plist>", 0644);
        assert(sheng_di_internal_quiesce_procs(apps, "QuiesceTarget.app", false, 0, 0) == SHENG_DI_EXIT_ERR);
        assert(waitpid(tpid, &st_live, WNOHANG) == 0);
        assert_no_bytes_ready(p_out[0], 40);
        write_file_str(qp,
            "<?xml version=\"1.0\" encoding=\"UTF-8\"?><plist version=\"1.0\"><dict>"
            "<key>CFBundleIdentifier</key><string>org.unixnu.dynamic-island</string></dict></plist>", 0644);

        g_spoof_uid_name = "QuiesceTarget.app";
        g_spoof_uid_skip = 0;
        g_spoof_uid_val = g_ops.expected_uid + 100u;
        assert(sheng_di_internal_quiesce_procs(apps, "QuiesceTarget.app", true, qapp_st.st_dev, qapp_st.st_ino) == SHENG_DI_EXIT_ERR);
        assert(waitpid(tpid, &st_live, WNOHANG) == 0);
        assert_no_bytes_ready(p_out[0], 40);
        g_spoof_uid_name = NULL;
        g_spoof_uid_fd = -1;

        /* R5-B2 (1 & 2): Hard-linked outer executable (0755 and 0000) -> ZERO SIGTERM! */
        char qex_hl[PATH_MAX];
        snprintf(qex_hl, sizeof(qex_hl), "%s/quiesce_exec_hl", g_root);
        assert(link(qex, qex_hl) == 0);
        assert(sheng_di_internal_quiesce_procs(apps, "QuiesceTarget.app", true, qapp_st.st_dev, qapp_st.st_ino) == SHENG_DI_EXIT_ERR);
        assert(waitpid(tpid, &st_live, WNOHANG) == 0);
        assert_no_bytes_ready(p_out[0], 40);
        assert(chmod(qex_hl, 0000) == 0);
        assert(sheng_di_internal_quiesce_procs(apps, "QuiesceTarget.app", true, qapp_st.st_dev, qapp_st.st_ino) == SHENG_DI_EXIT_ERR);
        assert(waitpid(tpid, &st_live, WNOHANG) == 0);
        assert_no_bytes_ready(p_out[0], 40);
        assert(chmod(qex_hl, 0755) == 0);
        assert(unlink(qex_hl) == 0);

        /* R5-B2 (3): User-owned inner executable -> ZERO SIGTERM! */
        g_spoof_uid_name = "DynamicIslandMenuBar";
        g_spoof_uid_skip = 0;
        g_spoof_uid_val = g_ops.expected_uid + 100u;
        assert(sheng_di_internal_quiesce_procs(apps, "QuiesceTarget.app", true, qapp_st.st_dev, qapp_st.st_ino) == SHENG_DI_EXIT_ERR);
        assert(waitpid(tpid, &st_live, WNOHANG) == 0);
        assert_no_bytes_ready(p_out[0], 40);
        g_spoof_uid_name = NULL;
        g_spoof_uid_fd = -1;

        /* R5-B2 (4): User-owned inner Info.plist -> ZERO SIGTERM! */
        g_spoof_uid_name = "Info.plist";
        g_spoof_uid_skip = 1;
        g_spoof_uid_val = g_ops.expected_uid + 100u;
        assert(sheng_di_internal_quiesce_procs(apps, "QuiesceTarget.app", true, qapp_st.st_dev, qapp_st.st_ino) == SHENG_DI_EXIT_ERR);
        assert(waitpid(tpid, &st_live, WNOHANG) == 0);
        assert_no_bytes_ready(p_out[0], 40);
        g_spoof_uid_name = NULL;
        g_spoof_uid_skip = 0;
        g_spoof_uid_fd = -1;

        /* (c) R3-M12 + R4-M13: Real per-PID proc_pidpath EINVAL and ENOENT -> fails closed, ZERO SIGTERM! */
        g_pidpath_hook_pid = tpid;
        g_pidpath_hook_errno = EINVAL;
        assert(sheng_di_internal_quiesce_procs(apps, "QuiesceTarget.app", true, qapp_st.st_dev, qapp_st.st_ino) == SHENG_DI_EXIT_ERR);
        assert(waitpid(tpid, &st_live, WNOHANG) == 0);
        assert_no_bytes_ready(p_out[0], 40);
        g_pidpath_hook_errno = ENOENT;
        assert(sheng_di_internal_quiesce_procs(apps, "QuiesceTarget.app", true, qapp_st.st_dev, qapp_st.st_ino) == SHENG_DI_EXIT_ERR);
        assert(waitpid(tpid, &st_live, WNOHANG) == 0);
        assert_no_bytes_ready(p_out[0], 40);
        g_pidpath_hook_pid = -1;

        /* (d) R3-M13 + R4-M13: Phase-1 PROC_MATCH_INSPECT_ERR -> fails closed, ZERO SIGTERM & ZERO SIGKILL! */
        g_phase_err_pid = tpid;
        g_phase_err_phase = 1;
        g_phase_err_count = 10;
        assert(sheng_di_internal_quiesce_procs(apps, "QuiesceTarget.app", true, qapp_st.st_dev, qapp_st.st_ino) == SHENG_DI_EXIT_ERR);
        assert(waitpid(tpid, &st_live, WNOHANG) == 0);
        assert_no_bytes_ready(p_out[0], 40);
        g_phase_err_pid = -1;
        g_phase_err_count = 0;

        /* (d2) R4-B1 + R5-B2: Process identity changes DURING Phase-1 Info.plist read -> proc_check_identity runs AFTER
         * full bundle verification (outer+inner plists = 2 opens per check -> 4 opens in entry+collect; open #5 = Phase-1)! */
        g_plist_open_mutate_pid = tpid;
        g_plist_open_skip = 4;
        g_plist_open_mutated = false;
        g_plist_open_returned_unrelated = false;
        assert(sheng_di_internal_quiesce_procs(apps, "QuiesceTarget.app", true, qapp_st.st_dev, qapp_st.st_ino) == SHENG_DI_EXIT_OK);
        assert(g_plist_open_mutated && g_plist_open_returned_unrelated);
        assert(waitpid(tpid, &st_live, WNOHANG) == 0);
        assert_no_bytes_ready(p_out[0], 40); /* PROVES ZERO SIGTERM was sent despite changed identity! */
        g_plist_open_mutate_pid = -1;
        g_plist_open_mutated = false;
        g_plist_open_returned_unrelated = false;

        /* (e) R3-M12 + R4-M13: Clean verified quiesce -> child receives FRESH SIGTERM (prints GOT_TERM), waits >=1.8s, dies by SIGKILL (-9)! */
        uint64_t qt0 = sheng_di_monotonic_ms();
        assert(sheng_di_internal_quiesce_procs(apps, "QuiesceTarget.app", true, qapp_st.st_dev, qapp_st.st_ino) == SHENG_DI_EXIT_OK);
        uint64_t qdt = sheng_di_monotonic_ms() - qt0;
        assert(read_line_timeout(p_out[0], line, sizeof(line), 2000) && strcmp(line, "GOT_TERM") == 0);
        int ws_t = 0;
        assert(waitpid(tpid, &ws_t, 0) == tpid && WIFSIGNALED(ws_t) && WTERMSIG(ws_t) == SIGKILL);
        assert(qdt >= 1800ull);
        close(p_out[0]);
        assert(sheng_di_internal_remove_bundle(apps, "QuiesceTarget.app") == SHENG_DI_EXIT_OK);

        /* A real process in a partially removed quarantine is drained only by removal. */
        const char *name = ".DynamicIsland.removing.1234.0123456789abcdef";
        snprintf(qapp, sizeof(qapp), "%s/%s", apps, name);
        make_full_bundle_c(qapp, "org.unixnu.dynamic-island", "org.unixnu.dynamic-island.menubar", term_recorder_bin);
        snprintf(qp, sizeof(qp), "%s/%s", qapp, inner_paths[0]);
        assert(unlink(qp) == 0);
        snprintf(qex, sizeof(qex), "%s/%s", qapp, SHENG_DI_EXEC_REL_OUTER);
        assert(pipe(p_out) == 0);
        tpid = fork();
        assert(tpid >= 0);
        if (tpid == 0) {
            close(p_out[0]);
            dup2(p_out[1], STDOUT_FILENO);
            close(p_out[1]);
            alarm(10);
            execl(qex, "DynamicIsland", (char *)NULL);
            _exit(127);
        }
        close(p_out[1]);
        assert(read_line_timeout(p_out[0], line, sizeof(line), 3000) && !strcmp(line, "READY"));
        assert(sheng_di_internal_quiesce_procs(apps, name, false, 0, 0) == SHENG_DI_EXIT_ERR);
        assert_no_bytes_ready(p_out[0], 40);
        assert(sheng_di_internal_remove_bundle(apps, "Dynamic Island.app") == SHENG_DI_EXIT_OK);
        assert(read_line_timeout(p_out[0], line, sizeof(line), 2000) && !strcmp(line, "GOT_TERM"));
        assert(waitpid(tpid, &ws_t, 0) == tpid && WIFSIGNALED(ws_t) && WTERMSIG(ws_t) == SIGKILL);
        close(p_out[0]);
        assert(access(qapp, F_OK) != 0 && errno == ENOENT);
    }

    /* R2 B2 + R3-B2 + R3-M12: Runtime lock strictness (reject 0644 & nlink>1) + BOTH-SIDES synchronized lock drainage! */
    setup_tree();
    char state_p[PATH_MAX], lock_p[PATH_MAX], lock_hl[PATH_MAX], maint_p[PATH_MAX];
    snprintf(state_p, sizeof(state_p), "%s/private/var/db/unixnu/dynamic-island/state", g_root);
    snprintf(lock_p, sizeof(lock_p), "%s/private/var/db/unixnu/dynamic-island/lock", g_root);
    snprintf(lock_hl, sizeof(lock_hl), "%s/private/var/db/unixnu/dynamic-island/lock_hl", g_root);
    snprintf(maint_p, sizeof(maint_p), "%s/private/var/db/unixnu/dynamic-island/.maintenance", g_root);
    write_file_str(state_p, "0\n", 0644);
    write_file_str(maint_p, "", 0644);
    /* Reject non-0600 (0644 & 0700) or hardlinked runtime lock on cleanup (R4-M2) */
    assert(chmod(lock_p, 0644) == 0);
    assert(sheng_di_internal_remove_data_dir() == SHENG_DI_EXIT_ERR);
    assert(access(state_p, F_OK) == 0);
    assert(chmod(lock_p, 0700) == 0);
    assert(sheng_di_internal_remove_data_dir() == SHENG_DI_EXIT_ERR);
    assert(access(state_p, F_OK) == 0);
    assert(chmod(lock_p, 0600) == 0);
    assert(link(lock_p, lock_hl) == 0);
    assert(sheng_di_internal_remove_data_dir() == SHENG_DI_EXIT_ERR);
    unlink(lock_hl);

    g_fail_flock = true;
    assert(sheng_di_internal_remove_data_dir() == SHENG_DI_EXIT_ERR);
    assert(access(state_p, F_OK) == 0 && access(lock_p, F_OK) == 0 && access(maint_p, F_OK) == 0);
    g_fail_flock = false;

    /* Synchronized BOTH-sides runtime lock drainage: cleaner signals p_entering BEFORE real flock(LOCK_EX)! */
    int p_locked[2], p_entering[2], p_release[2];
    assert(pipe(p_locked) == 0 && pipe(p_entering) == 0 && pipe(p_release) == 0);
    pid_t hpid = fork();
    assert(hpid >= 0);
    if (hpid == 0) {
        close(p_locked[0]); close(p_entering[0]); close(p_entering[1]); close(p_release[1]);
        int lfd = open(lock_p, O_RDONLY);
        assert(lfd >= 0 && flock(lfd, LOCK_EX) == 0);
        assert(write(p_locked[1], "L", 1) == 1);
        char go = 0;
        assert(read(p_release[0], &go, 1) == 1);
        assert(access(state_p, F_OK) == 0 && access(maint_p, F_OK) == 0);
        close(lfd);
        close(p_locked[1]); close(p_release[0]);
        _exit(0);
    }
    close(p_locked[1]); close(p_release[0]);
    char ready_c = 0;
    assert(read(p_locked[0], &ready_c, 1) == 1 && ready_c == 'L');
    close(p_locked[0]);
    pid_t cpid = fork();
    assert(cpid >= 0);
    if (cpid == 0) {
        close(p_entering[0]); close(p_release[1]);
        g_flock_notify_fd = p_entering[1];
        int rc = sheng_di_internal_remove_data_dir();
        close(p_entering[1]);
        _exit(rc);
    }
    close(p_entering[1]);
    /* PROVE cleaner has actually entered flock(LOCK_EX) before asserting preservation & releasing holder! */
    char enter_c = 0;
    assert(read(p_entering[0], &enter_c, 1) == 1 && enter_c == 'W');
    close(p_entering[0]);
    usleep(30000);
    int st_c = 0;
    assert(waitpid(cpid, &st_c, WNOHANG) == 0);
    assert(access(state_p, F_OK) == 0 && access(maint_p, F_OK) == 0);
    assert(write(p_release[1], "G", 1) == 1);
    close(p_release[1]);
    int ws_h = 0, ws_c = 0;
    assert(waitpid(hpid, &ws_h, 0) == hpid && WIFEXITED(ws_h) && WEXITSTATUS(ws_h) == 0);
    assert(waitpid(cpid, &ws_c, 0) == cpid && WIFEXITED(ws_c) && WEXITSTATUS(ws_c) == 0);
    assert(access(state_p, F_OK) != 0);

    /* R3-B2 + R3-M12: clean_user_home MUST create & lock absent menubar.lock BEFORE deleting prefs,
     * AND must synchronize BOTH sides when competing holder holds menubar.lock! */
    char home[PATH_MAX], lib[PATH_MAX], pref[PATH_MAX], appsup[PATH_MAX], udi[PATH_MAX], f1[PATH_MAX], f2[PATH_MAX], f3[PATH_MAX];
    snprintf(home, sizeof(home), "%s/UserHome", g_root); mk_dir(home, 0755);
    snprintf(lib, sizeof(lib), "%s/Library", home); mk_dir(lib, 0755);
    snprintf(pref, sizeof(pref), "%s/Preferences", lib); mk_dir(pref, 0755);
    snprintf(appsup, sizeof(appsup), "%s/Application Support", lib); mk_dir(appsup, 0755);
    snprintf(udi, sizeof(udi), "%s/org.unixnu.dynamic-island", appsup); mk_dir(udi, 0700);
    snprintf(f1, sizeof(f1), "%s/org.unixnu.dynamic-island.ui.plist", pref); write_file_str(f1, "p", 0600);
    snprintf(f2, sizeof(f2), "%s/menubar.lock", udi);
    snprintf(f3, sizeof(f3), "%s/menubar.ready", udi); write_file_str(f3, "pid=99999\n", 0600);

    /* R3-B2 + R4-M2 + R5-M3: menubar.lock INITIALLY ABSENT while udi exists:
     * (1) Failed fchown MUST unlink private temp lock & leave canonical menubar.lock ABSENT!
     * (2) Failed initial temp fstat EIO MUST NOT leak canonical menubar.lock (R5-M3)!
     * (3) Failed flock MUST preserve Preferences & leave 0600 lock intact!
     * (4) Existing 0666, nlink==2, or root-owned (uid=0) lock MUST ALL be rejected with Preferences preserved! */
    unlink(f2);
    g_fail_fchown_once = 1;
    assert(sheng_di_internal_clean_user_home(home, geteuid()) == SHENG_DI_EXIT_ERR);
    assert(access(f1, F_OK) == 0 && access(f2, F_OK) != 0 && access(f3, F_OK) == 0 && access(udi, F_OK) == 0);

    /* Swap the temporary slot before rename, before failed-init cleanup, or the published slot. */
    for (int window = 1; window <= 3; ++window) {
        g_replace_temp = window;
        g_fail_fchown_once = (window == 2);
        assert(sheng_di_internal_clean_user_home(home, geteuid()) == SHENG_DI_EXIT_ERR);
        assert(!g_replace_temp && access(f1, F_OK) == 0 && access(f3, F_OK) == 0);
        char conflict[PATH_MAX], bytes[8] = {0};
        snprintf(conflict, sizeof(conflict), "%s/%s", udi, g_conflict);
        int fd = open(conflict, O_RDONLY | O_NOFOLLOW);
        assert(fd >= 0 && read(fd, bytes, 8) == 7 && !strcmp(bytes, "foreign"));
        assert(close(fd) == 0 && unlink(conflict) == 0 && access(f2, F_OK) != 0);
    }
    g_fail_temp_lock_fstat_once = 1;
    g_tracked_temp_lock_fd = -1;
    assert(sheng_di_internal_clean_user_home(home, geteuid()) == SHENG_DI_EXIT_ERR);
    assert(access(f1, F_OK) == 0 && access(f2, F_OK) != 0 && access(f3, F_OK) == 0 && access(udi, F_OK) == 0);
    g_fail_temp_lock_fstat_once = 0;
    g_tracked_temp_lock_fd = -1;

    g_fail_flock = true;
    assert(sheng_di_internal_clean_user_home(home, geteuid()) == SHENG_DI_EXIT_ERR);
    assert(access(f1, F_OK) == 0 && access(f2, F_OK) == 0 && access(f3, F_OK) == 0 && access(udi, F_OK) == 0);
    struct stat created_lst;
    assert(lstat(f2, &created_lst) == 0 && (created_lst.st_mode & 07777u) == 0600u);
    g_fail_flock = false;

    /* R4-M2: Reject 0666, nlink==2, and mismatched-UID (e.g. root-owned uid=0) existing user locks! */
    assert(chmod(f2, 0666) == 0);
    assert(sheng_di_internal_clean_user_home(home, geteuid()) == SHENG_DI_EXIT_ERR);
    assert(access(f1, F_OK) == 0);
    assert(chmod(f2, 0600) == 0);

    char f2_hl[PATH_MAX];
    snprintf(f2_hl, sizeof(f2_hl), "%s/menubar.lock.hl", g_root);
    assert(link(f2, f2_hl) == 0);
    assert(sheng_di_internal_clean_user_home(home, geteuid()) == SHENG_DI_EXIT_ERR);
    assert(access(f1, F_OK) == 0);
    unlink(f2_hl);

    g_spoof_uid_name = "menubar.lock";
    g_spoof_uid_val = 0; /* root-owned lock inside non-root user dir -> MUST reject! */
    assert(sheng_di_internal_clean_user_home(home, geteuid()) == SHENG_DI_EXIT_ERR);
    assert(access(f1, F_OK) == 0);
    g_spoof_uid_name = NULL;
    g_spoof_uid_fd = -1;

    /* Invalid expected_uid (0) -> fail closed with all 4 artifacts intact! */
    assert(sheng_di_internal_clean_user_home(home, 0) == SHENG_DI_EXIT_ERR);
    assert(access(f1, F_OK) == 0 && access(f2, F_OK) == 0);

    /* R4-B2: Support-directory replacement during flock MUST fail closed WITHOUT deleting Preferences (f1)! */
    char udi_moved[PATH_MAX];
    snprintf(udi_moved, sizeof(udi_moved), "%s/org.unixnu.dynamic-island.moved", appsup);
    g_rebind_parent_dir = appsup;
    g_rebind_backup_dir = udi_moved;
    g_rebind_triggered = false;
    assert(sheng_di_internal_clean_user_home(home, geteuid()) == SHENG_DI_EXIT_ERR);
    assert(g_rebind_triggered);
    assert(access(f1, F_OK) == 0); /* CRITICAL R4-B2: Preferences plist MUST NOT be deleted after dir rebind! */
    g_rebind_parent_dir = NULL;
    g_rebind_backup_dir = NULL;
    /* Restore original udi from udi_moved for next tests */
    {
        char tmp_new_lock[PATH_MAX];
        snprintf(tmp_new_lock, sizeof(tmp_new_lock), "%s/menubar.lock", udi);
        unlink(tmp_new_lock);
        assert(rmdir(udi) == 0);
        assert(rename(udi_moved, udi) == 0);
    }

    /* R5-B1 (1): Application Support ancestor replacement during flock MUST fail closed WITHOUT deleting Preferences
     * OR touching the detached original Application Support artifacts! */
    {
        char as_moved[PATH_MAX], as_moved_rdy[PATH_MAX], as_moved_lk[PATH_MAX];
        snprintf(as_moved, sizeof(as_moved), "%s/Application Support.moved", lib);
        g_rebind_appsup_lib = lib;
        g_rebind_appsup_backup = as_moved;
        g_rebind_appsup_triggered = false;
        assert(sheng_di_internal_clean_user_home(home, geteuid()) == SHENG_DI_EXIT_ERR);
        assert(g_rebind_appsup_triggered);
        assert(access(f1, F_OK) == 0);
        snprintf(as_moved_rdy, sizeof(as_moved_rdy), "%s/org.unixnu.dynamic-island/menubar.ready", as_moved);
        snprintf(as_moved_lk, sizeof(as_moved_lk), "%s/org.unixnu.dynamic-island/menubar.lock", as_moved);
        assert(access(as_moved_rdy, F_OK) == 0 && access(as_moved_lk, F_OK) == 0);
        g_rebind_appsup_lib = NULL;
        g_rebind_appsup_backup = NULL;
        char repl_lk[PATH_MAX];
        snprintf(repl_lk, sizeof(repl_lk), "%s/menubar.lock", udi);
        unlink(repl_lk);
        assert(rmdir(udi) == 0);
        assert(rmdir(appsup) == 0);
        assert(rename(as_moved, appsup) == 0);
    }

    /* Rebind Application Support during Phase 3 lookup, during the last pre-rmdir
     * lookup, and immediately after successful rmdir with a new canonical subtree. */
    for (int window = 1; window <= 3; ++window) {
        char moved[PATH_MAX], child[PATH_MAX], leaf[PATH_MAX];
        snprintf(moved, sizeof(moved), "%s/Detached", lib);
        snprintf(child, sizeof(child), "%s/org.unixnu.dynamic-island", moved);
        g_swap_support = appsup;
        g_moved_support = moved;
        g_swap_window = window;
        g_support_scans = g_detached_unlinks = 0;
        g_parent_swapped = g_lock_removed = false;
        int before = fd_count();
        assert(sheng_di_internal_clean_user_home(home, geteuid()) == SHENG_DI_EXIT_ERR);
        assert(fd_count() == before && g_parent_swapped && g_detached_unlinks == 0);
        g_parent_swapped = false;
        g_swap_window = 0;
        if (window == 1) {
            snprintf(leaf, sizeof(leaf), "%s/menubar.ready", child);
            assert(access(leaf, F_OK) == 0);
            snprintf(leaf, sizeof(leaf), "%s/menubar.lock", child);
            assert(access(leaf, F_OK) == 0);
        } else if (window == 2) {
            assert(access(child, F_OK) == 0);
        } else {
            assert(rmdir(udi) == 0);
        }
        assert(rmdir(appsup) == 0 && rename(moved, appsup) == 0);
        if (window == 3) mk_dir(udi, 0700);
        write_file_str(f1, "p", 0600);
        write_file_str(f2, "", 0600);
        write_file_str(f3, "pid=99999\n", 0600);
    }
    g_drop_prefs = true;
    assert(sheng_di_internal_verify_user_cleaned(home, geteuid()) != 0 && !g_drop_prefs);
    char moved_pref[PATH_MAX];
    snprintf(moved_pref, sizeof(moved_pref), "%s/Prefs.moved", lib);
    assert(rename(moved_pref, pref) == 0);

    /* R5-B1 (2): Support-directory replacement AFTER Phase 3 validation (right before first entry unlink)
     * MUST fail closed with menubar.ready & menubar.lock BOTH preserved in the moved original directory! */
    {
        char p3_moved[PATH_MAX], p3_rdy[PATH_MAX], p3_lk[PATH_MAX];
        snprintf(p3_moved, sizeof(p3_moved), "%s/org.unixnu.dynamic-island.p3moved", appsup);
        g_support_scans = 0;
        g_rebind_phase3_appsup = appsup;
        g_rebind_phase3_backup = p3_moved;
        g_rebind_phase3_skip = 0; /* Arm only after opening the deletion scan. */
        g_rebind_phase3_triggered = false;
        assert(sheng_di_internal_clean_user_home(home, geteuid()) == SHENG_DI_EXIT_ERR);
        assert(g_rebind_phase3_triggered);
        snprintf(p3_rdy, sizeof(p3_rdy), "%s/menubar.ready", p3_moved);
        snprintf(p3_lk, sizeof(p3_lk), "%s/menubar.lock", p3_moved);
        assert(access(p3_rdy, F_OK) == 0 && access(p3_lk, F_OK) == 0);
        g_rebind_phase3_appsup = NULL;
        g_rebind_phase3_backup = NULL;
        assert(rmdir(udi) == 0);
        assert(rename(p3_moved, udi) == 0);
        write_file_str(f1, "p", 0600);
    }

    /* R5-B1 (3): Unexpected ordinary file inside org.unixnu.dynamic-island MUST fail closed with ZERO partial
     * deletion of support-dir artifacts (menubar.ready, menubar.lock, and unrelated.txt ALL survive)! */
    {
        char extra_f[PATH_MAX];
        snprintf(extra_f, sizeof(extra_f), "%s/unrelated.txt", udi);
        write_file_str(extra_f, "keep-me", 0600);
        const char *paths[] = {f1, f2, f3, extra_f};
        struct stat original[4], after;
        for (int i = 0; i < 4; ++i) assert(lstat(paths[i], &original[i]) == 0);
        assert(sheng_di_internal_clean_user_home(home, geteuid()) == SHENG_DI_EXIT_ERR);
        for (int i = 0; i < 4; ++i) {
            assert(lstat(paths[i], &after) == 0 && after.st_ino == original[i].st_ino &&
                   after.st_dev == original[i].st_dev && after.st_size == original[i].st_size);
        }
        assert(unlink(extra_f) == 0);
    }

    /* R4-M12 + R4-B2: REAL lock-replacement retry (holder unlinks & recreates menubar.lock with a NEW inode
     * while cleaner waits in flock, forcing cleaner to detect inode change & retry!) + lock_fd held through AT_REMOVEDIR! */
    int up_locked[2], up_entering[2], up_release[2];
    assert(pipe(up_locked) == 0 && pipe(up_entering) == 0 && pipe(up_release) == 0);
    pid_t uhpid = fork();
    assert(uhpid >= 0);
    if (uhpid == 0) {
        close(up_locked[0]); close(up_entering[0]); close(up_entering[1]); close(up_release[1]);
        int lfd = open(f2, O_RDONLY);
        assert(lfd >= 0 && flock(lfd, LOCK_EX) == 0);
        assert(write(up_locked[1], "U", 1) == 1);
        char go = 0;
        assert(read(up_release[0], &go, 1) == 1);
        assert(access(f1, F_OK) == 0 && access(f2, F_OK) == 0 && access(f3, F_OK) == 0);
        /* Replace menubar.lock with a brand new inode BEFORE releasing old flock! */
        assert(unlink(f2) == 0);
        int nfd = open(f2, O_RDWR | O_CREAT | O_EXCL, 0600);
        assert(nfd >= 0);
        assert(fchmod(nfd, 0600) == 0);
        close(nfd);
        close(lfd);
        close(up_locked[1]); close(up_release[0]);
        _exit(0);
    }
    close(up_locked[1]); close(up_release[0]);
    assert(read(up_locked[0], &ready_c, 1) == 1 && ready_c == 'U');
    close(up_locked[0]);
    pid_t ucpid = fork();
    assert(ucpid >= 0);
    if (ucpid == 0) {
        close(up_entering[0]); close(up_release[1]);
        g_flock_notify_fd = up_entering[1];
        g_user_flock_calls = 0;
        g_track_user_lock_open = true;
        g_tracked_user_lock_fd = -1;
        g_observed_lock_held_on_rmdir = false;
        int rc = sheng_di_internal_clean_user_home(home, geteuid());
        /* PROVE cleaner retried on replaced lock (>=2 flock calls) AND held lock_fd through AT_REMOVEDIR! */
        if (rc == 0 && (g_user_flock_calls < 2 || !g_observed_lock_held_on_rmdir)) {
            rc = 77;
        }
        close(up_entering[1]);
        _exit(rc);
    }
    close(up_entering[1]);
    assert(read(up_entering[0], &enter_c, 1) == 1 && enter_c == 'W');
    close(up_entering[0]);
    usleep(30000);
    int st_u = 0;
    assert(waitpid(ucpid, &st_u, WNOHANG) == 0);
    assert(access(f1, F_OK) == 0 && access(f3, F_OK) == 0);
    assert(write(up_release[1], "G", 1) == 1);
    close(up_release[1]);
    assert(waitpid(uhpid, &ws_h, 0) == uhpid && WIFEXITED(ws_h) && WEXITSTATUS(ws_h) == 0);
    assert(waitpid(ucpid, &ws_c, 0) == ucpid && WIFEXITED(ws_c) && WEXITSTATUS(ws_c) == 0);
    assert(access(f1, F_OK) != 0 && access(f2, F_OK) != 0 && access(f3, F_OK) != 0 && access(udi, F_OK) != 0);

    /* R3-B2: Genuinely absent support directory still cleans Preferences cleanly! */
    write_file_str(f1, "p2", 0600);
    assert(sheng_di_internal_clean_user_home(home, geteuid()) == SHENG_DI_EXIT_OK);
    assert(access(f1, F_OK) != 0);

    /* R2 M4 + R3-m4: expect-absent rejects non-canonical paths AND accepts legal 255-byte component! */
    char reg_home[PATH_MAX], sym_home[PATH_MAX], slash_home[PATH_MAX];
    snprintf(reg_home, sizeof(reg_home), "%s/not_a_dir", g_root);
    write_file_str(reg_home, "x", 0644);
    assert(sheng_di_internal_check_menubar_ready("expect-absent", reg_home, "/x", 0) == SHENG_DI_EXIT_ERR);
    snprintf(sym_home, sizeof(sym_home), "%s/sym_home", g_root);
    assert(symlink(home, sym_home) == 0);
    assert(sheng_di_internal_check_menubar_ready("expect-absent", sym_home, "/x", 0) == SHENG_DI_EXIT_ERR);
    unlink(sym_home);
    snprintf(slash_home, sizeof(slash_home), "%s/", home);
    assert(sheng_di_internal_check_menubar_ready("expect-absent", slash_home, "/x", 0) == SHENG_DI_EXIT_ERR);
    assert(sheng_di_internal_check_menubar_ready("expect-absent", "/tmp", "/x", 0) == SHENG_DI_EXIT_ERR);
    assert(sheng_di_internal_check_menubar_ready("expect-absent", "/tmp/", "/x", 0) == SHENG_DI_EXIT_ERR);
    assert(sheng_di_internal_check_menubar_ready("expect-absent", "/var", "/x", 0) == SHENG_DI_EXIT_ERR);
    assert(sheng_di_internal_check_menubar_ready("expect-absent", "/var/", "/x", 0) == SHENG_DI_EXIT_ERR);

    /* R3-m4: Legal 255-byte (NAME_MAX) directory component MUST be accepted! */
    char max_comp[NAME_MAX + 1];
    memset(max_comp, 'a', NAME_MAX);
    max_comp[NAME_MAX] = '\0';
    char max_home[PATH_MAX];
    snprintf(max_home, sizeof(max_home), "%s/%s", g_root, max_comp);
    mk_dir(max_home, 0755);
    assert(sheng_di_internal_check_menubar_ready("expect-absent", max_home, "/x", 0) == SHENG_DI_EXIT_OK);
    rmdir(max_home);

    /* Symlink at org.unixnu.dynamic-island -> expect-absent MUST return ERR */
    assert(symlink("/private/tmp", udi) == 0);
    assert(sheng_di_internal_check_menubar_ready("expect-absent", home, "/x", 0) == SHENG_DI_EXIT_ERR);
    unlink(udi);

    /* Confirmed ENOENT on org.unixnu.dynamic-island inside valid canonical home -> expect-absent returns OK! */
    assert(sheng_di_internal_check_menubar_ready("expect-absent", home, "/x", 0) == SHENG_DI_EXIT_OK);

    /* R5-M2: Contended menubar.lock identity checks (mode 0666, nlink==2, root-owned uid=0, rebound inode)
     * MUST ALL fail expect-ready even when holder PID & exec path match! */
    {
        mk_dir(udi, 0700);
        int held = open(f2, O_RDWR | O_CREAT | O_EXCL, 0600);
        assert(held >= 0 && flock(held, LOCK_EX) == 0);
        write_file_str(f3, "pid=333\npid=333\n", 0600);
        g_short_ready = 1;
        g_pid_checked = false;
        assert(sheng_di_internal_check_menubar_ready("expect-ready", home, "/holder", 0) != 0);
        assert(g_short_ready == 4 && !g_pid_checked);
        write_file_str(f3, "pid=333\n", 0600);
        assert(sheng_di_internal_check_menubar_ready("expect-ready", home, "/holder", 0) == 0);
        g_short_ready = 0;
        for (int race = 1; race <= 3; ++race) {
            assert(flock(held, LOCK_EX) == 0);
            write_file_str(f3, "pid=333\n", 0600);
            g_pid_checked = false;
            g_release_lock = race & 1 ? held : -1;
            g_withdraw_ready = race & 2 ? f3 : NULL;
            assert(sheng_di_internal_check_menubar_ready("expect-ready", home, "/holder", 0) != 0);
            assert(g_pid_checked);
        }
        g_release_lock = -1;
        g_withdraw_ready = NULL;
        assert(close(held) == 0 && unlink(f2) == 0);
        int hp[2];
        assert(pipe(hp) == 0);
        char m_exec[PATH_MAX];
        snprintf(m_exec, sizeof(m_exec), "%s/mock_mb_exec", g_root);
        copy_exec_file(term_recorder_bin, m_exec);
        int lfd_init = open(f2, O_RDWR | O_CREAT | O_EXCL, 0600);
        assert(lfd_init >= 0 && fchmod(lfd_init, 0600) == 0);
        close(lfd_init);
        pid_t mpid = fork();
        assert(mpid >= 0);
        if (mpid == 0) {
            close(hp[0]);
            int clfd = open(f2, O_RDWR);
            assert(clfd >= 0 && flock(clfd, LOCK_EX) == 0);
            char rdy[64];
            snprintf(rdy, sizeof(rdy), "pid=%d\n", (int)getpid());
            write_file_str(f3, rdy, 0600);
            dup2(hp[1], STDOUT_FILENO);
            close(hp[1]);
            execl(m_exec, "mock_mb_exec", (char *)NULL);
            _exit(127);
        }
        close(hp[1]);
        char mline[64];
        assert(read_line_timeout(hp[0], mline, sizeof(mline), 3000) && strcmp(mline, "READY") == 0);

        /* Positive control: valid 0600 nlink==1 lock -> OK! */
        assert(sheng_di_internal_check_menubar_ready("expect-ready", home, m_exec, 0) == SHENG_DI_EXIT_OK);

        /* (1) Contended lock chmodded to 0666 during flock -> ERR! */
        g_contend_hook_lock_path = f2;
        g_contend_hook_action = 1;
        assert(sheng_di_internal_check_menubar_ready("expect-ready", home, m_exec, 0) == SHENG_DI_EXIT_ERR);
        assert(g_contend_hook_action == 0);
        assert(chmod(f2, 0600) == 0);

        /* (2) Contended lock hard-linked (nlink==2) during flock -> ERR! */
        char m_hl[PATH_MAX];
        snprintf(m_hl, sizeof(m_hl), "%s/contend_hl", g_root);
        g_contend_hook_lock_path = f2;
        g_contend_hook_hl_path = m_hl;
        g_contend_hook_action = 2;
        assert(sheng_di_internal_check_menubar_ready("expect-ready", home, m_exec, 0) == SHENG_DI_EXIT_ERR);
        assert(g_contend_hook_action == 0);
        assert(unlink(m_hl) == 0);

        /* (3) Contended lock spoofed root-owned (uid=0) on held FD -> ERR! */
        g_contend_hook_action = 3;
        assert(sheng_di_internal_check_menubar_ready("expect-ready", home, m_exec, 0) == SHENG_DI_EXIT_ERR);
        assert(g_contend_hook_action == 0);
        g_spoof_uid_fd = -1;

        /* (4) Contended lock rebound to new inode during flock -> ERR! */
        g_contend_hook_lock_path = f2;
        g_contend_hook_action = 4;
        assert(sheng_di_internal_check_menubar_ready("expect-ready", home, m_exec, 0) == SHENG_DI_EXIT_ERR);
        assert(g_contend_hook_action == 0);

        g_contend_hook_lock_path = NULL;
        g_contend_hook_hl_path = NULL;
        g_contend_hook_action = 0;
        kill(mpid, SIGKILL);
        int mws = 0;
        assert(waitpid(mpid, &mws, 0) == mpid);
        close(hp[0]);
        unlink(f2);
        unlink(f3);
        rmdir(udi);
        unlink(m_exec);
    }

    /* R5-M1: Native descriptor-relative stage dir verification (empty vs displaced) */
    {
        char vst[PATH_MAX], vstray[PATH_MAX], vdisp[PATH_MAX];
        snprintf(vst, sizeof(vst), "%s/Apps/.vstage", g_root);
        mk_dir(vst, 0700);
        assert(sheng_di_internal_verify_stage_dir(vst, false, NULL, 0, 0) == SHENG_DI_EXIT_OK);
        /* Non-0700 stage dir -> ERR */
        assert(chmod(vst, 0755) == 0);
        assert(sheng_di_internal_verify_stage_dir(vst, false, NULL, 0, 0) == SHENG_DI_EXIT_ERR);
        assert(chmod(vst, 0700) == 0);
        /* Unexpected stray file -> ERR */
        snprintf(vstray, sizeof(vstray), "%s/stray.txt", vst);
        write_file_str(vstray, "x", 0600);
        assert(sheng_di_internal_verify_stage_dir(vst, false, NULL, 0, 0) == SHENG_DI_EXIT_ERR);
        assert(unlink(vstray) == 0);
        /* Displaced full trusted bundle -> OK, wrong inode -> ERR, extra sibling -> ERR, bad inner plist -> ERR */
        snprintf(vdisp, sizeof(vdisp), "%s/Dynamic Island.app", vst);
        make_full_bundle_c(vdisp, "org.unixnu.dynamic-island", "org.unixnu.dynamic-island.menubar", NULL);
        struct stat vdst;
        assert(stat(vdisp, &vdst) == 0);
        assert(sheng_di_internal_verify_stage_dir(vst, true, "Dynamic Island.app", vdst.st_dev, vdst.st_ino) == SHENG_DI_EXIT_OK);
        assert(sheng_di_internal_verify_stage_dir(vst, true, "Dynamic Island.app", vdst.st_dev, vdst.st_ino + 1) == SHENG_DI_EXIT_ERR);
        write_file_str(vstray, "extra", 0600);
        assert(sheng_di_internal_verify_stage_dir(vst, true, "Dynamic Island.app", vdst.st_dev, vdst.st_ino) == SHENG_DI_EXIT_ERR);
        assert(unlink(vstray) == 0);
        char vdisp_inp[PATH_MAX];
        snprintf(vdisp_inp, sizeof(vdisp_inp), "%s/Contents/Helpers/DynamicIslandMenuBar.app/Contents/Info.plist", vdisp);
        assert(chmod(vdisp_inp, 0664) == 0);
        assert(sheng_di_internal_verify_stage_dir(vst, true, "Dynamic Island.app", vdst.st_dev, vdst.st_ino) == SHENG_DI_EXIT_ERR);
        assert(chmod(vdisp_inp, 0644) == 0);
        assert(sheng_di_internal_remove_bundle(vst, "Dynamic Island.app") == SHENG_DI_EXIT_OK);
        assert(rmdir(vst) == 0);
    }

    /* R5-M5: Native read-only user-cleaned verification requires explicit ENOENT (rejects ENOTDIR, symlinks, residuals) */
    {
        assert(sheng_di_internal_verify_user_cleaned(home, geteuid()) == SHENG_DI_EXIT_OK);
        /* Residual preference file -> ERR */
        write_file_str(f1, "left", 0600);
        assert(sheng_di_internal_verify_user_cleaned(home, geteuid()) == SHENG_DI_EXIT_ERR);
        assert(unlink(f1) == 0);
        /* Residual support dir -> ERR */
        mk_dir(udi, 0700);
        assert(sheng_di_internal_verify_user_cleaned(home, geteuid()) == SHENG_DI_EXIT_ERR);
        assert(rmdir(udi) == 0);
        /* Non-directory ancestor at Library (ENOTDIR) -> ERR! */
        char nd_home[PATH_MAX], nd_lib[PATH_MAX];
        snprintf(nd_home, sizeof(nd_home), "%s/NDHome", g_root); mk_dir(nd_home, 0755);
        snprintf(nd_lib, sizeof(nd_lib), "%s/Library", nd_home); write_file_str(nd_lib, "file", 0644);
        assert(sheng_di_internal_verify_user_cleaned(nd_home, geteuid()) == SHENG_DI_EXIT_ERR);
        assert(unlink(nd_lib) == 0);
        /* Symlink at Library -> ERR! */
        assert(symlink(lib, nd_lib) == 0);
        assert(sheng_di_internal_verify_user_cleaned(nd_home, geteuid()) == SHENG_DI_EXIT_ERR);
        assert(unlink(nd_lib) == 0 && rmdir(nd_home) == 0);
    }

    /* R5-M8: Unexpected child-pipe read EIO after partial bytes MUST fail (rc == 1, NEVER 0)! */
    {
        int devnull = open("/dev/null", O_WRONLY);
        assert(devnull >= 0);
        int saved_out = dup(STDOUT_FILENO);
        assert(saved_out >= 0 && dup2(devnull, STDOUT_FILENO) >= 0);
        close(devnull);
        char *cmd_argv[] = { "/bin/sh", "-c", "printf 1234567890", NULL };
        g_read_eio_after_bytes = 6;
        int brc = sheng_di_internal_run_bounded(1000, cmd_argv);
        g_read_eio_after_bytes = -1;
        assert(dup2(saved_out, STDOUT_FILENO) >= 0);
        close(saved_out);
        assert(brc == SHENG_DI_EXIT_ERR);
    }
}

int main(int argc, char **argv) {
    assert(argc == 5);
    snprintf(g_root, sizeof(g_root), "%s", argv[1]);
    const char *kernel_preinit = argv[2];
    const char *kernel_unsupported = argv[3];
    const char *term_recorder_bin = argv[4];

    test_parsers_and_wire_frames();
    test_m10_semantic_and_15_states(kernel_preinit, kernel_unsupported);
    test_commit_cas_close_fus_and_deadlines();
    test_b2_b3_b4_m1_m5_helpers(term_recorder_bin);

    puts("PASS C core + helpers + R3-B2/B3/B4/M1/M4/M10/M12/M13/m4 (ASan+UBSan)");
    return 0;
}
'''


DAEMON_HARNESS = r'''
#define _DARWIN_C_SOURCE 1
#include "DynamicIslandCore.h"
#include <assert.h>
#include <dirent.h>
#include <errno.h>
#include <fcntl.h>
#include <poll.h>
#include <pthread.h>
#include <signal.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <sys/socket.h>
#include <sys/stat.h>
#include <sys/un.h>
#include <unistd.h>

extern int sheng_di_daemon_entry(void);

static int g_mock_listen_fd = -1;
int mock_launch_activate_socket(const char *name, int **fds, size_t *cnt) {
    if (strcmp(name, "Listeners") != 0 || g_mock_listen_fd < 0) {
        return ENOENT;
    }
    int *arr = malloc(sizeof(int));
    if (!arr) return ENOMEM;
    arr[0] = dup(g_mock_listen_fd);
    *fds = arr;
    *cnt = 1;
    return 0;
}

static char g_root[PATH_MAX];
static char g_sock[PATH_MAX];
static sheng_di_test_ops_t g_dops;

static int d_sysctl_int(int *v, size_t *l, int *e) { *v = 1; *l = sizeof(int); *e = 0; return 0; }
static int d_sysctl_diag(char *b, size_t c, size_t *l, int *e) {
    const char *s = "initialized=1 supported=1 faulted=0 boot_applied=1 source=default reader_err=0 apply_err=0 orig_subtype=1986 orig_occluded=1 reg_subtype=1986 reg_occluded=1 reg_err=0 gen=1\n";
    size_t n = strlen(s);
    assert(n + 1 <= c);
    memcpy(b, s, n + 1);
    *l = n + 1;
    *e = 0;
    return 0;
}
static int d_ioreg(bool *ok, bool *hs, uint32_t *sv, bool *sb, bool *ho, uint32_t *ov, bool *ob) {
    *ok = true; *hs = true; *sv = 1986; *sb = false; *ho = true; *ov = 1; *ob = false; return 0;
}
static int d_console(uid_t *u, bool *c) { *u = geteuid(); *c = true; return 0; }
static int d_admin(uid_t u, int *m) { (void)u; *m = 1; return 0; }

static void *run_daemon_thread(void *arg) {
    (void)arg;
    int rc = sheng_di_daemon_entry();
    assert(rc == 0);
    return NULL;
}

int main(int argc, char **argv) {
    assert(argc == 2);
    snprintf(g_root, sizeof(g_root), "%s", argv[1]);
    snprintf(g_sock, sizeof(g_sock), "%s/d.sock", g_root);

    char p[PATH_MAX];
    snprintf(p, sizeof(p), "%s/private", g_root); assert(mkdir(p, 0755) == 0);
    snprintf(p, sizeof(p), "%s/private/var", g_root); assert(mkdir(p, 0755) == 0);
    snprintf(p, sizeof(p), "%s/private/var/db", g_root); assert(mkdir(p, 0755) == 0);
    snprintf(p, sizeof(p), "%s/private/var/db/unixnu", g_root); assert(mkdir(p, 0755) == 0);
    snprintf(p, sizeof(p), "%s/private/var/db/unixnu/dynamic-island", g_root); assert(mkdir(p, 0755) == 0);
    snprintf(p, sizeof(p), "%s/private/var/db/unixnu/dynamic-island/lock", g_root);
    int lfd = open(p, O_WRONLY | O_CREAT | O_EXCL, 0600);
    assert(lfd >= 0); close(lfd);

    struct stat rst;
    assert(stat(g_root, &rst) == 0);
    memset(&g_dops, 0, sizeof(g_dops));
    g_dops.root_prefix = g_root;
    g_dops.sock_path_override = g_sock;
    g_dops.relax_owner_check = true;
    g_dops.expected_uid = rst.st_uid;
    g_dops.expected_gid = rst.st_gid;
    g_dops.expected_sock_gid = rst.st_gid;
    g_dops.sysctl_int_fn = d_sysctl_int;
    g_dops.sysctl_diag_fn = d_sysctl_diag;
    g_dops.ioreg_fn = d_ioreg;
    g_dops.console_uid_fn = d_console;
    g_dops.admin_check_fn = d_admin;
    sheng_di_set_test_ops(&g_dops);

    g_mock_listen_fd = socket(AF_UNIX, SOCK_STREAM, 0);
    assert(g_mock_listen_fd >= 0);
    struct sockaddr_un sa;
    memset(&sa, 0, sizeof(sa));
    sa.sun_family = AF_UNIX;
    snprintf(sa.sun_path, sizeof(sa.sun_path), "%s", g_sock);
    assert(bind(g_mock_listen_fd, (struct sockaddr *)&sa, sizeof(sa)) == 0);
    assert(chmod(g_sock, 0660) == 0);
    assert(listen(g_mock_listen_fd, 8) == 0);

    pthread_t th;
    assert(pthread_create(&th, NULL, run_daemon_thread, NULL) == 0);

    /* 1. Client V1 SET 0 -> OK */
    sheng_di_request_t r1 = { SHENG_DI_VERB_SET, 0 };
    sheng_di_commit_result_t res;
    assert(sheng_di_client_request(&r1, &res) == SHENG_DI_ERR_OK);
    assert(strcmp(res.persisted, "0") == 0 && res.pending_reboot == 1);

    /* 2. Client CAS conflict V1 TOGGLE 1 while state==0 -> EBUSY_CONFLICT (exit 4) */
    sheng_di_request_t r2 = { SHENG_DI_VERB_TOGGLE, 1 };
    assert(sheng_di_client_request(&r2, &res) == SHENG_DI_ERR_EBUSY_CONFLICT);

    /* 3. Raw client sending trailing bytes after '\n' -> V1 ERR EPROTO\n (R4-M13: explicit EOF & exact length!) */
    int cfd = socket(AF_UNIX, SOCK_STREAM, 0);
    assert(cfd >= 0 && connect(cfd, (struct sockaddr *)&sa, sizeof(sa)) == 0);
    assert(write(cfd, "V1 SET 1\nTRAILING", 17) == 17);
    assert(shutdown(cfd, SHUT_WR) == 0);
    char buf[128];
    size_t got_tot = 0;
    bool got_eof = false;
    while (got_tot + 1 < sizeof(buf)) {
        ssize_t n = read(cfd, buf + got_tot, sizeof(buf) - 1 - got_tot);
        if (n < 0) {
            if (errno == EINTR) continue;
            assert(0 && "unexpected read error from daemon");
        }
        if (n == 0) {
            got_eof = true;
            break;
        }
        got_tot += (size_t)n;
    }
    close(cfd);
    buf[got_tot] = '\0';
    assert(got_eof && got_tot == strlen("V1 ERR EPROTO\n") && strcmp(buf, "V1 ERR EPROTO\n") == 0);

    /* 4. Immediate client disconnect before response -> daemon survives without SIGPIPE */
    cfd = socket(AF_UNIX, SOCK_STREAM, 0);
    assert(cfd >= 0 && connect(cfd, (struct sockaddr *)&sa, sizeof(sa)) == 0);
    assert(write(cfd, "V1 RESET\n", 9) == 9);
    close(cfd);

    /* 5. Wait for idle timeout (400ms) -> daemon exits 0 cleanly WITHOUT unlinking g_sock! */
    assert(pthread_join(th, NULL) == 0);
    assert(access(g_sock, F_OK) == 0);

    /* 6. R2 M14: Exercise real SIGTERM shutdown on a fresh daemon thread (no fork after os_log)! */
    pthread_t th2;
    assert(pthread_create(&th2, NULL, run_daemon_thread, NULL) == 0);
    /* Synchronize: serve one live request proving daemon is actively running, then send SIGTERM. */
    sheng_di_request_t r3 = { SHENG_DI_VERB_SET, 1 };
    assert(sheng_di_client_request(&r3, &res) == SHENG_DI_ERR_OK);
    assert(pthread_kill(th2, SIGTERM) == 0);
    assert(pthread_join(th2, NULL) == 0);
    assert(access(g_sock, F_OK) == 0);

    close(g_mock_listen_fd);
    unlink(g_sock);
    puts("PASS real sheng-dynamic-islandd.c daemon entry (idle + SIGTERM) under ASan+UBSan");
    return 0;
}
'''


SWIFT_TEST_DRIVER = r'''
import Carbon
import Darwin
import Foundation

// These controls live only in the temporary test driver. Production has no injection API.
enum Fixture {
    static var dir: Int32 = -1
    static var root = ""
    static var maintenance = false
    static var contention: (() -> Void)?
    static var spoofOwner = false
    static var attempts = 0
    static var interruptAt = 0
    static var afterCreate = false
    static var swap = ""
    static var foreign = ""
    static var readLimit = 32
    static var reads = 0
    static var checkedPID: (() -> Void)?
    static var statuses: [Int32] = []
    static var commands: [String] = []
    static var now: UInt64?
    static var afterCommand: ((String) -> Void)?
    static var openProbe: (() -> Void)?

    static func launch(_ args: [String]) -> (Int32, String) {
        let rc = statuses.removeFirst()
        commands.append(args[0])
        afterCommand?(args[0])
        return (rc, rc == 112 ? "Could not find domain for gui" : rc == 113 ? "Could not find service" : "")
    }

    static func mutation<T: SignedInteger>(_ op: () -> T) -> T {
        attempts += 1
        if attempts == interruptAt {
            maintenance = true
            errno = EINTR
            return -1
        }
        if attempts == 2 && swap == "cleanup" {
            errno = EIO
            return -1
        }
        let result = op()
        if afterCreate && attempts == 1 { maintenance = true }
        return result
    }

    static func replaceIfArmed(_ name: String, trusted: Bool) {
        guard !swap.isEmpty else { return }
        let temp = name.contains(".tmp.")
        if (swap == "rename" && temp && trusted) || (swap == "cleanup" && temp && !trusted) ||
           (swap == "published" && !temp) {
            swap = ""
            foreign = root + "/" + name
            assert(unlink(foreign) == 0)
            let fd = open(foreign, O_RDWR | O_CREAT | O_EXCL, 0o600)
            assert(fd >= 0 && close(fd) == 0)
        }
    }
}

@main
struct SwiftUnitChecks {
    static func main() {
        let args = CommandLine.arguments
        assert(args.count == 3, "expected kernel preinit and unsupported-donor diag strings")
        let kernelPreinit = args[1]
        let kernelUnsupported = args[2]

        // 1. Canonical 6-form state byte parser
        assert(SharedClient.parseStateBytes(Array("0".utf8)) == 0)
        assert(SharedClient.parseStateBytes(Array("0\n".utf8)) == 0)
        assert(SharedClient.parseStateBytes(Array("0\r\n".utf8)) == 0)
        assert(SharedClient.parseStateBytes(Array("1".utf8)) == 1)
        assert(SharedClient.parseStateBytes(Array("1\n".utf8)) == 1)
        assert(SharedClient.parseStateBytes(Array("1\r\n".utf8)) == 1)
        assert(SharedClient.parseStateBytes(Array("1\n\n".utf8)) == nil)
        assert(SharedClient.parseStateBytes(Array("2\n".utf8)) == nil)

        // 2. Real kernel-formatted pre-init & unsupported-donor strings + M10 + m1 checks
        let preinitNul = Array(kernelPreinit.utf8) + [0]
        let (khPre, _, _, dPre) = SharedClient.classifyKernelHealth(
            intRC: 0, intVal: -1, intLen: 4, intErr: 0, diagRC: 0, diagRawBytes: preinitNul)
        assert(khPre == .uninitialized && dPre != nil)

        // m1: Missing terminal NUL must be rejected as diagInvalid
        let (khNoNul, _, _, dNoNul) = SharedClient.classifyKernelHealth(
            intRC: 0, intVal: -1, intLen: 4, intErr: 0, diagRC: 0, diagRawBytes: Array(kernelPreinit.utf8))
        assert(khNoNul == .diagInvalid && dNoNul == nil)

        // m1: Reordered diag keys rejected
        let reorderedDiag = "supported=1 initialized=1 faulted=0 boot_applied=1 source=default reader_err=0 apply_err=0 orig_subtype=1986 orig_occluded=1 reg_subtype=1986 reg_occluded=1 reg_err=0 gen=1\n"
        assert(SharedClient.parseDiag(reorderedDiag) == nil)

        // M10: Contradictory supported=1 source=unsupported rejected as diagInvalid
        let badSup = "initialized=1 supported=1 faulted=0 boot_applied=1 source=unsupported reader_err=0 apply_err=0 orig_subtype=1986 orig_occluded=1 reg_subtype=1986 reg_occluded=1 reg_err=0 gen=1\n"
        let (khBadSup, _, _, dBadSup) = SharedClient.classifyKernelHealth(
            intRC: 0, intVal: 1, intLen: 4, intErr: 0, diagRC: 0, diagRawBytes: Array(badSup.utf8) + [0])
        assert(khBadSup == .diagInvalid && dBadSup == nil)

        // M10: Pre-init with non-unknown reg_subtype=absent rejected
        let badPre = "initialized=0 supported=0 faulted=0 boot_applied=-1 source=uninitialized reader_err=0 apply_err=0 orig_subtype=absent orig_occluded=absent reg_subtype=absent reg_occluded=unknown reg_err=0 gen=0\n"
        let (khBadPre, _, _, _) = SharedClient.classifyKernelHealth(
            intRC: 0, intVal: -1, intLen: 4, intErr: 0, diagRC: 0, diagRawBytes: Array(badPre.utf8) + [0])
        assert(khBadPre == .diagInvalid)

        // R2 M7: Complete producer invariant negative & positive matrix matching DynamicIslandCore.c 1:1
        let m7Bad: [(Int32, String)] = [
            (0,  "initialized=1 supported=1 faulted=0 boot_applied=0 source=default reader_err=0 apply_err=0 orig_subtype=1986 orig_occluded=1 reg_subtype=absent reg_occluded=absent reg_err=0 gen=1\n"),
            (0,  "initialized=1 supported=1 faulted=0 boot_applied=0 source=invalid_fallback reader_err=13 apply_err=0 orig_subtype=1986 orig_occluded=1 reg_subtype=absent reg_occluded=absent reg_err=0 gen=1\n"),
            (1,  "initialized=1 supported=1 faulted=0 boot_applied=1 source=default reader_err=0 apply_err=0 orig_subtype=1986 orig_occluded=1 reg_subtype=1986 reg_occluded=1 reg_err=0 gen=2\n"),
            (1,  "initialized=1 supported=1 faulted=0 boot_applied=1 source=default reader_err=0 apply_err=0 orig_subtype=1986 orig_occluded=1 reg_subtype=unknown reg_occluded=1 reg_err=0 gen=1\n"),
            (-1, "initialized=1 supported=0 faulted=0 boot_applied=-1 source=unsupported reader_err=0 apply_err=45 orig_subtype=absent orig_occluded=absent reg_subtype=absent reg_occluded=absent reg_err=0 gen=1\n"),
            (-1, "initialized=1 supported=1 faulted=1 boot_applied=-1 source=default reader_err=0 apply_err=5 orig_subtype=1986 orig_occluded=1 reg_subtype=1986 reg_occluded=1 reg_err=0 gen=1\n"),
            (-1, "initialized=1 supported=0 faulted=1 boot_applied=-1 source=default reader_err=0 apply_err=12 orig_subtype=1986 orig_occluded=absent reg_subtype=unknown reg_occluded=unknown reg_err=19 gen=1\n"),
            (1,  "initialized=1 supported=1 faulted=0 boot_applied=1 source=default reader_err=5 apply_err=0 orig_subtype=1986 orig_occluded=1 reg_subtype=1986 reg_occluded=1 reg_err=0 gen=1\n"),
            (1,  "initialized=1 supported=1 faulted=0 boot_applied=1 source=invalid_fallback reader_err=0 apply_err=0 orig_subtype=1986 orig_occluded=1 reg_subtype=1986 reg_occluded=1 reg_err=0 gen=1\n"),
            (1,  "initialized=1 supported=1 faulted=0 boot_applied=1 source=default reader_err=0 apply_err=0 orig_subtype=1986 orig_occluded=1 reg_subtype=unknown reg_occluded=unknown reg_err=45 gen=1\n"),
        ]
        for (iv, ds) in m7Bad {
            let (kh, _, _, d) = SharedClient.classifyKernelHealth(
                intRC: 0, intVal: iv, intLen: 4, intErr: 0, diagRC: 0, diagRawBytes: Array(ds.utf8) + [0])
            assert(kh == .diagInvalid && d == nil, "M7 failed to reject: \(ds)")
        }
        // Legitimate post-boot mutation & live EFTYPE stay .ready!
        let mutOk = "initialized=1 supported=1 faulted=0 boot_applied=1 source=default reader_err=0 apply_err=0 orig_subtype=1986 orig_occluded=1 reg_subtype=1986 reg_occluded=absent reg_err=0 gen=1\n"
        let (khMut, _, _, _) = SharedClient.classifyKernelHealth(
            intRC: 0, intVal: 1, intLen: 4, intErr: 0, diagRC: 0, diagRawBytes: Array(mutOk.utf8) + [0])
        assert(khMut == .ready)
        let eftOk = "initialized=1 supported=1 faulted=0 boot_applied=0 source=state_file reader_err=0 apply_err=0 orig_subtype=1986 orig_occluded=1 reg_subtype=unknown reg_occluded=absent reg_err=79 gen=1\n"
        let (khEft, _, _, _) = SharedClient.classifyKernelHealth(
            intRC: 0, intVal: 0, intLen: 4, intErr: 0, diagRC: 0, diagRawBytes: Array(eftOk.utf8) + [0])
        assert(khEft == .ready)

        // M10 + M14: Real kernel unsupported-donor output (unknown/ENODEV + partial orig) -> .unsupportedDonor
        let (khUnsup, _, _, dUnsup) = SharedClient.classifyKernelHealth(
            intRC: 0, intVal: -1, intLen: 4, intErr: 0, diagRC: 0, diagRawBytes: Array(kernelUnsupported.utf8) + [0])
        assert(khUnsup == .unsupportedDonor && dUnsup != nil && dUnsup!.regErr == 19)

        // m1: V1 OK canonical ordering check
        let validOk = Array("V1 OK persisted=0 desired=0 boot_applied=1 pending_reboot=1 dir_sync=warn\n".utf8)
        if case .ok(let r) = SharedClient.parseResponseFrame(validOk) {
            assert(r.persisted == "0" && r.desired == 0 && r.bootApplied == 1 && r.pendingReboot == 1 && r.dirSyncWarn)
        } else {
            fatalError("Expected valid V1 OK")
        }
        let reorderedOk = Array("V1 OK desired=0 persisted=0 boot_applied=1 pending_reboot=1 dir_sync=ok\n".utf8)
        if case .outcomeUnknown = SharedClient.parseResponseFrame(reorderedOk) {
        } else {
            fatalError("Reordered V1 OK must be rejected")
        }
        // R3-m5: Non-ASCII canonical Unicode equivalent (Kelvin sign U+212A) MUST be rejected!
        let kelvinErr = Array("V1 ERR UNSUPPORTED_\u{212A}ERNEL\n".utf8)
        if case .outcomeUnknown = SharedClient.parseResponseFrame(kelvinErr) {
        } else {
            fatalError("R3-m5: non-ASCII Kelvin sign must be rejected as outcomeUnknown")
        }

        // M14: Live host readStatus() executes cleanly without crashing
        let hostSt = SharedClient.readStatus()
        assert(hostSt.kernelHealth == .oldKernel || hostSt.kernelHealth == .ready)

        // M14 + M11: Real AF_UNIX socketpair transport tests (V1 OK, V1 ERR, OUTCOME_UNKNOWN, absolute deadline)
        func makePair() -> (Int32, Int32) {
            var sp: [Int32] = [-1, -1]
            assert(socketpair(AF_UNIX, SOCK_STREAM, 0, &sp) == 0)
            var one: Int32 = 1
            assert(setsockopt(sp[0], SOL_SOCKET, SO_NOSIGPIPE, &one, socklen_t(MemoryLayout<Int32>.size)) == 0)
            assert(setsockopt(sp[1], SOL_SOCKET, SO_NOSIGPIPE, &one, socklen_t(MemoryLayout<Int32>.size)) == 0)
            let fl = fcntl(sp[0], F_GETFL, 0)
            assert(fl >= 0 && fcntl(sp[0], F_SETFL, fl | O_NONBLOCK) == 0)
            return (sp[0], sp[1])
        }

        // Case A: Happy path V1 OK (R3-M12: scoped mutable buffer pointer with explicit offset!)
        let (c1, s1) = makePair()
        DispatchQueue.global().async {
            var buf = [UInt8](repeating: 0, count: 64)
            var got = 0
            while got < buf.count {
                let r = buf.withUnsafeMutableBytes { ptr -> Int in
                    read(s1, ptr.baseAddress!.advanced(by: got), ptr.count - got)
                }
                if r <= 0 { break }
                got += r
            }
            assert(String(bytes: buf[0..<got], encoding: .utf8) == "V1 SET 0\n")
            let resp = Array("V1 OK persisted=0 desired=0 boot_applied=1 pending_reboot=1 dir_sync=ok\n".utf8)
            _ = write(s1, resp, resp.count)
            _ = close(s1)
        }
        if case .ok(let r) = SharedClient.exchangeFrameOnConnectedSocket(fd: c1, verb: .set(0)) {
            assert(r.persisted == "0" && r.pendingReboot == 1 && !r.dirSyncWarn)
        } else {
            fatalError("Expected V1 OK over socketpair")
        }
        _ = close(c1)

        // Case B: Server closes after full write -> OUTCOME_UNKNOWN
        let (c2, s2) = makePair()
        DispatchQueue.global().async {
            var buf = [UInt8](repeating: 0, count: 64)
            while read(s2, &buf, buf.count) > 0 {}
            _ = close(s2)
        }
        if case .outcomeUnknown = SharedClient.exchangeFrameOnConnectedSocket(fd: c2, verb: .toggle(1)) {
        } else {
            fatalError("Expected OUTCOME_UNKNOWN on EOF without response")
        }
        _ = close(c2)

        // Case C (M11): Trickle peer exceeding absolute 200ms deadline -> OUTCOME_UNKNOWN in < 1s
        let (c3, s3) = makePair()
        DispatchQueue.global().async {
            var buf = [UInt8](repeating: 0, count: 64)
            while read(s3, &buf, buf.count) > 0 {}
            let slow = Array("V1 OK persisted=0 desired=0 boot_applied=1 pending_reboot=1 dir_sync=ok\n".utf8)
            for b in slow {
                var byte = b
                if write(s3, &byte, 1) <= 0 { break }
                usleep(50_000)
            }
            _ = close(s3)
        }
        let t0 = SharedClient.monotonicMs()
        if case .outcomeUnknown = SharedClient.exchangeFrameOnConnectedSocket(fd: c3, verb: .set(0), readTimeoutMs: 200) {
        } else {
            fatalError("Expected OUTCOME_UNKNOWN on absolute deadline expiry")
        }
        assert(SharedClient.monotonicMs() - t0 < 1000)
        _ = close(c3)

        // Case D (R2 M14): Real V1 ERR EPERM & EBUSY_CONFLICT over AF_UNIX socketpair
        for errCode in ["EPERM", "EBUSY_CONFLICT"] {
            let (ce, se) = makePair()
            DispatchQueue.global().async {
                var buf = [UInt8](repeating: 0, count: 64)
                while read(se, &buf, buf.count) > 0 {}
                let resp = Array("V1 ERR \(errCode)\n".utf8)
                _ = write(se, resp, resp.count)
                _ = close(se)
            }
            if case .serverError(let got) = SharedClient.exchangeFrameOnConnectedSocket(fd: ce, verb: .toggle(1)) {
                assert(got == errCode)
            } else {
                fatalError("Expected .serverError(\(errCode)) over socketpair")
            }
            _ = close(ce)
        }

        // R2 M9 + R3-M8 + R3-M12: runSubprocessBounded checks (normal, tightened 300ms stubborn child,
        // >256 KiB above-cap 320 KiB output, tightened 250ms delayed pipe-holder, launch failure)
        let (nrc, nout) = SharedClient.runSubprocessBounded(executablePath: "/bin/echo", arguments: ["hello-di"], timeoutMs: 1000)
        assert(nrc == 0 && nout == "hello-di\n")

        // Stubborn child trapping SIGTERM -> escalated to SIGKILL strictly inside 300ms budget (<=450ms)!
        let ts0 = SharedClient.monotonicMs()
        let (trc, _) = SharedClient.runSubprocessBounded(
            executablePath: "/bin/sh",
            arguments: ["-c", "trap '' TERM; sleep 10"],
            timeoutMs: 300
        )
        let tElapsed = SharedClient.monotonicMs() - ts0
        assert(trc == -2 && tElapsed <= 450, "stubborn child timeout failed: rc=\(trc) dt=\(tElapsed)")

        // R3-M12: Large output 320 KiB (STRICTLY ABOVE 256 KiB retention cap!) drains cleanly without deadlock and caps at 256 KiB!
        let (lrc, lout) = SharedClient.runSubprocessBounded(
            executablePath: "/bin/sh",
            arguments: ["-c", "head -c 327680 /dev/zero | tr '\\0' 'A'"],
            timeoutMs: 3000
        )
        assert(lrc == 0 && lout.utf8.count == 262144, "above-cap output failed: rc=\(lrc) len=\(lout.utf8.count)")

        // Delayed pipe-holder: parent exits immediately (rc=0) while background sleep holds stdout open past 250ms deadline -> MUST return -2 in <=400ms!
        let td0 = SharedClient.monotonicMs()
        let (drc, _) = SharedClient.runSubprocessBounded(
            executablePath: "/bin/sh",
            arguments: ["-c", "(sleep 2) & exit 0"],
            timeoutMs: 250
        )
        let dElapsed = SharedClient.monotonicMs() - td0
        assert(drc == -2 && dElapsed <= 400, "delayed pipe drain must time out as -2 within 400ms, got rc=\(drc) dt=\(dElapsed)")

        // Launch failure returns -1 promptly!
        let tf0 = SharedClient.monotonicMs()
        let (frc, _) = SharedClient.runSubprocessBounded(executablePath: "/nonexistent/di-missing-bin", arguments: [], timeoutMs: 500)
        assert(frc == -1 && (SharedClient.monotonicMs() - tf0) <= 300)

        // R4-M2 + R4-M7: tryAcquireMenuBarLock enforces exact 0600 + nlink==1 and returns .failed(EPERM), NEVER .busy!
        let tmpLockDir = URL(fileURLWithPath: NSTemporaryDirectory())
            .appendingPathComponent("di-swift-lock-\(getpid())-\(arc4random())")
        try! FileManager.default.createDirectory(at: tmpLockDir, withIntermediateDirectories: true)
        defer { try? FileManager.default.removeItem(at: tmpLockDir) }
        let dfd = open(tmpLockDir.path, O_RDONLY | O_DIRECTORY | O_NOFOLLOW | O_CLOEXEC)
        assert(dfd >= 0)
        defer { _ = close(dfd) }

        // 0666 lock -> .failed(EPERM)
        let badModePath = tmpLockDir.appendingPathComponent("menubar.lock").path
        let bfd = open(badModePath, O_WRONLY | O_CREAT | O_EXCL, 0o666)
        assert(bfd >= 0 && fchmod(bfd, 0o666) == 0)
        _ = close(bfd)
        if case .failed(let e) = SharedClient.tryAcquireMenuBarLock(dirFD: dfd, createIfMissing: false) {
            assert(e == EPERM)
        } else {
            fatalError("R4-M2/M7: 0666 lock must fail with .failed(EPERM), not .busy")
        }
        assert(chmod(badModePath, 0o600) == 0)

        // nlink == 2 lock -> .failed(EPERM)
        let hlPath = tmpLockDir.appendingPathComponent("menubar.lock.hl").path
        assert(link(badModePath, hlPath) == 0)
        if case .failed(let e) = SharedClient.tryAcquireMenuBarLock(dirFD: dfd, createIfMissing: false) {
            assert(e == EPERM)
        } else {
            fatalError("R4-M2/M7: nlink==2 lock must fail with .failed(EPERM)")
        }
        _ = unlink(hlPath)

        // Valid 0600 nlink==1 -> .acquired; hold lock to test R5-M2 contended identity contract!
        if case .acquired(let lfd) = SharedClient.tryAcquireMenuBarLock(dirFD: dfd, createIfMissing: false) {
            // R5-M2 positive contention control: valid contended lock -> .busy
            if case .busy = SharedClient.tryAcquireMenuBarLock(dirFD: dfd, createIfMissing: false) {
            } else {
                fatalError("Expected .busy on valid contended 0600 nlink==1 lock")
            }
            // Mutate only after flock has actually reported contention.
            for action in ["mode", "links", "owner", "inode"] {
                Fixture.contention = {
                    switch action {
                    case "mode": assert(chmod(badModePath, 0o666) == 0)
                    case "links": assert(link(badModePath, hlPath) == 0)
                    case "owner": Fixture.spoofOwner = true
                    default:
                        assert(rename(badModePath, hlPath) == 0)
                        let other = open(badModePath, O_RDWR | O_CREAT | O_EXCL, 0o600)
                        assert(other >= 0 && close(other) == 0)
                    }
                }
                guard case .failed(let e) = SharedClient.tryAcquireMenuBarLock(dirFD: dfd, createIfMissing: false)
                else { fatalError("contended lock accepted after \(action)") }
                assert(Fixture.contention == nil && e == (action == "inode" ? ESTALE : EPERM))
                Fixture.spoofOwner = false
                if action == "links" { assert(unlink(hlPath) == 0) }
                if action == "inode" { assert(rename(hlPath, badModePath) == 0) }
                assert(chmod(badModePath, 0o600) == 0)
            }
            _ = close(lfd)
        } else {
            fatalError("Expected .acquired on valid 0600 nlink==1 lock")
        }

        assert(unlink(badModePath) == 0)
        Fixture.dir = dfd
        Fixture.root = tmpLockDir.path
        let canonical = Bundle.main.bundlePath
        func publish(_ lock: Bool, expectMaintenance: Bool) {
            if lock {
                let result = SharedClient.tryAcquireMenuBarLock(dirFD: dfd, expectedBundlePath: canonical)
                switch result {
                case .maintenance: assert(expectMaintenance)
                case .failed: assert(!expectMaintenance)
                default: fatalError("unexpected lock publication")
                }
            } else {
                let result = SharedClient.writeMenuBarReadyAtomic(dirFD: dfd, pid: 333, expectedBundlePath: canonical)
                assert(result == (expectMaintenance ? .maintenance : .failed))
            }
        }
        for lock in [true, false] {
            // Step zero activates maintenance after open. Subsequent cases return
            // EINTR at each mutating operation, including both rename variants.
            for attempt in 0...(lock ? 3 : 5) {
                Fixture.attempts = 0
                Fixture.afterCreate = attempt == 0
                Fixture.interruptAt = attempt
                publish(lock, expectMaintenance: true)
                assert(Fixture.maintenance && Fixture.attempts == max(1, attempt))
                Fixture.maintenance = false
                let entries = try! FileManager.default.contentsOfDirectory(atPath: tmpLockDir.path)
                assert(entries.isEmpty, "cancelled publication left \(entries)")
            }
            Fixture.interruptAt = 0
            Fixture.afterCreate = false
            for window in ["rename", "cleanup", "published"] {
                Fixture.attempts = 0
                Fixture.swap = window
                publish(lock, expectMaintenance: false)
                assert(Fixture.swap.isEmpty && unlink(Fixture.foreign) == 0)
                let entries = try! FileManager.default.contentsOfDirectory(atPath: tmpLockDir.path)
                assert(entries.isEmpty)
            }
        }
        // Positive atomic temp-lock publication control (R5-M3 + R5-M6)
        if case .acquired(let newLfd) = SharedClient.tryAcquireMenuBarLock(
            dirFD: dfd, createIfMissing: true, expectedBundlePath: Bundle.main.bundlePath
        ) {
            _ = close(newLfd)
        } else {
            fatalError("R5-M3/M6: positive createIfMissing lock creation failed")
        }
        let afterGoodLock = try! FileManager.default.contentsOfDirectory(atPath: tmpLockDir.path)
        assert(afterGoodLock.contains("menubar.lock") &&
               !afterGoodLock.contains(where: { $0.hasPrefix(".menubar.lock.tmp.") }),
               "R5-M3: expected clean menubar.lock with zero leftover temps: \(afterGoodLock)")

        // R5-m1 (1) + R4-M6: Positive control reaches temp creation & writes menubar.ready cleanly,
        // THEN negative non-canonical expectedBundlePath aborts cleanly & leaves ZERO temp/ready files!
        assert(SharedClient.writeMenuBarReadyAtomic(dirFD: dfd, pid: getpid(), expectedBundlePath: Bundle.main.bundlePath) == .ok)
        let rdyPath = tmpLockDir.appendingPathComponent("menubar.ready").path
        let rdyBody = try! String(contentsOfFile: rdyPath, encoding: .utf8)
        assert(rdyBody == "pid=\(getpid())\n", "R5-m1: unexpected menubar.ready body: \(rdyBody)")
        let afterGoodReady = try! FileManager.default.contentsOfDirectory(atPath: tmpLockDir.path)
        assert(!afterGoodReady.contains(where: { $0.hasPrefix(".menubar.ready.tmp.") }),
               "R5-m1: leftover ready temp after positive write: \(afterGoodReady)")
        _ = unlink(rdyPath)

        assert(SharedClient.writeMenuBarReadyAtomic(dirFD: dfd, pid: getpid(), expectedBundlePath: "/nonexistent/canonical.app") == .maintenance)
        let leftEntries = try! FileManager.default.contentsOfDirectory(atPath: tmpLockDir.path)
        assert(!leftEntries.contains(where: { $0.hasPrefix(".menubar.ready.tmp.") || $0 == "menubar.ready" }),
               "R4-M6: maintenance-aborted writeMenuBarReadyAtomic left temp or ready file behind: \(leftEntries)")

        // R5-m3: isCanonicalBundle enforces exact raw path equality (rejecting symlink aliases resolving to same path)!
        let bundleAlias = tmpLockDir.appendingPathComponent("bundle-alias.app").path
        assert(symlink(Bundle.main.bundlePath, bundleAlias) == 0)
        assert(SharedClient.isCanonicalBundle(expectedPath: Bundle.main.bundlePath) == true)
        assert(SharedClient.isCanonicalBundle(expectedPath: bundleAlias) == false,
               "R5-m3: isCanonicalBundle must reject resolved symlink alias!")

        // Real ready reader, with an executable lookup that can release the lock or withdraw ready.
        let holder = open(badModePath, O_RDWR)
        assert(holder >= 0 && flock(holder, LOCK_EX) == 0)
        func writeRecord(_ text: String) {
            let fd = open(rdyPath, O_WRONLY | O_CREAT | O_TRUNC, 0o600)
            let bytes = Array(text.utf8)
            assert(fd >= 0 && write(fd, bytes, bytes.count) == bytes.count && close(fd) == 0)
        }
        Fixture.readLimit = 8
        Fixture.reads = 0
        writeRecord("pid=333\npid=333\n")
        assert(!SharedClient.checkMenuBarAliveAndReady() && Fixture.reads == 3)
        writeRecord("pid=333\n")
        Fixture.readLimit = 3
        assert(SharedClient.checkMenuBarAliveAndReady())
        for race in [1, 2, 3] {
            assert(flock(holder, LOCK_EX) == 0)
            writeRecord("pid=333\n")
            var reached = false
            Fixture.checkedPID = {
                reached = true
                if race & 1 != 0 { assert(flock(holder, LOCK_UN) == 0) }
                if race & 2 != 0 { assert(unlink(rdyPath) == 0) }
            }
            assert(!SharedClient.checkMenuBarAliveAndReady() && reached)
        }
        Fixture.checkedPID = nil
        Fixture.readLimit = 32
        assert(close(holder) == 0)

        // Exercise the real launchctl classifier, including concurrent 113 on bootout.
        for (codes, commands) in [([112], ["print"]), ([113,112], ["print","print"]),
                                  ([0,0,112], ["print","bootout","print"]),
                                  ([0,113,113], ["print","bootout","print"])] {
            Fixture.statuses = codes.map(Int32.init)
            Fixture.commands = []
            switch SharedClient.reconcileDisableMenuBar() {
            case .success: assert(codes.last == 113)
            case .failure(let err): assert(codes.last == 112 && err.code == 112)
            }
            assert(Fixture.statuses.isEmpty && Fixture.commands == commands)
        }
        // No real sleeps. A fully valid final probe finishing at or beyond the deadline fails.
        for delay: UInt64 in [2999, 3000, 3003] {
            Fixture.now = 10
            Fixture.statuses = [113, 0]
            var probeFD: Int32 = -1
            Fixture.afterCommand = { verb in
                if verb == "bootstrap" {
                    probeFD = open(badModePath, O_RDWR)
                    assert(probeFD >= 0 && flock(probeFD, LOCK_EX) == 0)
                    writeRecord("pid=333\n")
                }
            }
            Fixture.checkedPID = { Fixture.now! += delay }
            let enabled = SharedClient.reconcileEnableMenuBar()
            assert(Fixture.statuses.isEmpty && Fixture.now == 10 + delay)
            if case .success = enabled { assert(delay < 3000) } else { assert(delay >= 3000) }
            assert(close(probeFD) == 0)
            Fixture.checkedPID = nil
            Fixture.afterCommand = nil
            Fixture.now = 10
            Fixture.statuses = [0, 0, 113]
            Fixture.openProbe = { Fixture.now! += delay }
            let disabled = SharedClient.reconcileDisableMenuBar()
            assert(Fixture.statuses.isEmpty && Fixture.now == 10 + delay)
            if case .success = disabled { assert(delay < 3000) } else { assert(delay >= 3000) }
            Fixture.openProbe = nil
        }
        Fixture.now = 10
        Fixture.statuses = [113, 113]
        Fixture.afterCommand = { _ in if Fixture.statuses.isEmpty { Fixture.now! += 3000 } }
        Fixture.openProbe = { fatalError("late launchctl result used for cleanup") }
        guard case .failure = SharedClient.reconcileDisableMenuBar() else { fatalError("accepted late print") }
        Fixture.openProbe = nil
        Fixture.afterCommand = nil
        Fixture.now = nil
        Fixture.dir = -1

        // R4-M9: Under SIGCHLD=SIG_IGN (simulated ECHILD child ownership loss), runSubprocessBounded returns -1 cleanly!
        let prevSigChld = signal(SIGCHLD, SIG_IGN)
        let (ecRc, ecOut) = SharedClient.runSubprocessBounded(executablePath: "/usr/bin/true", arguments: [], timeoutMs: 500)
        _ = signal(SIGCHLD, prevSigChld)
        assert(ecRc == -1 && ecOut.contains("waitid lost child ownership"), "R4-M9: expected ECHILD error return, got rc=\(ecRc) out=\(ecOut)")

        // kAEShowRestartDialog strict binary reply classifier
        assert(SharedClient.classifyRestartDialogReply(sendErr: noErr, paramErr: OSStatus(errAEDescNotFound), actualSize: 0, handlerErr: 0) == true)
        assert(SharedClient.classifyRestartDialogReply(sendErr: noErr, paramErr: noErr, actualSize: 4, handlerErr: 0) == true)
        assert(SharedClient.classifyRestartDialogReply(sendErr: -1743, paramErr: -1743, actualSize: 0, handlerErr: 0) == false)
        assert(SharedClient.classifyRestartDialogReply(sendErr: -1744, paramErr: -1744, actualSize: 0, handlerErr: 0) == false)
        assert(SharedClient.classifyRestartDialogReply(sendErr: -600, paramErr: -600, actualSize: 0, handlerErr: 0) == false)
        assert(SharedClient.classifyRestartDialogReply(sendErr: -1712, paramErr: -1712, actualSize: 0, handlerErr: 0) == false)
        assert(SharedClient.classifyRestartDialogReply(sendErr: noErr, paramErr: -1700, actualSize: 0, handlerErr: 0) == false)
        assert(SharedClient.classifyRestartDialogReply(sendErr: noErr, paramErr: -1702, actualSize: 0, handlerErr: 0) == false)
        assert(SharedClient.classifyRestartDialogReply(sendErr: noErr, paramErr: -1703, actualSize: 0, handlerErr: 0) == false)
        assert(SharedClient.classifyRestartDialogReply(sendErr: noErr, paramErr: noErr, actualSize: 4, handlerErr: -50) == false)
        assert(SharedClient.classifyRestartDialogReply(sendErr: noErr, paramErr: noErr, actualSize: 2, handlerErr: 0) == false)

        print("PASS Swift SharedClient unit + kernel-parity + AF_UNIX transport + bounded subprocess checks")
    }
}
'''


def generate_kernel_diag_fixtures(tdir: Path) -> tuple[str, str]:
    """Produce pre-init and unsupported-donor diag strings directly from kernel ShengDynamicIslandPolicy.h.

    R2 M14: Never silently fall back to hardcoded strings if the kernel header is missing;
    only allow standalone fallback when SHENG_DI_ALLOW_STANDALONE_FIXTURE=1 is explicitly set.
    """
    if not KERNEL_POLICY_H.exists():
        if os.environ.get("SHENG_DI_ALLOW_STANDALONE_FIXTURE") != "1":
            raise RuntimeError(
                f"Kernel policy header missing at {KERNEL_POLICY_H}; "
                "refusing silent hardcoded fallback (set SHENG_DI_ALLOW_STANDALONE_FIXTURE=1 only for standalone runs)"
            )
        return (
            "initialized=0 supported=0 faulted=0 boot_applied=-1 source=uninitialized reader_err=0 apply_err=0 "
            "orig_subtype=absent orig_occluded=absent reg_subtype=unknown reg_occluded=unknown reg_err=0 gen=0\n",
            "initialized=1 supported=0 faulted=0 boot_applied=-1 source=unsupported reader_err=0 apply_err=45 "
            "orig_subtype=1986 orig_occluded=absent reg_subtype=unknown reg_occluded=unknown reg_err=19 gen=1\n",
        )
    gen_c = tdir / "gen_kernel_diag.c"
    gen_exe = tdir / "gen_kernel_diag"
    gen_c.write_text(textwrap.dedent(f"""\
        #include <errno.h>
        #include <stdio.h>
        #include "{KERNEL_POLICY_H}"
        int main(void) {{
            char b1[SHENG_DI_DIAG_TEXT];
            struct sheng_di_diag pre = sheng_di_uninitialized_diag();
            sheng_di_format_diag_text(&pre, b1, sizeof(b1));
            fputs(b1, stdout);
            char b2[SHENG_DI_DIAG_TEXT];
            struct sheng_di_diag unsup;
            memset(&unsup, 0, sizeof(unsup));
            unsup.initialized = 1;
            unsup.supported = 0;
            unsup.faulted = 0;
            unsup.boot_applied = -1;
            unsup.source = SHENG_DI_SOURCE_UNSUPPORTED;
            unsup.apply_err = ENOTSUP;
            unsup.orig_subtype_state = SHENG_DI_PROP_PRESENT;
            unsup.orig_subtype = 1986;
            unsup.orig_occluded_state = SHENG_DI_PROP_ABSENT;
            unsup.reg_subtype_state = SHENG_DI_PROP_UNKNOWN;
            unsup.reg_occluded_state = SHENG_DI_PROP_UNKNOWN;
            unsup.reg_err = ENODEV;
            unsup.gen = 1;
            sheng_di_format_diag_text(&unsup, b2, sizeof(b2));
            fputs(b2, stdout);
            return 0;
        }}
    """))
    subprocess.run(["xcrun", "clang", "-std=c11", "-Wall", "-Wextra", "-Werror", str(gen_c), "-o", str(gen_exe)], check=True, timeout=15)
    out = subprocess.check_output([str(gen_exe)], text=True)
    lines = out.splitlines(keepends=True)
    assert len(lines) == 2
    return lines[0], lines[1]


def test_plists() -> None:
    plists = [
        HERE / "org.unixnu.dynamic-islandd.plist",
        HERE / "org.unixnu.dynamic-island-menubar.plist",
        HERE / "gui" / "Info.plist",
        HERE / "gui" / "MenuBarInfo.plist",
    ]
    for p in plists:
        subprocess.run(["plutil", "-lint", str(p)], check=True, stdout=subprocess.DEVNULL)

    dplist = plistlib.loads(plists[0].read_bytes())
    assert dplist["Label"] == "org.unixnu.dynamic-islandd"
    sock = dplist["Sockets"]["Listeners"]
    assert sock["SockPathName"] == "/private/var/db/unixnu/dynamic-island/sock/control.sock"
    assert sock["SockPathMode"] == 0o660
    assert sock["SockPathOwner"] == 0
    assert sock["SockPathGroup"] == 80
    assert dplist["ThrottleInterval"] == 10

    aplist = plistlib.loads(plists[1].read_bytes())
    assert aplist["Label"] == "org.unixnu.dynamic-island-menubar"
    assert aplist["LimitLoadToSessionType"] == "Aqua"
    assert aplist["RunAtLoad"] is True
    assert aplist["KeepAlive"] == {"SuccessfulExit": False}
    assert aplist["ProgramArguments"] == [
        "/Applications/Dynamic Island.app/Contents/Helpers/DynamicIslandMenuBar.app/Contents/MacOS/DynamicIslandMenuBar"
    ]

    outer = plistlib.loads(plists[2].read_bytes())
    assert outer["CFBundleIdentifier"] == "org.unixnu.dynamic-island"
    assert "LSMultipleInstancesProhibited" not in outer
    assert "NSAppleEventsUsageDescription" in outer

    inner = plistlib.loads(plists[3].read_bytes())
    assert inner["CFBundleIdentifier"] == "org.unixnu.dynamic-island.menubar"
    assert inner["LSUIElement"] is True
    print("PASS all 4 plists structural & plutil checks")


def read_line_bounded(stream, timeout_s: float = 5.0) -> str:
    """R3-M12 + R4-M13: Incremental non-blocking read under an absolute monotonic deadline;
    a partial byte without '\\n' NEVER blocks past timeout_s!"""
    fd = stream.fileno()
    deadline = time.monotonic() + timeout_s
    buf = bytearray()
    while True:
        rem = deadline - time.monotonic()
        if rem <= 0:
            raise TimeoutError(f"child readiness line timed out after {timeout_s:.3f}s (partial={bytes(buf)!r})")
        rlist, _, _ = select.select([fd], [], [], rem)
        if not rlist:
            raise TimeoutError(f"child readiness line timed out after {timeout_s:.3f}s (partial={bytes(buf)!r})")
        ch = os.read(fd, 1)
        if not ch:
            raise EOFError(f"child closed stdout before newline (partial={bytes(buf)!r})")
        if ch == b"\n":
            return buf.decode("utf-8", errors="replace").strip()
        buf.extend(ch)


def test_c_core_daemon_and_quiesce_asan() -> tuple[str, str]:
    # R4-M13 self-test: prove read_line_bounded times out promptly on a partial byte without '\n'!
    pr_fd, pw_fd = os.pipe()
    pr_f = os.fdopen(pr_fd, "rb", buffering=0)
    try:
        os.write(pw_fd, b"x")
        t_rl0 = time.monotonic()
        timed_out = False
        try:
            read_line_bounded(pr_f, timeout_s=0.06)
        except TimeoutError:
            timed_out = True
        dt_rl = time.monotonic() - t_rl0
        assert timed_out and dt_rl < 0.25, f"R4-M13 partial-line timeout failed: timed_out={timed_out} dt={dt_rl:.3f}s"
    finally:
        pr_f.close()
        os.close(pw_fd)

    with tempfile.TemporaryDirectory(prefix="di-c-", dir="/tmp") as td:
        tdir = Path(td).resolve()
        kernel_preinit, kernel_unsupported = generate_kernel_diag_fixtures(tdir)

        # Compile SIGTERM-recording child BEFORE running C_HARNESS so C_HARNESS exercises REAL live processes!
        dummy_src = tdir / "dummy.c"
        dummy_src.write_text(textwrap.dedent("""\
            #include <signal.h>
            #include <stdio.h>
            #include <unistd.h>
            static void on_term(int sig) {
                (void)sig;
                const char msg[] = "GOT_TERM\\n";
                (void)write(STDOUT_FILENO, msg, sizeof(msg) - 1);
            }
            int main(void) {
                struct sigaction sa;
                sa.sa_handler = on_term;
                sigemptyset(&sa.sa_mask);
                sa.sa_flags = 0;
                sigaction(SIGTERM, &sa, NULL);
                puts("READY");
                fflush(stdout);
                for (;;) pause();
            }
        """))
        term_recorder_bin = tdir / "term_recorder"
        subprocess.run(["xcrun", "clang", "-O1", str(dummy_src), "-o", str(term_recorder_bin)], check=True, timeout=15)

        # 1. Core + helpers ASan+UBSan harness (includes live-process R3-B3/M12/M13 & synchronized lock drainage!)
        src = tdir / "harness.c"
        exe = tdir / "harness"
        src.write_text(C_HARNESS)
        subprocess.run(
            [
                "xcrun", "clang", "-std=c11", "-Wall", "-Wextra", "-Werror", "-O1", "-g",
                "-fsanitize=address,undefined", "-fno-sanitize-recover=all", "-fno-omit-frame-pointer",
                "-DSHENG_DI_USERLAND_TEST", "-I", str(HERE),
                "-framework", "CoreFoundation", "-framework", "IOKit",
                str(HERE / "DynamicIslandCore.c"), str(src), "-o", str(exe),
            ],
            check=True, timeout=30,
        )
        root = tdir / "fsroot"
        root.mkdir()
        subprocess.run([str(exe), str(root), kernel_preinit, kernel_unsupported, str(term_recorder_bin)], check=True, timeout=45)

        # 2a. R2 M12: Production compilation MUST reject -DSHENG_DI_DAEMON_IDLE_MS without SHENG_DI_USERLAND_TEST!
        m12_r = subprocess.run(
            [
                "xcrun", "clang", "-std=c11", "-Wall", "-Wextra", "-Werror", "-O2",
                "-DSHENG_DI_DAEMON_IDLE_MS=400ull",
                "-I", str(HERE), "-fsyntax-only", str(HERE / "sheng-dynamic-islandd.c"),
            ],
            capture_output=True, text=True, timeout=15,
        )
        assert m12_r.returncode != 0 and "SHENG_DI_DAEMON_IDLE_MS" in m12_r.stderr, \
            f"M12: production build failed to reject idle override: rc={m12_r.returncode} err={m12_r.stderr}"
        print("PASS R2 M12 production build rejects external SHENG_DI_DAEMON_IDLE_MS override")

        # 2b. M14: Real unmodified sheng-dynamic-islandd.c entry point under ASan+UBSan!
        d_src = tdir / "daemon_harness.c"
        d_obj = tdir / "daemon.o"
        d_exe = tdir / "daemon_harness"
        d_src.write_text(DAEMON_HARNESS)
        subprocess.run(
            [
                "xcrun", "clang", "-std=c11", "-Wall", "-Wextra", "-Werror", "-O1", "-g",
                "-fsanitize=address,undefined", "-fno-sanitize-recover=all", "-fno-omit-frame-pointer",
                "-DSHENG_DI_USERLAND_TEST", "-DSHENG_DI_DAEMON_IDLE_MS=400ull",
                "-Dlaunch_activate_socket=mock_launch_activate_socket",
                "-Dmain=sheng_di_daemon_entry",
                "-I", str(HERE), "-c", str(HERE / "sheng-dynamic-islandd.c"), "-o", str(d_obj),
            ],
            check=True, timeout=30,
        )
        subprocess.run(
            [
                "xcrun", "clang", "-std=c11", "-Wall", "-Wextra", "-Werror", "-O1", "-g",
                "-fsanitize=address,undefined", "-fno-sanitize-recover=all", "-fno-omit-frame-pointer",
                "-DSHENG_DI_USERLAND_TEST", "-I", str(HERE),
                "-framework", "CoreFoundation", "-framework", "IOKit",
                str(HERE / "DynamicIslandCore.c"), str(d_obj), str(d_src), "-o", str(d_exe),
            ],
            check=True, timeout=30,
        )
        droot = tdir / "droot"
        droot.mkdir()
        subprocess.run([str(d_exe), str(droot)], check=True, timeout=20)

        # 3. Production CLI (NO SHENG_DI_USERLAND_TEST) under ASan+UBSan
        cli_asan = tdir / "sheng-dynamic-island-asan"
        subprocess.run(
            [
                "xcrun", "clang", "-std=c11", "-Wall", "-Wextra", "-Werror", "-O1", "-g",
                "-fsanitize=address,undefined", "-fno-sanitize-recover=all", "-fno-omit-frame-pointer",
                "-I", str(HERE),
                "-framework", "CoreFoundation", "-framework", "IOKit",
                str(HERE / "DynamicIslandCore.c"), str(HERE / "sheng-dynamic-island.c"),
                "-o", str(cli_asan),
            ],
            check=True, timeout=30,
        )
        # R3-M3 + R5: Verify capabilities handshake (sheng-di-internal-v4)
        rcap = subprocess.run([str(cli_asan), "--internal-capabilities"], capture_output=True, text=True, timeout=10)
        assert rcap.returncode == 0 and rcap.stdout == "sheng-di-internal-v4\n"

        # R3-B3 + R5-m1 (2): Production CLI --internal-quiesce-procs rejects non-root parent dir & unrelated app
        # without signaling (explicitly verifying ZERO "GOT_TERM" bytes on pipe, not just process survival)!
        bundle = tdir / "Mock.app"
        exec_dir = bundle / "Contents" / "MacOS"
        exec_dir.mkdir(parents=True)
        dummy_bin = exec_dir / "DynamicIsland"
        shutil.copy2(term_recorder_bin, dummy_bin)
        dummy_bin.chmod(0o755)
        proc = subprocess.Popen([str(dummy_bin)], stdout=subprocess.PIPE, text=True)
        try:
            assert read_line_bounded(proc.stdout, 5.0) == "READY"
            for identity in ([], ["--expect-dev-ino", str(bundle.stat().st_dev), str(bundle.stat().st_ino)]):
                rejected = subprocess.run(
                    [str(cli_asan), "--internal-quiesce-procs", str(tdir), bundle.name,
                     "--allow-quarantine-id", *identity], capture_output=True, timeout=5)
                assert rejected.returncode == 2
            r_untr = subprocess.run(
                [str(cli_asan), "--internal-quiesce-procs", str(tdir), "Mock.app"],
                capture_output=True, text=True, timeout=10,
            )
            assert r_untr.returncode == 1 and proc.poll() is None, "production CLI must reject untrusted parent without signaling!"
            r_ready, _, _ = select.select([proc.stdout], [], [], 0.05)
            assert not r_ready, "R5-m1: Mock.app child received unexpected SIGTERM/output bytes!"
        finally:
            if proc.poll() is None:
                proc.kill()
                proc.wait()

        # 4. --status --json, R2 m1 + R3-m1 + R3-m3 strict CLI arg & credential validation
        st_r = subprocess.run([str(cli_asan), "--status", "--json"], capture_output=True, text=True, timeout=10)
        parsed_json = json.loads(st_r.stdout)
        assert "state_summary" in parsed_json and "pending_reboot" in parsed_json and "kernel_health" in parsed_json

        # R2 m1: Strict decimal UID/GID CLI validation
        for bad_uid in (" 1", " +1", "+1", "-1", "0", "01", "2147483648", "4294967295", "4294967296"):
            r_u1 = subprocess.run([str(cli_asan), "--internal-read-menubar-pref", "--as-uid", bad_uid, "20"],
                                  capture_output=True, text=True, timeout=10)
            assert r_u1.returncode == 2, f"m1 failed to reject uid {bad_uid!r}: rc={r_u1.returncode}"
            r_u2 = subprocess.run([str(cli_asan), "--internal-clean-user-home", "/private/tmp/x", bad_uid],
                                  capture_output=True, text=True, timeout=10)
            assert r_u2.returncode == 2, f"m1 failed to reject clean-user-home uid {bad_uid!r}: rc={r_u2.returncode}"
        for bad_gid in (" 20", " +20", "+20", "-1", "01", "2147483648", "4294967295"):
            r_g = subprocess.run([str(cli_asan), "--internal-check-pref-absent", "--as-uid", "501", bad_gid],
                                 capture_output=True, text=True, timeout=10)
            assert r_g.returncode == 2, f"m1 failed to reject gid {bad_gid!r}: rc={r_g.returncode}"

        # R3-m3: Reject out-of-range 32-bit Darwin dev_t (4294967296 / -2147483649) with usage exit 2!
        for bad_dev in ("4294967296", "2147483648", "-2147483649"):
            r_d1 = subprocess.run(
                [str(cli_asan), "--internal-verify-bundle-id", "/Applications", "Dynamic Island.app",
                 "--expect-dev-ino", bad_dev, "1"],
                capture_output=True, text=True, timeout=10,
            )
            assert r_d1.returncode == 2, f"R3-m3 failed to reject dev_t {bad_dev}: rc={r_d1.returncode}"
            r_d2 = subprocess.run(
                [str(cli_asan), "--internal-quiesce-procs", "/Applications", "Dynamic Island.app",
                 "--expect-dev-ino", bad_dev, "1"],
                capture_output=True, text=True, timeout=10,
            )
            assert r_d2.returncode == 2, f"R3-m3 quiesce failed to reject dev_t {bad_dev}: rc={r_d2.returncode}"

        # R3-m1: Non-root --as-uid enforces the exact same single-group supplemental-group postcondition!
        cur_uid, cur_gid, cur_groups = os.getuid(), os.getgid(), os.getgroups()
        if cur_uid != 0 and (len(cur_groups) != 1 or cur_groups[0] != cur_gid):
            r_sg = subprocess.run(
                [str(cli_asan), "--internal-read-menubar-pref", "--as-uid", str(cur_uid), str(cur_gid)],
                capture_output=True, text=True, timeout=10,
            )
            assert r_sg.returncode == 1, f"R3-m1: non-root with {len(cur_groups)} groups must fail --as-uid, got {r_sg.returncode}"

        # R2 M14: Typed CFPreferences reader must return concrete boolean ("true"/"false")!
        pr = subprocess.run([str(cli_asan), "--internal-read-menubar-pref"], capture_output=True, text=True, timeout=10)
        assert pr.returncode == 0 and pr.stdout.strip() in ("true", "false"), f"unexpected pref read: rc={pr.returncode} out={pr.stdout!r}"

        # R2 M4: Live CLI readiness checks reject /tmp/, /tmp, /var/, /var, trailing slash on valid home!
        mb_home = tdir / "mb_home"
        mb_dir = mb_home / "Library/Application Support/org.unixnu.dynamic-island"
        mb_dir.mkdir(parents=True)
        for bad_home in ("/tmp", "/tmp/", "/var", "/var/", "/bin/bash", "/dev/null", f"{mb_home.resolve()}/"):
            rbh = subprocess.run(
                [str(cli_asan), "--internal-check-menubar-ready", "expect-absent", bad_home, str(dummy_bin.resolve()), "0"],
                capture_output=True, text=True, timeout=10,
            )
            assert rbh.returncode == 1, f"R2 M4: expect-absent MUST reject {bad_home!r}, got rc={rbh.returncode}"
        assert subprocess.run(
            [str(cli_asan), "--internal-check-menubar-ready", "expect-absent", str(mb_home.resolve()), str(dummy_bin.resolve()), "200"],
            capture_output=True, text=True, timeout=10,
        ).returncode == 0

        # R2 M10 + R3-M9 + R3-M12: Tightened stubborn sleep (<=450ms for 250ms budget) AND descendant-held pipe
        # (/bin/bash -c '/bin/sleep 0.4 & exit 0' under 150ms budget via bash cmdsub -> rc=124 in <=320ms)!
        t_rb0 = time.monotonic()
        r_rb = subprocess.run(
            [str(cli_asan), "--internal-run-bounded", "250", "/bin/sh", "-c", "trap '' TERM; sleep 10"],
            capture_output=True, text=True, timeout=10,
        )
        dt_rb = (time.monotonic() - t_rb0) * 1000
        assert r_rb.returncode == 124 and dt_rb <= 450, f"stubborn sleep bound failed: rc={r_rb.returncode} dt={dt_rb:.1f}ms"

        t_desc0 = time.monotonic()
        r_desc = subprocess.run(
            ["/bin/bash", "-c",
             f'out=$("{cli_asan}" --internal-run-bounded 150 /bin/bash -c "/bin/sleep 0.4 & exit 0" 2>&1); echo "RC=$?"'],
            capture_output=True, text=True, timeout=5,
        )
        dt_desc = (time.monotonic() - t_desc0) * 1000
        assert "RC=124" in r_desc.stdout and dt_desc <= 320, \
            f"R3-M9 descendant-held pipe violated deadline: out={r_desc.stdout!r} dt={dt_desc:.1f}ms"

        # R4-M10: Stalled caller stdout pipe with 80ms budget MUST return 124 well under 220ms
        # WITHOUT mutating O_NONBLOCK on the caller's pipe FD!
        st_r, st_w = os.pipe()
        try:
            orig_fl = fcntl.fcntl(st_w, fcntl.F_GETFL)
            t_st0 = time.monotonic()
            p_st = subprocess.Popen(
                [str(cli_asan), "--internal-run-bounded", "80", "/bin/sh", "-c",
                 "head -c 1048576 /dev/zero | tr '\\0' 'A'"],
                stdout=st_w, stderr=subprocess.DEVNULL,
            )
            rc_st = p_st.wait(timeout=1.5)
            dt_st = (time.monotonic() - t_st0) * 1000
            after_fl = fcntl.fcntl(st_w, fcntl.F_GETFL)
            assert rc_st == 124 and dt_st <= 250, f"R4-M10 stalled stdout violated deadline: rc={rc_st} dt={dt_st:.1f}ms"
            assert (orig_fl & os.O_NONBLOCK) == (after_fl & os.O_NONBLOCK), "R4-M10 mutated caller stdout O_NONBLOCK flag!"
        finally:
            os.close(st_r)
            os.close(st_w)

        # R4-M10: Closed caller stdout reader MUST surface write failure (rc == 1, NEVER 0 and NEVER -SIGPIPE)!
        cl_r, cl_w = os.pipe()
        os.close(cl_r)
        try:
            p_cl = subprocess.Popen(
                [str(cli_asan), "--internal-run-bounded", "500", "/bin/sh", "-c",
                 "head -c 262144 /dev/zero | tr '\\0' 'A'"],
                stdout=cl_w, stderr=subprocess.DEVNULL,
            )
            rc_cl = p_cl.wait(timeout=2.0)
            assert rc_cl == 1, f"R4-M10 closed stdout reader must return rc=1 (not 0 or -SIGPIPE), got rc={rc_cl}"
        finally:
            os.close(cl_w)

        # R5-M7: Darwin /dev/null stdout MUST preserve real child exit codes (0 and 113), NEVER fail on POLLNVAL!
        r_dn0 = subprocess.run(
            [str(cli_asan), "--internal-run-bounded", "1000", "/bin/echo", "ok"],
            stdout=subprocess.DEVNULL, stderr=subprocess.PIPE, text=True, timeout=5,
        )
        assert r_dn0.returncode == 0, f"R5-M7 /bin/echo >/dev/null failed: rc={r_dn0.returncode} err={r_dn0.stderr!r}"
        r_dn113 = subprocess.run(
            [str(cli_asan), "--internal-run-bounded", "1000", "/bin/sh", "-c", "echo x; exit 113"],
            stdout=subprocess.DEVNULL, stderr=subprocess.PIPE, text=True, timeout=5,
        )
        assert r_dn113.returncode == 113, f"R5-M7 exit 113 >/dev/null masked: rc={r_dn113.returncode} err={r_dn113.stderr!r}"
        r_dnt = subprocess.run(
            [str(cli_asan), "--internal-run-bounded", "1000", "/usr/bin/true"],
            stdout=subprocess.DEVNULL, stderr=subprocess.PIPE, text=True, timeout=5,
        )
        assert r_dnt.returncode == 0, f"R5-M7 /usr/bin/true >/dev/null failed: rc={r_dnt.returncode}"

        # R4-m2: Extra inherited FD without FD_CLOEXEC MUST NOT be visible to bounded child!
        ex_r, ex_w = os.pipe()
        try:
            os.set_inheritable(ex_w, True)
            r_fd = subprocess.run(
                [str(cli_asan), "--internal-run-bounded", "500", "/bin/sh", "-c", f"echo leaked >&{ex_w}"],
                pass_fds=(ex_w,), capture_output=True, text=True, timeout=5,
            )
            os.close(ex_w)
            ex_w = -1
            leaked = os.read(ex_r, 64)
            assert r_fd.returncode != 0 and leaked == b"", \
                f"R4-m2 extra FD leaked to child: rc={r_fd.returncode} leaked={leaked!r}"
        finally:
            os.close(ex_r)
            if ex_w >= 0:
                os.close(ex_w)

        # R4-m3: Unavailable readiness probe with 2ms timeout MUST clamp sleep (NEVER 50ms+ overshoot)!
        t_rd0 = time.monotonic()
        r_rd = subprocess.run(
            [str(cli_asan), "--internal-check-menubar-ready", "expect-ready",
             str(mb_home.resolve()), str(dummy_bin.resolve()), "2"],
            capture_output=True, text=True, timeout=5,
        )
        dt_rd = (time.monotonic() - t_rd0) * 1000
        assert r_rd.returncode == 1 and dt_rd < 40, f"R4-m3 readiness poll exceeded 2ms budget: rc={r_rd.returncode} dt={dt_rd:.1f}ms"

        holder_src = tdir / "holder.c"
        holder_src.write_text(textwrap.dedent("""\
            #include <fcntl.h>
            #include <stdio.h>
            #include <sys/file.h>
            #include <sys/stat.h>
            #include <unistd.h>
            int main(int argc, char **argv) {
                int lfd = open(argv[1], O_RDWR | O_CREAT, 0600);
                if (lfd < 0 || flock(lfd, LOCK_EX | LOCK_NB) != 0) return 2;
                int ready = open(argv[2], O_WRONLY | O_CREAT | O_TRUNC | O_NOFOLLOW, 0600);
                if (ready < 0 || fchmod(ready, 0600) != 0) return 3;
                FILE *f = fdopen(ready, "w");
                if (!f) return 3;
                fprintf(f, "pid=%d\\n", (int)getpid());
                fclose(f);
                puts("LOCKED");
                fflush(stdout);
                for (;;) pause();
            }
        """))
        holder_bin = exec_dir / "DynamicIslandMenuBar"
        subprocess.run(["xcrun", "clang", "-O1", str(holder_src), "-o", str(holder_bin)], check=True, timeout=15)
        hproc = subprocess.Popen(
            [str(holder_bin), str(mb_dir / "menubar.lock"), str(mb_dir / "menubar.ready")],
            stdout=subprocess.PIPE, text=True,
        )
        try:
            assert read_line_bounded(hproc.stdout, 5.0) == "LOCKED"
            assert subprocess.run(
                [str(cli_asan), "--internal-check-menubar-ready", "expect-ready",
                 str(mb_home.resolve()), str(holder_bin.resolve()), "2000"],
                capture_output=True, text=True, timeout=10,
            ).returncode == 0
        finally:
            hproc.kill()
            hproc.wait()
        print("PASS production CLI checks (R3-M3/M9/m1/m3, typed pref, readiness) under ASan+UBSan")
        return kernel_preinit, kernel_unsupported


def swift_fixture_source() -> str:
    """Inject syscall outcomes only in the temporary copy compiled alongside the driver."""
    source = (HERE / "gui/Sources/SharedClient.swift").read_text()

    def inject(anchor: str, replacement: str) -> None:
        nonlocal source
        assert source.count(anchor) == 1, anchor
        source = source.replace(anchor, replacement)

    inject('static let canonicalOuterAppPath = "/Applications/Dynamic Island.app"',
           'static let canonicalOuterAppPath = Bundle.main.bundlePath')
    inject("static func isMaintenancePresent() -> Bool {",
           "static func isMaintenancePresent() -> Bool {\n        if Fixture.maintenance { return true }")
    inject("static func monotonicMs() -> UInt64 {",
           "static func monotonicMs() -> UInt64 {\n        if let now = Fixture.now { return now }")
    inject("let result = operation()", "let result = Fixture.mutation(operation)")
    inject("var entry = stat()\n        return retryFstatAt(dir, name,",
           "Fixture.replaceIfArmed(name, trusted: trusted)\n        var entry = stat()\n        return retryFstatAt(dir, name,")
    inject("let rc = flock(fd, op)", """let rc = flock(fd, op)
            if rc < 0 && (errno == EWOULDBLOCK || errno == EAGAIN), let action = Fixture.contention {
                let saved = errno
                Fixture.contention = nil
                action()
                errno = saved
            }""")
    inject("let rc = fstat(fd, st)", """let rc = fstat(fd, st)
            if rc == 0 && Fixture.spoofOwner { st.pointee.st_uid = getuid() &+ 1 }""")
    inject("retryRead(rfd, $0.baseAddress!.advanced(by: n), $0.count - n)",
           "Fixture.reads += 1\n                return retryRead(rfd, $0.baseAddress!.advanced(by: n), min(Fixture.readLimit, $0.count - n))")
    inject("static func openExistingUserSupportDirFD() -> ExistingDirOpenResult {", """static func openExistingUserSupportDirFD() -> ExistingDirOpenResult {
        if Fixture.dir >= 0 {
            Fixture.openProbe?()
            return .opened(dup(Fixture.dir))
        }""")
    inject("static func procPathForPID(_ pid: pid_t) -> String? {", """static func procPathForPID(_ pid: pid_t) -> String? {
        if pid == 333 && Fixture.dir >= 0 {
            Fixture.checkedPID?()
            return canonicalMenuBarExecPath
        }""")
    inject('return runSubprocessBounded(executablePath: "/bin/launchctl", arguments: args, timeoutMs: timeoutMs)',
           'return Fixture.launch(args)')
    return source


def test_swift_shared_client(kernel_preinit: str, kernel_unsupported: str) -> None:
    with tempfile.TemporaryDirectory(prefix="di-swift-", dir="/tmp") as td:
        tdir = Path(td).resolve()
        drv = tdir / "Driver.swift"
        exe = tdir / "swift_tests"
        drv.write_text(SWIFT_TEST_DRIVER)
        client = tdir / "SharedClient.swift"
        client.write_text(swift_fixture_source())
        subprocess.run(
            [
                "swiftc", "-swift-version", "5", "-target", "arm64-apple-macos13.0",
                "-parse-as-library",
                str(client),
                str(drv),
                "-framework", "AppKit", "-framework", "IOKit", "-framework", "Carbon",
                "-o", str(exe),
            ],
            check=True, timeout=30,
        )
        subprocess.run([str(exe), kernel_preinit, kernel_unsupported], check=True, timeout=20)


def extract_heredoc(text: str, tag: str) -> str:
    m = re.search(rf"<<'{tag}'\n(.*?)\n{tag}", text, re.S)
    assert m, f"heredoc {tag} not found in deploy-to-tablet.sh"
    return m.group(1)


def patch_locked_script_for_sandbox(script: str, root: Path, uid_now: int, gid_now: int) -> str:
    s = script
    replacements = [
        ("/private/var/db/unixnu", f"{root}/private/var/db/unixnu"),
        ("/private/var/db/.sheng-di-uninst.", f"{root}/private/var/db/.sheng-di-uninst."),
        ("/private/var/db/.sheng-di-ops.", f"{root}/private/var/db/.sheng-di-ops."),
        ("/private/var/db/.sheng-dynamic-island-deploy.lock", f"{root}/private/var/db/.sheng-dynamic-island-deploy.lock"),
        ("/private/var/ngpu", f"{root}/private/var/ngpu"),
        ("/Library/LaunchDaemons", f"{root}/Library/LaunchDaemons"),
        ("/Library/LaunchAgents", f"{root}/Library/LaunchAgents"),
        ('"/Applications"', f'"{root}/Applications"'),
        ("APPS_DIR=\"/Applications\"", f"APPS_DIR=\"{root}/Applications\""),
        ("check_safe_dir /private\n", f"check_safe_dir {root}/private\n"),
        ("check_safe_dir /private/var\n", f"check_safe_dir {root}/private/var\n"),
        ("check_safe_dir /private/var/db\n", f"check_safe_dir {root}/private/var/db\n"),
        ("check_safe_dir /Library\n", f"check_safe_dir {root}/Library\n"),
        ('LAUNCHCTL_BIN="/bin/launchctl"', 'LAUNCHCTL_BIN="$(command -v launchctl)"'),
        ("/bin/launchctl", "launchctl"),
        ("0:0:600:1", f"{uid_now}:{gid_now}:600:1"),
        ("0:0:600", f"{uid_now}:{gid_now}:600"),
        ("0:0:700", f"{uid_now}:{gid_now}:700"),
        ("0:0:755", f"{uid_now}:{gid_now}:755"),
        ("0:0:644", f"{uid_now}:{gid_now}:644"),
        ('[ "$owner" = "0" ] && [ "$group" = "0" ]', f'[ "$owner" = "{uid_now}" ] && [ "$group" = "{gid_now}" ]'),
        ('[ "$owner" = "0" ] && { [ "$group" = "80" ] || [ "$group" = "0" ]; }', f'[ "$owner" = "{uid_now}" ]'),
        ("chown -R 0:0", "true chown_r"),
        ("chown 0:0", "true chown"),
        ("-o root -g wheel", ""),
        ('[[ "$uhome" == /Users/* ]]', f'[[ "$uhome" == {root}/Users/* ]]'),
    ]
    for old, new in replacements:
        s = s.replace(old, new)
    return s


def build_sandbox_helper(tdir: Path, root: Path, pref_state_dir: Path, name: str) -> Path:
    """Compile ASan+UBSan native helper redirecting /private -> root and enforcing exact --as-uid pref contracts (R3-M11)."""
    src = tdir / f"{name}.c"
    exe = tdir / name
    src.write_text(textwrap.dedent(f"""\
        #define _DARWIN_C_SOURCE 1
        #include "DynamicIslandCore.h"
        #include <limits.h>
        #include <stdio.h>
        #include <stdlib.h>
        #include <string.h>
        #include <sys/stat.h>
        #include <unistd.h>
        static sheng_di_test_ops_t g_sb_ops;
        static bool parse_uid_strict(const char *s, unsigned long *out) {{
            if (!s || !s[0] || (s[0] == '0' && s[1] != '\\0')) return false;
            char *end = NULL;
            unsigned long v = strtoul(s, &end, 10);
            if (!end || *end != '\\0' || v < 1ul || v > (unsigned long)UID_MAX) return false;
            *out = v;
            return true;
        }}
        static bool parse_gid_strict(const char *s, unsigned long *out) {{
            if (!s || !s[0] || (s[0] == '0' && s[1] != '\\0')) return false;
            char *end = NULL;
            unsigned long v = strtoul(s, &end, 10);
            if (!end || *end != '\\0' || v > (unsigned long)GID_MAX) return false;
            *out = v;
            return true;
        }}
        int main(int argc, char **argv) {{
            struct stat st;
            if (stat("{root}", &st) != 0) return 99;
            memset(&g_sb_ops, 0, sizeof(g_sb_ops));
            g_sb_ops.root_prefix = "{root}";
            g_sb_ops.relax_owner_check = true;
            g_sb_ops.expected_uid = st.st_uid;
            g_sb_ops.expected_gid = st.st_gid;
            g_sb_ops.expected_sock_gid = st.st_gid;
            sheng_di_set_test_ops(&g_sb_ops);
            if (argc == 2 && strcmp(argv[1], "--internal-capabilities") == 0) {{
                puts("sheng-di-internal-v4");
                return 0;
            }}
            if (argc == 7 && strcmp(argv[1], "--internal-verify-bundle-perms") == 0 &&
                strcmp(argv[4], "--expect-dev-ino") == 0) {{
                return sheng_di_internal_verify_bundle_perms(argv[2], argv[3], true,
                    (dev_t)strtoll(argv[5], NULL, 10), (ino_t)strtoull(argv[6], NULL, 10));
            }}
            if (argc == 6 && strcmp(argv[1], "--internal-remove-staged-bundle") == 0) {{
                return sheng_di_internal_remove_staged_bundle(argv[2], argv[3],
                    (dev_t)strtoll(argv[4], NULL, 10), (ino_t)strtoull(argv[5], NULL, 10));
            }}
            if (argc >= 4 && strcmp(argv[1], "--internal-verify-stage-dir") == 0) {{
                if (argc == 4 && strcmp(argv[3], "empty") == 0) {{
                    return sheng_di_internal_verify_stage_dir(argv[2], false, NULL, 0, 0);
                }}
                if (argc == 7 && strcmp(argv[3], "displaced") == 0) {{
                    return sheng_di_internal_verify_stage_dir(
                        argv[2], true, argv[4],
                        (dev_t)strtoll(argv[5], NULL, 10),
                        (ino_t)strtoull(argv[6], NULL, 10));
                }}
                return 2;
            }}
            if (argc == 4 && strcmp(argv[1], "--internal-verify-user-cleaned") == 0) {{
                return sheng_di_internal_verify_user_cleaned(argv[2], (uid_t)strtoul(argv[3], NULL, 10));
            }}
            if (argc >= 2 && strcmp(argv[1], "--status") == 0) {{
                sheng_di_status_t s;
                sheng_di_read_status(&s);
                sheng_di_print_status_text(&s);
                return s.status_exit_code;
            }}
            if (argc >= 4 && strcmp(argv[1], "--internal-verify-bundle-id") == 0) {{
                bool has_exp = false, verify_layout = false;
                dev_t edev = 0; ino_t eino = 0;
                for (int i = 4; i < argc; i++) {{
                    if (strcmp(argv[i], "--expect-dev-ino") == 0 && i + 2 < argc) {{
                        edev = (dev_t)strtoll(argv[i + 1], NULL, 10);
                        eino = (ino_t)strtoull(argv[i + 2], NULL, 10);
                        has_exp = true; i += 2;
                    }} else if (strcmp(argv[i], "--verify-layout") == 0) {{
                        verify_layout = true;
                    }} else {{
                        return 2;
                    }}
                }}
                return sheng_di_internal_verify_bundle_id(argv[2], argv[3], has_exp, edev, eino, verify_layout);
            }}
            if (argc >= 11 && strcmp(argv[1], "--internal-atomic-swap") == 0) {{
                bool has_dst = (argc == 13);
                return sheng_di_internal_atomic_swap(
                    argv[2], argv[3], argv[4], argv[5], argv[6],
                    (dev_t)strtoll(argv[7], NULL, 10), (ino_t)strtoull(argv[8], NULL, 10),
                    (dev_t)strtoll(argv[9], NULL, 10), (ino_t)strtoull(argv[10], NULL, 10),
                    has_dst,
                    has_dst ? (dev_t)strtoll(argv[11], NULL, 10) : 0,
                    has_dst ? (ino_t)strtoull(argv[12], NULL, 10) : 0);
            }}
            if (argc >= 4 && strcmp(argv[1], "--internal-quiesce-procs") == 0) {{
                bool has_exp = false;
                dev_t edev = 0; ino_t eino = 0;
                for (int i = 4; i < argc; i++) {{
                    if (strcmp(argv[i], "--expect-dev-ino") == 0 && i + 2 < argc) {{
                        edev = (dev_t)strtoll(argv[i + 1], NULL, 10);
                        eino = (ino_t)strtoull(argv[i + 2], NULL, 10);
                        has_exp = true; i += 2;
                    }} else {{
                        return 2;
                    }}
                }}
                return sheng_di_internal_quiesce_procs(argv[2], argv[3], has_exp, edev, eino);
            }}
            if (argc == 4 && strcmp(argv[1], "--internal-remove-bundle") == 0)
                return sheng_di_internal_remove_bundle(argv[2], argv[3]);
            if (argc == 2 && strcmp(argv[1], "--internal-remove-managed-bins") == 0)
                return sheng_di_internal_remove_managed_bins();
            if (argc == 2 && strcmp(argv[1], "--internal-remove-data-dir") == 0)
                return sheng_di_internal_remove_data_dir();
            if (argc == 4 && strcmp(argv[1], "--internal-clean-user-home") == 0)
                return sheng_di_internal_clean_user_home(argv[2], (uid_t)strtoul(argv[3], NULL, 10));
            if (argc == 6 && strcmp(argv[1], "--internal-check-menubar-ready") == 0)
                return sheng_di_internal_check_menubar_ready(argv[2], argv[3], argv[4], atoi(argv[5]));
            if (argc == 2 && strcmp(argv[1], "--internal-monotonic-ms") == 0) {{
                printf("%llu\\n", (unsigned long long)sheng_di_monotonic_ms());
                return 0;
            }}
            if (argc >= 4 && strcmp(argv[1], "--internal-run-bounded") == 0) {{
                return sheng_di_internal_run_bounded(strtoull(argv[2], NULL, 10), &argv[3]);
            }}
            /* R3-M11: Honor exact --as-uid <uid> <gid> contract (keyed by <uid>, cross-checking USER mapping!). */
            if (argc == 5 && strcmp(argv[1], "--internal-read-menubar-pref") == 0 && strcmp(argv[2], "--as-uid") == 0) {{
                unsigned long uid = 0, gid = 0;
                if (!parse_uid_strict(argv[3], &uid) || !parse_gid_strict(argv[4], &gid)) return 2;
                if (gid != (unsigned long)st.st_gid) return 1;
                const char *u = getenv("USER");
                char want_u[64];
                snprintf(want_u, sizeof(want_u), "user%lu", uid);
                if (!u || strcmp(u, want_u) != 0) return 1;
                char p[PATH_MAX];
                snprintf(p, sizeof(p), "{pref_state_dir}/user%lu.pref", uid);
                FILE *f = fopen(p, "r");
                if (!f) {{ puts("true"); return 0; }}
                char line[32] = {{0}};
                if (fgets(line, sizeof(line), f)) {{
                    char *nl = strchr(line, '\\n'); if (nl) *nl = '\\0';
                    puts(line);
                }} else {{
                    puts("true");
                }}
                fclose(f);
                return 0;
            }}
            if (argc == 5 && strcmp(argv[1], "--internal-check-pref-absent") == 0 && strcmp(argv[2], "--as-uid") == 0) {{
                unsigned long uid = 0, gid = 0;
                if (!parse_uid_strict(argv[3], &uid) || !parse_gid_strict(argv[4], &gid)) return 2;
                if (gid != (unsigned long)st.st_gid) return 2;
                const char *u = getenv("USER");
                char want_u[64];
                snprintf(want_u, sizeof(want_u), "user%lu", uid);
                if (!u || strcmp(u, want_u) != 0) return 2;
                char p[PATH_MAX];
                snprintf(p, sizeof(p), "{pref_state_dir}/user%lu.pref", uid);
                if (access(p, F_OK) == 0) {{
                    fprintf(stderr, "error: residual pref remains in --internal-check-pref-absent for uid=%lu\\n", uid);
                    return 1;
                }}
                return 0;
            }}
            return 2;
        }}
    """))
    subprocess.run(
        [
            "xcrun", "clang", "-std=c11", "-Wall", "-Wextra", "-Werror", "-O1", "-g",
            "-fsanitize=address,undefined", "-fno-sanitize-recover=all",
            "-DSHENG_DI_USERLAND_TEST", "-I", str(HERE),
            "-framework", "CoreFoundation", "-framework", "IOKit",
            str(HERE / "DynamicIslandCore.c"), str(src), "-o", str(exe),
        ],
        check=True, timeout=30,
    )
    return exe


def register_holder(helper: str, executable: str, directory: str, ledger: str) -> None:
    """Do not release the holder into pause() until its exact identity is on disk."""
    expected = str(Path(executable).resolve(strict=True))
    if executable != expected:
        raise ValueError("noncanonical holder executable")
    child = subprocess.Popen(
        [expected, str(Path(directory) / "menubar.lock"), str(Path(directory) / "menubar.ready")],
        stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL)
    assert child.stdout is not None and child.stdin is not None
    pid = str(child.pid)
    try:
        if read_line_bounded(child.stdout, 2.0) != "LOCKED":
            raise RuntimeError("holder startup failed")
        identity = subprocess.check_output([helper, "query", pid], text=True, timeout=2).rstrip("\n")
        sec, usec, path = identity.split("|", 2)
        if not sec.isdecimal() or not usec.isdecimal() or path != expected:
            raise RuntimeError("holder identity mismatch")
        with open(ledger, "a", encoding="utf-8") as log:
            log.write(f"{pid}|{sec}|{usec}|{expected}\n")
        child.stdin.write(b"Y")
        child.stdin.flush()
        if read_line_bounded(child.stdout, 1.0) != "REGISTERED":
            raise RuntimeError("holder acknowledgment failed")
    except BaseException:
        # EOF cancels startup even when the identity query itself failed. Only a
        # freshly verified holder may be signalled if the child has already started.
        child.stdin.close()
        try:
            child.wait(timeout=1)
        except subprocess.TimeoutExpired:
            identity = subprocess.check_output([helper, "query", pid], text=True, timeout=2).rstrip("\n")
            sec, usec, path = identity.split("|", 2)
            if path != expected:
                raise RuntimeError("refusing to signal a different executable")
            subprocess.run([helper, "kill", pid, sec, usec, expected], check=True, timeout=2)
            child.wait(timeout=2)
        raise
    finally:
        child.stdin.close()
        child.stdout.close()


def test_deploy_and_uninstall_scripts() -> None:
    deploy = HERE / "deploy-to-tablet.sh"
    text = deploy.read_text()
    locked_install = extract_heredoc(text, "LOCKED_INSTALL")
    locked_uninstall = extract_heredoc(text, "LOCKED_UNINSTALL")
    root_install = extract_heredoc(text, "ROOT_INSTALL")
    remote_status = extract_heredoc(text, "REMOTE_STATUS")

    with tempfile.TemporaryDirectory(prefix="di-deploy-", dir="/tmp") as td:
        tdir = Path(td).resolve()
        st_td = os.stat(tdir)
        uid_now, gid_now = st_td.st_uid, st_td.st_gid

        # 1. Outer CLI arg validation + m6 --status exit code propagation
        fake_bin = tdir / "cli_bin"
        fake_bin.mkdir()
        ssh_log = tdir / "ssh.log"
        (fake_bin / "ssh").write_text(f"#!/bin/sh\nprintf '%s\\n' \"$@\" >> '{ssh_log}'\nexit 0\n")
        (fake_bin / "ssh").chmod(0o755)
        env = dict(os.environ, PATH=f"{fake_bin}:{os.environ['PATH']}")

        for bad in ([], ["--host", "-oProxyCommand=evil"], ["--host", "user@bad host"],
                    ["--host", "user@ok", "--known-hosts", "-bad"], ["--host", "user@ok", "--unknown"]):
            r = subprocess.run([str(deploy), *bad], env=env, capture_output=True, text=True, timeout=10)
            assert r.returncode == 2, f"expected rc=2 for {bad}, got {r.returncode}"

        # m6: REMOTE_STATUS returns non-zero when CLI is missing or reports error (NOT masked by || true)
        rs_test = remote_status.replace("/private/var/ngpu/bin/sheng-dynamic-island", "/nonexistent/cli")
        r_st = subprocess.run(["/bin/bash", "-s"], input=rs_test, capture_output=True, text=True, timeout=10)
        assert r_st.returncode == 1, f"m6: REMOTE_STATUS masked missing CLI exit code! rc={r_st.returncode}"

        # R5-B3: Extract ACTUAL outer install & uninstall remote-stage validation + EXIT cleanup traps!
        # Rejected remote path (/__mock__/unrelated) AND non-zero SSH exit with partial valid stdout MUST NEVER
        # reach `ssh ... rm -rf -- <path>`; valid rc=0 positive control MUST clean its own validated path!
        m_inst_val = re.search(r"(is_valid_remote_install_stage\(\) \{.*?\n[ \t]*\})", text, re.S)
        m_inst_cln = re.search(r"(cleanup_local_and_remote\(\) \{.*?\n[ \t]*\})", text, re.S)
        m_inst_cap = re.search(
            r'(RAW_REMOTE_STAGE="".*?REMOTE_STAGE="\$RAW_REMOTE_STAGE")', text, re.S
        )
        m_un_val = re.search(r"(is_valid_remote_uninst_stage\(\) \{.*?\n[ \t]*\})", text, re.S)
        m_un_cln = re.search(r"(cleanup_uninst_remote_stage\(\) \{.*?\n[ \t]*\})", text, re.S)
        m_un_cap = re.search(
            r'(RAW_HELPER_STAGE="".*?HELPER_STAGE="\$RAW_HELPER_STAGE")', text, re.S
        )
        assert m_inst_val and m_inst_cln and m_inst_cap and m_un_val and m_un_cln and m_un_cap, \
            "R5-B3: missing extracted remote stage validation/trap blocks in deploy-to-tablet.sh"
        for mode_lbl, vfn, cfn, capblk, good_path in [
            ("install", m_inst_val.group(1), m_inst_cln.group(1), m_inst_cap.group(1), "/private/tmp/sheng-di-install.AbCd12"),
            ("uninstall", m_un_val.group(1), m_un_cln.group(1), m_un_cap.group(1), "/private/tmp/sheng-di-uninst.XyZw89"),
        ]:
            for cname, ssh_out, ssh_rc, exp_rc, exp_rm in [
                ("bad_path_rc0", "/__mock__/unrelated", 0, 1, False),
                ("valid_path_rc255", good_path, 255, 1, False),
                ("valid_path_rc0", good_path, 0, 0, True),
            ]:
                rm_log = tdir / f"r5_b3_{mode_lbl}_{cname}.log"
                loc_stg = tdir / f"r5_b3_loc_{mode_lbl}_{cname}"
                loc_stg.mkdir()
                probe_b3 = textwrap.dedent(f"""\
                    set -euo pipefail
                    HOST="mock@host"
                    SSH_ARGS=(-o BatchMode=yes)
                    LOCAL_STAGE="{loc_stg}"
                    REMOTE_STAGE=""
                    HELPER_STAGE=""
                    ssh() {{
                        case "$*" in
                            *"mktemp -d"*) printf '%s\\n' "{ssh_out}"; return {ssh_rc} ;;
                            *"rm -rf"*) printf 'SSH_RM:%s\\n' "$*" >> "{rm_log}"; return 0 ;;
                            *) return 0 ;;
                        esac
                    }}
                    {vfn}
                    {cfn}
                    trap {'cleanup_local_and_remote' if mode_lbl == 'install' else 'cleanup_uninst_remote_stage'} EXIT
                    {capblk}
                """)
                r_b3 = subprocess.run(["/bin/bash", "-c", probe_b3], capture_output=True, text=True, timeout=10)
                assert r_b3.returncode == exp_rc, f"R5-B3 {mode_lbl}/{cname}: rc={r_b3.returncode} err={r_b3.stderr!r}"
                logged = rm_log.read_text() if rm_log.exists() else ""
                if exp_rm:
                    assert f"rm -rf -- {good_path}" in logged, f"R5-B3 {mode_lbl}/{cname} positive control didn't clean: {logged!r}"
                else:
                    assert logged == "", f"R5-B3 {mode_lbl}/{cname} sent remote rm -rf on rejected stage: {logged!r}"
        print("PASS R5-B3 rejected & non-zero remote staging responses never trigger remote rm -rf (install + uninstall)")

        # 2. B1: Real macOS /Applications validator under Bash 3.2 (accepts 0:80:775 & 0:0:755, rejects 0:80:777 & symlink)
        m_appfn = re.search(r"(check_safe_applications_dir\(\) \{.*?\n\})", locked_install, re.S)
        assert m_appfn
        assert subprocess.run(["/bin/bash", "-c", m_appfn.group(1) + "\ncheck_safe_applications_dir /Applications"],
                              capture_output=True, text=True).returncode == 0
        # Synthetic stat checks: 0:80:775 OK, 0:0:755 OK, 0:80:777 FAIL, 501:80:775 FAIL
        app_probe_dir = tdir / "app_probe"
        app_probe_dir.mkdir()
        for owner, group, mode, expect_rc in [
            ("0", "80", "775", 0), ("0", "0", "755", 0), ("0", "80", "777", 1), ("501", "80", "775", 1)
        ]:
            script_b1 = (
                f"stat() {{ case \"$1\" in -f%u) echo {owner};; -f%g) echo {group};; -f%Lp) echo {mode};; esac; }}\n"
                + m_appfn.group(1)
                + f"\ncheck_safe_applications_dir '{app_probe_dir}'\n"
            )
            r_b1 = subprocess.run(["/bin/bash", "-c", script_b1], capture_output=True, text=True)
            assert r_b1.returncode == expect_rc, f"B1 failed for {owner}:{group}:{mode}: got {r_b1.returncode}"
        print("PASS B1 check_safe_applications_dir (real /Applications + 0:80:775/0:0:755/0:80:777 matrix)")

        # 3. M6: system/* MUST reject 112 in BOTH query_loaded AND bootout_and_confirm_absent (BOTH copies!)
        for label, src_doc in (("LOCKED_INSTALL", locked_install), ("LOCKED_UNINSTALL", locked_uninstall)):
            m_ql = re.search(r"(query_loaded\(\) \{.*?\n\})", src_doc, re.S)
            m_bo = re.search(r"(bootout_and_confirm_absent\(\) \{.*?\n\})", src_doc, re.S)
            assert m_ql and m_bo, f"missing helpers in {label}"
            m6_body = (
                'monotonic_now_ms() { echo 1000; }\n'
                'run_launchctl_bounded() { shift; echo "Could not find domain for user gui"; return 112; }\n'
                + m_ql.group(1) + "\n" + m_bo.group(1)
                + '\nset +e\n'
                + 'query_loaded "system/org.unixnu.dynamic-islandd"; rc_qs=$?\n'
                + 'query_loaded "gui/502/org.unixnu.dynamic-island-menubar"; rc_qg=$?\n'
                + 'bootout_and_confirm_absent "system/org.unixnu.dynamic-islandd"; rc_bs=$?\n'
                + 'bootout_and_confirm_absent "gui/502/org.unixnu.dynamic-island-menubar"; rc_bg=$?\n'
                + 'printf "qs=%d qg=%d bs=%d bg=%d\\n" "$rc_qs" "$rc_qg" "$rc_bs" "$rc_bg"\n'
            )
            r_m6 = subprocess.run(["/bin/bash", "-c", m6_body], capture_output=True, text=True)
            assert r_m6.stdout.strip() == "qs=2 qg=112 bs=1 bg=0", f"M6 failed in {label}: {r_m6.stdout} {r_m6.stderr}"
        print("PASS M6 system/* rejects 112 while gui/* accepts 112 in query_loaded & bootout (install + uninstall)")

        # 3b. R2 M2: Bash 3.2 user enumeration failure propagation for stat/who/dscl in BOTH copies!
        for label, src_doc in (("LOCKED_INSTALL", locked_install), ("LOCKED_UNINSTALL", locked_uninstall)):
            m_vu = re.search(r"(validate_uid\(\) \{.*?\n\})", src_doc, re.S)
            m_cu = re.search(r"(collect_candidate_uids\(\) \{.*?\n\})", src_doc, re.S)
            assert m_vu and m_cu
            for fail_cmd in ("stat", "who", "dscl"):
                stubs = {
                    "stat": "stat() { echo 501; }",
                    "who": "who() { echo 'user501 console Jan 1 00:00'; }",
                    "id": "id() { echo 501; }",
                    "dscl": "dscl() { echo 'user502 502'; }",
                }
                stubs[fail_cmd] = f"{fail_cmd}() {{ return 1; }}"
                m2_body = "\n".join(stubs.values()) + "\n" + m_vu.group(1) + "\n" + m_cu.group(1) + "\ncollect_candidate_uids\n"
                r_m2 = subprocess.run(["/bin/bash", "-c", m2_body], capture_output=True, text=True)
                assert r_m2.returncode != 0, f"R2 M2: {label} collect_candidate_uids ignored {fail_cmd} failure! out={r_m2.stdout!r}"
        print("PASS R2 M2 Bash 3.2 collect_candidate_uids propagates stat/who/dscl failures in install & uninstall")

        # 3c. R2 M3 + R3-M5: Structured dscl -plist home parsing in BOTH copies (spaced, external,
        # missing key, failed dscl, AND reject integer 501, Boolean true, trailing/embedded newlines, non-canonical paths)!
        for label, src_doc in (("LOCKED_INSTALL", locked_install), ("LOCKED_UNINSTALL", locked_uninstall)):
            m_rh = re.search(r"(read_user_home_dir\(\) \{.*?\n\})", src_doc, re.S)
            assert m_rh
            for case_name, dscl_stub, expect_rc, expect_out in [
                ("spaced",
                 'dscl() { cat <<EOF\n<?xml version="1.0" encoding="UTF-8"?><plist version="1.0"><dict>'
                 '<key>dsAttrTypeStandard:NFSHomeDirectory</key><array><string>/Users/Demo User</string></array>'
                 '</dict></plist>\nEOF\n}', 0, "/Users/Demo User"),
                ("external",
                 'dscl() { cat <<EOF\n<?xml version="1.0" encoding="UTF-8"?><plist version="1.0"><dict>'
                 '<key>dsAttrTypeStandard:NFSHomeDirectory</key><array><string>/Volumes/Ext Home/u503</string></array>'
                 '</dict></plist>\nEOF\n}', 0, "/Volumes/Ext Home/u503"),
                ("missing_key",
                 'dscl() { cat <<EOF\n<?xml version="1.0" encoding="UTF-8"?><plist version="1.0"><dict></dict></plist>\nEOF\n}', 1, ""),
                ("dscl_fail", 'dscl() { return 56; }', 1, ""),
                ("int_501",
                 'dscl() { cat <<EOF\n<?xml version="1.0" encoding="UTF-8"?><plist version="1.0"><dict>'
                 '<key>dsAttrTypeStandard:NFSHomeDirectory</key><array><integer>501</integer></array>'
                 '</dict></plist>\nEOF\n}', 1, ""),
                ("bool_true",
                 'dscl() { cat <<EOF\n<?xml version="1.0" encoding="UTF-8"?><plist version="1.0"><dict>'
                 '<key>dsAttrTypeStandard:NFSHomeDirectory</key><array><true/></array>'
                 '</dict></plist>\nEOF\n}', 1, ""),
                ("trailing_newline",
                 'dscl() { cat <<EOF\n<?xml version="1.0" encoding="UTF-8"?><plist version="1.0"><dict>'
                 '<key>dsAttrTypeStandard:NFSHomeDirectory</key><array><string>/Users/Demo\n</string></array>'
                 '</dict></plist>\nEOF\n}', 1, ""),
                ("embedded_newline",
                 'dscl() { cat <<EOF\n<?xml version="1.0" encoding="UTF-8"?><plist version="1.0"><dict>'
                 '<key>dsAttrTypeStandard:NFSHomeDirectory</key><array><string>/Users/a\nb</string></array>'
                 '</dict></plist>\nEOF\n}', 1, ""),
                ("trailing_slash",
                 'dscl() { cat <<EOF\n<?xml version="1.0" encoding="UTF-8"?><plist version="1.0"><dict>'
                 '<key>dsAttrTypeStandard:NFSHomeDirectory</key><array><string>/Users/alice/</string></array>'
                 '</dict></plist>\nEOF\n}', 1, ""),
                ("dotdot_path",
                 'dscl() { cat <<EOF\n<?xml version="1.0" encoding="UTF-8"?><plist version="1.0"><dict>'
                 '<key>dsAttrTypeStandard:NFSHomeDirectory</key><array><string>/Users/../etc</string></array>'
                 '</dict></plist>\nEOF\n}', 1, ""),
            ]:
                r_rh = subprocess.run(["/bin/bash", "-c", dscl_stub + "\n" + m_rh.group(1) + "\nread_user_home_dir demo\n"],
                                      capture_output=True, text=True)
                assert r_rh.returncode == expect_rc, f"R3-M5 {label}/{case_name}: rc={r_rh.returncode} out={r_rh.stdout!r} err={r_rh.stderr}"
                if expect_rc == 0:
                    assert r_rh.stdout == expect_out, f"R3-M5 {label}/{case_name}: got {r_rh.stdout!r}"
        print("PASS R3-M5 structured dscl -plist home extraction (rejects int/bool/newlines/non-canonical in both scripts)")

        # 3c2. R3-M2: Conditional check_safe_dir MUST fail when mode stat fails; write_maintenance_sentinel MUST NOT overwrite!
        m_csd = re.search(r"(check_safe_dir\(\) \{.*?\n\})", locked_install, re.S)
        m_ves = re.search(r"(verify_exact_stat\(\) \{.*?\n\})", locked_install, re.S)
        m_wms = re.search(r"(write_maintenance_sentinel\(\) \{.*?\n\})", locked_install, re.S)
        assert m_csd and m_ves and m_wms
        csd_probe = (
            'set -e\n'
            'stat() { case "$1" in -f%u) echo 0;; -f%g) echo 0;; -f%Lp) return 1;; esac; }\n'
            + m_csd.group(1)
            + f'\nif check_safe_dir "{app_probe_dir}"; then echo BAD_PASS; exit 9; else echo MODE_FAIL_CAUGHT; fi\n'
        )
        r_csd = subprocess.run(["/bin/bash", "-c", csd_probe], capture_output=True, text=True)
        assert r_csd.returncode == 0 and "MODE_FAIL_CAUGHT" in r_csd.stdout, f"R3-M2 mode stat failure passed! {r_csd.stdout} {r_csd.stderr}"

        wms_dir = tdir / "wms_probe"
        (wms_dir / "unixnu/dynamic-island").mkdir(parents=True)
        wms_maint = wms_dir / "unixnu/dynamic-island/.maintenance"
        wms_maint.write_text("KEEP_CONTENT")
        wms_maint.chmod(0o644)
        wms_probe = (
            'set -e\n'
            f'DATA_HIERARCHY_TRUSTED=1; HAD_PREEXISTING_MAINT=1; MAINTENANCE_OWNED_BY_US=0\n'
            f'UNIXNU_DIR="{wms_dir}/unixnu"; DATA_DIR="{wms_dir}/unixnu/dynamic-island"; MAINT_FILE="{wms_maint}"\n'
            'install() { echo "INSTALL_CALLED_OVER_EXISTING" >&2; return 99; }\n'
            + patch_locked_script_for_sandbox(m_csd.group(1) + "\n" + m_ves.group(1) + "\n" + m_wms.group(1), wms_dir, uid_now, gid_now)
            + '\nwrite_maintenance_sentinel\necho "WMS_OK:$MAINTENANCE_OWNED_BY_US"\n'
        )
        r_wms = subprocess.run(["/bin/bash", "-c", wms_probe], capture_output=True, text=True)
        assert r_wms.returncode == 0 and "WMS_OK:0" in r_wms.stdout and wms_maint.read_text() == "KEEP_CONTENT", \
            f"R3-M2 write_maintenance_sentinel overwrote existing marker! {r_wms.stdout} {r_wms.stderr}"
        print("PASS R3-M2 check_safe_dir rejects mode-stat failure & write_maintenance_sentinel validates existing marker in place")

        # 3d. R2 M10 + R3-M9 + R3-M12: BOTH install and uninstall bootout_and_confirm_absent:
        # (a) clamp sleep to 0.002 when 2ms remain (never sleep 0.1!), (b) stalled launchctl finishes <= 3.5s!
        m10_root = tdir / "m10_deadline"
        m10_root.mkdir()
        helper_m10 = build_sandbox_helper(tdir, m10_root, m10_root, "helper_m10")
        stall_lc = m10_root / "stall_launchctl"
        stall_lc.write_text("#!/bin/sh\nif [ \"$1\" = print ]; then echo loaded; exit 0; fi\nsleep 10\n")
        stall_lc.chmod(0o755)
        for label, src_doc in (("LOCKED_UNINSTALL", locked_uninstall), ("LOCKED_INSTALL", locked_install)):
            m_slp = re.search(r"(sleep_ms_clamped\(\) \{.*?\n\})", src_doc, re.S)
            m_ql = re.search(r"(query_loaded\(\) \{.*?\n\})", src_doc, re.S)
            m_bo = re.search(r"(bootout_and_confirm_absent\(\) \{.*?\n\})", src_doc, re.S)
            assert m_slp and m_ql and m_bo, f"missing bootout helpers in {label}"
            # Clamped-sleep probe: 2ms remaining -> MUST call sleep 0.002, NEVER 0.1!
            clk_file = m10_root / f"clk_{label}"
            clk_file.write_text("0\n")
            clamp_script = (
                f'CLK_FILE="{clk_file}"\n'
                'monotonic_now_ms() {\n'
                '  local s; s=$(cat "$CLK_FILE"); s=$((s+1)); printf "%d\\n" "$s" > "$CLK_FILE"\n'
                '  case "$s" in 1) echo 1000;; 2|3|4) echo 1100;; 5) echo 3998;; *) echo 4001;; esac\n'
                '}\n'
                'run_launchctl_bounded() { shift; if [ "$1" = print ]; then echo loaded; return 0; fi; return 0; }\n'
                'sleep() { echo "SLEEP_ARG:$1"; }\n'
                + m_slp.group(1) + "\n" + m_ql.group(1) + "\n" + m_bo.group(1)
                + '\nbootout_and_confirm_absent "system/org.unixnu.dynamic-islandd" || true\n'
            )
            r_cl = subprocess.run(["/bin/bash", "-c", clamp_script], capture_output=True, text=True, timeout=5)
            assert "SLEEP_ARG:0.002" in r_cl.stdout and "SLEEP_ARG:0.1" not in r_cl.stdout, \
                f"R3-M9 {label} sleep not clamped to remaining 2ms: {r_cl.stdout!r}"
            assert "did not confirm absent within 3s" in r_cl.stderr, \
                f"R4-M12 {label} expected timeout diagnostic on persistent loaded service: {r_cl.stderr!r}"

            # Live stalled launchctl deadline probes (tightened <= 3.5s!) covering BOTH:
            # (1) stalled bootout (rc=124 diagnostic) AND (2) stalled print convergence ("did not confirm absent within 3s")!
            m_mono = re.search(r"(monotonic_now_ms\(\) \{.*?\n\})", src_doc, re.S)
            m_run = re.search(r"(run_launchctl_bounded\(\) \{.*?\n\})", src_doc, re.S)
            assert m_mono and m_run
            prefix = (f'UNINST_HELPER="{helper_m10}"\n' if label == "LOCKED_UNINSTALL"
                      else f'helper_bin_for_ops() {{ printf "%s" "{helper_m10}"; }}\n')
            m10_script_bo = (
                prefix + f'LAUNCHCTL_BIN="{stall_lc}"\n'
                + m_mono.group(1) + "\n" + m_slp.group(1) + "\n" + m_run.group(1) + "\n" + m_ql.group(1) + "\n" + m_bo.group(1)
                + '\nbootout_and_confirm_absent "system/org.unixnu.dynamic-islandd"\n'
            )
            t_m10_0 = time.monotonic()
            r_m10 = subprocess.run(["/bin/bash", "-c", m10_script_bo], capture_output=True, text=True, timeout=10)
            dt_m10 = time.monotonic() - t_m10_0
            assert r_m10.returncode == 1 and dt_m10 <= 3.5 and "launchctl bootout system/org.unixnu.dynamic-islandd failed (rc=124)" in r_m10.stderr, \
                f"R3-M9/R4-M12 {label} stalled bootout mismatch: rc={r_m10.returncode} dt={dt_m10:.2f}s err={r_m10.stderr!r}"

            stall_print_lc = m10_root / f"stall_print_lc_{label}"
            stall_print_lc.write_text('#!/bin/sh\nif [ "$1" = "bootout" ]; then exit 0; fi\nexec /bin/sleep 10\n')
            stall_print_lc.chmod(0o755)
            m10_script_pr = (
                prefix + f'LAUNCHCTL_BIN="{stall_print_lc}"\n'
                + m_mono.group(1) + "\n" + m_slp.group(1) + "\n" + m_run.group(1) + "\n" + m_ql.group(1) + "\n" + m_bo.group(1)
                + '\nbootout_and_confirm_absent "system/org.unixnu.dynamic-islandd"\n'
            )
            t_m10_1 = time.monotonic()
            r_m10_pr = subprocess.run(["/bin/bash", "-c", m10_script_pr], capture_output=True, text=True, timeout=10)
            dt_m10_1 = time.monotonic() - t_m10_1
            assert r_m10_pr.returncode == 1 and dt_m10_1 <= 3.5 and "indeterminate launchctl print for system/org.unixnu.dynamic-islandd (rc=124)" in r_m10_pr.stderr, \
                f"R3-M9/R4-M12 {label} stalled print mismatch: rc={r_m10_pr.returncode} dt={dt_m10_1:.2f}s err={r_m10_pr.stderr!r}"
        print("PASS R3-M9 + R4-M12 bootout_and_confirm_absent (install + uninstall): clamped 2ms sleep, stalled bootout (rc=124) & stalled print (3s)")

        # The actual native verifier is exercised below with a truncated shell listing.
        m_vbtp = re.search(r"(verify_bundle_tree_perms\(\) \{.*?\n\})", locked_install, re.S)
        assert m_vbtp and "--internal-verify-bundle-perms" in m_vbtp.group(1)
        assert 'verify_bundle_tree_perms "$APP_STAGE_DIR"' in locked_install
        assert 'verify_bundle_tree_perms "$APPS_DIR"' in locked_install

        # 4. M13: Exercise ACTUAL ROOT_INSTALL outer umask 077 -> /usr/bin/lockf -> LOCKED_INSTALL umask 022!
        root_u = tdir / "umask_root"
        (root_u / "private/var/db").mkdir(parents=True)
        outer_prefix = root_install[:root_install.index("<<'LOCKED_INSTALL'")]
        outer_patched = patch_locked_script_for_sandbox(outer_prefix, root_u, uid_now, gid_now)
        probe_file = root_u / "umask_result.txt"
        umask_stmt = "\numask 022\n"
        locked_head = locked_install[:locked_install.index(umask_stmt) + len(umask_stmt)]
        locked_head = patch_locked_script_for_sandbox(locked_head, root_u, uid_now, gid_now)
        full_umask_script = (
            outer_patched + "<<'LOCKED_INSTALL'\n" + locked_head + "\n"
            f"printf 'lock=%s umask=%s\\n' \"$(stat -f '%Lp' \"$DEPLOY_LOCK\")\" \"$(umask)\" > '{probe_file}'\n"
            "LOCKED_INSTALL\n"
        )
        r_um = subprocess.run(
            ["/bin/bash", "-s", "--", "stg", "a", "b", "c", "d", "e", "f"],
            input=full_umask_script, capture_output=True, text=True, timeout=10,
        )
        assert r_um.returncode == 0, f"ROOT_INSTALL umask 077->022 failed: {r_um.stderr}"
        assert probe_file.read_text().strip() == "lock=600 umask=0022", probe_file.read_text()
        print("PASS M13 real ROOT_INSTALL umask 077 -> lockf 0600 -> LOCKED_INSTALL umask 022")

        # 5. R2 m4/m5 + R3-M10 + R4-M12: Extract ACTUAL build.sh find + grep hygiene blocks & verify scan-failure gates!
        build_text = (HERE / "build.sh").read_text()
        re_lines = [ln for ln in build_text.splitlines() if ln.startswith(("FORBIDDEN_RE=", "FORBIDDEN_ICASE_RE=", "SYM_FORBIDDEN_RE="))]
        assert len(re_lines) == 3, f"expected 3 regex defs in build.sh, got {re_lines}"
        m_ag = re.search(r"(assert_grep_no_match\(\) \{.*?\n\})", build_text, re.S)
        m_kf = re.search(r'(KEY_FOUND=""\nKEY_FOUND=\$\(find .*?\nfi)', build_text, re.S)
        m_sf = re.search(r'(SYM_FOUND=""\nSYM_FOUND=\$\(find .*?\nfi)', build_text, re.S)
        assert m_ag and m_kf and m_sf, "missing actual build.sh find/grep gate blocks"
        re_defs = "\n".join(re_lines)
        m11_dir = tdir / "build-hygiene"
        m11_dir.mkdir()
        m45_script = f"""set -euo pipefail
{re_defs}
{m_ag.group(1)}
NM_OUT=$(python3 -c 'print("000000 T _g_test_ops"); print("\\n".join("000000 T _ok_%d" % i for i in range(5000)))')
printf '%s\\n' "$NM_OUT" | grep -E "$SYM_FORBIDDEN_RE" >/dev/null
for m in "SHENG_DI_USERLAND_TEST" "SHENG_DI_DAEMON_IDLE_MS" "unique_chip_id=0x1" "PRIVATE KEY"; do
    printf '%s\\n' "$m" | LC_ALL=C grep -aE "$FORBIDDEN_RE" >/dev/null
done
for m in "co-authored-by: someone" "Co-Authored-By: Someone" "generated with claude"; do
    printf '%s\\n' "$m" | LC_ALL=C grep -aEi "$FORBIDDEN_ICASE_RE" >/dev/null
done
# R3-M10: assert_grep_no_match MUST fail on rc=0 (match) AND rc=2 (grep error), pass ONLY on rc=1 (no match)!
if ( assert_grep_no_match "err_test" /bin/sh -c 'exit 2' ) 2>/dev/null; then exit 94; fi
if ( assert_grep_no_match "match_test" /bin/sh -c 'exit 0' ) 2>/dev/null; then exit 95; fi
assert_grep_no_match "clean_test" /bin/sh -c 'exit 1'
# R4-M12: Execute ACTUAL extracted KEY_FOUND and SYM_FOUND blocks from build.sh!
OUTER_APP="{m11_dir}"
# Clean control succeeds
( {m_kf.group(1)} )
( {m_sf.group(1)} )
# Failing find (rc=1) aborts BOTH extracted production blocks!
if ( find() {{ return 1; }}; {m_kf.group(1)} ) 2>/dev/null; then exit 96; fi
if ( find() {{ return 1; }}; {m_sf.group(1)} ) 2>/dev/null; then exit 97; fi
echo "BUILD_HYGIENE_OK"
"""
        r_m45 = subprocess.run(["/bin/bash", "-c", m45_script], capture_output=True, text=True, timeout=10)
        assert r_m45.returncode == 0 and r_m45.stdout.strip() == "BUILD_HYGIENE_OK", f"m4/m5/R3-M10 failed: {r_m45.stdout} {r_m45.stderr}"
        print("PASS R2 m4/m5 + R3-M10 + R4-M12 actual extracted build.sh regexes & find/grep scan-failure gates")

        # Helper to build sandbox + mock commands with per-user HOME/USER env preservation & real readiness process!
        holder_src = tdir / "mb_holder.c"
        holder_src.write_text(textwrap.dedent("""\
            #include <fcntl.h>
            #include <signal.h>
            #include <stdio.h>
            #include <sys/file.h>
            #include <sys/stat.h>
            #include <unistd.h>
            int main(int argc, char **argv) {
                alarm(6);
                int lfd = open(argv[1], O_RDWR | O_CREAT | O_NOFOLLOW, 0600);
                if (lfd < 0 || flock(lfd, LOCK_EX | LOCK_NB) != 0) return 2;
                puts("LOCKED");
                fflush(stdout);
                if (getchar() != 'Y') return 3;
                int ready = open(argv[2], O_WRONLY | O_CREAT | O_TRUNC | O_NOFOLLOW, 0600);
                if (ready < 0 || fchmod(ready, 0600) != 0) return 4;
                if (dprintf(ready, "pid=%d\\n", (int)getpid()) <= 0 || close(ready) != 0) return 5;
                puts("REGISTERED");
                if (fflush(stdout)) return 6;
                alarm(0);
                for (;;) pause();
            }
        """))

        # R5-M9: Exact process identity helper using proc_pidinfo(PROC_PIDTBSDINFO) + proc_pidpath
        # (microsecond start time + exact executable path equality — NEVER ps prefix matching!).
        holder_id_src = tdir / "holder_id_helper.c"
        holder_id_bin = tdir / "holder_id_helper"
        holder_id_src.write_text(textwrap.dedent("""\
            #include <errno.h>
            #include <libproc.h>
            #include <limits.h>
            #include <signal.h>
            #include <stdio.h>
            #include <stdlib.h>
            #include <string.h>
            #include <sys/proc_info.h>
            static int query_pid(pid_t pid, unsigned long long *sec, unsigned long long *usec, char *path, size_t cap) {
                if (pid <= 0) return -1;
                struct proc_bsdinfo bi;
                if (proc_pidinfo(pid, PROC_PIDTBSDINFO, 0, &bi, (int)sizeof(bi)) != (int)sizeof(bi)) return -1;
                int plen = proc_pidpath(pid, path, (uint32_t)cap);
                if (plen <= 0 || (size_t)plen >= cap) return -1;
                path[plen] = '\\0';
                *sec = (unsigned long long)bi.pbi_start_tvsec;
                *usec = (unsigned long long)bi.pbi_start_tvusec;
                return 0;
            }
            int main(int argc, char **argv) {
                if (argc == 3 && strcmp(argv[1], "query") == 0) {
                    char *end = NULL;
                    long p = strtol(argv[2], &end, 10);
                    if (!end || *end != '\\0' || p <= 0 || p > INT_MAX) return 2;
                    unsigned long long sec = 0, usec = 0;
                    char path[PROC_PIDPATHINFO_MAXSIZE];
                    if (query_pid((pid_t)p, &sec, &usec, path, sizeof(path)) != 0) return 1;
                    printf("%llu|%llu|%s\\n", sec, usec, path);
                    return 0;
                }
                if (argc == 6 && strcmp(argv[1], "kill") == 0) {
                    char *end = NULL;
                    long p = strtol(argv[2], &end, 10);
                    if (!end || *end != '\\0' || p <= 0 || p > INT_MAX) return 2;
                    unsigned long long want_sec = strtoull(argv[3], &end, 10);
                    if (!end || *end != '\\0') return 2;
                    unsigned long long want_usec = strtoull(argv[4], &end, 10);
                    if (!end || *end != '\\0') return 2;
                    const char *want_path = argv[5];
                    unsigned long long cur_sec = 0, cur_usec = 0;
                    char cur_path[PROC_PIDPATHINFO_MAXSIZE];
                    if (query_pid((pid_t)p, &cur_sec, &cur_usec, cur_path, sizeof(cur_path)) != 0) {
                        return kill((pid_t)p, 0) < 0 && errno == ESRCH ? 0 : 1;
                    }
                    if (cur_sec != want_sec || cur_usec != want_usec || strcmp(cur_path, want_path) != 0) return 3;
                    return (kill((pid_t)p, SIGKILL) == 0 || errno == ESRCH) ? 0 : 1;
                }
                return 2;
            }
        """))
        subprocess.run(
            ["xcrun", "clang", "-std=c11", "-Wall", "-Wextra", "-Werror", "-O1", str(holder_id_src), "-o", str(holder_id_bin)],
            check=True, timeout=15,
        )
        # R5-M9 self-test: prove <exec>.backup sharing the exact prefix + PID + microsecond start time is NEVER killed!
        m9_base = tdir / "r5_m9_exec"
        m9_backup = Path(str(m9_base) + ".backup")
        m9_sleep_src = tdir / "r5_m9_sleep.c"
        m9_sleep_src.write_text("#include <stdio.h>\n#include <unistd.h>\nint main(void){puts(\"UP\");fflush(stdout);for(;;)pause();}\n")
        subprocess.run(["xcrun", "clang", "-O1", str(m9_sleep_src), "-o", str(m9_backup)], check=True, timeout=15)
        m9_proc = subprocess.Popen([str(m9_backup)], stdout=subprocess.PIPE, text=True)
        try:
            assert read_line_bounded(m9_proc.stdout, 5.0) == "UP"
            q_out = subprocess.check_output([str(holder_id_bin), "query", str(m9_proc.pid)], text=True).strip()
            q_sec, q_usec, q_path = q_out.split("|", 2)
            assert q_path == str(m9_backup.resolve())
            r_pfx = subprocess.run(
                [str(holder_id_bin), "kill", str(m9_proc.pid), q_sec, q_usec, str(m9_base.resolve())],
                capture_output=True, text=True, timeout=5,
            )
            assert r_pfx.returncode == 3 and m9_proc.poll() is None, \
                f"R5-M9: prefix path {m9_base} matched {m9_backup}! rc={r_pfx.returncode}"
            r_exact = subprocess.run(
                [str(holder_id_bin), "kill", str(m9_proc.pid), q_sec, q_usec, q_path],
                capture_output=True, text=True, timeout=5,
            )
            assert r_exact.returncode == 0
            m9_proc.wait(timeout=5)
        finally:
            if m9_proc.poll() is None:
                m9_proc.kill()
                m9_proc.wait()
        print("PASS R5-M9 holder cleanup enforces exact proc_pidpath + microsecond start time (rejects .backup prefix)")

        # A failed query, mismatched executable or timeout must cancel the real
        # child's handshake before it can publish ready or enter pause().
        startup = tdir / "holder-startup"
        startup.mkdir()
        startup_bin = startup / "holder"
        subprocess.run(["xcrun", "clang", "-O1", str(holder_src), "-o", str(startup_bin)],
                       check=True, timeout=15)
        fake_query = startup / "query"
        for command, expected_error in (
            ("exit 1", subprocess.CalledProcessError),
            ("echo '1|2|/wrong/holder'", RuntimeError),
            ("exec /bin/sleep 5", subprocess.TimeoutExpired),
        ):
            fake_query.write_text("#!/bin/sh\n" + command + "\n")
            fake_query.chmod(0o700)
            try:
                register_holder(str(fake_query), str(startup_bin), str(startup), str(startup / "ledger"))
            except expected_error:
                pass
            else:
                raise AssertionError("invalid holder registration accepted")
            assert not (startup / "ledger").exists() and not (startup / "menubar.ready").exists()
            with (startup / "menubar.lock").open("rb") as lock:
                fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)

        def make_sandbox(name: str, extra_homes: Optional[list[str]] = None):
            root = tdir / name
            for sub in (
                "private/var/db/unixnu/dynamic-island/sock",
                "private/var/ngpu/bin",
                "Library/LaunchDaemons",
                "Library/LaunchAgents",
                "Applications",
                "Users/user501/Library/Preferences",
                "Users/user501/Library/Application Support/org.unixnu.dynamic-island",
                "Users/user502/Library/Preferences",
                "Users/user502/Library/Application Support/org.unixnu.dynamic-island",
                "Users/user503/Library/Preferences",
                "Users/user503/Library/Application Support/org.unixnu.dynamic-island",
                "prefs",
                "stage",
            ):
                (root / sub).mkdir(parents=True, exist_ok=True)
            for eh in (extra_homes or []):
                (root / eh / "Library/Preferences").mkdir(parents=True, exist_ok=True)
                (root / eh / "Library/Application Support/org.unixnu.dynamic-island").mkdir(parents=True, exist_ok=True)
            (root / "Applications").chmod(0o775) # realistic macOS template mode!
            lockf = root / "private/var/db/.sheng-dynamic-island-deploy.lock"
            lockf.write_text("")
            lockf.chmod(0o600)
            rt_lock = root / "private/var/db/unixnu/dynamic-island/lock"
            rt_lock.write_text("")
            rt_lock.chmod(0o600)
            return root

        def install_mock_cmds(mdir: Path, root: Path, lc_state_file: Path, lc_log: Path,
                              user_rows: list[tuple[str, str, str]], extra_lc_hook: str = "",
                              spawn_ready_on_kickstart: bool = False):
            mdir.mkdir(parents=True, exist_ok=True)
            pids_file = root / "spawned_holders.pids"

            # Optional real holder launcher on kickstart -k so REAL --internal-check-menubar-ready verifies it!
            # Honors prefs/user<uid>.pref == "false" matching real MenuBarAgentMain.swift exit-0 behavior.
            ks_spawn = ""
            if spawn_ready_on_kickstart:
                ks_spawn = textwrap.dedent(f"""\
                    tgt="${{2:-$1}}"
                    uid_k="${{tgt#gui/}}"; uid_k="${{uid_k%%/*}}"
                    h_home="{root}/Users/user${{uid_k}}"
                    h_pref="{root}/prefs/user${{uid_k}}.pref"
                    h_exec="{root}/Applications/Dynamic Island.app/Contents/Helpers/DynamicIslandMenuBar.app/Contents/MacOS/DynamicIslandMenuBar"
                    pref_val="true"
                    if [ -f "$h_pref" ]; then pref_val="$(cat "$h_pref")"; fi
                    if [ "$pref_val" != "false" ] && [ -x "$h_exec" ] && [ -d "$h_home" ]; then
                      mkdir -p "$h_home/Library/Application Support/org.unixnu.dynamic-island"
                      "{sys.executable}" -B -c 'import runpy, sys; runpy.run_path(sys.argv[1])["register_holder"](*sys.argv[2:])' \\
                        "{Path(__file__).resolve()}" "{holder_id_bin}" "$h_exec" \\
                        "$h_home/Library/Application Support/org.unixnu.dynamic-island" "{pids_file}" || {{
                          echo "holder registration failed" > "{pids_file}.failed"
                          exit 98
                      }}
                    fi
                """)

            lc_head = textwrap.dedent(f"""\
                #!/bin/bash
                set -euo pipefail
                STATE="{lc_state_file}"
                LOG="{lc_log}"
                printf 'LC:%s\\n' "$*" >> "$LOG"
            """)
            lc_mid = textwrap.dedent("""\
                cmd="$1"; shift
                case "$cmd" in
                  print)
                    tgt="$1"
                    if grep -Fxq "$tgt" "$STATE" 2>/dev/null; then echo "loaded $tgt"; exit 0; fi
                    if grep -Fxq "NODOMAIN:$tgt" "$STATE" 2>/dev/null; then echo "Could not find domain for user gui"; exit 112; fi
                    echo "Could not find service"; exit 113
                    ;;
                  bootstrap)
                    dom="$1"; plist="$2"
                    if [[ "$dom" == "system" ]]; then tgt="system/org.unixnu.dynamic-islandd"
                    else tgt="${dom}/org.unixnu.dynamic-island-menubar"; fi
                    grep -Fxq "$tgt" "$STATE" 2>/dev/null || echo "$tgt" >> "$STATE"
                    exit 0
                    ;;
                  bootout)
                    tgt="$1"
                    if grep -Fxq "$tgt" "$STATE" 2>/dev/null; then
                      grep -Fxv "$tgt" "$STATE" > "${STATE}.tmp" || true
                      mv "${STATE}.tmp" "$STATE"
                      exit 0
                    fi
                    echo "Could not find service"; exit 113
                    ;;
                  kickstart)
            """)
            lc_tail = textwrap.dedent("""\
                    exit 0
                    ;;
                  asuser)
                    shift # uid
                    exec "$@"
                    ;;
                esac
                exit 0
            """)
            (mdir / "launchctl").write_text(lc_head + extra_lc_hook + "\n" + lc_mid + ks_spawn + "\n" + lc_tail)
            (mdir / "launchctl").chmod(0o755)

            # R2 M3: Authentic Apple dscl -plist XML format for -read NFSHomeDirectory
            dscl_list = "\n".join(f"{uname} {uid}" for uname, uid, _ in user_rows)
            dscl_cases = "\n".join(
                f'  "/Users/{uname}") printf \'<?xml version="1.0" encoding="UTF-8"?><plist version="1.0"><dict>'
                f'<key>dsAttrTypeStandard:NFSHomeDirectory</key><array><string>%s</string></array></dict></plist>\\n\' "{uhome}"; exit 0 ;;'
                for uname, _, uhome in user_rows
            )
            (mdir / "dscl").write_text(
                "#!/bin/bash\n"
                'if [ "$1" = "-plist" ]; then shift; fi\n'
                'if [ "$2" = "-list" ]; then\n'
                f'  printf \'%s\\n\' "{dscl_list}"\n'
                "  exit 0\n"
                "fi\n"
                'if [ "$2" = "-read" ]; then\n'
                '  case "$3" in\n'
                f"{dscl_cases}\n"
                "  *) exit 1 ;;\n"
                "  esac\n"
                "fi\n"
                "exit 0\n"
            )
            (mdir / "dscl").chmod(0o755)

            (mdir / "who").write_text("#!/bin/sh\nexit 0\n")
            (mdir / "who").chmod(0o755)

            id_un_cases = "\n".join(f'  "{uid}") echo "{uname}"; exit 0 ;;' for uname, uid, _ in user_rows)
            id_u_cases = "\n".join(f'  "{uname}") echo "{uid}"; exit 0 ;;' for uname, uid, _ in user_rows)
            (mdir / "id").write_text(
                "#!/bin/bash\n"
                'if [ "$1" = "-un" ]; then\n'
                '  case "$2" in\n'
                f"{id_un_cases}\n"
                "  *) exit 1 ;;\n"
                "  esac\n"
                "fi\n"
                'if [ "$1" = "-u" ]; then\n'
                '  case "$2" in\n'
                f"{id_u_cases}\n"
                "  *) exit 1 ;;\n"
                "  esac\n"
                "fi\n"
                f'if [ "$1" = "-g" ]; then echo "{gid_now}"; exit 0; fi\n'
                'exec /usr/bin/id "$@"\n'
            )
            (mdir / "id").chmod(0o755)

            # R2 M13 + R3-M11: Unconditionally validate sudo -u "#<uid>" against known user_rows!
            uid_map_cases = "\n".join(f'  "{uname}") want_uid="{uid}" ;;' for uname, uid, _ in user_rows)
            known_uids_cases = "\n".join(f'  "{uid}") ;;' for _, uid, _ in user_rows)
            sudo_body = (
                "#!/bin/bash\n"
                "set -euo pipefail\n"
                'req_uid=""\n'
                'while [ "$#" -gt 0 ]; do\n'
                '  case "$1" in\n'
                '    -u) req_uid="${2#\\#}"; shift 2 ;;\n'
                "    -H) shift ;;\n"
                "    env)\n"
                "      shift\n"
                '      [ "${1:-}" = "-i" ] && shift\n'
                '      while [[ "${1:-}" == *=* ]]; do\n'
                '        kv="$1"; shift\n'
                '        k="${kv%%=*}"; v="${kv#*=}"\n'
                '        if [ "$k" != "PATH" ]; then export "$k=$v"; fi\n'
                "      done\n"
                "      break\n"
                "      ;;\n"
                "    *) break ;;\n"
                "  esac\n"
                "done\n"
                'if [ -z "$req_uid" ]; then\n'
                '  echo "sudo mock: missing required -u #<uid>" >&2\n'
                "  exit 97\n"
                "fi\n"
                'case "$req_uid" in\n'
                f"{known_uids_cases}\n"
                '  *) echo "sudo mock: unknown uid=$req_uid" >&2; exit 97 ;;\n'
                "esac\n"
                'want_uid=""\n'
                'case "${USER:-}" in\n'
                f"{uid_map_cases}\n"
                '  *) echo "sudo mock: unknown or missing USER=${USER:-}" >&2; exit 97 ;;\n'
                "esac\n"
                'if [ "$req_uid" != "$want_uid" ]; then\n'
                '  echo "sudo mock: UID mismatch req=$req_uid want=$want_uid for USER=$USER" >&2\n'
                "  exit 97\n"
                "fi\n"
                'exec "$@"\n'
            )
            (mdir / "sudo").write_text(sudo_body)
            (mdir / "sudo").chmod(0o755)
            (mdir / "codesign").write_text("#!/bin/sh\nexit 0\n")
            (mdir / "codesign").chmod(0o755)

            # M13 + R3-M11: Independent per-user preference store; returns non-zero when domain is already absent
            # (or when root/prefs/fail_delete_<USER> marker exists, refusing deletion to exercise check-pref-absent!).
            (mdir / "defaults").write_text(textwrap.dedent(f"""\
                #!/bin/bash
                set -euo pipefail
                u="${{USER:-}}"
                [ -n "$u" ] || exit 1
                pf="{root}/prefs/${{u}}.pref"
                if [ "$1" = "delete" ]; then
                  if [ -f "{root}/prefs/fail_delete_${{u}}" ]; then
                    echo "Domain org.unixnu.dynamic-island.ui delete simulated failure" >&2
                    exit 1
                  fi
                  if [ ! -f "$pf" ]; then
                    echo "Domain (org.unixnu.dynamic-island.ui) not found." >&2
                    exit 1
                  fi
                  rm -f -- "$pf"
                  exit 0
                fi
                exit 0
            """))
            (mdir / "defaults").chmod(0o755)
            return pids_file

        def cleanup_holders(pids_file: Path) -> None:
            """Drain every registered child, then surface any startup or cleanup errors."""
            failures = []
            if Path(str(pids_file) + ".failed").exists():
                failures.append("holder registration failed")
            if pids_file.exists():
                expected = str(pids_file.parent / "Applications/Dynamic Island.app/Contents/Helpers/"
                               "DynamicIslandMenuBar.app/Contents/MacOS/DynamicIslandMenuBar")
                for line in pids_file.read_text().splitlines():
                    parts = line.split("|", 3)
                    if len(parts) != 4 or parts[3] != expected or not all(v.isdecimal() for v in parts[:3]):
                        failures.append("invalid holder record")
                        continue
                    try:
                        subprocess.run([str(holder_id_bin), "kill", *parts],
                                       capture_output=True, check=True, text=True, timeout=3)
                    except (OSError, subprocess.SubprocessError) as exc:
                        failures.append(str(exc))
                if not failures:
                    pids_file.unlink()
            if failures:
                raise AssertionError(failures)

        def sha(p: Path) -> str:
            return subprocess.check_output(["shasum", "-a", "256", str(p)], text=True).split()[0]

        def make_valid_bundle(dst: Path, marker: str, bundle_id: str,
                              compile_real_holder: bool = False,
                              inner_bundle_id: str = "org.unixnu.dynamic-island.menubar") -> None:
            (dst / "Contents/MacOS").mkdir(parents=True, exist_ok=True)
            (dst / "Contents/Helpers/DynamicIslandMenuBar.app/Contents/MacOS").mkdir(parents=True, exist_ok=True)
            (dst / "Contents/MacOS/DynamicIsland").write_text(marker)
            (dst / "Contents/MacOS/DynamicIsland").chmod(0o755)
            mb_exec = dst / "Contents/Helpers/DynamicIslandMenuBar.app/Contents/MacOS/DynamicIslandMenuBar"
            if compile_real_holder:
                subprocess.run(["xcrun", "clang", "-O1", str(holder_src), "-o", str(mb_exec)], check=True, timeout=15)
            else:
                mb_exec.write_text(marker)
            mb_exec.chmod(0o755)
            (dst / "Contents/Info.plist").write_text(
                f'<?xml version="1.0" encoding="UTF-8"?><plist version="1.0"><dict>'
                f'<key>CFBundleIdentifier</key><string>{bundle_id}</string></dict></plist>'
            )
            (dst / "Contents/Info.plist").chmod(0o644)
            (dst / "Contents/Helpers/DynamicIslandMenuBar.app/Contents/Info.plist").write_text(
                f'<?xml version="1.0" encoding="UTF-8"?><plist version="1.0"><dict>'
                f'<key>CFBundleIdentifier</key><string>{inner_bundle_id}</string></dict></plist>'
            )
            (dst / "Contents/Helpers/DynamicIslandMenuBar.app/Contents/Info.plist").chmod(0o644)

        # ------------------------------------------------------------------
        # B2 Regression: Unrelated same-name Dynamic Island.app MUST NOT be quiesced or overwritten!
        # ------------------------------------------------------------------
        root_b2 = make_sandbox("b2_unrelated")
        helper_b2 = build_sandbox_helper(tdir, root_b2, root_b2 / "prefs", "helper_b2")
        audit_dir = root_b2 / "audit"
        audit_dir.mkdir(mode=0o700)
        audit_bundle = audit_dir / "Dynamic Island.app"
        make_valid_bundle(audit_bundle, "audit", "org.unixnu.dynamic-island")
        entry = audit_bundle / "Contents/extra"
        entry.write_text("resource")
        audit = (m_vbtp.group(1) + "\n" + r"""find() { printf 'build\0'; }
OPS_HELPER="$1"
APP_NAME="Dynamic Island.app"
NEW_APP_DEV="$3"
NEW_APP_INO="$4"
verify_bundle_tree_perms "$2"
""")
        for mode, rc in [(0o644, 0), (0o755, 1)]:
            entry.chmod(mode)
            ident = audit_bundle.stat()
            result = subprocess.run(["/bin/bash", "-s", "--", str(helper_b2), str(audit_dir),
                                     str(ident.st_dev), str(ident.st_ino)], input=audit,
                                    text=True, capture_output=True, timeout=5)
            assert result.returncode == rc, result.stderr
        mdir_b2 = tdir / "m_b2"
        lc_state_b2 = root_b2 / "lc_state"
        lc_log_b2 = root_b2 / "lc.log"
        lc_state_b2.write_text("")
        install_mock_cmds(mdir_b2, root_b2, lc_state_b2, lc_log_b2, [("user501", "501", str(root_b2 / "Users/user501"))])
        unrelated_app = root_b2 / "Applications/Dynamic Island.app"
        make_valid_bundle(unrelated_app, "UNRELATED_DATA", "com.thirdparty.unrelated")
        unrelated_ino = os.stat(unrelated_app).st_ino

        shutil.copy2(helper_b2, root_b2 / "stage/sheng-dynamic-island")
        (root_b2 / "stage/sheng-dynamic-islandd").write_text("dmn"); (root_b2 / "stage/sheng-dynamic-islandd").chmod(0o755)
        shutil.copy2(HERE / "org.unixnu.dynamic-islandd.plist", root_b2 / "stage/org.unixnu.dynamic-islandd.plist")
        shutil.copy2(HERE / "org.unixnu.dynamic-island-menubar.plist", root_b2 / "stage/org.unixnu.dynamic-island-menubar.plist")
        app_src_b2 = root_b2 / "stage_src"
        make_valid_bundle(app_src_b2 / "Dynamic Island.app", "MANAGED", "org.unixnu.dynamic-island")
        app_tar_b2 = root_b2 / "stage/app.tar"
        subprocess.run(["tar", "-C", str(app_src_b2), "-cf", str(app_tar_b2), "Dynamic Island.app"], check=True)

        script_b2 = patch_locked_script_for_sandbox(locked_install, root_b2, uid_now, gid_now)
        script_b2 = script_b2.replace('if validate_uid "$CUID_TEST"; then', 'if false; then')
        env_b2 = dict(os.environ, PATH=f"{mdir_b2}:{os.environ['PATH']}")
        r_b2 = subprocess.run(
            ["/bin/bash", "-s", "--", str(root_b2 / "private/var/db/.sheng-dynamic-island-deploy.lock"),
             str(root_b2 / "stage"),
             sha(root_b2 / "stage/sheng-dynamic-island"), sha(root_b2 / "stage/sheng-dynamic-islandd"),
             sha(root_b2 / "stage/org.unixnu.dynamic-islandd.plist"),
             sha(root_b2 / "stage/org.unixnu.dynamic-island-menubar.plist"),
             "app.tar", sha(app_tar_b2)],
            input=script_b2, env=env_b2, capture_output=True, text=True, timeout=20,
        )
        assert r_b2.returncode != 0, "B2: install must abort on unrelated Dynamic Island.app!"
        assert "CFBundleIdentifier verification failed" in r_b2.stderr, \
            f"R2 M13: B2 must fail specifically on CFBundleIdentifier, got stderr: {r_b2.stderr!r}"
        assert os.stat(unrelated_app).st_ino == unrelated_ino
        assert (unrelated_app / "Contents/MacOS/DynamicIsland").read_text() == "UNRELATED_DATA"
        print("PASS B2 unrelated same-name Dynamic Island.app rejected specifically on CFBundleIdentifier")

        # ------------------------------------------------------------------
        # R2 B1 + R3-B3 TOCTOU Regression: Intervening replacement of Dynamic Island.app with a LIVE running process!
        # MUST fail at --internal-quiesce-procs BEFORE signaling the unrelated live process AND BEFORE swap!
        # ------------------------------------------------------------------
        live_dummy_src = tdir / "live_unrel.c"
        live_dummy_src.write_text("#include <stdio.h>\n#include <unistd.h>\nint main(void){puts(\"LIVE\");fflush(stdout);for(;;)pause();}\n")
        live_dummy_bin = tdir / "live_unrel"
        subprocess.run(["xcrun", "clang", "-O1", str(live_dummy_src), "-o", str(live_dummy_bin)], check=True, timeout=15)

        root_b1t = make_sandbox("b1_toctou")
        helper_b1t = build_sandbox_helper(tdir, root_b1t, root_b1t / "prefs", "helper_b1t")
        mdir_b1t = tdir / "m_b1t"
        lc_state_b1t = root_b1t / "lc_state"
        lc_log_b1t = root_b1t / "lc.log"
        lc_state_b1t.write_text("system/org.unixnu.dynamic-islandd\n")
        intervening_app = root_b1t / "Applications/InterveningApp"
        make_valid_bundle(intervening_app, "INTERVENING_UNRELATED", "com.thirdparty.intervening")
        shutil.copy2(live_dummy_bin, intervening_app / "Contents/MacOS/DynamicIsland")
        (intervening_app / "Contents/MacOS/DynamicIsland").chmod(0o755)
        intervening_ino = os.stat(intervening_app).st_ino
        hook_b1t = textwrap.dedent(f"""\
            if [ "$1" = "bootout" ] && [ "$2" = "system/org.unixnu.dynamic-islandd" ] && [ -d "{intervening_app}" ]; then
              mv "{root_b1t}/Applications/Dynamic Island.app" "{root_b1t}/Applications/DisplacedOrig"
              mv "{intervening_app}" "{root_b1t}/Applications/Dynamic Island.app"
            fi
        """)
        install_mock_cmds(mdir_b1t, root_b1t, lc_state_b1t, lc_log_b1t,
                          [("user501", "501", str(root_b1t / "Users/user501"))], extra_lc_hook=hook_b1t)
        make_valid_bundle(root_b1t / "Applications/Dynamic Island.app", "ORIG_MANAGED", "org.unixnu.dynamic-island")
        shutil.copy2(helper_b1t, root_b1t / "private/var/ngpu/bin/sheng-dynamic-island")
        (root_b1t / "private/var/ngpu/bin/sheng-dynamic-islandd").write_text("old-dmn")
        (root_b1t / "private/var/ngpu/bin/sheng-dynamic-islandd").chmod(0o755)
        (root_b1t / "Library/LaunchDaemons/org.unixnu.dynamic-islandd.plist").write_text("old-dp")
        shutil.copy2(helper_b1t, root_b1t / "stage/sheng-dynamic-island")
        (root_b1t / "stage/sheng-dynamic-islandd").write_text("new-dmn"); (root_b1t / "stage/sheng-dynamic-islandd").chmod(0o755)
        shutil.copy2(HERE / "org.unixnu.dynamic-islandd.plist", root_b1t / "stage/org.unixnu.dynamic-islandd.plist")
        shutil.copy2(HERE / "org.unixnu.dynamic-island-menubar.plist", root_b1t / "stage/org.unixnu.dynamic-island-menubar.plist")
        app_src_b1t = root_b1t / "stage_src"
        make_valid_bundle(app_src_b1t / "Dynamic Island.app", "NEW_MANAGED", "org.unixnu.dynamic-island")
        app_tar_b1t = root_b1t / "stage/app.tar"
        subprocess.run(["tar", "-C", str(app_src_b1t), "-cf", str(app_tar_b1t), "Dynamic Island.app"], check=True)
        script_b1t = patch_locked_script_for_sandbox(locked_install, root_b1t, uid_now, gid_now)
        script_b1t = script_b1t.replace('if validate_uid "$CUID_TEST"; then', 'if false; then')
        env_b1t = dict(os.environ, PATH=f"{mdir_b1t}:{os.environ['PATH']}")

        # Spawn LIVE process from intervening_app BEFORE install replaces Dynamic Island.app with it!
        live_proc = subprocess.Popen([str(intervening_app / "Contents/MacOS/DynamicIsland")], stdout=subprocess.PIPE, text=True)
        try:
            assert read_line_bounded(live_proc.stdout, 5.0) == "LIVE"
            r_b1t = subprocess.run(
                ["/bin/bash", "-s", "--", str(root_b1t / "private/var/db/.sheng-dynamic-island-deploy.lock"),
                 str(root_b1t / "stage"),
                 sha(root_b1t / "stage/sheng-dynamic-island"), sha(root_b1t / "stage/sheng-dynamic-islandd"),
                 sha(root_b1t / "stage/org.unixnu.dynamic-islandd.plist"),
                 sha(root_b1t / "stage/org.unixnu.dynamic-island-menubar.plist"),
                 "app.tar", sha(app_tar_b1t)],
                input=script_b1t, env=env_b1t, capture_output=True, text=True, timeout=20,
            )
            assert r_b1t.returncode != 0 and "quiesce bundle identity mismatch" in r_b1t.stderr, \
                f"R3-B3 intervening replacement must fail quiesce identity check before signaling: {r_b1t.stderr}"
            assert live_proc.poll() is None, "R3-B3: live process in intervening replacement was terminated!"
            assert os.stat(root_b1t / "Applications/Dynamic Island.app").st_ino == intervening_ino
        finally:
            if live_proc.poll() is None:
                live_proc.kill()
                live_proc.wait()
        print("PASS R3-B3 intervening bundle replacement aborts quiesce BEFORE signaling live process or swapping")

        # ------------------------------------------------------------------
        # R2 B4 + R5-m1 (3) Regression:
        # (a) Symlink UNIXNU_DIR with a REAL staged OPS_HELPER -> passes helper staging & fails SPECIFICALLY
        #     on "unsafe directory", and rollback makes ZERO mutations in rejected Data hierarchy!
        # (b) Pre-existing .maintenance -> preserved intact after early rollback!
        # ------------------------------------------------------------------
        root_b4a = make_sandbox("b4_untrusted_hier")
        helper_b4a = build_sandbox_helper(tdir, root_b4a, root_b4a / "prefs", "helper_b4a")
        shutil.rmtree(root_b4a / "private/var/db/unixnu")
        target_outside = root_b4a / "outside_target"
        (target_outside / "dynamic-island").mkdir(parents=True)
        os.symlink(target_outside, root_b4a / "private/var/db/unixnu")
        shutil.copy2(helper_b4a, root_b4a / "stage/sheng-dynamic-island")
        mdir_b4a = tdir / "m_b4a"
        install_mock_cmds(mdir_b4a, root_b4a, root_b4a / "lc_state", root_b4a / "lc.log",
                          [("user501", "501", str(root_b4a / "Users/user501"))])
        script_b4a = patch_locked_script_for_sandbox(locked_install, root_b4a, uid_now, gid_now)
        env_b4a = dict(os.environ, PATH=f"{mdir_b4a}:{os.environ['PATH']}")
        r_b4a = subprocess.run(
            ["/bin/bash", "-s", "--", str(root_b4a / "private/var/db/.sheng-dynamic-island-deploy.lock"),
             str(root_b4a / "stage"), sha(root_b4a / "stage/sheng-dynamic-island"), "0000", "0000", "0000", "app.tar", "0000"],
            input=script_b4a, env=env_b4a, capture_output=True, text=True, timeout=15,
        )
        assert r_b4a.returncode != 0 and "unsafe directory" in r_b4a.stderr, \
            f"R5-m1 (3): expected symlink UNIXNU_DIR to fail on 'unsafe directory', got rc={r_b4a.returncode} err={r_b4a.stderr!r}"
        assert not (target_outside / "dynamic-island/.maintenance").exists(), \
            "R2 B4: rollback MUST NOT write .maintenance through a rejected symlink ancestor!"
        # (b) Pre-existing .maintenance preserved on rollback WITH explicit branch & content assertions (R3-M2/M11)!
        root_b4b = make_sandbox("b4_preexist_maint")
        pre_maint = root_b4b / "private/var/db/unixnu/dynamic-island/.maintenance"
        pre_maint.write_text("PREEXIST_KEEP")
        pre_maint.chmod(0o644)
        helper_b4b = build_sandbox_helper(tdir, root_b4b, root_b4b / "prefs", "helper_b4b")
        mdir_b4b = tdir / "m_b4b"
        (root_b4b / "lc_state").write_text("")
        install_mock_cmds(mdir_b4b, root_b4b, root_b4b / "lc_state", root_b4b / "lc.log",
                          [("user501", "501", str(root_b4b / "Users/user501"))])
        shutil.copy2(helper_b4b, root_b4b / "stage/sheng-dynamic-island")
        shutil.copy2(helper_b4b, root_b4b / "stage/sheng-dynamic-islandd")
        (root_b4b / "stage/org.unixnu.dynamic-islandd.plist").write_text("d")
        (root_b4b / "stage/org.unixnu.dynamic-island-menubar.plist").write_text("a")
        (root_b4b / "stage/app.tar").write_text("t")
        script_b4b = patch_locked_script_for_sandbox(locked_install, root_b4b, uid_now, gid_now)
        script_b4b = script_b4b.replace('if validate_uid "$CUID_TEST"; then', 'if false; then')
        env_b4b = dict(os.environ, PATH=f"{mdir_b4b}:{os.environ['PATH']}")
        r_b4b = subprocess.run(
            ["/bin/bash", "-s", "--", str(root_b4b / "private/var/db/.sheng-dynamic-island-deploy.lock"),
             str(root_b4b / "stage"), sha(root_b4b / "stage/sheng-dynamic-island"), "0000baddaemonsha",
             "0000", "0000", "app.tar", "0000"],
            input=script_b4b, env=env_b4b, capture_output=True, text=True, timeout=15,
        )
        assert r_b4b.returncode != 0
        assert "daemon sha mismatch" in r_b4b.stderr and "preserving pre-existing maintenance sentinel" in r_b4b.stderr, \
            f"R3-M11 pre-existing maint failure point not matched: {r_b4b.stderr}"
        assert pre_maint.exists() and pre_maint.read_text() == "PREEXIST_KEEP", \
            "R3-M2: pre-existing recovery .maintenance marker must be preserved without overwrite!"
        print("PASS R2 B4 + R3-M2/M11 rollback skips symlink hierarchy & preserves pre-existing .maintenance unmodified")

        # ------------------------------------------------------------------
        # Rollback Test 1 + R2 B5 + R3-M3:
        # (a) Bad CLI_SHA canary trap fails BEFORE writing .maintenance or touching services, never executing canary!
        # (b) Valid incoming CLI + bad DAEMON_SHA at BASELINE_CAPTURED==0 with incompatible old CLI_DST uses verified
        #     OPS_HELPER (never touching old CLI_DST!) and reactivates existing agent with REAL readiness check!
        # ------------------------------------------------------------------
        root1 = make_sandbox("rb_early")
        helper1 = build_sandbox_helper(tdir, root1, root1 / "prefs", "helper_rb1")
        mdir1 = tdir / "m_early"
        lc_state1 = root1 / "lc_state"
        lc_log1 = root1 / "lc.log"
        lc_state1.write_text("gui/501/org.unixnu.dynamic-island-menubar\n")
        pids1 = install_mock_cmds(
            mdir1, root1, lc_state1, lc_log1,
            [("user501", "501", str(root1 / "Users/user501"))],
            spawn_ready_on_kickstart=True,
        )
        make_valid_bundle(root1 / "Applications/Dynamic Island.app", "OLD", "org.unixnu.dynamic-island", compile_real_holder=True)
        (root1 / "Library/LaunchAgents/org.unixnu.dynamic-island-menubar.plist").write_text("orig-aplist")
        # Install an incompatible old CLI_DST that must NEVER be executed during install rollback!
        old_cli_canary = root1 / "OLD_INCOMPAT_CLI_EXECUTED"
        (root1 / "private/var/ngpu/bin/sheng-dynamic-island").write_text(f"#!/bin/sh\necho OLD > '{old_cli_canary}'\nexit 99\n")
        (root1 / "private/var/ngpu/bin/sheng-dynamic-island").chmod(0o755)
        # (a) Distinguishably tampered staged CLI -> fails CLI sha mismatch BEFORE writing .maintenance!
        rejected_canary = root1 / "REJECTED_CLI_EXECUTED"
        (root1 / "stage/sheng-dynamic-island").write_text(f"#!/bin/sh\necho BAD > '{rejected_canary}'\nexit 0\n")
        (root1 / "stage/sheng-dynamic-island").chmod(0o755)
        shutil.copy2(helper1, root1 / "stage/sheng-dynamic-islandd")
        (root1 / "stage/org.unixnu.dynamic-islandd.plist").write_text("d")
        (root1 / "stage/org.unixnu.dynamic-island-menubar.plist").write_text("a")
        (root1 / "stage/app.tar").write_text("t")

        script1 = patch_locked_script_for_sandbox(locked_install, root1, uid_now, gid_now)
        script1 = script1.replace('if validate_uid "$CUID_TEST"; then', 'if false; then')
        env1 = dict(os.environ, PATH=f"{mdir1}:{os.environ['PATH']}")
        try:
            r1a = subprocess.run(
                ["/bin/bash", "-s", "--", str(root1 / "private/var/db/.sheng-dynamic-island-deploy.lock"),
                 str(root1 / "stage"), "0000badsha", "0000", "0000", "0000", "app.tar", "0000"],
                input=script1, env=env1, capture_output=True, text=True, timeout=20,
            )
            assert r1a.returncode != 0 and "CLI sha mismatch" in r1a.stderr
            assert not rejected_canary.exists() and not old_cli_canary.exists()
            assert not (root1 / "private/var/db/unixnu/dynamic-island/.maintenance").exists()
            assert not lc_log1.exists() or lc_log1.read_text().strip() == ""

            # (b) Valid incoming OPS_HELPER + incompatible old CLI_DST + bad DAEMON_SHA at BASELINE_CAPTURED==0!
            shutil.copy2(helper1, root1 / "stage/sheng-dynamic-island")
            r1b = subprocess.run(
                ["/bin/bash", "-s", "--", str(root1 / "private/var/db/.sheng-dynamic-island-deploy.lock"),
                 str(root1 / "stage"), sha(root1 / "stage/sheng-dynamic-island"), "0000baddaemon",
                 "0000", "0000", "app.tar", "0000"],
                input=script1, env=env1, capture_output=True, text=True, timeout=20,
            )
            assert r1b.returncode != 0 and "daemon sha mismatch" in r1b.stderr
            assert not old_cli_canary.exists(), "R3-M3: rollback invoked incompatible installed CLI instead of verified OPS_HELPER!"
            assert (root1 / "Library/LaunchAgents/org.unixnu.dynamic-island-menubar.plist").read_text() == "orig-aplist"
            log1 = lc_log1.read_text()
            assert "LC:bootout gui/501/org.unixnu.dynamic-island-menubar" not in log1
            assert "LC:kickstart -k gui/501/org.unixnu.dynamic-island-menubar" in log1
            assert not (root1 / "private/var/db/unixnu/dynamic-island/.maintenance").exists()
        finally:
            cleanup_holders(pids1)
        print("PASS R2 B5 + R3-M3 + BASELINE_CAPTURED==0 rollback uses capability-verified OPS_HELPER & passes REAL readiness")

        # ------------------------------------------------------------------
        # Rollback Test 2: WAS_AGENT_LOADED==0 not re-registered + new 503 restored + real readiness!
        # ------------------------------------------------------------------
        root2 = make_sandbox("rb_multi_uid")
        helper2 = build_sandbox_helper(tdir, root2, root2 / "prefs", "helper_rb2")
        mdir2 = tdir / "m_multi_uid"
        lc_state2 = root2 / "lc_state"
        lc_log2 = root2 / "lc.log"
        lc_state2.write_text(
            "system/org.unixnu.dynamic-islandd\n"
            "gui/501/org.unixnu.dynamic-island-menubar\n"
            "NODOMAIN:gui/503/org.unixnu.dynamic-island-menubar\n"
        )
        # user503 has ShowInMenuBar=false -> real expect-absent verified; user501 has ShowInMenuBar=true -> real holder verified!
        (root2 / "prefs/user501.pref").write_text("true\n")
        (root2 / "prefs/user502.pref").write_text("false\n")
        (root2 / "prefs/user503.pref").write_text("false\n")
        hook2 = textwrap.dedent(f"""\
            if [ "$1" = "bootstrap" ] && [ "$2" = "gui/502" ]; then
              grep -Fxv "NODOMAIN:gui/503/org.unixnu.dynamic-island-menubar" "{lc_state2}" > "{lc_state2}.t" || true
              mv "{lc_state2}.t" "{lc_state2}"
              echo "gui/503/org.unixnu.dynamic-island-menubar" >> "{lc_state2}"
            fi
            if [ "$1" = "kickstart" ] && [ ! -f "{root2}/did_fail_once" ]; then
              touch "{root2}/did_fail_once"
              exit 1
            fi
        """)
        pids2 = install_mock_cmds(
            mdir2, root2, lc_state2, lc_log2,
            [
                ("user501", "501", str(root2 / "Users/user501")),
                ("user502", "502", str(root2 / "Users/user502")),
                ("user503", "503", str(root2 / "Users/user503")),
            ],
            extra_lc_hook=hook2,
            spawn_ready_on_kickstart=True,
        )
        orig_app = root2 / "Applications/Dynamic Island.app"
        make_valid_bundle(orig_app, "old-bin", "org.unixnu.dynamic-island", compile_real_holder=True)
        orig_app_ino = os.stat(orig_app).st_ino
        shutil.copy2(helper2, root2 / "private/var/ngpu/bin/sheng-dynamic-island")
        (root2 / "private/var/ngpu/bin/sheng-dynamic-islandd").write_text("old-daemon")
        (root2 / "private/var/ngpu/bin/sheng-dynamic-islandd").chmod(0o755)
        (root2 / "Library/LaunchDaemons/org.unixnu.dynamic-islandd.plist").write_text("old-dplist")
        (root2 / "Library/LaunchAgents/org.unixnu.dynamic-island-menubar.plist").write_text("old-aplist")

        shutil.copy2(helper2, root2 / "stage/sheng-dynamic-island")
        (root2 / "stage/sheng-dynamic-islandd").write_text("new-daemon"); (root2 / "stage/sheng-dynamic-islandd").chmod(0o755)
        shutil.copy2(HERE / "org.unixnu.dynamic-islandd.plist", root2 / "stage/org.unixnu.dynamic-islandd.plist")
        shutil.copy2(HERE / "org.unixnu.dynamic-island-menubar.plist", root2 / "stage/org.unixnu.dynamic-island-menubar.plist")
        app_build_src = root2 / "stage_src"
        make_valid_bundle(app_build_src / "Dynamic Island.app", "new-bin", "org.unixnu.dynamic-island", compile_real_holder=True)
        app_tar = root2 / "stage/app.tar"
        subprocess.run(["tar", "-C", str(app_build_src), "-cf", str(app_tar), "Dynamic Island.app"], check=True)

        script2 = patch_locked_script_for_sandbox(locked_install, root2, uid_now, gid_now)
        script2 = script2.replace('if validate_uid "$CUID_TEST"; then', 'if false; then')
        env2 = dict(os.environ, PATH=f"{mdir2}:{os.environ['PATH']}")
        try:
            r2 = subprocess.run(
                ["/bin/bash", "-s", "--", str(root2 / "private/var/db/.sheng-dynamic-island-deploy.lock"),
                 str(root2 / "stage"),
                 sha(root2 / "stage/sheng-dynamic-island"), sha(root2 / "stage/sheng-dynamic-islandd"),
                 sha(root2 / "stage/org.unixnu.dynamic-islandd.plist"),
                 sha(root2 / "stage/org.unixnu.dynamic-island-menubar.plist"),
                 "app.tar", sha(app_tar)],
                input=script2, env=env2, capture_output=True, text=True, timeout=25,
            )
            assert r2.returncode != 0
            assert os.stat(orig_app).st_ino == orig_app_ino
            assert (root2 / "private/var/ngpu/bin/sheng-dynamic-islandd").read_text() == "old-daemon"
            assert (root2 / "Library/LaunchAgents/org.unixnu.dynamic-island-menubar.plist").read_text() == "old-aplist"
            final_loaded = set(lc_state2.read_text().splitlines())
            assert "system/org.unixnu.dynamic-islandd" in final_loaded
            assert "gui/501/org.unixnu.dynamic-island-menubar" in final_loaded
            assert "gui/502/org.unixnu.dynamic-island-menubar" not in final_loaded
            assert "gui/503/org.unixnu.dynamic-island-menubar" in final_loaded
            assert not (root2 / "private/var/db/unixnu/dynamic-island/.maintenance").exists()
        finally:
            cleanup_holders(pids2)
        print("PASS deploy rollback: WAS_AGENT_LOADED==0 stayed unloaded, 501/503 restored with REAL readiness checks")

        # ------------------------------------------------------------------
        # B4 + Stage B Isolation (R2 M13: empty lc_state so Stage D NEVER masks Stage B restore_ok!)
        # ------------------------------------------------------------------
        root3 = make_sandbox("rb_b4_swap20")
        helper3 = build_sandbox_helper(tdir, root3, root3 / "prefs", "helper_rb3")
        mdir3 = tdir / "m_b4"
        lc_state3 = root3 / "lc_state"
        lc_log3 = root3 / "lc.log"
        lc_state3.write_text("") # Empty: zero loaded services so Stage D cannot mask Stage B failure!
        install_mock_cmds(mdir3, root3, lc_state3, lc_log3, [("user501", "501", str(root3 / "Users/user501"))])
        shutil.copy2(helper3, root3 / "private/var/ngpu/bin/sheng-dynamic-island")
        (root3 / "private/var/ngpu/bin/sheng-dynamic-island").chmod(0o755)

        rb_funcs3 = patch_locked_script_for_sandbox(locked_install, root3, uid_now, gid_now)
        rb_funcs3 = rb_funcs3[:rb_funcs3.index("trap rollback EXIT") + len("trap rollback EXIT\n")]
        env3 = dict(os.environ, PATH=f"{mdir3}:{os.environ['PATH']}")

        # Positive control: absent APP_DST + present stage matches HAD_APP=0 untouched -> removes .maintenance!
        stg_ctrl = root3 / "Applications/.stage-ctrl"
        stg_ctrl.mkdir(mode=0o700)
        new_ctrl = stg_ctrl / "Dynamic Island.app"
        make_valid_bundle(new_ctrl, "CTRL_NEW", "org.unixnu.dynamic-island")
        nc_st = os.stat(new_ctrl)
        drv_ctrl = (
            rb_funcs3
            + "DATA_HIERARCHY_TRUSTED=1; MAINTENANCE_OWNED_BY_US=1; HAD_PREEXISTING_MAINT=0\n"
            + "HAD_APP=0; APP_STATE=uncertain; BASELINE_CAPTURED=1; HAD_APLIST=0\n"
            + f"NEW_APP_DEV={nc_st.st_dev}; NEW_APP_INO={nc_st.st_ino}\n"
            + f"APP_STAGE_DIR='{stg_ctrl}'\nexit 1\n"
        )
        r_ctrl = subprocess.run(
            ["/bin/bash", "-s", "--", str(root3 / "private/var/db/.sheng-dynamic-island-deploy.lock"),
             "s", "a", "b", "c", "d", "e", "f"],
            input=drv_ctrl, env=env3, capture_output=True, text=True, timeout=15,
        )
        assert r_ctrl.returncode != 0
        assert not (root3 / "private/var/db/unixnu/dynamic-island/.maintenance").exists(), \
            "B4 positive control: clean untouched HAD_APP=0 with empty lc_state MUST succeed rollback & clear .maintenance!"

        # B4 test 1: Regular file at APP_DST under HAD_APP=0 MUST fail Stage B & preserve .maintenance!
        (root3 / "Applications/Dynamic Island.app").write_text("unexpected-regular-file")
        stg_b4 = root3 / "Applications/.stage-b4"
        stg_b4.mkdir(mode=0o700)
        new_b4 = stg_b4 / "Dynamic Island.app"
        new_b4.mkdir()
        nb4_st = os.stat(new_b4)
        bk_b4 = root3 / "private/var/ngpu/bin/.backup-b4"
        bk_b4.mkdir(mode=0o700)
        drv_b4 = (
            rb_funcs3
            + "DATA_HIERARCHY_TRUSTED=1; MAINTENANCE_OWNED_BY_US=1; HAD_PREEXISTING_MAINT=0\n"
            + f"HAD_APP=0; APP_STATE=uncertain; BASELINE_CAPTURED=1; HAD_APLIST=0\n"
            + f"NEW_APP_DEV={nb4_st.st_dev}; NEW_APP_INO={nb4_st.st_ino}\n"
            + f"APP_STAGE_DIR='{stg_b4}'; BK='{bk_b4}'\nexit 1\n"
        )
        r_b4 = subprocess.run(
            ["/bin/bash", "-s", "--", str(root3 / "private/var/db/.sheng-dynamic-island-deploy.lock"),
             "s", "a", "b", "c", "d", "e", "f"],
            input=drv_b4, env=env3, capture_output=True, text=True, timeout=15,
        )
        assert r_b4.returncode != 0
        assert "Stage B dual-slot reconciliation failed" in r_b4.stderr
        assert (root3 / "private/var/db/unixnu/dynamic-island/.maintenance").exists(), \
            "B4: regular file at APP_DST MUST be indeterminate -> preserve .maintenance!"
        assert stg_b4.exists() and bk_b4.exists()
        (root3 / "Applications/Dynamic Island.app").unlink()

        # B4 test 2: Directory exists at APP_DST but `stat` fails -> MUST fail Stage B, NEVER ENOENT!
        (root3 / "Applications/Dynamic Island.app").mkdir()
        (root3 / "private/var/db/unixnu/dynamic-island/.maintenance").unlink()
        drv_b4_stat = (
            rb_funcs3
            + "DATA_HIERARCHY_TRUSTED=1; MAINTENANCE_OWNED_BY_US=1; HAD_PREEXISTING_MAINT=0\n"
            + 'stat() { if [ "${3:-}" = "' + str(root3 / "Applications/Dynamic Island.app") + '" ]; then return 1; fi; command stat "$@"; }\n'
            + f"HAD_APP=0; APP_STATE=uncertain; BASELINE_CAPTURED=1; HAD_APLIST=0\n"
            + f"NEW_APP_DEV={nb4_st.st_dev}; NEW_APP_INO={nb4_st.st_ino}\n"
            + f"APP_STAGE_DIR='{stg_b4}'; BK='{bk_b4}'\nexit 1\n"
        )
        r_b4s = subprocess.run(
            ["/bin/bash", "-s", "--", str(root3 / "private/var/db/.sheng-dynamic-island-deploy.lock"),
             "s", "a", "b", "c", "d", "e", "f"],
            input=drv_b4_stat, env=env3, capture_output=True, text=True, timeout=15,
        )
        assert r_b4s.returncode != 0
        assert "Stage B dual-slot reconciliation failed" in r_b4s.stderr
        assert (root3 / "private/var/db/unixnu/dynamic-island/.maintenance").exists(), \
            "B4: failed stat on APP_DST directory MUST be indeterminate -> preserve .maintenance!"
        assert stg_b4.exists() and bk_b4.exists()
        print("PASS B4 isolated Stage B (positive control + non-dir + failed-stat, unmasked by Stage D)")

        # Stage B dual-slot recovery on APP_STATE=post_swap_verify_failed + Stage D.2 failure preserves .maintenance/BK after stage cleanup
        root3b = make_sandbox("rb_swap20_d2fail")
        helper3b = build_sandbox_helper(tdir, root3b, root3b / "prefs", "helper_rb3b")
        mdir3b = tdir / "m_swap20"
        lc_state3b = root3b / "lc_state"
        lc_log3b = root3b / "lc.log"
        lc_state3b.write_text("gui/501/org.unixnu.dynamic-island-menubar\n")
        hook3b = 'if [ "$1" = "kickstart" ]; then exit 1; fi\n'
        install_mock_cmds(
            mdir3b, root3b, lc_state3b, lc_log3b,
            [("user501", "501", str(root3b / "Users/user501"))],
            extra_lc_hook=hook3b,
        )
        shutil.copy2(helper3b, root3b / "private/var/ngpu/bin/sheng-dynamic-island")
        (root3b / "private/var/ngpu/bin/sheng-dynamic-island").chmod(0o755)
        (root3b / "Library/LaunchAgents/org.unixnu.dynamic-island-menubar.plist").write_text("orig-aplist")
        new_in_dst = root3b / "Applications/Dynamic Island.app"
        make_valid_bundle(new_in_dst, "NEW_AFTER_SWAP", "org.unixnu.dynamic-island")
        stg3b = root3b / "Applications/.stage-swap20"
        stg3b.mkdir(mode=0o700)
        old_in_stage = stg3b / "Dynamic Island.app"
        make_valid_bundle(old_in_stage, "OLD_IN_STAGE", "org.unixnu.dynamic-island")
        old_st = os.stat(old_in_stage)
        new_st = os.stat(new_in_dst)
        apps_st = os.stat(root3b / "Applications")
        bk3b = root3b / "private/var/ngpu/bin/.backup-swap20"
        bk3b.mkdir(mode=0o700)
        rb_funcs3b = patch_locked_script_for_sandbox(locked_install, root3b, uid_now, gid_now)
        rb_funcs3b = rb_funcs3b[:rb_funcs3b.index("trap rollback EXIT") + len("trap rollback EXIT\n")]
        drv3b = (
            rb_funcs3b
            + "DATA_HIERARCHY_TRUSTED=1; MAINTENANCE_OWNED_BY_US=1; HAD_PREEXISTING_MAINT=0\n"
            + f"HAD_APP=1; APP_STATE=post_swap_verify_failed; BASELINE_CAPTURED=1; HAD_APLIST=1\n"
            + f"APPS_DIR_DEV={apps_st.st_dev}; APPS_DIR_INO={apps_st.st_ino}\n"
            + f"ORIG_APP_DEV={old_st.st_dev}; ORIG_APP_INO={old_st.st_ino}\n"
            + f"NEW_APP_DEV={new_st.st_dev}; NEW_APP_INO={new_st.st_ino}\n"
            + f"APP_STAGE_DIR='{stg3b}'; BK='{bk3b}'\n"
            + f'uid_set WAS_AGENT_LOADED 501 1\n'
            + f'uid_set BASELINE_ENUM_UID 501 1\n'
            + "exit 1\n"
        )
        env3b = dict(os.environ, PATH=f"{mdir3b}:{os.environ['PATH']}")
        r3b = subprocess.run(
            ["/bin/bash", "-s", "--", str(root3b / "private/var/db/.sheng-dynamic-island-deploy.lock"),
             "s", "a", "b", "c", "d", "e", "f"],
            input=drv3b, env=env3b, capture_output=True, text=True, timeout=15,
        )
        assert r3b.returncode != 0
        assert "LC:kickstart -k gui/501/org.unixnu.dynamic-island-menubar" in lc_log3b.read_text(), \
            f"R3-M11: expected failed Stage D.2 kickstart in log, got: {lc_log3b.read_text()!r}"
        assert "reactivation failed after rollback" in r3b.stderr, \
            f"R3-M11: expected Stage D.2 failure message in stderr, got: {r3b.stderr!r}"
        assert os.stat(new_in_dst).st_ino == old_st.st_ino, "APP_STATE=post_swap_verify_failed must swap OLD back to APP_DST!"
        assert (new_in_dst / "Contents/MacOS/DynamicIsland").read_text() == "OLD_IN_STAGE"
        assert (root3b / "private/var/db/unixnu/dynamic-island/.maintenance").exists(), \
            "Stage D.2 reactivation failure MUST retain .maintenance!"
        assert not stg3b.exists() and bk3b.exists(), "Stage D.2 must clean the stage before activation and retain BK on failure"
        print("PASS deploy rollback: APP_STATE=post_swap_verify_failed swaps old bundle back & D.2 failed kickstart preserves .maintenance/BK")

        # ------------------------------------------------------------------
        # R3-B1 + R3-M4 + R3-M11: Successful fresh install + successful upgrade + displaced-slot failure
        # BEFORE commit + isolated COMMITTED==1 (missing/regular-file/wrong-ID) preserving stage & BK!
        # ------------------------------------------------------------------
        root_ok = make_sandbox("e2e_fresh_and_upgrade")
        helper_ok = build_sandbox_helper(tdir, root_ok, root_ok / "prefs", "helper_e2e")
        mdir_ok = tdir / "m_e2e"
        lc_state_ok = root_ok / "lc_state"
        lc_log_ok = root_ok / "lc.log"
        lc_state_ok.write_text("")
        (root_ok / "prefs/user501.pref").write_text("true\n")
        pids_ok = install_mock_cmds(
            mdir_ok, root_ok, lc_state_ok, lc_log_ok,
            [("user501", "501", str(root_ok / "Users/user501"))],
            spawn_ready_on_kickstart=True,
        )
        shutil.copy2(helper_ok, root_ok / "stage/sheng-dynamic-island")
        (root_ok / "stage/sheng-dynamic-islandd").write_text("dmn-v1"); (root_ok / "stage/sheng-dynamic-islandd").chmod(0o755)
        shutil.copy2(HERE / "org.unixnu.dynamic-islandd.plist", root_ok / "stage/org.unixnu.dynamic-islandd.plist")
        shutil.copy2(HERE / "org.unixnu.dynamic-island-menubar.plist", root_ok / "stage/org.unixnu.dynamic-island-menubar.plist")
        app_src_v1 = root_ok / "stage_src_v1"
        make_valid_bundle(app_src_v1 / "Dynamic Island.app", "V1_APP", "org.unixnu.dynamic-island", compile_real_holder=True)
        app_tar_v1 = root_ok / "stage/app_v1.tar"
        subprocess.run(["tar", "-C", str(app_src_v1), "-cf", str(app_tar_v1), "Dynamic Island.app"], check=True)
        script_ok = patch_locked_script_for_sandbox(locked_install, root_ok, uid_now, gid_now)
        script_ok = script_ok.replace('if validate_uid "$CUID_TEST"; then', 'if false; then')
        env_ok = dict(os.environ, PATH=f"{mdir_ok}:{os.environ['PATH']}")
        try:
            # (a) R3-M4: Archive with wrong inner CFBundleIdentifier MUST fail BEFORE swap!
            app_src_bad = root_ok / "stage_src_bad_inner"
            make_valid_bundle(app_src_bad / "Dynamic Island.app", "BAD_INNER", "org.unixnu.dynamic-island",
                              inner_bundle_id="com.wrong.menubar")
            app_tar_bad = root_ok / "stage/app_bad.tar"
            subprocess.run(["tar", "-C", str(app_src_bad), "-cf", str(app_tar_bad), "Dynamic Island.app"], check=True)
            r_bad_in = subprocess.run(
                ["/bin/bash", "-s", "--", str(root_ok / "private/var/db/.sheng-dynamic-island-deploy.lock"),
                 str(root_ok / "stage"),
                 sha(root_ok / "stage/sheng-dynamic-island"), sha(root_ok / "stage/sheng-dynamic-islandd"),
                 sha(root_ok / "stage/org.unixnu.dynamic-islandd.plist"),
                 sha(root_ok / "stage/org.unixnu.dynamic-island-menubar.plist"),
                 "app_bad.tar", sha(app_tar_bad)],
                input=script_ok, env=env_ok, capture_output=True, text=True, timeout=20,
            )
            assert r_bad_in.returncode != 0 and "bundle trust/CFBundleIdentifier verification failed" in r_bad_in.stderr, r_bad_in.stderr
            assert not (root_ok / "Applications/Dynamic Island.app").exists()

            # The rejected archive never acquired a trusted identity. Verify that rollback
            # retained it under maintenance, then isolate the next fresh-install fixture.
            rejected = list((root_ok / "Applications").glob(".stage-di.*"))
            assert len(rejected) == 1 and (rejected[0] / "Dynamic Island.app").is_dir()
            assert (root_ok / "private/var/db/unixnu/dynamic-island/.maintenance").exists()
            rejected[0].rename(root_ok / "rejected-stage")
            (root_ok / "private/var/db/unixnu/dynamic-island/.maintenance").unlink()
            for rejected_bk in (root_ok / "private/var/ngpu/bin").glob(".backup-di-*"):
                rejected_bk.rename(root_ok / "rejected-backup")

            # (b) Successful fresh install (HAD_APP==0)
            r_fresh = subprocess.run(
                ["/bin/bash", "-s", "--", str(root_ok / "private/var/db/.sheng-dynamic-island-deploy.lock"),
                 str(root_ok / "stage"),
                 sha(root_ok / "stage/sheng-dynamic-island"), sha(root_ok / "stage/sheng-dynamic-islandd"),
                 sha(root_ok / "stage/org.unixnu.dynamic-islandd.plist"),
                 sha(root_ok / "stage/org.unixnu.dynamic-island-menubar.plist"),
                 "app_v1.tar", sha(app_tar_v1)],
                input=script_ok, env=env_ok, capture_output=True, text=True, timeout=20,
            )
            assert r_fresh.returncode == 0 and "installed dynamic-island userland cleanly" in r_fresh.stdout, \
                f"Fresh install failed: rc={r_fresh.returncode} out={r_fresh.stdout} err={r_fresh.stderr}"
            assert (root_ok / "Applications/Dynamic Island.app/Contents/MacOS/DynamicIsland").read_text() == "V1_APP"
            assert not list((root_ok / "Applications").glob(".stage-di.*")), "fresh install left stage dir behind!"
            assert not (root_ok / "private/var/db/unixnu/dynamic-island/.maintenance").exists()

            # (c) Successful upgrade (HAD_APP==1) -> displaced v1 verified & cleaned cleanly!
            cleanup_holders(pids_ok)
            (root_ok / "stage/sheng-dynamic-islandd").write_text("dmn-v2"); (root_ok / "stage/sheng-dynamic-islandd").chmod(0o755)
            app_src_v2 = root_ok / "stage_src_v2"
            make_valid_bundle(app_src_v2 / "Dynamic Island.app", "V2_APP", "org.unixnu.dynamic-island", compile_real_holder=True)
            app_tar_v2 = root_ok / "stage/app_v2.tar"
            subprocess.run(["tar", "-C", str(app_src_v2), "-cf", str(app_tar_v2), "Dynamic Island.app"], check=True)
            r_upg = subprocess.run(
                ["/bin/bash", "-s", "--", str(root_ok / "private/var/db/.sheng-dynamic-island-deploy.lock"),
                 str(root_ok / "stage"),
                 sha(root_ok / "stage/sheng-dynamic-island"), sha(root_ok / "stage/sheng-dynamic-islandd"),
                 sha(root_ok / "stage/org.unixnu.dynamic-islandd.plist"),
                 sha(root_ok / "stage/org.unixnu.dynamic-island-menubar.plist"),
                 "app_v2.tar", sha(app_tar_v2)],
                input=script_ok, env=env_ok, capture_output=True, text=True, timeout=20,
            )
            assert r_upg.returncode == 0 and "installed dynamic-island userland cleanly" in r_upg.stdout, \
                f"Upgrade failed: rc={r_upg.returncode} out={r_upg.stdout} err={r_upg.stderr}"
            assert (root_ok / "Applications/Dynamic Island.app/Contents/MacOS/DynamicIsland").read_text() == "V2_APP"
            assert (root_ok / "private/var/ngpu/bin/sheng-dynamic-islandd").read_text() == "dmn-v2"
            assert not list((root_ok / "Applications").glob(".stage-di.*")), "upgrade left stage dir behind!"
            assert not list((root_ok / "private/var/ngpu/bin").glob(".backup-di-*")), "upgrade left backup dir behind!"

            # (d) R3-B1: Displaced bundle deleted right before Step 5 commit -> MUST abort BEFORE announcing success
            # AND preserve recovery artifacts!
            cleanup_holders(pids_ok)
            script_tamper = script_ok.replace(
                "reactivate_menubar_agents\n",
                'reactivate_menubar_agents\nrm -rf -- "${APP_STAGE_DIR}/${APP_NAME}"\n',
                1,
            )
            r_b1_pre = subprocess.run(
                ["/bin/bash", "-s", "--", str(root_ok / "private/var/db/.sheng-dynamic-island-deploy.lock"),
                 str(root_ok / "stage"),
                 sha(root_ok / "stage/sheng-dynamic-island"), sha(root_ok / "stage/sheng-dynamic-islandd"),
                 sha(root_ok / "stage/org.unixnu.dynamic-islandd.plist"),
                 sha(root_ok / "stage/org.unixnu.dynamic-island-menubar.plist"),
                 "app_v2.tar", sha(app_tar_v2)],
                input=script_tamper, env=env_ok, capture_output=True, text=True, timeout=20,
            )
            assert r_b1_pre.returncode != 0
            assert "installed dynamic-island userland cleanly" not in r_b1_pre.stdout, \
                "R3-B1: announced clean install despite missing displaced bundle!"
            assert "stage directory verification failed before commit" in r_b1_pre.stderr
            assert (root_ok / "private/var/db/unixnu/dynamic-island/.maintenance").exists()
            assert list((root_ok / "private/var/ngpu/bin").glob(".backup-di-*"))
        finally:
            cleanup_holders(pids_ok)

        # (d2) R4-M1 + R5-M1 + R5-m1 (4):
        # - fresh_stray_sibling: rolls back Dynamic Island.app AND preserves unexpected_stray.txt intact + .maintenance!
        # - committed_rm_fail: committed stage removal failure on upgrade MUST exit 1, NEVER print clean banner,
        #   AND MUST preserve BK intact (R5-M1)!
        for m1_case in ("fresh_stray_sibling", "committed_rm_fail", "late_upgrade_sibling"):
            root_m1 = make_sandbox(f"r4_m1_{m1_case}")
            helper_m1 = build_sandbox_helper(tdir, root_m1, root_m1 / "prefs", f"helper_m1_{m1_case}")
            mdir_m1 = tdir / f"m_m1_{m1_case}"
            lc_state_m1 = root_m1 / "lc_state"
            lc_state_m1.write_text("")
            pids_m1 = install_mock_cmds(
                mdir_m1, root_m1, lc_state_m1, root_m1 / "lc.log",
                [("user501", "501", str(root_m1 / "Users/user501"))],
                spawn_ready_on_kickstart=True,
            )
            if m1_case != "fresh_stray_sibling":
                # Pre-populate existing CLI/app so BK is created during upgrade -> verify BK is preserved on stage rm failure!
                shutil.copy2(helper_m1, root_m1 / "private/var/ngpu/bin/sheng-dynamic-island")
                make_valid_bundle(root_m1 / "Applications/Dynamic Island.app", "PREV_APP", "org.unixnu.dynamic-island")
            shutil.copy2(helper_m1, root_m1 / "stage/sheng-dynamic-island")
            (root_m1 / "stage/sheng-dynamic-islandd").write_text("dmn"); (root_m1 / "stage/sheng-dynamic-islandd").chmod(0o755)
            (root_m1 / "stage/org.unixnu.dynamic-islandd.plist").write_bytes((HERE / "org.unixnu.dynamic-islandd.plist").read_bytes())
            (root_m1 / "stage/org.unixnu.dynamic-island-menubar.plist").write_bytes((HERE / "org.unixnu.dynamic-island-menubar.plist").read_bytes())
            app_src_m1 = root_m1 / "src_m1"
            make_valid_bundle(app_src_m1 / "Dynamic Island.app", "M1_APP", "org.unixnu.dynamic-island", compile_real_holder=True)
            app_tar_m1 = root_m1 / "stage/app_m1.tar"
            subprocess.run(["tar", "-C", str(app_src_m1), "-cf", str(app_tar_m1), "Dynamic Island.app"], check=True)
            scr_m1 = patch_locked_script_for_sandbox(locked_install, root_m1, uid_now, gid_now)
            scr_m1 = scr_m1.replace('if validate_uid "$CUID_TEST"; then', 'if false; then')
            if m1_case == "fresh_stray_sibling":
                scr_m1 = scr_m1.replace(
                    "reactivate_menubar_agents\n",
                    'reactivate_menubar_agents\nprintf "KEEP_STRAY" > "${APP_STAGE_DIR}/unexpected_stray.txt"\n',
                    1,
                )
            elif m1_case == "late_upgrade_sibling":
                scr_m1 = scr_m1.replace(
                    "COMMITTED=1\n",
                    'COMMITTED=1\nprintf KEEP_LATE > "${APP_STAGE_DIR}/late"\n', 1)
            else:
                scr_m1 = scr_m1.replace(
                    "COMMITTED=1\n",
                    'COMMITTED=1\nremove_app_stage_committed() { return 1; }\n',
                    1,
                )
            try:
                r_m1 = subprocess.run(
                    ["/bin/bash", "-s", "--", str(root_m1 / "private/var/db/.sheng-dynamic-island-deploy.lock"),
                     str(root_m1 / "stage"),
                     sha(root_m1 / "stage/sheng-dynamic-island"), sha(root_m1 / "stage/sheng-dynamic-islandd"),
                     sha(root_m1 / "stage/org.unixnu.dynamic-islandd.plist"),
                     sha(root_m1 / "stage/org.unixnu.dynamic-island-menubar.plist"),
                     "app_m1.tar", sha(app_tar_m1)],
                    input=scr_m1, env=dict(os.environ, PATH=f"{mdir_m1}:{os.environ['PATH']}"),
                    capture_output=True, text=True, timeout=20,
                )
                assert r_m1.returncode != 0, f"R4-M1 {m1_case} must fail, got rc=0"
                assert "installed dynamic-island userland cleanly" not in r_m1.stdout, \
                    f"R4-M1 {m1_case} falsely announced clean install!"
                if m1_case == "fresh_stray_sibling":
                    assert "stage directory verification failed before commit" in r_m1.stderr
                    assert not (root_m1 / "Applications/Dynamic Island.app").exists(), \
                        "R4-M1 pre-commit stray sibling failure should roll back fresh install!"
                    stray_hits = list((root_m1 / "Applications").glob(".stage-di.*/unexpected_stray.txt"))
                    assert len(stray_hits) == 1 and stray_hits[0].read_text() == "KEEP_STRAY", \
                        f"R5-M1/R5-m1: unexpected sibling was deleted during pre-commit rollback! hits={stray_hits}"
                    assert (root_m1 / "private/var/db/unixnu/dynamic-island/.maintenance").exists(), \
                        "R5-M1: incomplete rollback stage cleanup must retain .maintenance!"
                else:
                    assert "preserving backup" in r_m1.stderr and "post-commit cleanup was incomplete" in r_m1.stderr
                    if m1_case == "late_upgrade_sibling":
                        late = list((root_m1 / "Applications").glob(".stage-di.*/late"))
                        assert len(late) == 1 and late[0].read_text() == "KEEP_LATE"
                        assert not (late[0].parent / "Dynamic Island.app").exists()
                    bks_left = list((root_m1 / "private/var/ngpu/bin").glob(".backup-di-*"))
                    assert len(bks_left) == 1, f"R5-M1: BK must be preserved when APP_STAGE_DIR removal fails! bks={bks_left}"
            finally:
                cleanup_holders(pids_m1)

        # (e) R3-B1 + R4-M1 + R4-M12: Isolated COMMITTED==1 branch tests for missing, regfile, wrong_id (with REAL matching
        # dev/ino so ID mismatch is what rejects it!), fresh_stray (HAD_APP==0 with unrelated sibling), AND valid_match control!
        for b1_case in ("missing", "regfile", "wrong_id", "fresh_stray", "valid_match"):
            root_c1 = make_sandbox(f"b1_commit_{b1_case}")
            helper_c1 = build_sandbox_helper(tdir, root_c1, root_c1 / "prefs", f"helper_c1_{b1_case}")
            stg_c1 = root_c1 / "Applications/.stage-c1"
            stg_c1.mkdir(mode=0o700)
            bk_c1 = root_c1 / "private/var/ngpu/bin/.backup-c1"
            bk_c1.mkdir(mode=0o700)
            had_app_v = 0 if b1_case == "fresh_stray" else 1
            orig_dev, orig_ino = 1, 9999999
            if b1_case == "regfile":
                (stg_c1 / "Dynamic Island.app").write_text("not-a-dir")
            elif b1_case == "fresh_stray":
                (stg_c1 / "unrelated_sibling.txt").write_text("stray")
            elif b1_case == "wrong_id":
                make_valid_bundle(stg_c1 / "Dynamic Island.app", "X", "com.wrong.displaced")
                st_w = os.stat(stg_c1 / "Dynamic Island.app")
                orig_dev, orig_ino = st_w.st_dev, st_w.st_ino
            elif b1_case == "valid_match":
                make_valid_bundle(stg_c1 / "Dynamic Island.app", "OK", "org.unixnu.dynamic-island")
                st_v = os.stat(stg_c1 / "Dynamic Island.app")
                orig_dev, orig_ino = st_v.st_dev, st_v.st_ino
            rb_c1 = patch_locked_script_for_sandbox(locked_install, root_c1, uid_now, gid_now)
            rb_c1 = rb_c1[:rb_c1.index("trap rollback EXIT") + len("trap rollback EXIT\n")]
            drv_c1 = (
                rb_c1
                + f'OPS_HELPER="{helper_c1}"; OPS_HELPER_VERIFIED=1\n'
                + f'COMMITTED=1; HAD_APP={had_app_v}; ORIG_APP_DEV={orig_dev}; ORIG_APP_INO={orig_ino}\n'
                + f'APP_STAGE_DIR="{stg_c1}"; BK="{bk_c1}"\nexit 0\n'
            )
            r_c1 = subprocess.run(
                ["/bin/bash", "-s", "--", str(root_c1 / "private/var/db/.sheng-dynamic-island-deploy.lock"),
                 "s", "a", "b", "c", "d", "e", "f"],
                input=drv_c1, capture_output=True, text=True, timeout=15,
            )
            if b1_case == "valid_match":
                assert r_c1.returncode == 0, f"R4-M12 COMMITTED==1 positive control failed: {r_c1.stderr}"
                assert not stg_c1.exists() and not bk_c1.exists()
            else:
                assert r_c1.returncode == 1, f"R3-B1 COMMITTED==1/{b1_case} must fail with rc=1, got {r_c1.returncode}"
                assert stg_c1.exists() and bk_c1.exists(), \
                    f"R3-B1 COMMITTED==1/{b1_case} must preserve BOTH stage and BK!"

        # (f) R4-M4: Early rollback (BASELINE_CAPTURED==0, HAD_APP==0) with reactivation failure MUST verify & quiesce
        # an existing managed bundle at APP_DST rather than skipping quiescence!
        root_m4 = make_sandbox("r4_m4_early_reactivate_fail")
        helper_m4 = build_sandbox_helper(tdir, root_m4, root_m4 / "prefs", "helper_m4")
        app_m4 = root_m4 / "Applications/Dynamic Island.app"
        make_valid_bundle(app_m4, "EXISTING_M4", "org.unixnu.dynamic-island")
        st_m4 = os.stat(app_m4)
        qlog_m4 = root_m4 / "qhelper.log"
        qwrap_m4 = root_m4 / "qhelper_wrap.sh"
        qwrap_m4.write_text(textwrap.dedent(f"""\
            #!/bin/bash
            printf 'CALL:%s\\n' "$*" >> "{qlog_m4}"
            exec "{helper_m4}" "$@"
        """))
        qwrap_m4.chmod(0o700)
        rb_m4 = patch_locked_script_for_sandbox(locked_install, root_m4, uid_now, gid_now)
        rb_m4 = rb_m4[:rb_m4.index("trap rollback EXIT") + len("trap rollback EXIT\n")]
        drv_m4 = (
            rb_m4
            + f'OPS_HELPER="{qwrap_m4}"; OPS_HELPER_VERIFIED=1\n'
            + 'DATA_HIERARCHY_TRUSTED=1; BASELINE_CAPTURED=0; HAD_APP=0; MAINTENANCE_OWNED_BY_US=1\n'
            + 'reactivate_menubar_agents() { return 1; }\n'
            + 'exit 1\n'
        )
        r_m4 = subprocess.run(
            ["/bin/bash", "-s", "--", str(root_m4 / "private/var/db/.sheng-dynamic-island-deploy.lock"),
             "s", "a", "b", "c", "d", "e", "f"],
            input=drv_m4, capture_output=True, text=True, timeout=15,
        )
        assert r_m4.returncode != 0
        qlog_txt = qlog_m4.read_text()
        assert f"--internal-verify-bundle-id {root_m4}/Applications Dynamic Island.app --expect-dev-ino {st_m4.st_dev} {st_m4.st_ino}" in qlog_txt, qlog_txt
        assert f"--internal-quiesce-procs {root_m4}/Applications Dynamic Island.app --expect-dev-ino {st_m4.st_dev} {st_m4.st_ino}" in qlog_txt, qlog_txt
        assert (root_m4 / "private/var/db/unixnu/dynamic-island/.maintenance").exists()

        # R6-M4: retain the marker through a rejected stage. After a release, even
        # failed sentinel restoration must drain a real, verified GUI executable.
        mdir_m4 = tdir / "m_recover"
        pids_m4 = install_mock_cmds(mdir_m4, root_m4, root_m4 / "lc_state", root_m4 / "lc.log",
                                    [("user501", "501", str(root_m4 / "Users/user501"))],
                                    spawn_ready_on_kickstart=True)
        gui = app_m4 / "Contents/Helpers/DynamicIslandMenuBar.app/Contents/MacOS/DynamicIslandMenuBar"
        subprocess.run(["xcrun", "clang", "-O1", str(holder_src), "-o", str(gui)], check=True, timeout=15)
        for case in ("stray", "sentinel_failure", "post_activation"):
            marker = root_m4 / "private/var/db/unixnu/dynamic-island/.maintenance"
            if marker.exists():
                marker.unlink()
            stage = root_m4 / "Applications" / (".stage-" + case)
            stage.mkdir(mode=0o700)
            backup = root_m4 / ("backup-" + case)
            backup.mkdir()
            dropped = root_m4 / ("released-" + case)
            if case == "stray":
                (stage / "late").write_text("keep")
            qlog_m4.write_text("")
            release = (f'remove_maintenance_sentinel() {{ rm -f "$MAINT_FILE" && touch "{dropped}"; }}\n'
                       f'reactivate_menubar_agents() {{ "{mdir_m4}/launchctl" kickstart -k gui/501/agent || return 1; ')
            if case == "sentinel_failure":
                release += 'write_maintenance_sentinel() { return 1; }; return 1; }\n'
            else:
                release += 'return 0; }\n'
            if case == "post_activation":
                release += 'remove_dir_checked() { [ "$1" != "$BK" ]; }\n'
            driver = (rb_m4 + f'OPS_HELPER="{qwrap_m4}"; OPS_HELPER_VERIFIED=1\n'
                      'DATA_HIERARCHY_TRUSTED=1; BASELINE_CAPTURED=0; MAINTENANCE_OWNED_BY_US=1\n'
                      f'APP_STAGE_DIR="{stage}"; BK="{backup}"\n' + release + 'exit 1\n')
            try:
                checked = subprocess.run(
                    ["/bin/bash", "-s", "--", str(root_m4 / "private/var/db/.sheng-dynamic-island-deploy.lock"),
                     "s", "a", "b", "c", "d", "e", "f"], input=driver, text=True, capture_output=True, timeout=15)
                assert checked.returncode != 0 and backup.is_dir() and "rollback incomplete" in checked.stderr, checked.stderr
                assert "--internal-quiesce-procs" in qlog_m4.read_text()
                if case == "stray":
                    assert marker.exists() and not dropped.exists() and (stage / "late").read_text() == "keep"
                    assert not pids_m4.exists()
                else:
                    assert dropped.exists() and not stage.exists()
                    live = pids_m4.read_text().split("|", 1)[0]
                    assert subprocess.run([str(holder_id_bin), "query", live], capture_output=True, timeout=2).returncode != 0
                    if case == "sentinel_failure":
                        assert not marker.exists() and "maintenance sentinel restoration failed" in checked.stderr
                    else:
                        assert marker.exists()
            finally:
                cleanup_holders(pids_m4)

        # (g) R4-m1: Mismatched CLI_SHA MUST fail BEFORE creating or chmodding ANY managed directory!
        root_m1_ord = tdir / "r4_m1_dir_order"
        for sub in ("private/var/db", "Library/LaunchDaemons", "Library/LaunchAgents", "Applications", "stage"):
            (root_m1_ord / sub).mkdir(parents=True, exist_ok=True)
        (root_m1_ord / "Applications").chmod(0o775)
        lk_ord = root_m1_ord / "private/var/db/.sheng-dynamic-island-deploy.lock"
        lk_ord.write_text(""); lk_ord.chmod(0o600)
        (root_m1_ord / "stage/sheng-dynamic-island").write_text("bad-cli")
        (root_m1_ord / "stage/sheng-dynamic-island").chmod(0o755)
        scr_ord = patch_locked_script_for_sandbox(locked_install, root_m1_ord, uid_now, gid_now)
        r_ord = subprocess.run(
            ["/bin/bash", "-s", "--", str(lk_ord), str(root_m1_ord / "stage"),
             "0" * 64, "b", "c", "d", "e", "f"],
            input=scr_ord, capture_output=True, text=True, timeout=15,
        )
        assert r_ord.returncode != 0 and "CLI sha mismatch" in r_ord.stderr
        assert not (root_m1_ord / "private/var/db/unixnu").exists(), "R4-m1: created unixnu dir before CLI_SHA verification!"
        assert not (root_m1_ord / "private/var/ngpu").exists(), "R4-m1: created ngpu dir before CLI_SHA verification!"
        print("PASS R3-B1 + R3-M4 + R3-M11 + R4-M1/M4/M12/m1 install, stage verification, early rollback quiesce & dir-order checks")

        # ------------------------------------------------------------------
        # Uninstall Test (M1 + M3 spaces & non-/Users active GUI + M4 typed pref + m2 0700 helper)
        # ------------------------------------------------------------------
        root4 = make_sandbox("uninst_full", extra_homes=["Users/Demo User", "custom_homes/ext503"])
        helper4 = build_sandbox_helper(tdir, root4, root4 / "prefs", "helper_u4")
        mdir4 = tdir / "m_uninst"
        lc_state4 = root4 / "lc_state"
        lc_log4 = root4 / "lc.log"
        lc_state4.write_text(
            "system/org.unixnu.dynamic-islandd\n"
            "gui/501/org.unixnu.dynamic-island-menubar\n"
            "gui/503/org.unixnu.dynamic-island-menubar\n"
        )
        # Hook: assert BOTH plists removed BEFORE bootout AND .maintenance EXISTS during bootout (R2 M13) + spawn late gui/502!
        hook4 = textwrap.dedent(f"""\
            if [ "$1" = "bootout" ]; then
              if [ -e "{root4}/Library/LaunchAgents/org.unixnu.dynamic-island-menubar.plist" ] || \
                 [ -e "{root4}/Library/LaunchDaemons/org.unixnu.dynamic-islandd.plist" ]; then
                echo "BUG: plists must be deleted BEFORE bootout!" >&2
                exit 98
              fi
              if [ ! -f "{root4}/private/var/db/unixnu/dynamic-island/.maintenance" ]; then
                echo "BUG: .maintenance must exist during bootout even when DATA_DIR started absent!" >&2
                exit 99
              fi
              echo "MAINT_SEEN" > "{root4}/maint_seen_during_bootout"
            fi
            if [ "$1" = "bootout" ] && [ "$2" = "gui/501/org.unixnu.dynamic-island-menubar" ] && [ ! -f "{root4}/spawned_502" ]; then
              touch "{root4}/spawned_502"
              echo "gui/502/org.unixnu.dynamic-island-menubar" >> "{lc_state4}"
            fi
            if [ "$1" = "asuser" ]; then
              for udir in "{root4}/private/var/db/.sheng-di-uninst."*; do
                if [ -d "$udir" ] && [ -f "$udir/sheng-dynamic-island" ]; then
                  dm="$(stat -f '%Lp' "$udir")"
                  hm="$(stat -f '%Lp' "$udir/sheng-dynamic-island")"
                  if [ "$dm" = "700" ] && [ "$hm" = "700" ]; then
                    echo "M2_OK" > "{root4}/m2_checked"
                  fi
                fi
              done
            fi
        """)
        user_rows_4 = [
            ("user501", "501", str(root4 / "Users/Demo User")),       # M3: space in /Users path!
            ("user502", "502", str(root4 / "Users/user502")),
            ("user503", "503", str(root4 / "custom_homes/ext503")),   # M3: active GUI user outside /Users/*!
        ]
        install_mock_cmds(mdir4, root4, lc_state4, lc_log4, user_rows_4, extra_lc_hook=hook4)

        # Remove DATA_DIR beforehand to test M1 (recreates .maintenance when managed artifacts still exist!)
        shutil.rmtree(root4 / "private/var/db/unixnu/dynamic-island")
        (root4 / "private/var/db/unixnu/icon-cache-build").write_text("preserve-me")
        shutil.copy2(helper4, root4 / "private/var/ngpu/bin/sheng-dynamic-island")
        (root4 / "private/var/ngpu/bin/sheng-dynamic-islandd").write_text("dmn")
        (root4 / "Library/LaunchDaemons/org.unixnu.dynamic-islandd.plist").write_text("dp")
        (root4 / "Library/LaunchAgents/org.unixnu.dynamic-island-menubar.plist").write_text("ap")

        app4 = root4 / "Applications/Dynamic Island.app"
        make_valid_bundle(app4, "bin", "org.unixnu.dynamic-island")
        # M1: Also drop an orphaned interrupted quarantine to confirm retry convergence!
        orphan4 = root4 / "Applications/.DynamicIsland.removing.7777.deadbeefcafebabe"
        make_valid_bundle(orphan4, "oldquar", "org.unixnu.dynamic-island")

        # Populate per-user artifacts AND distinct per-user preference files (user502 has already-absent pref
        # so mock defaults delete returns non-zero — exercising R3-M11 already-absent domain tolerance!).
        for uname, _, uhome in user_rows_4:
            hp = Path(uhome)
            (hp / "Library/Preferences/org.unixnu.dynamic-island.ui.plist").write_text("p")
            mlk = hp / "Library/Application Support/org.unixnu.dynamic-island/menubar.lock"
            mlk.write_text("")
            mlk.chmod(0o600)
            (hp / "Library/Application Support/org.unixnu.dynamic-island/menubar.ready").write_text("pid=99999\n")
            if uname != "user502":
                (root4 / "prefs" / f"{uname}.pref").write_text("true\n")

        # R3-M3 + R3-M11: Exercise SUPPLIED-helper selection (USER_HELPER_STAGE) while installed CLI_DST is an
        # incompatible canary that MUST NOT be executed (and MUST still be removed via --internal-remove-managed-bins!).
        uninst_canary = root4 / "OLD_INSTALLED_CLI_CANARY"
        (root4 / "private/var/ngpu/bin/sheng-dynamic-island").write_text(f"#!/bin/sh\necho BAD > '{uninst_canary}'\nexit 99\n")
        (root4 / "private/var/ngpu/bin/sheng-dynamic-island").chmod(0o755)
        shutil.copy2(helper4, root4 / "stage/sheng-dynamic-island")
        sup_sha4 = sha(root4 / "stage/sheng-dynamic-island")

        script4 = patch_locked_script_for_sandbox(locked_uninstall, root4, uid_now, gid_now)
        env4 = dict(os.environ, PATH=f"{mdir4}:{os.environ['PATH']}")
        r4 = subprocess.run(
            ["/bin/bash", "-s", "--", str(root4 / "private/var/db/.sheng-dynamic-island-deploy.lock"),
             str(root4 / "stage"), sup_sha4],
            input=script4, env=env4, capture_output=True, text=True, timeout=25,
        )
        assert r4.returncode == 0, f"uninstall failed: rc={r4.returncode}\nout={r4.stdout}\nerr={r4.stderr}"
        assert not uninst_canary.exists(), "R3-M3/M11: uninstall executed incompatible installed CLI instead of supplied helper!"
        assert not (root4 / "private/var/ngpu/bin/sheng-dynamic-island").exists()
        assert not (root4 / "private/var/ngpu/bin/sheng-dynamic-islandd").exists()
        assert (root4 / "private/var/ngpu/bin").is_dir(), "R3-B4: managed bin directory must be preserved!"
        assert not app4.exists() and not orphan4.exists(), "M1: canonical app and orphaned quarantine must both be removed"
        assert not (root4 / "private/var/db/unixnu/dynamic-island").exists()
        assert (root4 / "private/var/db/unixnu/icon-cache-build").read_text() == "preserve-me"
        assert (root4 / "private/var/db/.sheng-dynamic-island-deploy.lock").exists()
        for uname, _, uhome in user_rows_4:
            hp = Path(uhome)
            assert not (hp / "Library/Preferences/org.unixnu.dynamic-island.ui.plist").exists(), f"M3 residual plist for {uname}"
            assert not (hp / "Library/Application Support/org.unixnu.dynamic-island").exists(), f"M3 residual dir for {uname}"
            assert not (root4 / "prefs" / f"{uname}.pref").exists(), f"M13 pref not deleted for {uname}"
        assert lc_state4.read_text().strip() == ""
        assert (root4 / "m2_checked").exists() and (root4 / "m2_checked").read_text().strip() == "M2_OK", \
            "m2: UNINST_STAGE and UNINST_HELPER must both be 0700 during uninstall"
        assert (root4 / "maint_seen_during_bootout").exists(), \
            "R2 M13: .maintenance was not observed on disk during bootout when DATA_DIR started missing!"
        print("PASS deploy --uninstall: supplied helper + already-absent defaults + M1/M3/M4/m2 + R3-B4 bin removal")

        # ------------------------------------------------------------------
        # R3-B3 + R3-B4 + R3-M3 + R3-M11 Uninstall Guard Regressions:
        # (a) Redirected symlink /private/var/ngpu aborts uninstall BEFORE fallback or file removal!
        # (b) Incompatible installed CLI fallback (lacking --internal-capabilities) aborts BEFORE mutations!
        # (c) Unrelated Dynamic Island.app with a LIVE running process aborts BEFORE signaling or deletion!
        # (d) Failed defaults delete leaving residual pref key fails --internal-check-pref-absent!
        # ------------------------------------------------------------------
        # (a) R3-B4: symlinked /private/var/ngpu
        root_u_sym = make_sandbox("uninst_b4_sym")
        shutil.rmtree(root_u_sym / "private/var/ngpu")
        outside_u = root_u_sym / "outside_bin_target"
        (outside_u / "bin").mkdir(parents=True)
        (outside_u / "bin/sheng-dynamic-island").write_text("DO_NOT_DELETE")
        os.symlink(outside_u, root_u_sym / "private/var/ngpu")
        mdir_us = tdir / "m_u_sym"
        install_mock_cmds(mdir_us, root_u_sym, root_u_sym / "lc_state", root_u_sym / "lc.log",
                          [("user501", "501", str(root_u_sym / "Users/user501"))])
        script_us = patch_locked_script_for_sandbox(locked_uninstall, root_u_sym, uid_now, gid_now)
        r_us = subprocess.run(
            ["/bin/bash", "-s", "--", str(root_u_sym / "private/var/db/.sheng-dynamic-island-deploy.lock"), "", ""],
            input=script_us, env=dict(os.environ, PATH=f"{mdir_us}:{os.environ['PATH']}"),
            capture_output=True, text=True, timeout=15,
        )
        assert r_us.returncode != 0 and "unsafe symlink" in r_us.stderr
        assert (outside_u / "bin/sheng-dynamic-island").read_text() == "DO_NOT_DELETE"

        # (b) R3-M3: incompatible installed CLI fallback (lacks --internal-capabilities)
        root_u_inc = make_sandbox("uninst_m3_incompat")
        (root_u_inc / "private/var/ngpu/bin/sheng-dynamic-island").write_text("#!/bin/sh\nexit 2\n")
        (root_u_inc / "private/var/ngpu/bin/sheng-dynamic-island").chmod(0o755)
        (root_u_inc / "Library/LaunchAgents/org.unixnu.dynamic-island-menubar.plist").write_text("KEEP_APLIST")
        mdir_ui = tdir / "m_u_inc"
        install_mock_cmds(mdir_ui, root_u_inc, root_u_inc / "lc_state", root_u_inc / "lc.log",
                          [("user501", "501", str(root_u_inc / "Users/user501"))])
        script_ui = patch_locked_script_for_sandbox(locked_uninstall, root_u_inc, uid_now, gid_now)
        r_ui = subprocess.run(
            ["/bin/bash", "-s", "--", str(root_u_inc / "private/var/db/.sheng-dynamic-island-deploy.lock"), "", ""],
            input=script_ui, env=dict(os.environ, PATH=f"{mdir_ui}:{os.environ['PATH']}"),
            capture_output=True, text=True, timeout=15,
        )
        assert r_ui.returncode != 0 and "lacks required internal capability" in r_ui.stderr
        assert (root_u_inc / "Library/LaunchAgents/org.unixnu.dynamic-island-menubar.plist").read_text() == "KEEP_APLIST"

        # (c) R3-B3: Uninstall encountering unrelated Dynamic Island.app with a LIVE running process!
        root_u_unrel = make_sandbox("uninst_b3_live")
        helper_uu = build_sandbox_helper(tdir, root_u_unrel, root_u_unrel / "prefs", "helper_uu")
        mdir_uu = tdir / "m_u_unrel"
        (root_u_unrel / "lc_state").write_text("")
        install_mock_cmds(mdir_uu, root_u_unrel, root_u_unrel / "lc_state", root_u_unrel / "lc.log",
                          [("user501", "501", str(root_u_unrel / "Users/user501"))])
        unrel_u_app = root_u_unrel / "Applications/Dynamic Island.app"
        make_valid_bundle(unrel_u_app, "UNREL", "com.thirdparty.other")
        shutil.copy2(live_dummy_bin, unrel_u_app / "Contents/MacOS/DynamicIsland")
        (unrel_u_app / "Contents/MacOS/DynamicIsland").chmod(0o755)
        shutil.copy2(helper_uu, root_u_unrel / "stage/sheng-dynamic-island")
        script_uu = patch_locked_script_for_sandbox(locked_uninstall, root_u_unrel, uid_now, gid_now)
        u_live_proc = subprocess.Popen([str(unrel_u_app / "Contents/MacOS/DynamicIsland")], stdout=subprocess.PIPE, text=True)
        try:
            assert read_line_bounded(u_live_proc.stdout, 5.0) == "LIVE"
            r_uu = subprocess.run(
                ["/bin/bash", "-s", "--", str(root_u_unrel / "private/var/db/.sheng-dynamic-island-deploy.lock"),
                 str(root_u_unrel / "stage"), sha(root_u_unrel / "stage/sheng-dynamic-island")],
                input=script_uu, env=dict(os.environ, PATH=f"{mdir_uu}:{os.environ['PATH']}"),
                capture_output=True, text=True, timeout=15,
            )
            assert r_uu.returncode != 0 and "CFBundleIdentifier verification failed" in r_uu.stderr
            assert u_live_proc.poll() is None, "R3-B3: uninstall signaled a live process belonging to an unrelated app!"
            assert unrel_u_app.exists()
        finally:
            if u_live_proc.poll() is None:
                u_live_proc.kill()
                u_live_proc.wait()

        # (d) R3-M11 + R4-M12: Simulated defaults delete failure leaving residual pref -> assert EXACT
        # --internal-check-pref-absent failure reason (while confirming filesystem paths were cleaned)!
        root_u_pf = make_sandbox("uninst_m11_pref_fail")
        helper_upf = build_sandbox_helper(tdir, root_u_pf, root_u_pf / "prefs", "helper_upf")
        mdir_upf = tdir / "m_u_pf"
        (root_u_pf / "lc_state").write_text("")
        install_mock_cmds(mdir_upf, root_u_pf, root_u_pf / "lc_state", root_u_pf / "lc.log",
                          [("user501", "501", str(root_u_pf / "Users/user501"))])
        (root_u_pf / "prefs/user501.pref").write_text("true\n")
        (root_u_pf / "prefs/fail_delete_user501").write_text("1")
        shutil.copy2(helper_upf, root_u_pf / "stage/sheng-dynamic-island")
        script_upf = patch_locked_script_for_sandbox(locked_uninstall, root_u_pf, uid_now, gid_now)
        r_upf = subprocess.run(
            ["/bin/bash", "-s", "--", str(root_u_pf / "private/var/db/.sheng-dynamic-island-deploy.lock"),
             str(root_u_pf / "stage"), sha(root_u_pf / "stage/sheng-dynamic-island")],
            input=script_upf, env=dict(os.environ, PATH=f"{mdir_upf}:{os.environ['PATH']}"),
            capture_output=True, text=True, timeout=15,
        )
        assert r_upf.returncode == 1 and "residual pref remains in --internal-check-pref-absent" in r_upf.stderr, \
            f"R3-M11/R4-M12 expected exact pref-absent failure, got rc={r_upf.returncode} err={r_upf.stderr!r}"
        assert not (root_u_pf / "Users/user501/Library/Application Support/org.unixnu.dynamic-island").exists()

        # (e) R4-M5: Inactive /Users/* account with symlink OR regular file home MUST fail closed;
        # genuinely absent /Users/* home MUST be confirmed ENOENT and succeed!
        for m5_case in ("symlink", "regfile", "absent"):
            root_m5 = make_sandbox(f"uninst_r4_m5_{m5_case}")
            helper_m5 = build_sandbox_helper(tdir, root_m5, root_m5 / "prefs", f"helper_m5_{m5_case}")
            mdir_m5 = tdir / f"m_m5_{m5_case}"
            (root_m5 / "lc_state").write_text("NODOMAIN:gui/509/org.unixnu.dynamic-island-menubar\n")
            bad_home = root_m5 / "Users/inactive509"
            if m5_case == "symlink":
                os.symlink(root_m5 / "Users/user501", bad_home)
            elif m5_case == "regfile":
                bad_home.write_text("not-a-dir")
            install_mock_cmds(mdir_m5, root_m5, root_m5 / "lc_state", root_m5 / "lc.log",
                              [("user501", "501", str(root_m5 / "Users/user501")),
                               ("user509", "509", str(bad_home))])
            shutil.copy2(helper_m5, root_m5 / "stage/sheng-dynamic-island")
            scr_m5 = patch_locked_script_for_sandbox(locked_uninstall, root_m5, uid_now, gid_now)
            r_m5 = subprocess.run(
                ["/bin/bash", "-s", "--", str(root_m5 / "private/var/db/.sheng-dynamic-island-deploy.lock"),
                 str(root_m5 / "stage"), sha(root_m5 / "stage/sheng-dynamic-island")],
                input=scr_m5, env=dict(os.environ, PATH=f"{mdir_m5}:{os.environ['PATH']}"),
                capture_output=True, text=True, timeout=15,
            )
            if m5_case == "absent":
                assert r_m5.returncode == 0, f"R4-M5 genuinely absent inactive home should succeed: rc={r_m5.returncode} err={r_m5.stderr}"
            elif m5_case == "symlink":
                assert r_m5.returncode != 0 and "invalid or symlink home directory" in r_m5.stderr, \
                    f"R4-M5 inactive symlink home must fail with symlink diagnostic: rc={r_m5.returncode} err={r_m5.stderr!r}"
            else:
                assert r_m5.returncode != 0 and "non-directory home path" in r_m5.stderr, \
                    f"R4-M5 inactive regfile home must fail with non-dir diagnostic: rc={r_m5.returncode} err={r_m5.stderr!r}"

        # (f) R5-M5: Non-directory ancestor at Library (ENOTDIR) introduced right before final 4-path check
        # MUST fail closed via native --internal-verify-user-cleaned (NOT pass silently like shell -e/-L)!
        root_r5m5 = make_sandbox("uninst_r5_m5_enotdir")
        helper_r5m5 = build_sandbox_helper(tdir, root_r5m5, root_r5m5 / "prefs", "helper_r5m5")
        mdir_r5m5 = tdir / "m_r5m5"
        (root_r5m5 / "lc_state").write_text("")
        install_mock_cmds(mdir_r5m5, root_r5m5, root_r5m5 / "lc_state", root_r5m5 / "lc.log",
                          [("user501", "501", str(root_r5m5 / "Users/user501"))])
        # Replace defaults mock so right after clean_user_home runs, Library becomes a regular file (ENOTDIR)!
        (mdir_r5m5 / "defaults").write_text(textwrap.dedent(f"""\
            #!/bin/bash
            set -euo pipefail
            rm -rf -- "{root_r5m5}/Users/user501/Library"
            printf 'not-a-dir' > "{root_r5m5}/Users/user501/Library"
            exit 0
        """))
        (mdir_r5m5 / "defaults").chmod(0o755)
        shutil.copy2(helper_r5m5, root_r5m5 / "stage/sheng-dynamic-island")
        scr_r5m5 = patch_locked_script_for_sandbox(locked_uninstall, root_r5m5, uid_now, gid_now)
        r_r5m5 = subprocess.run(
            ["/bin/bash", "-s", "--", str(root_r5m5 / "private/var/db/.sheng-dynamic-island-deploy.lock"),
             str(root_r5m5 / "stage"), sha(root_r5m5 / "stage/sheng-dynamic-island")],
            input=scr_r5m5, env=dict(os.environ, PATH=f"{mdir_r5m5}:{os.environ['PATH']}"),
            capture_output=True, text=True, timeout=15,
        )
        assert r_r5m5.returncode != 0 and "residual user artifacts or inspection error" in r_r5m5.stderr, \
            f"R5-M5 ENOTDIR at Library must fail native final verification: rc={r_r5m5.returncode} err={r_r5m5.stderr!r}"

        # (g) R5-M10: Uninstall private helper stage removal failure MUST exit non-zero & NEVER announce clean uninstall!
        root_r5m10 = make_sandbox("uninst_r5_m10_stage_rm_fail")
        helper_r5m10 = build_sandbox_helper(tdir, root_r5m10, root_r5m10 / "prefs", "helper_r5m10")
        mdir_r5m10 = tdir / "m_r5m10"
        (root_r5m10 / "lc_state").write_text("")
        install_mock_cmds(mdir_r5m10, root_r5m10, root_r5m10 / "lc_state", root_r5m10 / "lc.log",
                          [("user501", "501", str(root_r5m10 / "Users/user501"))])
        shutil.copy2(helper_r5m10, root_r5m10 / "stage/sheng-dynamic-island")
        scr_r5m10 = patch_locked_script_for_sandbox(locked_uninstall, root_r5m10, uid_now, gid_now)
        step6_marker = "\n# R5-M10: Remove & confirm private UNINST_STAGE/UNINST_HELPER deletion BEFORE announcing clean uninstall!\n"
        assert step6_marker in scr_r5m10
        scr_r5m10 = scr_r5m10.replace(
            step6_marker,
            step6_marker + "remove_uninst_stage_checked() { return 1; }\n",
            1,
        )
        r_r5m10 = subprocess.run(
            ["/bin/bash", "-s", "--", str(root_r5m10 / "private/var/db/.sheng-dynamic-island-deploy.lock"),
             str(root_r5m10 / "stage"), sha(root_r5m10 / "stage/sheng-dynamic-island")],
            input=scr_r5m10, env=dict(os.environ, PATH=f"{mdir_r5m10}:{os.environ['PATH']}"),
            capture_output=True, text=True, timeout=15,
        )
        assert r_r5m10.returncode == 1, f"R5-M10: expected exit 1 on UNINST_STAGE rm failure, got rc={r_r5m10.returncode}"
        assert "failed to remove temporary helper stage" in r_r5m10.stderr, r_r5m10.stderr
        assert "uninstalled dynamic-island userland components cleanly" not in r_r5m10.stdout, \
            f"R5-M10: announced clean uninstall despite stage removal failure! out={r_r5m10.stdout!r}"
        # Also test EXIT-trap path directly (rc=0 with UNINST_CLEANUP_DONE=0 and failing remove_uninst_stage_checked -> exit 1!)
        trap_prefix = scr_r5m10[:scr_r5m10.index("trap cleanup_uninst_helper EXIT") + len("trap cleanup_uninst_helper EXIT\n")]
        drv_trap = trap_prefix + 'UNINST_STAGE="/tmp/fake-stage"; remove_uninst_stage_checked() { return 1; }; exit 0\n'
        r_trap = subprocess.run(
            ["/bin/bash", "-s", "--", str(root_r5m10 / "private/var/db/.sheng-dynamic-island-deploy.lock"), "", ""],
            input=drv_trap, capture_output=True, text=True, timeout=10,
        )
        assert r_trap.returncode == 1 and "failed to remove temporary uninstall helper stage" in r_trap.stderr, \
            f"R5-M10 EXIT trap masked cleanup failure: rc={r_trap.returncode} err={r_trap.stderr!r}"
        print("PASS R3-B3/B4/M3/M11 + R4-M5/M12 + R5-M5/M10 uninstall guards (symlink ngpu, incompat fallback, live unrelated app, residual pref, inactive home, ENOTDIR, stage cleanup)")

        # 6. m6: REMOTE_STATUS propagates non-zero --status exit code transparently
        m6_root = tdir / "m6_status"
        (m6_root / "bin").mkdir(parents=True)
        fake_cli = m6_root / "bin/sheng-dynamic-island"
        fake_cli.write_text("#!/bin/sh\necho 'state_summary: kernel_fault'\nexit 4\n")
        fake_cli.chmod(0o755)
        rs_patched = remote_status.replace("/private/var/ngpu/bin/sheng-dynamic-island", str(fake_cli))
        rs_patched = rs_patched.replace("/private/var/db/unixnu/dynamic-island/.maintenance", str(m6_root / ".maintenance"))
        r_rs = subprocess.run(["/bin/bash", "-c", rs_patched], capture_output=True, text=True, timeout=10)
        assert r_rs.returncode == 4, f"m6: expected propagated exit code 4, got {r_rs.returncode}"
        assert "state_summary: kernel_fault" in r_rs.stdout and "daemon_print_rc=" in r_rs.stdout
        print("PASS m6 REMOTE_STATUS propagates non-zero --status exit code transparently")


def main() -> int:
    test_plists()
    kernel_preinit, kernel_unsupported = test_c_core_daemon_and_quiesce_asan()
    test_swift_shared_client(kernel_preinit, kernel_unsupported)
    test_deploy_and_uninstall_scripts()
    print("PASS: all dynamic-island userland host checks passed")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
