// SPDX-License-Identifier: BSD-2-Clause-Patent
#import <CoreGraphics/CoreGraphics.h>
#import <Foundation/Foundation.h>
#import <IOKit/IOKitLib.h>
#import <IOKit/IOMessage.h>
#import <IOKit/pwr_mgt/IOPM.h>
#import <IOKit/pwr_mgt/IOPMLib.h>
#include <dlfcn.h>
#include <errno.h>
#include <notify.h>
#include <os/log.h>
#include <signal.h>
#include <stdatomic.h>
#include <stdlib.h>
#include <sys/sysctl.h>

#include "LidLockPolicy.h"
#include "LidLockSubprocess.h"

#define LID_LOCK_POLL_INTERVAL_NS (2ull * NSEC_PER_SEC)
#define LID_LOCK_POLICY_REFRESH_NS (15ull * NSEC_PER_SEC)
#define LID_LOCK_POLICY_MAX_AGE_MS 30000ull
#define LID_LOCK_EXEC_TIMEOUT_MS 1000ull
#define LID_LOCK_EXEC_KILL_GRACE_MS 200ull
#define LID_LOCK_SHUTDOWN_WAIT_NS (1800ull * NSEC_PER_MSEC)
#define LID_LOCK_MAX_DISPLAYS 64u
#define LID_LOCK_MAX_DP_BYTES 16384u
#define LID_LOCK_EXEC_BUF_BYTES 16384u

static struct lid_lock_state gState;
static struct lid_lock_policy_gate gPolicyGate;
static os_log_t gLog = NULL;
static IONotificationPortRef gNotifyPort = NULL;
static io_object_t gInterestNotif = IO_OBJECT_NULL;
static io_service_t gRootDomain = IO_OBJECT_NULL;
static IONotificationPortRef gPowerPort = NULL;
static io_object_t gPowerNotifier = IO_OBJECT_NULL;
static io_connect_t gPowerConnect = IO_OBJECT_NULL;
static int gShieldToken = NOTIFY_TOKEN_INVALID;
static CFRunLoopRef gMainLoop = NULL;

static void *gLoginHandle = NULL;
static void (*gLockScreenFn)(void) = NULL;

// Keep dispatch objects in static strong storage under ARC.
static dispatch_source_t gSigTerm = nil;
static dispatch_source_t gSigInt = nil;
static dispatch_source_t gPollTimer = nil;
static dispatch_source_t gPolicyTimer = nil;
static dispatch_queue_t gWorkerQueue = nil;
static dispatch_group_t gWorkerGroup = nil;

static _Atomic int gShutdownFlag = 0;
static int gSleeping = 0;
static enum lid_lock_tri gCachedPolicy = LidLockUnknown;
static int gHasCachedPolicyTime = 0;
static uint64_t gCachedPolicyAtMs = 0;
static uint64_t gPendingEdgeGen = 0;
static int gNeedPolicyRefresh = 0;

static void invalidatePolicyCache(void) {
    lid_lock_policy_invalidate(&gPolicyGate);
    gCachedPolicy = LidLockUnknown;
    gHasCachedPolicyTime = 0;
    gCachedPolicyAtMs = 0;
}

static enum lid_lock_tri readClamshellClosedTri(io_service_t rootDomain) {
    CFTypeRef prop = IORegistryEntryCreateCFProperty(rootDomain, CFSTR("AppleClamshellState"), kCFAllocatorDefault, 0);
    if (!prop) return LidLockUnknown;
    enum lid_lock_tri res = LidLockUnknown;
    if (CFGetTypeID(prop) == CFBooleanGetTypeID()) {
        res = CFBooleanGetValue((CFBooleanRef)prop) ? LidLockTrue : LidLockFalse;
    }
    CFRelease(prop);
    return res;
}

