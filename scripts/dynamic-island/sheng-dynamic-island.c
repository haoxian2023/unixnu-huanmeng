/* SPDX-License-Identifier: BSD-2-Clause-Patent */
#define _DARWIN_C_SOURCE 1

#include "DynamicIslandCore.h"

#include <errno.h>
#include <limits.h>
#include <signal.h>
#include <stdbool.h>
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <unistd.h>

static void print_usage(void) {
    fprintf(stderr,
        "usage: sheng-dynamic-island --status [--json]\n"
        "       sheng-dynamic-island --verify-gestalt\n"
        "       sheng-dynamic-island --on [--stage-only]\n"
        "       sheng-dynamic-island --off [--stage-only]\n"
        "       sheng-dynamic-island --toggle\n"
        "       sheng-dynamic-island --reset\n");
}

/* m1: Strict canonical decimal integer parsers (reject whitespace, '+', leading zeros). */
static bool parse_u64_arg(const char *s, uint64_t *out) {
    if (!s || s[0] == '\0') return false;
    if (s[0] == '0' && s[1] != '\0') return false;
    uint64_t acc = 0;
    for (const char *p = s; *p != '\0'; p++) {
        if (*p < '0' || *p > '9') return false;
        uint64_t d = (uint64_t)(*p - '0');
        if (acc > (UINT64_MAX - d) / 10ull) return false;
        acc = acc * 10ull + d;
    }
    *out = acc;
    return true;
}

static bool parse_i64_arg(const char *s, int64_t *out) {
    if (!s || s[0] == '\0') return false;
    bool neg = false;
    const char *p = s;
    if (*p == '-') {
        neg = true;
        p++;
        if (*p == '\0' || *p == '0') return false;
    } else if (*p == '0' && p[1] != '\0') {
        return false;
    }
    uint64_t acc = 0;
    uint64_t limit = neg ? ((uint64_t)INT64_MAX + 1ull) : (uint64_t)INT64_MAX;
    for (; *p != '\0'; p++) {
        if (*p < '0' || *p > '9') return false;
        uint64_t d = (uint64_t)(*p - '0');
        if (acc > (limit - d) / 10ull) return false;
        acc = acc * 10ull + d;
    }
    if (neg) {
        if (acc == (uint64_t)INT64_MAX + 1ull) {
            *out = INT64_MIN;
        } else {
            *out = -(int64_t)acc;
        }
    } else {
        *out = (int64_t)acc;
    }
    return true;
}

/* R3-m3: Enforce exact representable Darwin 32-bit signed dev_t range before conversion. */
_Static_assert(sizeof(dev_t) == sizeof(int32_t), "expected 32-bit Darwin dev_t");

static bool parse_dev_t_arg(const char *s, dev_t *out) {
    int64_t v = 0;
    if (!parse_i64_arg(s, &v) || v < (int64_t)INT32_MIN || v > (int64_t)INT32_MAX) {
        return false;
    }
    *out = (dev_t)v;
    return true;
}

static bool parse_nonroot_uid_arg(const char *s, uid_t *out) {
    uint64_t v = 0;
    if (!parse_u64_arg(s, &v) || v < 1ull || v > (uint64_t)UID_MAX) {
        return false;
    }
    *out = (uid_t)v;
    return true;
}

static bool parse_gid_arg(const char *s, gid_t *out) {
    uint64_t v = 0;
    if (!parse_u64_arg(s, &v) || v > (uint64_t)GID_MAX) {
        return false;
    }
    *out = (gid_t)v;
    return true;
}

