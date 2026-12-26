// SPDX-License-Identifier: BSD-2-Clause-Patent
#ifndef SHENG_LID_LOCK_POLICY_H
#define SHENG_LID_LOCK_POLICY_H

#include <ctype.h>
#include <stdint.h>
#include <string.h>

#define LID_LOCK_COOLDOWN_MS 1000ull
#define LID_LOCK_VIRTUAL_VENDOR 0x756e6b6eu

enum lid_lock_tri {
    LidLockUnknown = -1,
    LidLockFalse = 0,
    LidLockTrue = 1
};

enum lid_lock_action {
    LidLockNone = 0,
    LidLockRetry = 1,
    LidLockSeedInitial = 2,
    LidLockReopened = 3,
    LidLockRisingEdge = 4,
    LidLockTrigger = 5,
    LidLockSkipExternal = 6,
    LidLockSkipAlreadyLocked = 7,
    LidLockSkipPolicy = 8,
    LidLockSkipCooldown = 9,
    LidLockSkipProbeError = 10,
    LidLockSkipClockError = 11,
    LidLockSkipStale = 12
};

struct lid_lock_state {
    int initialized;
    int prev_closed;
    int has_last_lock;
    uint64_t last_lock_ms;
    uint64_t generation;
};

struct lid_lock_policy_gate {
    uint64_t epoch;
    int in_flight;
    uint64_t active_epoch;
};

static inline int lid_lock_is_virtual_vendor(uint32_t vendor) {
    return vendor == LID_LOCK_VIRTUAL_VENDOR;
}

static inline int lid_lock_is_space(char c) {
    return c == ' ' || c == '\t' || c == '\n' || c == '\r';
}

static inline enum lid_lock_tri lid_lock_parse_dp_connected(const char *status) {
    if (!status) return LidLockUnknown;
    int saw_zero = 0;
    int saw_one = 0;
    const char *p = status;
    while (*p) {
        while (*p && lid_lock_is_space(*p)) ++p;
        if (!*p) break;
        const char *start = p;
        while (*p && !lid_lock_is_space(*p)) ++p;
        const size_t len = (size_t)(p - start);
        if (len >= 5 && strncmp(start, "conn=", 5) == 0) {
            if (len == 6 && start[5] == '1') {
                saw_one = 1;
            } else if (len == 6 && start[5] == '0') {
                saw_zero = 1;
            } else {
                return LidLockUnknown;
            }
        }
    }
    if (saw_one && !saw_zero) return LidLockTrue;
    if (saw_zero && !saw_one) return LidLockFalse;
    return LidLockUnknown;
}

static inline int lid_lock_match_duration(const char *val, size_t len) {
    size_t i = 0;
    if (len == 0) return 0;
    while (i < len && isdigit((unsigned char)val[i])) ++i;
    if (i == 0 || i >= len || val[i] != ' ') return 0;
    while (i < len && val[i] == ' ') ++i;
    const char *unit = val + i;
    const size_t ulen = len - i;
    return (ulen == 6 && strncmp(unit, "second", 6) == 0) ||
           (ulen == 7 && strncmp(unit, "seconds", 7) == 0) ||
           (ulen == 6 && strncmp(unit, "minute", 6) == 0) ||
           (ulen == 7 && strncmp(unit, "minutes", 7) == 0) ||
           (ulen == 4 && strncmp(unit, "hour", 4) == 0) ||
           (ulen == 5 && strncmp(unit, "hours", 5) == 0);
}

static inline int lid_lock_match_digits(const char *s, size_t len, size_t *pos, size_t min_d, size_t max_d) {
    size_t n = 0;
    while (*pos < len && isdigit((unsigned char)s[*pos])) {
        (*pos)++;
        n++;
        if (n > max_d) return 0;
    }
    return n >= min_d;
}