static enum lid_lock_tri hasExternalDisplayTri(void) {
    int cg_ok = 0;
    for (int attempt = 0; attempt < 3; ++attempt) {
        uint32_t count = 0;
        CGError err = CGGetOnlineDisplayList(0, NULL, &count);
        if (err != kCGErrorSuccess || count > LID_LOCK_MAX_DISPLAYS) {
            os_log_error(gLog, "CGGetOnlineDisplayList count failed err=%d count=%u", (int)err, count);
            return LidLockUnknown;
        }
        // Request one extra sentinel slot to detect display-list growth between calls.
        const uint32_t cap = count + 1u;
        CGDirectDisplayID *displays = calloc(cap, sizeof(*displays));
        if (!displays) return LidLockUnknown;
        uint32_t actual = 0;
        err = CGGetOnlineDisplayList(cap, displays, &actual);
        if (err != kCGErrorSuccess) {
            free(displays);
            os_log_error(gLog, "CGGetOnlineDisplayList list failed err=%d", (int)err);
            return LidLockUnknown;
        }
        if (actual > LID_LOCK_MAX_DISPLAYS) {
            free(displays);
            os_log_error(gLog, "CGGetOnlineDisplayList exceeded max displays actual=%u", actual);
            return LidLockUnknown;
        }
        if (actual == count) {
            for (uint32_t i = 0; i < actual; ++i) {
                if (CGDisplayIsBuiltin(displays[i])) continue;
                if (lid_lock_is_virtual_vendor(CGDisplayVendorNumber(displays[i]))) continue;
                free(displays);
                return LidLockTrue;
            }
            free(displays);
            cg_ok = 1;
            break;
        }
        free(displays);
    }
    if (!cg_ok) {
        os_log_error(gLog, "CGGetOnlineDisplayList unstable topology");
        return LidLockUnknown;
    }

    size_t need = 0;
    if (sysctlbyname("kern.unixnu_dp_status", NULL, &need, NULL, 0) != 0) {
        os_log_error(gLog, "sysctl kern.unixnu_dp_status size failed errno=%d", errno);
        return LidLockUnknown;
    }
    if (need == 0 || need > LID_LOCK_MAX_DP_BYTES) {
        os_log_error(gLog, "sysctl kern.unixnu_dp_status invalid size=%zu", need);
        return LidLockUnknown;
    }
    char *dpBuf = calloc(need + 1, 1);
    if (!dpBuf) return LidLockUnknown;
    size_t got = need;
    if (sysctlbyname("kern.unixnu_dp_status", dpBuf, &got, NULL, 0) != 0 || got > need) {
        os_log_error(gLog, "sysctl kern.unixnu_dp_status read failed errno=%d got=%zu", errno, got);
        free(dpBuf);
        return LidLockUnknown;
    }
    dpBuf[got] = '\0';
    const enum lid_lock_tri dp = lid_lock_parse_dp_connected(dpBuf);
    free(dpBuf);
    if (dp == LidLockUnknown) {
        os_log_error(gLog, "kern.unixnu_dp_status parse returned unknown");
    }
    return dp;
}

static enum lid_lock_tri ensureShieldToken(void) {
    if (gShieldToken != NOTIFY_TOKEN_INVALID) return LidLockTrue;
    uint32_t nr = notify_register_check("com.apple.sessionagent.shieldWindowIsShowing", &gShieldToken);
    if (nr != NOTIFY_STATUS_OK || gShieldToken == NOTIFY_TOKEN_INVALID) {
        gShieldToken = NOTIFY_TOKEN_INVALID;
        os_log_error(gLog, "notify_register_check shield failed status=%u", nr);
        return LidLockUnknown;
    }
    return LidLockTrue;
}

static void resetShieldToken(void) {
    if (gShieldToken != NOTIFY_TOKEN_INVALID) {
        notify_cancel(gShieldToken);
        gShieldToken = NOTIFY_TOKEN_INVALID;
    }
}

static enum lid_lock_tri isScreenAlreadyLockedTri(void) {
    CFDictionaryRef sess = CGSessionCopyCurrentDictionary();
    if (!sess) {
        os_log_error(gLog, "CGSessionCopyCurrentDictionary returned NULL");
        return LidLockUnknown;
    }
    CFTypeRef onConsole = CFDictionaryGetValue(sess, kCGSessionOnConsoleKey);
    if (!onConsole || CFGetTypeID(onConsole) != CFBooleanGetTypeID() || !CFBooleanGetValue((CFBooleanRef)onConsole)) {
        CFRelease(sess);
        os_log(gLog, "session console membership absent or false; failing closed");
        return LidLockUnknown;
    }
    CFTypeRef loginDone = CFDictionaryGetValue(sess, kCGSessionLoginDoneKey);
    if (!loginDone || CFGetTypeID(loginDone) != CFBooleanGetTypeID() || !CFBooleanGetValue((CFBooleanRef)loginDone)) {
        CFRelease(sess);
        os_log(gLog, "session login not confirmed complete; failing closed");
        return LidLockUnknown;
    }
    // On macOS 27.3, CGSSessionScreenIsLocked is omitted when unlocked and boolean true when locked.
    CFTypeRef locked = CFDictionaryGetValue(sess, CFSTR("CGSSessionScreenIsLocked"));
    enum lid_lock_tri sessLocked = LidLockFalse;
    if (locked) {
        if (CFGetTypeID(locked) == CFBooleanGetTypeID()) {
            sessLocked = CFBooleanGetValue((CFBooleanRef)locked) ? LidLockTrue : LidLockFalse;
        } else {
            CFRelease(sess);
            os_log_error(gLog, "CGSSessionScreenIsLocked unexpected CF type");
            return LidLockUnknown;
        }
    }
    CFRelease(sess);
    if (sessLocked == LidLockTrue) return LidLockTrue;