static int run_internal_subcommand(int argc, char **argv) {
    const char *sub = argv[1];
    if (strcmp(sub, "--internal-capabilities") == 0) {
        if (argc != 2) return SHENG_DI_EXIT_USAGE;
        puts("sheng-di-internal-v4");
        return SHENG_DI_EXIT_OK;
    }
    if (strcmp(sub, "--internal-atomic-swap") == 0) {
        if (argc != 11 && argc != 13) {
            return SHENG_DI_SWAP_EXIT_UNTOUCHED;
        }
        const char *mode = argv[2];
        const char *src_dir = argv[3];
        const char *src_name = argv[4];
        const char *dst_dir = argv[5];
        const char *dst_name = argv[6];
        dev_t ddir_dev = 0, src_dev = 0, dst_dev = 0;
        uint64_t ddir_ino_u = 0, src_ino_u = 0, dst_ino_u = 0;
        if (!parse_dev_t_arg(argv[7], &ddir_dev) ||
            !parse_u64_arg(argv[8], &ddir_ino_u) ||
            !parse_dev_t_arg(argv[9], &src_dev) ||
            !parse_u64_arg(argv[10], &src_ino_u)) {
            return SHENG_DI_SWAP_EXIT_UNTOUCHED;
        }
        bool has_dst = (argc == 13);
        if (has_dst) {
            if (!parse_dev_t_arg(argv[11], &dst_dev) ||
                !parse_u64_arg(argv[12], &dst_ino_u)) {
                return SHENG_DI_SWAP_EXIT_UNTOUCHED;
            }
        }
        return sheng_di_internal_atomic_swap(
            mode, src_dir, src_name, dst_dir, dst_name,
            ddir_dev, (ino_t)ddir_ino_u,
            src_dev, (ino_t)src_ino_u,
            has_dst, dst_dev, (ino_t)dst_ino_u);
    }
    if (strcmp(sub, "--internal-remove-staged-bundle") == 0) {
        dev_t dev = 0;
        uint64_t ino = 0;
        if (argc != 6 || !parse_dev_t_arg(argv[4], &dev) ||
            !parse_u64_arg(argv[5], &ino) || ino == 0) return SHENG_DI_EXIT_USAGE;
        return sheng_di_internal_remove_staged_bundle(argv[2], argv[3], dev, (ino_t)ino);
    }
    bool check_id = strcmp(sub, "--internal-verify-bundle-id") == 0;
    bool check_perms = strcmp(sub, "--internal-verify-bundle-perms") == 0;
    if (check_id || check_perms || strcmp(sub, "--internal-quiesce-procs") == 0) {
        if (argc < 4) return SHENG_DI_EXIT_USAGE;
        bool has_exp = false;
        dev_t exp_dev = 0;
        ino_t exp_ino = 0;
        bool verify_layout = false;
        for (int i = 4; i < argc; i++) {
            if (strcmp(argv[i], "--expect-dev-ino") == 0) {
                if (has_exp || i + 2 >= argc) return SHENG_DI_EXIT_USAGE;
                uint64_t ino_u = 0;
                if (!parse_dev_t_arg(argv[i + 1], &exp_dev) || !parse_u64_arg(argv[i + 2], &ino_u) || ino_u == 0) {
                    return SHENG_DI_EXIT_USAGE;
                }
                exp_ino = (ino_t)ino_u;
                has_exp = true;
                i += 2;
            } else if (check_id && strcmp(argv[i], "--verify-layout") == 0) {
                if (verify_layout) return SHENG_DI_EXIT_USAGE;
                verify_layout = true;
            } else {
                return SHENG_DI_EXIT_USAGE;
            }
        }
        if (check_perms) {
            return sheng_di_internal_verify_bundle_perms(argv[2], argv[3], has_exp, exp_dev, exp_ino);
        }
        if (!check_id) {
            return sheng_di_internal_quiesce_procs(argv[2], argv[3], has_exp, exp_dev, exp_ino);
        }
        return sheng_di_internal_verify_bundle_id(
            argv[2], argv[3], has_exp, exp_dev, exp_ino, true);
    }
    if (strcmp(sub, "--internal-verify-stage-dir") == 0) {
        if (argc == 4 && strcmp(argv[3], "empty") == 0) {
            return sheng_di_internal_verify_stage_dir(argv[2], false, NULL, 0, 0);
        }
        if (argc == 7 && strcmp(argv[3], "displaced") == 0) {
            dev_t exp_dev = 0;
            uint64_t ino_u = 0;
            if (!parse_dev_t_arg(argv[5], &exp_dev) || !parse_u64_arg(argv[6], &ino_u) || ino_u == 0) {
                return SHENG_DI_EXIT_USAGE;
            }
            return sheng_di_internal_verify_stage_dir(argv[2], true, argv[4], exp_dev, (ino_t)ino_u);
        }
        return SHENG_DI_EXIT_USAGE;
    }
    if (strcmp(sub, "--internal-read-menubar-pref") == 0) {
        if (argc == 2) {
            return sheng_di_internal_read_menubar_pref(false, 0, 0);
        }
        if (argc == 5 && strcmp(argv[2], "--as-uid") == 0) {
            uid_t u = 0;
            gid_t g = 0;
            if (!parse_nonroot_uid_arg(argv[3], &u) || !parse_gid_arg(argv[4], &g)) {
                return SHENG_DI_EXIT_USAGE;
            }
            return sheng_di_internal_read_menubar_pref(true, u, g);
        }
        return SHENG_DI_EXIT_USAGE;
    }
    if (strcmp(sub, "--internal-check-pref-absent") == 0) {
        if (argc == 2) {
            return sheng_di_internal_check_pref_absent(false, 0, 0);
        }
        if (argc == 5 && strcmp(argv[2], "--as-uid") == 0) {
            uid_t u = 0;
            gid_t g = 0;
            if (!parse_nonroot_uid_arg(argv[3], &u) || !parse_gid_arg(argv[4], &g)) {
                return SHENG_DI_EXIT_USAGE;
            }
            return sheng_di_internal_check_pref_absent(true, u, g);
        }
        return SHENG_DI_EXIT_USAGE;
    }
    if (strcmp(sub, "--internal-monotonic-ms") == 0) {
        if (argc != 2) return SHENG_DI_EXIT_USAGE;
        printf("%llu\n", (unsigned long long)sheng_di_monotonic_ms());
        return SHENG_DI_EXIT_OK;
    }
    if (strcmp(sub, "--internal-run-bounded") == 0) {
        if (argc < 4) return SHENG_DI_EXIT_USAGE;
        uint64_t timeout_ms = 0;
        if (!parse_u64_arg(argv[2], &timeout_ms) || timeout_ms > 60000ull) {
            return SHENG_DI_EXIT_USAGE;
        }
        return sheng_di_internal_run_bounded(timeout_ms, &argv[3]);
    }
    if (strcmp(sub, "--internal-remove-bundle") == 0) {
        if (argc != 4) return SHENG_DI_EXIT_USAGE;
        return sheng_di_internal_remove_bundle(argv[2], argv[3]);
    }
    if (strcmp(sub, "--internal-remove-managed-bins") == 0) {
        if (argc != 2) return SHENG_DI_EXIT_USAGE;
        return sheng_di_internal_remove_managed_bins();
    }
    if (strcmp(sub, "--internal-remove-data-dir") == 0) {
        if (argc != 2) return SHENG_DI_EXIT_USAGE;
        return sheng_di_internal_remove_data_dir();
    }
    if (strcmp(sub, "--internal-clean-user-home") == 0) {
        if (argc != 4) return SHENG_DI_EXIT_USAGE;
        uid_t u = 0;
        if (!parse_nonroot_uid_arg(argv[3], &u)) {
            return SHENG_DI_EXIT_USAGE;
        }
        return sheng_di_internal_clean_user_home(argv[2], u);
    }
    if (strcmp(sub, "--internal-verify-user-cleaned") == 0) {
        if (argc != 4) return SHENG_DI_EXIT_USAGE;
        uid_t u = 0;
        if (!parse_nonroot_uid_arg(argv[3], &u)) {
            return SHENG_DI_EXIT_USAGE;
        }
        return sheng_di_internal_verify_user_cleaned(argv[2], u);
    }
    if (strcmp(sub, "--internal-check-menubar-ready") == 0) {
        if (argc != 6) return SHENG_DI_EXIT_USAGE;
        int64_t timeout_i = 0;
        if (!parse_i64_arg(argv[5], &timeout_i) || timeout_i < 0 || timeout_i > 60000) {
            return SHENG_DI_EXIT_USAGE;
        }
        return sheng_di_internal_check_menubar_ready(argv[2], argv[3], argv[4], (int)timeout_i);
    }
    return -1;
}

