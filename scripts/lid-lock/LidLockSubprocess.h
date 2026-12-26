// SPDX-License-Identifier: BSD-2-Clause-Patent
#ifndef SHENG_LID_LOCK_SUBPROCESS_H
#define SHENG_LID_LOCK_SUBPROCESS_H

#include <errno.h>
#include <fcntl.h>
#include <poll.h>
#include <signal.h>
#include <spawn.h>
#include <stdatomic.h>
#include <stdint.h>
#include <stdlib.h>
#include <string.h>
#include <sys/wait.h>
#include <time.h>
#include <unistd.h>

#ifdef __APPLE__
#include <crt_externs.h>
#else
extern char **environ;
#endif

enum lid_lock_exec_rc {
    LidLockExecOk = 0,
    LidLockExecBadArgs = 1,
    LidLockExecSpawnError = 2,
    LidLockExecTimeout = 3,
    LidLockExecTooLarge = 4,
    LidLockExecNonZero = 5,
    LidLockExecSignaled = 6,
    LidLockExecReadError = 7,
    LidLockExecCanceled = 8
};

static inline uint64_t lid_lock_add_ms(uint64_t a, uint64_t b) {
    return (UINT64_MAX - a < b) ? UINT64_MAX : (a + b);
}

static inline int lid_lock_monotonic_ms(uint64_t *out_ms) {
    if (!out_ms) return 0;
    struct timespec ts = {0, 0};
    if (clock_gettime(CLOCK_MONOTONIC, &ts) != 0) return 0;
    if (ts.tv_sec < 0 || ts.tv_nsec < 0) return 0;
    const uint64_t sec = (uint64_t)ts.tv_sec;
    if (sec > UINT64_MAX / 1000ull) return 0;
    *out_ms = lid_lock_add_ms(sec * 1000ull, (uint64_t)(ts.tv_nsec / 1000000L));
    return 1;
}

static inline int lid_lock_normalize_fd_above_stdio(int *fd) {
    if (*fd > 2) return 0;
    int new_fd = fcntl(*fd, F_DUPFD_CLOEXEC, 3);
    if (new_fd < 0) return -1;
    close(*fd);
    *fd = new_fd;
    return 0;
}

// Checks whether the child leader has exited WITHOUT reaping it (keeps PID/PGID reserved).
static inline int lid_lock_poll_leader_nowait(pid_t pid, int *leader_exited, int *ownership_lost) {
    if (*leader_exited) return 1;
    if (*ownership_lost) return 0;
    for (;;) {
        siginfo_t si;
        memset(&si, 0, sizeof(si));
        int wr = waitid(P_PID, (id_t)pid, &si, WEXITED | WNOHANG | WNOWAIT);
        if (wr == 0) {
            if (si.si_pid == pid) {
                *leader_exited = 1;
                return 1;
            }
            return 0;
        }
        if (errno == EINTR) {
            return 0;
        }
        *ownership_lost = 1;
        return 0;
    }
}

static inline int lid_lock_reap_once_bounded(pid_t pid, int *status, int *reaped, int *ownership_lost, uint64_t deadline_ms) {
    if (*reaped) return 1;
    if (*ownership_lost) return 0;
    for (;;) {
        int st = 0;
        pid_t r = waitpid(pid, &st, WNOHANG);
        if (r == pid) {
            if (status) *status = st;
            *reaped = 1;
            return 1;
        }
        if (r < 0) {
            if (errno != EINTR) {
                *ownership_lost = 1;
                return 0;
            }
        }
        uint64_t now = 0;
        if (!lid_lock_monotonic_ms(&now) || now >= deadline_ms) return 0;
        const struct timespec nap = {0, 10 * 1000 * 1000L};
        nanosleep(&nap, NULL);
    }
}

// Sends SIGTERM then unconditional SIGKILL to the process group WHILE leader PID/PGID
// is still pinned un-reaped via WNOWAIT, preventing PID reuse and lingering descendants.
static inline void lid_lock_terminate_group_bounded(
    pid_t pid,
    int *leader_exited,
    int *reaped,
    int *ownership_lost,
    int *status,
    uint64_t kill_grace_ms
) {
    if (pid <= 1 || *reaped || *ownership_lost) return;

    (void)kill(-pid, SIGTERM);
    uint64_t now = 0;
    if (lid_lock_monotonic_ms(&now)) {
        const uint64_t term_deadline = lid_lock_add_ms(now, kill_grace_ms);
        while (!*leader_exited && !*ownership_lost) {
            (void)lid_lock_poll_leader_nowait(pid, leader_exited, ownership_lost);
            if (*leader_exited || *ownership_lost) break;
            if (!lid_lock_monotonic_ms(&now) || now >= term_deadline) break;
            const struct timespec nap = {0, 10 * 1000 * 1000L};
            nanosleep(&nap, NULL);
        }
    }

    if (*ownership_lost) return;
    // Always send SIGKILL to the group before reaping so descendants ignoring SIGTERM die too.
    (void)kill(-pid, SIGKILL);

    if (lid_lock_monotonic_ms(&now)) {
        const uint64_t kill_deadline = lid_lock_add_ms(now, 1000ull);
        (void)lid_lock_reap_once_bounded(pid, status, reaped, ownership_lost, kill_deadline);
    }
}

