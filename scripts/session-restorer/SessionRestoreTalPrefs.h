/* SPDX-License-Identifier: BSD-2-Clause-Patent */
/*
 * SessionRestoreTalPrefs.h - Shared CoreFoundation helper for reading
 * com.apple.loginwindow TAL boolean preferences with CurrentHost > AnyHost
 * precedence and fallback on invalid values.
 */
#ifndef UNIXNU_SESSION_RESTORE_TAL_PREFS_H
#define UNIXNU_SESSION_RESTORE_TAL_PREFS_H

#include <CoreFoundation/CoreFoundation.h>
#include <stdbool.h>
#include <stdint.h>

#ifdef __cplusplus
extern "C" {
#endif

typedef CFPropertyListRef (*SrPrefCopyFn)(CFStringRef key,
                                          CFStringRef domain,
                                          CFStringRef user,
                                          CFStringRef host);

static inline bool sr_decode_loginwindow_bool(CFPropertyListRef val, bool *out_found) {
    bool found = false;
    bool result = false;
    if (val != NULL) {
        if (CFGetTypeID(val) == CFBooleanGetTypeID()) {
            found = true;
            result = CFBooleanGetValue((CFBooleanRef)val);
        } else if (CFGetTypeID(val) == CFNumberGetTypeID() &&
                   !CFNumberIsFloatType((CFNumberRef)val)) {
            int64_t n = 0;
            if (CFNumberGetValue((CFNumberRef)val, kCFNumberSInt64Type, &n) &&
                (n == 0 || n == 1)) {
                found = true;
                result = (n != 0);
            }
        }
    }
    if (out_found != NULL) {
        *out_found = found;
    }
    return result;
}

static inline bool sr_read_domain_bool_with_copy(SrPrefCopyFn copy_fn,
                                                 CFStringRef domain,
                                                 CFStringRef key,
                                                 bool *out_found) {
    CFStringRef hosts[2] = { kCFPreferencesCurrentHost, kCFPreferencesAnyHost };
    for (int i = 0; i < 2; ++i) {
        CFPropertyListRef val = copy_fn(key, domain, kCFPreferencesCurrentUser, hosts[i]);
        if (val == NULL) {
            continue;
        }
        bool found = false;
        bool result = sr_decode_loginwindow_bool(val, &found);
        CFRelease(val);
        if (found) {
            if (out_found != NULL) {
                *out_found = true;
            }
            return result;
        }
    }
    if (out_found != NULL) {
        *out_found = false;
    }
    return false;
}

#ifdef __cplusplus
}
#endif

#endif /* UNIXNU_SESSION_RESTORE_TAL_PREFS_H */