    if (ensureShieldToken() != LidLockTrue) return LidLockUnknown;
    uint64_t val = 0;
    uint32_t nr = notify_get_state(gShieldToken, &val);
    if (nr != NOTIFY_STATUS_OK) {
        os_log_error(gLog, "notify_get_state shield failed status=%u; resetting token", nr);
        resetShieldToken();
        return LidLockUnknown;
    }
    return (val != 0) ? LidLockTrue : LidLockFalse;
}

static enum lid_lock_tri probeScreenLockImmediate(void) {
    static const char *const kArgv[] = {"/usr/sbin/sysadminctl", "-screenLock", "status", NULL};
    char buf[LID_LOCK_EXEC_BUF_BYTES];
    size_t outLen = 0;
    int exitCode = -1;
    enum lid_lock_exec_rc rc = lid_lock_run_capture(
        kArgv, buf, sizeof(buf), &outLen,
        LID_LOCK_EXEC_TIMEOUT_MS, LID_LOCK_EXEC_KILL_GRACE_MS,
        &gShutdownFlag, &exitCode);
    if (rc != LidLockExecOk) {
        os_log_error(gLog, "sysadminctl failed rc=%d code=%d len=%zu", (int)rc, exitCode, outLen);
        return LidLockUnknown;
    }
    enum lid_lock_tri parsed = lid_lock_parse_screenlock_immediate_len(buf, outLen);
    if (parsed == LidLockUnknown) {
        os_log_error(gLog, "sysadminctl status parse unknown len=%zu", outLen);
    }
    return parsed;
}

static enum lid_lock_tri currentCachedPolicy(int hasNow, uint64_t nowMs) {
    if (gCachedPolicy == LidLockUnknown || !gHasCachedPolicyTime || !hasNow) return LidLockUnknown;
    if (nowMs < gCachedPolicyAtMs || (nowMs - gCachedPolicyAtMs) > LID_LOCK_POLICY_MAX_AGE_MS) {
        return LidLockUnknown;
    }
    return gCachedPolicy;
}

static void attemptTriggerForGeneration(uint64_t expectedGen, const char *reason) {
    if (atomic_load(&gShutdownFlag)) return;
    if (gSleeping || !gState.initialized || gState.generation != expectedGen) {
        os_log(gLog, "skip gen=%llu (%s): sleeping or stale before probes", (unsigned long long)expectedGen, reason);
        return;
    }
    // Run display/sysctl/session/shield probes before the final lid + generation check.
    const enum lid_lock_tri ext = hasExternalDisplayTri();
    const enum lid_lock_tri locked = (ext == LidLockFalse) ? isScreenAlreadyLockedTri() : LidLockFalse;
    uint64_t nowMs = 0;
    const int hasNow = lid_lock_monotonic_ms(&nowMs);
    const enum lid_lock_tri policy = currentCachedPolicy(hasNow, nowMs);
    const enum lid_lock_tri closed = readClamshellClosedTri(gRootDomain);
    if (closed == LidLockFalse && gState.initialized && gState.generation == expectedGen) {
        // Record the observed reopen so a subsequent close is not suppressed.
        gPendingEdgeGen = 0;
        lid_lock_force_reopened(&gState);
        os_log(gLog, "skip gen=%llu (%s): final reread observed open; rearmed", (unsigned long long)expectedGen, reason);
        return;
    }
    if (gSleeping) {
        os_log(gLog, "skip gen=%llu (%s): system entered sleep", (unsigned long long)expectedGen, reason);
        return;
    }
    const enum lid_lock_action act = lid_lock_can_trigger(
        &gState, expectedGen, closed, ext, locked, policy, hasNow, nowMs);
    switch (act) {
    case LidLockTrigger:
        if (!gLockScreenFn) {
            os_log_error(gLog, "SACLockScreenImmediate unavailable");
            return;
        }
        os_log(gLog, "clamshell 0->1 (%s) gen=%llu: triggering immediate lock", reason, (unsigned long long)expectedGen);
        gLockScreenFn();
        {
            uint64_t doneMs = 0;
            int hasDone = lid_lock_monotonic_ms(&doneMs);
            lid_lock_note_locked(&gState, hasDone, doneMs);
        }
        os_log(gLog, "called SACLockScreenImmediate()");
        break;
    case LidLockSkipExternal:
        os_log(gLog, "clamshell 0->1 (%s): skip (external display active)", reason);
        break;
    case LidLockSkipAlreadyLocked:
        os_log(gLog, "clamshell 0->1 (%s): skip (already locked)", reason);
        break;
    case LidLockSkipPolicy:
        os_log(gLog, "clamshell 0->1 (%s): skip (screenLock delay not immediate)", reason);
        break;
    case LidLockSkipCooldown:
        os_log(gLog, "clamshell 0->1 (%s): skip (cooldown)", reason);
        break;
    case LidLockSkipProbeError:
        os_log_error(gLog, "clamshell 0->1 (%s): skip (probe error, fail closed)", reason);
        break;
    case LidLockSkipClockError:
        os_log_error(gLog, "clamshell 0->1 (%s): skip (clock error)", reason);
        break;
    case LidLockSkipStale:
        os_log(gLog, "clamshell 0->1 (%s): skip (stale generation or reopened)", reason);
        break;
    default:
        break;
    }
}