// Matches "YYYY-MM-DD HH:MM:SS(.frac)? sysadminctl[pid:tid] " exactly.
static inline int lid_lock_strip_sysadminctl_prefix(const char *line, size_t len, size_t *out_off) {
    size_t p = 0;
    if (!lid_lock_match_digits(line, len, &p, 4, 4)) return 0;
    if (p >= len || line[p++] != '-') return 0;
    if (!lid_lock_match_digits(line, len, &p, 2, 2)) return 0;
    if (p >= len || line[p++] != '-') return 0;
    if (!lid_lock_match_digits(line, len, &p, 2, 2)) return 0;
    if (p >= len || line[p++] != ' ') return 0;
    if (!lid_lock_match_digits(line, len, &p, 2, 2)) return 0;
    if (p >= len || line[p++] != ':') return 0;
    if (!lid_lock_match_digits(line, len, &p, 2, 2)) return 0;
    if (p >= len || line[p++] != ':') return 0;
    if (!lid_lock_match_digits(line, len, &p, 2, 2)) return 0;
    if (p < len && line[p] == '.') {
        p++;
        if (!lid_lock_match_digits(line, len, &p, 1, 9)) return 0;
    }
    const char *tag = " sysadminctl[";
    const size_t tag_len = strlen(tag);
    if (p + tag_len > len || strncmp(line + p, tag, tag_len) != 0) return 0;
    p += tag_len;
    if (!lid_lock_match_digits(line, len, &p, 1, 10)) return 0;
    if (p >= len || line[p++] != ':') return 0;
    if (!lid_lock_match_digits(line, len, &p, 1, 20)) return 0;
    if (p + 2 > len || line[p] != ']' || line[p + 1] != ' ') return 0;
    p += 2;
    *out_off = p;
    return 1;
}

static inline enum lid_lock_tri lid_lock_parse_screenlock_immediate_len(const char *text, size_t total_len) {
    if (!text || total_len == 0) return LidLockUnknown;
    if (memchr(text, '\0', total_len) != NULL) return LidLockUnknown;

    int saw_imm = 0;
    int saw_non_imm = 0;
    size_t off = 0;
    while (off < total_len) {
        const char *line = text + off;
        const char *eol = (const char *)memchr(line, '\n', total_len - off);
        const size_t raw_len = eol ? (size_t)(eol - line) : (total_len - off);
        size_t len = raw_len;
        while (len > 0 && (line[len - 1] == ' ' || line[len - 1] == '\t' || line[len - 1] == '\r')) --len;
        off += eol ? (raw_len + 1) : raw_len;
        if (len == 0) continue;

        size_t payload_off = 0;
        const int has_prefix = lid_lock_strip_sysadminctl_prefix(line, len, &payload_off);
        const char *payload = line + payload_off;
        const size_t plen = len - payload_off;

        if (!has_prefix) {
            if (plen >= 10 && strncmp(payload, "screenLock", 10) == 0) {
                // Raw status line without timestamp prefix is accepted below.
            } else {
                // Reject any unprefixed line mentioning screenLock to block ambiguous concatenation.
                for (size_t i = 0; i + 10 <= len; ++i) {
                    if (strncmp(line + i, "screenLock", 10) == 0) return LidLockUnknown;
                }
                continue;
            }
        }

        const char *delay_key = "screenLock delay is ";
        const size_t dk_len = strlen(delay_key);
        if (plen >= dk_len && strncmp(payload, delay_key, dk_len) == 0) {
            const char *val = payload + dk_len;
            const size_t vlen = plen - dk_len;
            if (vlen == 9 && strncmp(val, "immediate", 9) == 0) {
                saw_imm++;
            } else if ((vlen == 3 && strncmp(val, "off", 3) == 0) ||
                       lid_lock_match_duration(val, vlen)) {
                saw_non_imm++;
            } else {
                return LidLockUnknown;
            }
        } else if (plen == 17 && strncmp(payload, "screenLock is off", 17) == 0) {
            saw_non_imm++;
        } else {
            // Any prefixed or raw line mentioning screenLock that doesn't match exactly fails closed.
            for (size_t i = 0; i + 10 <= plen; ++i) {
                if (strncmp(payload + i, "screenLock", 10) == 0) return LidLockUnknown;
            }
        }
    }

    if (saw_imm == 1 && saw_non_imm == 0) return LidLockTrue;
    if (saw_non_imm == 1 && saw_imm == 0) return LidLockFalse;
    return LidLockUnknown;
}