static inline enum lid_lock_exec_rc lid_lock_run_capture(
    const char *const argv[],
    char *out,
    size_t out_cap,
    size_t *out_len,
    uint64_t timeout_ms,
    uint64_t kill_grace_ms,
    _Atomic int *cancel_flag,
    int *out_exit_code
) {
    if (out_len) *out_len = 0;
    if (out_exit_code) *out_exit_code = -1;
    if (!argv || !argv[0] || !out || out_cap < 2) return LidLockExecBadArgs;
    out[0] = '\0';
    if (cancel_flag && atomic_load(cancel_flag)) return LidLockExecCanceled;

    int pfd[2] = {-1, -1};
    if (pipe(pfd) != 0) return LidLockExecSpawnError;
    if (fcntl(pfd[0], F_SETFD, FD_CLOEXEC) != 0 ||
        fcntl(pfd[1], F_SETFD, FD_CLOEXEC) != 0 ||
        lid_lock_normalize_fd_above_stdio(&pfd[0]) != 0 ||
        lid_lock_normalize_fd_above_stdio(&pfd[1]) != 0) {
        close(pfd[0]);
        close(pfd[1]);
        return LidLockExecSpawnError;
    }
    int rflags = fcntl(pfd[0], F_GETFL, 0);
    if (rflags < 0 || fcntl(pfd[0], F_SETFL, rflags | O_NONBLOCK) != 0) {
        close(pfd[0]);
        close(pfd[1]);
        return LidLockExecSpawnError;
    }

    posix_spawn_file_actions_t fa;
    posix_spawnattr_t attr;
    if (posix_spawn_file_actions_init(&fa) != 0) {
        close(pfd[0]);
        close(pfd[1]);
        return LidLockExecSpawnError;
    }
    if (posix_spawnattr_init(&attr) != 0) {
        posix_spawn_file_actions_destroy(&fa);
        close(pfd[0]);
        close(pfd[1]);
        return LidLockExecSpawnError;
    }

    sigset_t def_sigs;
    sigset_t empty_mask;
    sigemptyset(&def_sigs);
    sigaddset(&def_sigs, SIGTERM);
    sigaddset(&def_sigs, SIGINT);
    sigaddset(&def_sigs, SIGHUP);
    sigaddset(&def_sigs, SIGQUIT);
    sigaddset(&def_sigs, SIGPIPE);
    sigemptyset(&empty_mask);

    short spawn_flags = POSIX_SPAWN_SETPGROUP | POSIX_SPAWN_SETSIGDEF | POSIX_SPAWN_SETSIGMASK;
#ifdef POSIX_SPAWN_CLOEXEC_DEFAULT
    spawn_flags |= POSIX_SPAWN_CLOEXEC_DEFAULT;
#endif

    if (posix_spawn_file_actions_addopen(&fa, STDIN_FILENO, "/dev/null", O_RDONLY, 0) != 0 ||
        posix_spawn_file_actions_adddup2(&fa, pfd[1], STDOUT_FILENO) != 0 ||
        posix_spawn_file_actions_adddup2(&fa, pfd[1], STDERR_FILENO) != 0 ||
        posix_spawn_file_actions_addclose(&fa, pfd[0]) != 0 ||
        posix_spawn_file_actions_addclose(&fa, pfd[1]) != 0 ||
        posix_spawnattr_setflags(&attr, spawn_flags) != 0 ||
        posix_spawnattr_setpgroup(&attr, 0) != 0 ||
        posix_spawnattr_setsigdefault(&attr, &def_sigs) != 0 ||
        posix_spawnattr_setsigmask(&attr, &empty_mask) != 0) {
        posix_spawnattr_destroy(&attr);
        posix_spawn_file_actions_destroy(&fa);
        close(pfd[0]);
        close(pfd[1]);
        return LidLockExecSpawnError;
    }

#ifdef __APPLE__
    char *const *envp = *_NSGetEnviron();
#else
    char *const *envp = environ;
#endif
    pid_t pid = -1;
    int spawn_err = posix_spawn(&pid, argv[0], &fa, &attr, (char *const *)argv, envp);
    posix_spawnattr_destroy(&attr);
    posix_spawn_file_actions_destroy(&fa);
    close(pfd[1]);
    if (spawn_err != 0 || pid <= 1) {
        close(pfd[0]);
        return LidLockExecSpawnError;
    }

    uint64_t start_ms = 0;
    int leader_exited = 0;
    int reaped = 0;
    int ownership_lost = 0;
    int status = 0;
    if (!lid_lock_monotonic_ms(&start_ms)) {
        lid_lock_terminate_group_bounded(pid, &leader_exited, &reaped, &ownership_lost, &status, kill_grace_ms);
        close(pfd[0]);
        return LidLockExecTimeout;
    }
    const uint64_t deadline_ms = lid_lock_add_ms(start_ms, timeout_ms);

    enum lid_lock_exec_rc rc = LidLockExecTimeout;
    size_t len = 0;
    int eof = 0;

    for (;;) {
        if (cancel_flag && atomic_load(cancel_flag)) {
            rc = LidLockExecCanceled;
            break;
        }
        uint64_t now_ms = 0;
        if (!lid_lock_monotonic_ms(&now_ms) || now_ms >= deadline_ms) {
            rc = LidLockExecTimeout;
            break;
        }
        (void)lid_lock_poll_leader_nowait(pid, &leader_exited, &ownership_lost);
        if (ownership_lost) {
            rc = LidLockExecReadError;
            break;
        }
        if (eof && leader_exited) {
            if (!lid_lock_monotonic_ms(&now_ms) || now_ms >= deadline_ms) {
                rc = LidLockExecTimeout;
                break;
            }
            rc = LidLockExecOk;
            break;
        }

        const uint64_t rem_ms = deadline_ms - now_ms;
        if (!eof) {
            const int wait_ms = (rem_ms > 20ull) ? 20 : (int)rem_ms;
            struct pollfd p = {pfd[0], POLLIN | POLLHUP | POLLERR, 0};
            int pr = poll(&p, 1, wait_ms);
            if (pr < 0) {
                if (errno == EINTR) continue;
                rc = LidLockExecReadError;
                break;
            }
            if (pr > 0) {
                for (;;) {
                    if (cancel_flag && atomic_load(cancel_flag)) {
                        rc = LidLockExecCanceled;
                        goto done;
                    }
                    if (!lid_lock_monotonic_ms(&now_ms) || now_ms >= deadline_ms) {
                        rc = LidLockExecTimeout;
                        goto done;
                    }
                    if (len >= out_cap - 1) {
                        char extra;
                        ssize_t n = read(pfd[0], &extra, 1);
                        if (n > 0) {
                            rc = LidLockExecTooLarge;
                            goto done;
                        }
                        if (n == 0) {
                            eof = 1;
                            break;
                        }
                        if (errno == EINTR) continue;
                        if (errno == EAGAIN || errno == EWOULDBLOCK) break;
                        rc = LidLockExecReadError;
                        goto done;
                    }
                    ssize_t n = read(pfd[0], out + len, (out_cap - 1) - len);
                    if (n > 0) {
                        len += (size_t)n;
                        continue;
                    }
                    if (n == 0) {
                        eof = 1;
                        break;
                    }
                    if (errno == EINTR) continue;
                    if (errno == EAGAIN || errno == EWOULDBLOCK) break;
                    rc = LidLockExecReadError;
                    goto done;
                }
            }
        } else {
            uint64_t sleep_ms = (rem_ms > 10ull) ? 10ull : rem_ms;
            const struct timespec nap = {0, (long)sleep_ms * 1000000L};
            nanosleep(&nap, NULL);
        }
    }

done:
    if (rc != LidLockExecOk) {
        lid_lock_terminate_group_bounded(pid, &leader_exited, &reaped, &ownership_lost, &status, kill_grace_ms);
    } else if (!reaped && !ownership_lost) {
        // Reap the leader exactly once after confirming EOF and deadline.
        (void)lid_lock_reap_once_bounded(pid, &status, &reaped, &ownership_lost, lid_lock_add_ms(deadline_ms, kill_grace_ms));
    }
    close(pfd[0]);
    out[len] = '\0';
    if (out_len) *out_len = len;
    if (rc != LidLockExecOk) return rc;
    if (!reaped) return LidLockExecTimeout;
    uint64_t done_ms = 0;
    if (!lid_lock_monotonic_ms(&done_ms) || done_ms >= lid_lock_add_ms(deadline_ms, kill_grace_ms)) {
        return LidLockExecTimeout;
    }
    if (WIFSIGNALED(status)) {
        if (out_exit_code) *out_exit_code = WTERMSIG(status);
        return LidLockExecSignaled;
    }
    if (!WIFEXITED(status)) return LidLockExecNonZero;
    const int code = WEXITSTATUS(status);
    if (out_exit_code) *out_exit_code = code;
    return (code == 0) ? LidLockExecOk : LidLockExecNonZero;
}

#endif