static void refreshPolicyAsync(const char *reason, uint64_t edgeGen) {
    if (atomic_load(&gShutdownFlag)) return;
    if (edgeGen != 0) gPendingEdgeGen = edgeGen;
    uint64_t myEpoch = 0;
    if (!lid_lock_policy_try_start(&gPolicyGate, &myEpoch)) {
        gNeedPolicyRefresh = 1;
        return;
    }
    gNeedPolicyRefresh = 0;
    const char *why = reason ? reason : "refresh";
    dispatch_group_async(gWorkerGroup, gWorkerQueue, ^{
        if (atomic_load(&gShutdownFlag)) return;
        const enum lid_lock_tri pol = probeScreenLockImmediate();
        uint64_t doneMs = 0;
        const int hasDone = lid_lock_monotonic_ms(&doneMs);
        if (atomic_load(&gShutdownFlag)) return;
        dispatch_async(dispatch_get_main_queue(), ^{
            if (atomic_load(&gShutdownFlag)) return;
            const int fresh = lid_lock_policy_complete(&gPolicyGate, myEpoch);
            if (!fresh) {
                os_log(gLog, "discarded obsolete policy result epoch=%llu current=%llu",
                       (unsigned long long)myEpoch, (unsigned long long)gPolicyGate.epoch);
                if (gPendingEdgeGen != 0 || gNeedPolicyRefresh) {
                    refreshPolicyAsync("epoch-retry", gPendingEdgeGen);
                }
                return;
            }
            gCachedPolicy = pol;
            gHasCachedPolicyTime = hasDone;
            gCachedPolicyAtMs = doneMs;
            const uint64_t pending = gPendingEdgeGen;
            gPendingEdgeGen = 0;
            if (pending != 0) {
                attemptTriggerForGeneration(pending, why);
            } else if (gNeedPolicyRefresh) {
                refreshPolicyAsync("queued-refresh", 0);
            }
        });
    });
}

static void reconcileClamshell(const char *reason) {
    if (atomic_load(&gShutdownFlag)) return;
    const enum lid_lock_tri closed = readClamshellClosedTri(gRootDomain);
    uint64_t gen = 0;
    const enum lid_lock_action act = lid_lock_observe(&gState, closed, &gen);
    switch (act) {
    case LidLockRetry:
        os_log_error(gLog, "AppleClamshellState unavailable (%s); will retry", reason);
        return;
    case LidLockSeedInitial:
        os_log(gLog, "seeded clamshell=%d (%s) gen=%llu", (int)closed, reason, (unsigned long long)gen);
        return;
    case LidLockReopened:
        gPendingEdgeGen = 0;
        os_log(gLog, "clamshell 1->0 (%s) gen=%llu", reason, (unsigned long long)gen);
        return;
    case LidLockRisingEdge: {
        uint64_t nowMs = 0;
        const int hasNow = lid_lock_monotonic_ms(&nowMs);
        const enum lid_lock_tri cached = currentCachedPolicy(hasNow, nowMs);
        if (cached != LidLockUnknown) {
            attemptTriggerForGeneration(gen, reason);
        } else {
            os_log(gLog, "clamshell 0->1 (%s) gen=%llu: policy cache cold, refreshing async", reason, (unsigned long long)gen);
            refreshPolicyAsync("edge-refresh", gen);
        }
        return;
    }
    default:
        return;
    }
}

