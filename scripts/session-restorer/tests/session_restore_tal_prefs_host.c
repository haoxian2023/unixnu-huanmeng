/* SPDX-License-Identifier: BSD-2-Clause-Patent */
/* Host unit tests for SessionRestoreTalPrefs.h (CurrentHost > AnyHost, validation). */
#include "../SessionRestoreTalPrefs.h"

#include <stdio.h>

static int g_checks = 0;
static int g_failures = 0;

#define CHECK(expr)                                                                  \
    do {                                                                             \
        ++g_checks;                                                                  \
        if (!(expr)) {                                                               \
            ++g_failures;                                                            \
            fprintf(stderr, "FAIL %s:%d: %s\n", __FILE__, __LINE__, #expr);          \
        }                                                                            \
    } while (0)

static CFPropertyListRef g_cur_val = NULL;
static CFPropertyListRef g_any_val = NULL;
static int g_cur_calls = 0;
static int g_any_calls = 0;

static CFPropertyListRef fake_copy_pref(CFStringRef key,
                                        CFStringRef domain,
                                        CFStringRef user,
                                        CFStringRef host) {
    (void)key;
    (void)domain;
    (void)user;
    CFPropertyListRef src = NULL;
    if (CFEqual(host, kCFPreferencesCurrentHost)) {
        ++g_cur_calls;
        src = g_cur_val;
    } else if (CFEqual(host, kCFPreferencesAnyHost)) {
        ++g_any_calls;
        src = g_any_val;
    }
    return src ? CFRetain(src) : NULL;
}

static void reset_stub(CFPropertyListRef cur, CFPropertyListRef any) {
    g_cur_val = cur;
    g_any_val = any;
    g_cur_calls = 0;
    g_any_calls = 0;
}

int main(void) {
    CFStringRef domain = CFSTR("com.apple.loginwindow");
    CFStringRef key = CFSTR("TALLogoutSavesState");
    bool found = false;
    bool val = false;

    /* 1. CurrentHost boolean wins over AnyHost boolean (both directions). */
    reset_stub(kCFBooleanTrue, kCFBooleanFalse);
    val = sr_read_domain_bool_with_copy(fake_copy_pref, domain, key, &found);
    CHECK(found == true && val == true);
    CHECK(g_cur_calls == 1 && g_any_calls == 0);

    reset_stub(kCFBooleanFalse, kCFBooleanTrue);
    val = sr_read_domain_bool_with_copy(fake_copy_pref, domain, key, &found);
    CHECK(found == true && val == false);
    CHECK(g_cur_calls == 1 && g_any_calls == 0);

    /* 2. Invalid CurrentHost values fall back to AnyHost. */
    double f_one = 1.0;
    CFNumberRef cf_float = CFNumberCreate(NULL, kCFNumberDoubleType, &f_one);
    reset_stub(cf_float, kCFBooleanTrue);
    val = sr_read_domain_bool_with_copy(fake_copy_pref, domain, key, &found);
    CHECK(found == true && val == true);
    CHECK(g_cur_calls == 1 && g_any_calls == 1);

    reset_stub(CFSTR("1"), kCFBooleanFalse);
    val = sr_read_domain_bool_with_copy(fake_copy_pref, domain, key, &found);
    CHECK(found == true && val == false);
    CHECK(g_cur_calls == 1 && g_any_calls == 1);

    int64_t two = 2;
    CFNumberRef cf_two = CFNumberCreate(NULL, kCFNumberSInt64Type, &two);
    int64_t zero = 0;
    CFNumberRef cf_zero = CFNumberCreate(NULL, kCFNumberSInt64Type, &zero);
    reset_stub(cf_two, cf_zero);
    val = sr_read_domain_bool_with_copy(fake_copy_pref, domain, key, &found);
    CHECK(found == true && val == false);
    CHECK(g_cur_calls == 1 && g_any_calls == 1);

    /* 3. Absent CurrentHost falls back to valid int64 AnyHost. */
    int64_t one = 1;
    CFNumberRef cf_one = CFNumberCreate(NULL, kCFNumberSInt64Type, &one);
    reset_stub(NULL, cf_one);
    val = sr_read_domain_bool_with_copy(fake_copy_pref, domain, key, &found);
    CHECK(found == true && val == true);
    CHECK(g_cur_calls == 1 && g_any_calls == 1);

    /* 4. Large int64 rejected; no fallback available. */
    int64_t big = ((int64_t)1 << 33);
    CFNumberRef cf_big = CFNumberCreate(NULL, kCFNumberSInt64Type, &big);
    reset_stub(cf_big, NULL);
    val = sr_read_domain_bool_with_copy(fake_copy_pref, domain, key, &found);
    CHECK(found == false && val == false);
    CHECK(g_cur_calls == 1 && g_any_calls == 1);

    /* 5. Both absent -> unset. */
    reset_stub(NULL, NULL);
    val = sr_read_domain_bool_with_copy(fake_copy_pref, domain, key, &found);
    CHECK(found == false && val == false);
    CHECK(g_cur_calls == 1 && g_any_calls == 1);

    /* 6. Direct decode checks for negative and float 0.0. */
    int64_t neg = -1;
    CFNumberRef cf_neg = CFNumberCreate(NULL, kCFNumberSInt64Type, &neg);
    double f_zero = 0.0;
    CFNumberRef cf_fzero = CFNumberCreate(NULL, kCFNumberDoubleType, &f_zero);
    CHECK(sr_decode_loginwindow_bool(cf_neg, &found) == false && found == false);
    CHECK(sr_decode_loginwindow_bool(cf_fzero, &found) == false && found == false);
    CHECK(sr_decode_loginwindow_bool(NULL, &found) == false && found == false);

    CFRelease(cf_float);
    CFRelease(cf_two);
    CFRelease(cf_zero);
    CFRelease(cf_one);
    CFRelease(cf_big);
    CFRelease(cf_neg);
    CFRelease(cf_fzero);

    if (g_failures != 0) {
        fprintf(stderr, "session_restore_tal_prefs_host: %d failure(s) out of %d checks\n",
                g_failures, g_checks);
        return 1;
    }
    printf("session_restore_tal_prefs_host: PASS (%d/%d checks)\n", g_checks, g_checks);
    return 0;
}