static int execute_write(sheng_di_verb_t verb, int arg) {
    sheng_di_commit_result_t res;
    memset(&res, 0, sizeof(res));

    if (verb == SHENG_DI_VERB_TOGGLE) {
        sheng_di_status_t cur;
        sheng_di_read_status(&cur);
        sheng_di_err_t pre = sheng_di_check_write_eligibility(SHENG_DI_VERB_TOGGLE, 0, false, &cur);
        if (pre != SHENG_DI_ERR_OK) {
            fprintf(stderr, "error: %s\n", sheng_di_err_code_str(pre));
            return sheng_di_err_to_exit_code(pre);
        }
        arg = cur.desired_next_boot;
    }

    sheng_di_err_t err;
    if (geteuid() == 0) {
        err = sheng_di_commit_locked(verb, arg, false, 0, &res);
    } else {
        sheng_di_request_t req;
        req.verb = verb;
        req.arg = arg;
        err = sheng_di_client_request(&req, &res);
    }

    if (err == SHENG_DI_ERR_OK) {
        printf("persisted=%s desired=%d boot_applied=%d pending_reboot=%d dir_sync=%s\n",
               res.persisted, res.desired, res.boot_applied, res.pending_reboot,
               res.dir_sync_warn ? "warn" : "ok");
        return SHENG_DI_EXIT_OK;
    }

    if (err == SHENG_DI_ERR_OUTCOME_UNKNOWN) {
        sheng_di_status_t snap;
        sheng_di_read_status(&snap);
        fprintf(stderr,
                "error: OUTCOME_UNKNOWN (request was sent; daemon commit may still complete in background; "
                "not retrying automatically; current snapshot: state_summary=%s persisted=%s)\n",
                sheng_di_state_summary_str(snap.state_summary),
                sheng_di_persisted_short_str(snap.persisted_status));
        return SHENG_DI_EXIT_OUTCOME_UNKNOWN;
    }

    fprintf(stderr, "error: %s\n", sheng_di_err_code_str(err));
    return sheng_di_err_to_exit_code(err);
}

