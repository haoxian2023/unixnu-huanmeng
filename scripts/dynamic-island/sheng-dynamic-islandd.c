/* SPDX-License-Identifier: BSD-2-Clause-Patent */
#define _DARWIN_C_SOURCE 1

#include "DynamicIslandCore.h"

#include <errno.h>
#include <fcntl.h>
#include <launch.h>
#include <os/log.h>
#include <poll.h>
#include <signal.h>
#include <stdlib.h>
#include <string.h>
#include <sys/socket.h>
#include <unistd.h>

#ifdef SHENG_DI_USERLAND_TEST
#ifndef SHENG_DI_DAEMON_IDLE_MS
#define SHENG_DI_DAEMON_IDLE_MS 15000ull
#endif
#else
#ifdef SHENG_DI_DAEMON_IDLE_MS
#error "SHENG_DI_DAEMON_IDLE_MS override is forbidden in production builds"
#endif
#define SHENG_DI_DAEMON_IDLE_MS 15000ull
#endif

static volatile sig_atomic_t g_stop = 0;

static void handle_stop_signal(int sig) {
    (void)sig;
    g_stop = 1;
}

int main(void) {
    os_log_t log = os_log_create("org.unixnu.dynamic-islandd", "daemon");

    /* Ignore SIGPIPE so disconnected clients only yield EPIPE. */
    if (signal(SIGPIPE, SIG_IGN) == SIG_ERR) {
        os_log_error(log, "failed to ignore SIGPIPE");
        return 1;
    }

    struct sigaction sa;
    memset(&sa, 0, sizeof(sa));
    sa.sa_handler = handle_stop_signal;
    sigemptyset(&sa.sa_mask);
    sa.sa_flags = 0;
    (void)sigaction(SIGTERM, &sa, NULL);
    (void)sigaction(SIGINT, &sa, NULL);

    int *activated = NULL;
    size_t cnt = 0;
    int lrc = launch_activate_socket("Listeners", &activated, &cnt);
    if (lrc != 0 || cnt == 0 || activated == NULL) {
        os_log_error(log, "launch_activate_socket(Listeners) failed: err=%d cnt=%zu", lrc, cnt);
        free(activated);
        return 1;
    }

    int *listen_fds = calloc(cnt, sizeof(int));
    struct pollfd *pfds = calloc(cnt, sizeof(struct pollfd));
    if (!listen_fds || !pfds) {
        for (size_t i = 0; i < cnt; i++) {
            (void)close(activated[i]);
        }
        free(activated);
        free(listen_fds);
        free(pfds);
        return 1;
    }

    for (size_t i = 0; i < cnt; i++) {
        listen_fds[i] = activated[i];
    }
    free(activated);
    activated = NULL;

    for (size_t i = 0; i < cnt; i++) {
        int fl = fcntl(listen_fds[i], F_GETFL, 0);
        if (fl < 0 ||
            fcntl(listen_fds[i], F_SETFL, fl | O_NONBLOCK) != 0 ||
            fcntl(listen_fds[i], F_SETFD, FD_CLOEXEC) != 0) {
            os_log_error(log, "failed to configure listener fd=%d errno=%d", listen_fds[i], errno);
            for (size_t j = 0; j < cnt; j++) {
                (void)close(listen_fds[j]);
            }
            free(listen_fds);
            free(pfds);
            return 1;
        }
    }

    uint64_t last_activity = sheng_di_monotonic_ms();

    while (!g_stop) {
        uint64_t now = sheng_di_monotonic_ms();
        if (now >= last_activity && (now - last_activity) >= SHENG_DI_DAEMON_IDLE_MS) {
            break;
        }
        uint64_t rem = SHENG_DI_DAEMON_IDLE_MS - (now >= last_activity ? (now - last_activity) : 0ull);
        int slice_ms = (rem > 500ull) ? 500 : (int)rem;

        for (size_t i = 0; i < cnt; i++) {
            pfds[i].fd = listen_fds[i];
            pfds[i].events = POLLIN;
            pfds[i].revents = 0;
        }

        int prc = poll(pfds, (nfds_t)cnt, slice_ms);
        if (prc < 0) {
            if (errno == EINTR) {
                continue;
            }
            os_log_error(log, "poll failed: errno=%d", errno);
            break;
        }
        if (prc == 0) {
            continue;
        }

        for (size_t i = 0; i < cnt; i++) {
            if ((pfds[i].revents & POLLIN) == 0) {
                continue;
            }
            while (!g_stop) {
                int cfd = accept(listen_fds[i], NULL, NULL);
                if (cfd < 0) {
                    if (errno == EINTR) {
                        continue;
                    }
                    if (errno == EAGAIN || errno == EWOULDBLOCK) {
                        break;
                    }
                    os_log_error(log, "accept failed: errno=%d", errno);
                    break;
                }
                int cfl = fcntl(cfd, F_GETFL, 0);
                int one = 1;
                if (cfl >= 0 &&
                    fcntl(cfd, F_SETFL, cfl | O_NONBLOCK) == 0 &&
                    fcntl(cfd, F_SETFD, FD_CLOEXEC) == 0 &&
                    setsockopt(cfd, SOL_SOCKET, SO_NOSIGPIPE, &one, (socklen_t)sizeof(one)) == 0) {
                    sheng_di_handle_client_fd(cfd);
                }
                (void)close(cfd);
                last_activity = sheng_di_monotonic_ms();
            }
        }
    }

    /* Close listener copies ONLY; never unlink launchd-managed control.sock. */
    for (size_t i = 0; i < cnt; i++) {
        (void)close(listen_fds[i]);
    }
    free(listen_fds);
    free(pfds);
    return 0;
}