static inline enum lid_lock_tri lid_lock_parse_screenlock_immediate(const char *text) {
    if (!text) return LidLockUnknown;
    return lid_lock_parse_screenlock_immediate_len(text, strlen(text));
}

static inline void lid_lock_policy_invalidate(struct lid_lock_policy_gate *g) {
    if (!g) return;
    g->epoch++;
}

static inline int lid_lock_policy_try_start(struct lid_lock_policy_gate *g, uint64_t *out_epoch) {
    if (!g || g->in_flight) return 0;
    g->in_flight = 1;
    g->active_epoch = g->epoch;
    if (out_epoch) *out_epoch = g->active_epoch;
    return 1;
}

static inline int lid_lock_policy_complete(struct lid_lock_policy_gate *g, uint64_t started_epoch) {
    if (!g) return 0;
    g->in_flight = 0;
    return started_epoch == g->epoch;
}

static inline void lid_lock_invalidate(struct lid_lock_state *s) {
    if (!s) return;
    s->generation++;
}

static inline void lid_lock_force_reopened(struct lid_lock_state *s) {
    if (!s || !s->initialized) return;
    s->prev_closed = 0;
    s->generation++;
}

static inline enum lid_lock_action lid_lock_observe(
    struct lid_lock_state *s,
    enum lid_lock_tri closed_state,
    uint64_t *out_gen
) {
    if (out_gen) *out_gen = 0;
    if (!s) return LidLockNone;
    if (closed_state == LidLockUnknown) return LidLockRetry;
    const int closed = (closed_state == LidLockTrue) ? 1 : 0;
    if (!s->initialized) {
        s->initialized = 1;
        s->prev_closed = closed;
        s->generation++;
        if (out_gen) *out_gen = s->generation;
        return LidLockSeedInitial;
    }
    if (s->prev_closed == closed) return LidLockNone;
    s->prev_closed = closed;
    s->generation++;
    if (out_gen) *out_gen = s->generation;
    return closed ? LidLockRisingEdge : LidLockReopened;
}

static inline enum lid_lock_action lid_lock_can_trigger(
    const struct lid_lock_state *s,
    uint64_t expected_gen,
    enum lid_lock_tri closed_state,
    enum lid_lock_tri external_display_state,
    enum lid_lock_tri already_locked_state,
    enum lid_lock_tri lock_immediate_state,
    int has_now,
    uint64_t now_ms
) {
    if (!s || !s->initialized || s->generation != expected_gen || closed_state != LidLockTrue) {
        return LidLockSkipStale;
    }
    if (external_display_state == LidLockTrue) return LidLockSkipExternal;
    if (external_display_state == LidLockUnknown) return LidLockSkipProbeError;
    if (already_locked_state == LidLockTrue) return LidLockSkipAlreadyLocked;
    if (already_locked_state == LidLockUnknown) return LidLockSkipProbeError;
    if (lock_immediate_state == LidLockFalse) return LidLockSkipPolicy;
    if (lock_immediate_state == LidLockUnknown) return LidLockSkipProbeError;
    if (!has_now) return LidLockSkipClockError;
    if (s->has_last_lock) {
        if (now_ms < s->last_lock_ms) return LidLockSkipCooldown;
        if ((now_ms - s->last_lock_ms) < LID_LOCK_COOLDOWN_MS) return LidLockSkipCooldown;
    }
    return LidLockTrigger;
}

static inline void lid_lock_note_locked(struct lid_lock_state *s, int has_now, uint64_t now_ms) {
    if (!s || !has_now) return;
    s->has_last_lock = 1;
    s->last_lock_ms = now_ms;
}

#endif