static void clamshellInterest(void *refcon, io_service_t service, uint32_t messageType, void *messageArgument) {
    (void)refcon;
    (void)service;
    if (messageType == kIOPMMessageClamshellStateChange) {
        const uintptr_t bits = (uintptr_t)messageArgument;
        const int eventClosed = (bits & kClamshellStateBit) ? 1 : 0;
        if (!eventClosed) {
            // Preserve rapid reopen -> reclose transitions even if registry already reads closed.
            gPendingEdgeGen = 0;
            lid_lock_force_reopened(&gState);
            os_log(gLog, "clamshell event reported open; rearmed state machine");
            reconcileClamshell("interest-open");
            return;
        }
        reconcileClamshell("interest-close");
    } else if (messageType == kIOMessageServicePropertyChange) {
        reconcileClamshell("property");
    } else {
        reconcileClamshell("event");
    }
}

static void systemPowerCallback(void *refcon, io_service_t service, uint32_t messageType, void *messageArgument) {
    (void)refcon;
    (void)service;
    switch (messageType) {
    case kIOMessageCanSystemSleep:
        IOAllowPowerChange(gPowerConnect, (intptr_t)messageArgument);
        break;
    case kIOMessageSystemWillSleep:
        gSleeping = 1;
        gPendingEdgeGen = 0;
        lid_lock_invalidate(&gState);
        invalidatePolicyCache();
        IOAllowPowerChange(gPowerConnect, (intptr_t)messageArgument);
        break;
    case kIOMessageSystemHasPoweredOn:
        gSleeping = 0;
        gPendingEdgeGen = 0;
        lid_lock_invalidate(&gState);
        invalidatePolicyCache();
        reconcileClamshell("wake");
        refreshPolicyAsync("wake", 0);
        break;
    default:
        break;
    }
}

static dispatch_source_t makeSignalSource(int sig) {
    dispatch_source_t src = dispatch_source_create(DISPATCH_SOURCE_TYPE_SIGNAL, (uintptr_t)sig, 0, dispatch_get_main_queue());
    if (!src) {
        signal(sig, SIG_DFL);
        return nil;
    }
    signal(sig, SIG_IGN);
    dispatch_source_set_event_handler(src, ^{
        atomic_store(&gShutdownFlag, 1);
        if (gMainLoop) CFRunLoopStop(gMainLoop);
    });
    dispatch_resume(src);
    return src;
}

static dispatch_source_t makeTimer(uint64_t intervalNs, void (^handler)(void)) {
    dispatch_source_t t = dispatch_source_create(DISPATCH_SOURCE_TYPE_TIMER, 0, 0, dispatch_get_main_queue());
    if (!t) return nil;
    dispatch_source_set_timer(t, dispatch_time(DISPATCH_TIME_NOW, (int64_t)intervalNs), intervalNs, intervalNs / 10);
    dispatch_source_set_event_handler(t, handler);
    dispatch_resume(t);
    return t;
}