int main(int argc, char **argv) {
    /* Protect CLI process from SIGPIPE on daemon disconnect (paired with SO_NOSIGPIPE=1). */
    (void)signal(SIGPIPE, SIG_IGN);

    if (argc < 2) {
        print_usage();
        return SHENG_DI_EXIT_USAGE;
    }

    if (strncmp(argv[1], "--internal-", 11) == 0) {
        int irc = run_internal_subcommand(argc, argv);
        if (irc >= 0) {
            return irc;
        }
        print_usage();
        return SHENG_DI_EXIT_USAGE;
    }

    enum {
        ACT_NONE = 0,
        ACT_STATUS,
        ACT_VERIFY_GESTALT,
        ACT_ON,
        ACT_OFF,
        ACT_TOGGLE,
        ACT_RESET
    } action = ACT_NONE;

    bool json_mode = false;
    bool stage_only = false;

    for (int i = 1; i < argc; i++) {
        if (strcmp(argv[i], "--status") == 0) {
            if (action != ACT_NONE) { print_usage(); return SHENG_DI_EXIT_USAGE; }
            action = ACT_STATUS;
        } else if (strcmp(argv[i], "--json") == 0) {
            json_mode = true;
        } else if (strcmp(argv[i], "--verify-gestalt") == 0) {
            if (action != ACT_NONE) { print_usage(); return SHENG_DI_EXIT_USAGE; }
            action = ACT_VERIFY_GESTALT;
        } else if (strcmp(argv[i], "--on") == 0) {
            if (action != ACT_NONE) { print_usage(); return SHENG_DI_EXIT_USAGE; }
            action = ACT_ON;
        } else if (strcmp(argv[i], "--off") == 0) {
            if (action != ACT_NONE) { print_usage(); return SHENG_DI_EXIT_USAGE; }
            action = ACT_OFF;
        } else if (strcmp(argv[i], "--toggle") == 0) {
            if (action != ACT_NONE) { print_usage(); return SHENG_DI_EXIT_USAGE; }
            action = ACT_TOGGLE;
        } else if (strcmp(argv[i], "--reset") == 0) {
            if (action != ACT_NONE) { print_usage(); return SHENG_DI_EXIT_USAGE; }
            action = ACT_RESET;
        } else if (strcmp(argv[i], "--stage-only") == 0) {
            stage_only = true;
        } else {
            print_usage();
            return SHENG_DI_EXIT_USAGE;
        }
    }

    if (action == ACT_NONE) {
        print_usage();
        return SHENG_DI_EXIT_USAGE;
    }
    if (json_mode && action != ACT_STATUS) {
        print_usage();
        return SHENG_DI_EXIT_USAGE;
    }
    if (stage_only && action != ACT_ON && action != ACT_OFF) {
        print_usage();
        return SHENG_DI_EXIT_USAGE;
    }

    switch (action) {
        case ACT_STATUS: {
            sheng_di_status_t st;
            sheng_di_read_status(&st);
            if (json_mode) {
                sheng_di_print_status_json(&st);
            } else {
                sheng_di_print_status_text(&st);
            }
            return st.status_exit_code;
        }
        case ACT_VERIFY_GESTALT:
            return sheng_di_verify_gestalt();
        case ACT_ON:
            return execute_write(stage_only ? SHENG_DI_VERB_STAGE : SHENG_DI_VERB_SET, 1);
        case ACT_OFF:
            return execute_write(stage_only ? SHENG_DI_VERB_STAGE : SHENG_DI_VERB_SET, 0);
        case ACT_TOGGLE:
            return execute_write(SHENG_DI_VERB_TOGGLE, 0);
        case ACT_RESET:
            return execute_write(SHENG_DI_VERB_RESET, 0);
        case ACT_NONE:
            break;
    }
    return SHENG_DI_EXIT_USAGE;
}
