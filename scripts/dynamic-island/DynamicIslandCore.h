/* SPDX-License-Identifier: BSD-2-Clause-Patent */
#ifndef SHENG_DYNAMIC_ISLAND_CORE_H
#define SHENG_DYNAMIC_ISLAND_CORE_H

#include <stdbool.h>
#include <stddef.h>
#include <stdint.h>
#include <sys/types.h>

#ifdef __cplusplus
extern "C" {
#endif

/* Wire protocol limits (Spec §4.3.2) */
#define SHENG_DI_REQ_MAX  64u
#define SHENG_DI_RESP_MAX 256u
#define SHENG_DI_DIAG_MAX 320u

/* Production system paths */
#define SHENG_DI_BASE_PRIVATE        "/private"
#define SHENG_DI_DIR_UNIXNU          "/private/var/db/unixnu"
#define SHENG_DI_DIR_DATA            "/private/var/db/unixnu/dynamic-island"
#define SHENG_DI_PATH_STATE          "/private/var/db/unixnu/dynamic-island/state"
#define SHENG_DI_PATH_LOCK           "/private/var/db/unixnu/dynamic-island/lock"
#define SHENG_DI_PATH_MAINTENANCE    "/private/var/db/unixnu/dynamic-island/.maintenance"
#define SHENG_DI_DIR_SOCK            "/private/var/db/unixnu/dynamic-island/sock"
#define SHENG_DI_PATH_SOCK           "/private/var/db/unixnu/dynamic-island/sock/control.sock"
#define SHENG_DI_PATH_CONSOLE        "/dev/console"
#define SHENG_DI_PATH_APPLICATIONS   "/Applications"
#define SHENG_DI_BUNDLE_NAME         "Dynamic Island.app"
#define SHENG_DI_BUNDLE_ID_OUTER     "org.unixnu.dynamic-island"
#define SHENG_DI_BUNDLE_ID_INNER     "org.unixnu.dynamic-island.menubar"
#define SHENG_DI_EXEC_REL_OUTER      "Contents/MacOS/DynamicIsland"
#define SHENG_DI_EXEC_REL_INNER      "Contents/Helpers/DynamicIslandMenuBar.app/Contents/MacOS/DynamicIslandMenuBar"
#define SHENG_DI_SYSCTL_INT          "kern.unixnu_dynamic_island"
#define SHENG_DI_SYSCTL_DIAG         "kern.unixnu_dynamic_island_diag"
#define SHENG_DI_IODT_PRODUCT_PATH   "IODeviceTree:/product"
#define SHENG_DI_PROP_SUBTYPE        "artwork-device-subtype"
#define SHENG_DI_PROP_OCCLUDED       "partially-occluded-display"
#define SHENG_DI_ADMIN_GID           80u
#define SHENG_DI_PREF_DOMAIN         "org.unixnu.dynamic-island.ui"
#define SHENG_DI_PREF_SHOW_MENUBAR   "ShowInMenuBar"

/* CLI exit codes (Spec §4.3.1, §4.3.2, §4.5) */
#define SHENG_DI_EXIT_OK              0
#define SHENG_DI_EXIT_ERR             1
#define SHENG_DI_EXIT_USAGE           2
#define SHENG_DI_EXIT_UNSUPPORTED     3
#define SHENG_DI_EXIT_BUSY_CONFLICT   4
#define SHENG_DI_EXIT_OUTCOME_UNKNOWN 5

/* Tri-state exit codes for --internal-atomic-swap (Spec §4.5) */
#define SHENG_DI_SWAP_EXIT_SWAPPED       0
#define SHENG_DI_SWAP_EXIT_UNTOUCHED     10
#define SHENG_DI_SWAP_EXIT_VERIFY_FAILED 20

/* Layer-1: Kernel health */
typedef enum {
    SHENG_DI_KH_OLD_KERNEL = 0,
    SHENG_DI_KH_DIAG_INVALID,
    SHENG_DI_KH_UNINITIALIZED,
    SHENG_DI_KH_UNSUPPORTED_DONOR,
    SHENG_DI_KH_FAULT,
    SHENG_DI_KH_READY
} sheng_di_kernel_health_t;

/* Layer-1: Live IORegistry check */
typedef enum {
    SHENG_DI_REG_OK = 0,
    SHENG_DI_REG_MISMATCH,
    SHENG_DI_REG_LOOKUP_ERR
} sheng_di_reg_status_t;

/* Layer-1: Persisted state */
typedef enum {
    SHENG_DI_PS_DEFAULT = 0,
    SHENG_DI_PS_ON,
    SHENG_DI_PS_OFF,
    SHENG_DI_PS_CORRUPT_LEAF,
    SHENG_DI_PS_UNREADABLE,
    SHENG_DI_PS_UNTRUSTED_ANCESTOR
} sheng_di_persisted_status_t;

typedef enum {
    SHENG_DI_SCOPE_NONE = 0,
    SHENG_DI_SCOPE_ANCESTOR,
    SHENG_DI_SCOPE_LEAF
} sheng_di_unreadable_scope_t;

typedef enum {
    SHENG_DI_DIAG_PROP_ABSENT = 0,
    SHENG_DI_DIAG_PROP_UNKNOWN,
    SHENG_DI_DIAG_PROP_VALUE
} sheng_di_diag_prop_state_t;

/* Layer-2: Exact 15-row state_summary (Spec §4.3.1) */
typedef enum {
    SHENG_DI_SUMMARY_UNTRUSTED_STATE_HIERARCHY = 1,
    SHENG_DI_SUMMARY_UNSUPPORTED_KERNEL_UNCONFIGURED = 2,
    SHENG_DI_SUMMARY_UNSUPPORTED_KERNEL_STAGED_ON = 3,
    SHENG_DI_SUMMARY_UNSUPPORTED_KERNEL_STAGED_OFF = 4,
    SHENG_DI_SUMMARY_UNSUPPORTED_KERNEL_BAD_STATE = 5,
    SHENG_DI_SUMMARY_KERNEL_DIAG_INVALID = 6,
    SHENG_DI_SUMMARY_KERNEL_UNINITIALIZED = 7,
    SHENG_DI_SUMMARY_UNSUPPORTED_DONOR = 8,
    SHENG_DI_SUMMARY_KERNEL_FAULT = 9,
    SHENG_DI_SUMMARY_REGISTRY_ERROR_OR_MISMATCH = 10,
    SHENG_DI_SUMMARY_BOOT_ARG_OVERRIDE_ON = 11,
    SHENG_DI_SUMMARY_BOOT_ARG_OVERRIDE_OFF = 12,
    SHENG_DI_SUMMARY_STATE_CORRUPT_OR_UNREADABLE = 13,
    SHENG_DI_SUMMARY_ACTIVE_SYNCED = 14,
    SHENG_DI_SUMMARY_PENDING_REBOOT_CHANGE = 15
} sheng_di_state_summary_t;

/* Write verbs */
typedef enum {
    SHENG_DI_VERB_SET = 0,
    SHENG_DI_VERB_TOGGLE,
    SHENG_DI_VERB_STAGE,
    SHENG_DI_VERB_RESET
} sheng_di_verb_t;

/* Canonical wire & internal error codes */
typedef enum {
    SHENG_DI_ERR_OK = 0,
    SHENG_DI_ERR_EPROTO,
    SHENG_DI_ERR_EPERM,
    SHENG_DI_ERR_EPERM_NOT_CONSOLE,
    SHENG_DI_ERR_EINTERNAL,
    SHENG_DI_ERR_ENOTINSTALLED,
    SHENG_DI_ERR_EUNTRUSTED_PATH,
    SHENG_DI_ERR_EIO_PRECOMMIT,
    SHENG_DI_ERR_UNSUPPORTED_KERNEL,
    SHENG_DI_ERR_EAMBIGUOUS_STATE,
    SHENG_DI_ERR_EBUSY_CONFLICT,
    SHENG_DI_ERR_EDAEMON_UNAVAILABLE,
    SHENG_DI_ERR_OUTCOME_UNKNOWN
} sheng_di_err_t;

typedef struct {
    bool valid;
    int initialized;
    int supported;
    int faulted;
    int boot_applied;
    char source[32];
    int32_t reader_err;
    int32_t apply_err;
    bool has_orig_subtype;
    uint32_t orig_subtype;
    bool has_orig_occluded;
    uint32_t orig_occluded;
    sheng_di_diag_prop_state_t reg_subtype_state;
    uint32_t reg_subtype;
    sheng_di_diag_prop_state_t reg_occluded_state;
    uint32_t reg_occluded;
    int32_t reg_err;
    uint32_t gen;
} sheng_di_diag_t;

typedef struct {
    /* Layer-1 facts */
    sheng_di_kernel_health_t kernel_health;
    bool has_raw_sysctl;
    int raw_sysctl;
    int boot_applied; /* -1 when unavailable/not ready, 0 or 1 when ready */
    sheng_di_diag_t diag;

    sheng_di_reg_status_t reg_status;
    bool reg_has_subtype;
    uint32_t reg_subtype;
    bool reg_has_occluded;
    uint32_t reg_occluded;

    sheng_di_persisted_status_t persisted_status;
    bool ancestor_trusted;
    sheng_di_unreadable_scope_t unreadable_scope;
    int unreadable_errno;
    int desired_next_boot; /* -1 (JSON null) when PS_UNREADABLE, else 0 or 1 */

    bool boot_arg_override;
    int pending_reboot; /* 0 or 1 via single guarded formula */

    /* Layer-2 summary */
    sheng_di_state_summary_t state_summary;
    int status_exit_code; /* 0 or 1 per 15-row table */
} sheng_di_status_t;

typedef struct {
    sheng_di_err_t err;
    char persisted[16];  /* "0", "1", "default" */
    int desired;         /* 0 or 1 */
    int boot_applied;    /* -1, 0, or 1 */
    int pending_reboot;  /* 0 or 1 */
    bool dir_sync_warn;  /* false => "ok", true => "warn" */
} sheng_di_commit_result_t;

typedef struct {
    sheng_di_verb_t verb;
    int arg; /* 0 or 1 for SET/TOGGLE/STAGE; 0 for RESET */
} sheng_di_request_t;

/* Pure parsers & classifiers */
bool sheng_di_parse_state_bytes(const char *buf, size_t len, int *out_val);
bool sheng_di_parse_diag(const char *buf, size_t len, sheng_di_diag_t *out);
bool sheng_di_parse_request_frame(const char *buf, size_t len, sheng_di_request_t *out);
bool sheng_di_format_request_frame(const sheng_di_request_t *req, char *buf, size_t cap, size_t *out_len);
bool sheng_di_format_ok_response(const sheng_di_commit_result_t *res, char *buf, size_t cap, size_t *out_len);
bool sheng_di_format_err_response(sheng_di_err_t err, char *buf, size_t cap, size_t *out_len);
bool sheng_di_parse_response_frame(const char *buf, size_t len, sheng_di_commit_result_t *out);

const char *sheng_di_kernel_health_str(sheng_di_kernel_health_t kh);
const char *sheng_di_reg_status_str(sheng_di_reg_status_t rs);
const char *sheng_di_persisted_status_str(sheng_di_persisted_status_t ps);
const char *sheng_di_persisted_short_str(sheng_di_persisted_status_t ps);
const char *sheng_di_unreadable_scope_str(sheng_di_unreadable_scope_t sc);
const char *sheng_di_state_summary_str(sheng_di_state_summary_t s);
const char *sheng_di_err_code_str(sheng_di_err_t err);
int sheng_di_err_to_exit_code(sheng_di_err_t err);

/* Layer-1 -> Layer-2 evaluation and 6-level total-order write eligibility */
void sheng_di_finalize_status(sheng_di_status_t *st);
sheng_di_err_t sheng_di_check_write_eligibility(
    sheng_di_verb_t verb,
    int toggle_expected,
    bool check_cas,
    const sheng_di_status_t *st);

/* Passwordless in-process status read (all UIDs, zero daemon socket dependency) */
void sheng_di_read_status(sheng_di_status_t *out);
void sheng_di_print_status_text(const sheng_di_status_t *st);
void sheng_di_print_status_json(const sheng_di_status_t *st);

/* 8-step durable commit (shared by daemon and root direct CLI) */
sheng_di_err_t sheng_di_commit_locked(
    sheng_di_verb_t verb,
    int arg,
    bool require_console_uid,
    uid_t client_uid,
    sheng_di_commit_result_t *out_res);

/* Client socket transaction (SO_NOSIGPIPE=1, SHUT_WR, OUTCOME_UNKNOWN boundary) */
sheng_di_err_t sheng_di_client_request(
    const sheng_di_request_t *req,
    sheng_di_commit_result_t *out_res);

/* Daemon peer authorization (LOCAL_PEERCRED + mbr_check_membership + /dev/console) */
sheng_di_err_t sheng_di_authorize_peer(int client_fd, uid_t *out_uid);

/* Server single-connection handler (usable by daemon and host tests) */
void sheng_di_handle_client_fd(int client_fd);

/* Native MobileGestalt verification (--verify-gestalt) */
int sheng_di_verify_gestalt(void);

/* Native privileged deployment/uninstall helpers */
int sheng_di_internal_verify_bundle_id(
    const char *apps_dir,
    const char *bundle_name,
    bool has_expected_id,
    dev_t expected_dev,
    ino_t expected_ino,
    bool verify_full_layout);
int sheng_di_internal_verify_bundle_perms(
    const char *parent_dir, const char *bundle_name, bool has_expected_id,
    dev_t expected_dev, ino_t expected_ino);
int sheng_di_internal_remove_staged_bundle(
    const char *stage_dir, const char *bundle_name, dev_t expected_dev, ino_t expected_ino);
int sheng_di_internal_verify_stage_dir(
    const char *stage_dir,
    bool expect_displaced,
    const char *bundle_name,
    dev_t expected_dev,
    ino_t expected_ino);
int sheng_di_internal_atomic_swap(
    const char *mode, /* "excl" or "swap" */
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
    ino_t expected_dst_ino);

int sheng_di_internal_quiesce_procs(
    const char *parent_dir,
    const char *bundle_name,
    bool has_expected_id,
    dev_t expected_dev,
    ino_t expected_ino);
int sheng_di_internal_remove_bundle(const char *apps_dir, const char *bundle_name);
int sheng_di_internal_remove_managed_bins(void);
int sheng_di_internal_remove_data_dir(void);
int sheng_di_internal_clean_user_home(const char *home_dir, uid_t expected_uid);
int sheng_di_internal_verify_user_cleaned(const char *home_dir, uid_t expected_uid);
int sheng_di_internal_check_menubar_ready(
    const char *mode, /* "expect-ready" or "expect-absent" */
    const char *home_dir,
    const char *expected_exec_path,
    int timeout_ms);
int sheng_di_internal_read_menubar_pref(bool drop_privs, uid_t uid, gid_t gid);
int sheng_di_internal_check_pref_absent(bool drop_privs, uid_t uid, gid_t gid);
int sheng_di_internal_run_bounded(uint64_t timeout_ms, char *const argv[]);

/* Utility: monotonic clock in ms */
uint64_t sheng_di_monotonic_ms(void);

#ifdef SHENG_DI_USERLAND_TEST
/* Host test dependency injection (NEVER compiled into production binaries) */
#include <sys/socket.h>
#include <sys/stat.h>
#include <sys/ucred.h>
#include <dirent.h>

typedef struct {
    const char *root_prefix;       /* overrides "/private" prefix if non-NULL */
    const char *sock_path_override;/* overrides control.sock path if non-NULL */
    bool relax_owner_check;        /* compare against expected_uid/gid instead of 0:0 */
    uid_t expected_uid;
    gid_t expected_gid;
    gid_t expected_sock_gid;
    uint64_t client_read_timeout_ms;  /* 0 => default 5000ms */
    uint64_t server_read_timeout_ms;  /* 0 => default 2000ms */

    int (*sysctl_int_fn)(int *out_val, size_t *out_len, int *out_errno);
    int (*sysctl_diag_fn)(char *out_buf, size_t cap, size_t *out_len, int *out_errno);
    int (*ioreg_fn)(bool *out_lookup_ok,
                    bool *out_has_sub, uint32_t *out_sub, bool *out_sub_bad_type,
                    bool *out_has_occ, uint32_t *out_occ, bool *out_occ_bad_type);
    int (*console_uid_fn)(uid_t *out_uid, bool *out_is_chr);
    int (*admin_check_fn)(uid_t uid, int *out_is_admin); /* returns 0 ok, non-zero API err */
    int (*peercred_fn)(int fd, struct xucred *cred, socklen_t *len);
    struct dirent *(*bundle_readdir_fn)(DIR *dir);
    int (*openat_fn)(int dirfd, const char *path, int oflag, mode_t mode);
    int (*fstat_fn)(int fd, struct stat *st);
    int (*fstatat_fn)(int dirfd, const char *path, struct stat *st, int flag);
    ssize_t (*read_fn)(int fd, void *buf, size_t n);
    ssize_t (*write_fn)(int fd, const void *buf, size_t n);
    int (*fsync_fn)(int fd);
    int (*flock_fn)(int fd, int op);
    int (*close_fn)(int fd);
    int (*fchmod_fn)(int fd, mode_t mode);
    int (*fchown_fn)(int fd, uid_t owner, gid_t group);
    int (*renameat_fn)(int oldfd, const char *oldp, int newfd, const char *newp);
    int (*renameatx_fn)(int oldfd, const char *oldp, int newfd, const char *newp, unsigned int flags);
    int (*unlinkat_fn)(int dirfd, const char *path, int flag);
    int (*setsockopt_fn)(int fd, int level, int optname, const void *val, socklen_t len);
    void (*post_fsync_tmp_hook)(void);
    void (*post_quarantine_chmod_hook)(const char *quar_full_path);
    void (*pre_quarantine_rmdir_hook)(const char *quar_full_path);
    bool (*quiesce_inject_inspect_err_fn)(void);
    int (*quiesce_pidpath_hook)(pid_t pid, char *buf, size_t cap, int *out_errno);
    int (*quiesce_phase_inspect_err_hook)(pid_t pid, int phase);
} sheng_di_test_ops_t;

void sheng_di_set_test_ops(const sheng_di_test_ops_t *ops);
#endif /* SHENG_DI_USERLAND_TEST */

#ifdef __cplusplus
}
#endif

#endif /* SHENG_DYNAMIC_ISLAND_CORE_H */