int main(void) {
    gLog = os_log_create("org.unixnu.sheng-lid-lock", "agent");
    gMainLoop = CFRunLoopGetCurrent();

    gLoginHandle = dlopen("/System/Library/PrivateFrameworks/login.framework/login", RTLD_LAZY);
    if (!gLoginHandle) {
        os_log_error(gLog, "dlopen login.framework failed");
        return 1;
    }
    gLockScreenFn = (void (*)(void))dlsym(gLoginHandle, "SACLockScreenImmediate");
    if (!gLockScreenFn) {
        os_log_error(gLog, "dlsym SACLockScreenImmediate failed");
        dlclose(gLoginHandle);
        return 1;
    }

    gWorkerQueue = dispatch_queue_create("org.unixnu.sheng-lid-lock.worker", DISPATCH_QUEUE_SERIAL);
    gWorkerGroup = dispatch_group_create();
    if (!gWorkerQueue || !gWorkerGroup) {
        os_log_error(gLog, "dispatch queue/group creation failed");
        return 1;
    }

    gSigTerm = makeSignalSource(SIGTERM);
    gSigInt = makeSignalSource(SIGINT);
    (void)ensureShieldToken();

    gRootDomain = IOServiceGetMatchingService(kIOMainPortDefault, IOServiceMatching("IOPMrootDomain"));
    if (gRootDomain == IO_OBJECT_NULL) {
        os_log_error(gLog, "IOPMrootDomain not found");
        return 1;
    }

    gNotifyPort = IONotificationPortCreate(kIOMainPortDefault);
    if (!gNotifyPort) {
        os_log_error(gLog, "IONotificationPortCreate failed");
        IOObjectRelease(gRootDomain);
        return 1;
    }
    CFRunLoopAddSource(gMainLoop, IONotificationPortGetRunLoopSource(gNotifyPort), kCFRunLoopDefaultMode);

    kern_return_t kr = IOServiceAddInterestNotification(
        gNotifyPort, gRootDomain, kIOGeneralInterest, clamshellInterest, NULL, &gInterestNotif);
    if (kr != KERN_SUCCESS) {
        os_log_error(gLog, "IOServiceAddInterestNotification failed: 0x%x", (unsigned)kr);
        IONotificationPortDestroy(gNotifyPort);
        IOObjectRelease(gRootDomain);
        return 1;
    }

    gPowerConnect = IORegisterForSystemPower(NULL, &gPowerPort, systemPowerCallback, &gPowerNotifier);
    if (gPowerConnect == IO_OBJECT_NULL || !gPowerPort) {
        os_log_error(gLog, "IORegisterForSystemPower failed");
        IOObjectRelease(gInterestNotif);
        IONotificationPortDestroy(gNotifyPort);
        IOObjectRelease(gRootDomain);
        return 1;
    }
    CFRunLoopAddSource(gMainLoop, IONotificationPortGetRunLoopSource(gPowerPort), kCFRunLoopDefaultMode);

    gPollTimer = makeTimer(LID_LOCK_POLL_INTERVAL_NS, ^{ reconcileClamshell("poll"); });
    gPolicyTimer = makeTimer(LID_LOCK_POLICY_REFRESH_NS, ^{ refreshPolicyAsync("periodic", 0); });
    if (!gPollTimer || !gPolicyTimer) {
        os_log_error(gLog, "failed to create periodic timers; exiting for launchd retry");
        if (gPollTimer) { dispatch_source_cancel(gPollTimer); gPollTimer = nil; }
        if (gPolicyTimer) { dispatch_source_cancel(gPolicyTimer); gPolicyTimer = nil; }
        IODeregisterForSystemPower(&gPowerNotifier);
        IOServiceClose(gPowerConnect);
        IONotificationPortDestroy(gPowerPort);
        IOObjectRelease(gInterestNotif);
        IONotificationPortDestroy(gNotifyPort);
        IOObjectRelease(gRootDomain);
        resetShieldToken();
        return 1;
    }

    os_log(gLog, "started");
    reconcileClamshell("startup");
    refreshPolicyAsync("startup", 0);
    CFRunLoopRun();

    atomic_store(&gShutdownFlag, 1);
    lid_lock_invalidate(&gState);
    invalidatePolicyCache();
    if (gPollTimer) { dispatch_source_cancel(gPollTimer); gPollTimer = nil; }
    if (gPolicyTimer) { dispatch_source_cancel(gPolicyTimer); gPolicyTimer = nil; }
    if (gSigTerm) { dispatch_source_cancel(gSigTerm); gSigTerm = nil; }
    if (gSigInt) { dispatch_source_cancel(gSigInt); gSigInt = nil; }
    if (dispatch_group_wait(gWorkerGroup, dispatch_time(DISPATCH_TIME_NOW, (int64_t)LID_LOCK_SHUTDOWN_WAIT_NS)) != 0) {
        os_log_error(gLog, "timed out waiting for active policy worker during shutdown");
    }
    if (gPowerNotifier != IO_OBJECT_NULL) IODeregisterForSystemPower(&gPowerNotifier);
    if (gPowerConnect != IO_OBJECT_NULL) IOServiceClose(gPowerConnect);
    if (gPowerPort) IONotificationPortDestroy(gPowerPort);
    if (gInterestNotif != IO_OBJECT_NULL) IOObjectRelease(gInterestNotif);
    if (gNotifyPort) IONotificationPortDestroy(gNotifyPort);
    if (gRootDomain != IO_OBJECT_NULL) IOObjectRelease(gRootDomain);
    resetShieldToken();
    os_log(gLog, "exited cleanly");
    return 0;
}
