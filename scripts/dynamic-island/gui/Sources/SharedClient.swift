// SPDX-License-Identifier: BSD-2-Clause-Patent
import AppKit
import Carbon
import Darwin
import Foundation
import IOKit
import OSLog

@_silgen_name("proc_pidpath")
private func c_proc_pidpath(_ pid: pid_t, _ buffer: UnsafeMutableRawPointer, _ buffersize: UInt32) -> Int32

@_silgen_name("_NSGetEnviron")
private func c_NSGetEnviron() -> UnsafeMutablePointer<UnsafeMutablePointer<UnsafeMutablePointer<CChar>?>?>

enum KernelHealth: String {
    case oldKernel = "old_kernel"
    case diagInvalid = "diag_invalid"
    case uninitialized = "uninitialized"
    case unsupportedDonor = "unsupported_donor"
    case fault = "fault"
    case ready = "ready"
}

enum RegStatus: String {
    case ok = "ok"
    case mismatch = "mismatch"
    case lookupErr = "lookup_err"
}

enum PersistedStatus: String {
    case defaultState = "default"
    case on = "on"
    case off = "off"
    case corruptLeaf = "corrupt_leaf"
    case unreadable = "unreadable"
    case untrustedAncestor = "untrusted_ancestor"
}

enum UnreadableScope: String {
    case none = "none"
    case ancestor = "ancestor"
    case leaf = "leaf"
}

enum DiagPropState {
    case absent
    case unknown
    case value(UInt32)
}

struct KernelDiag {
    var initialized: Int
    var supported: Int
    var faulted: Int
    var bootApplied: Int
    var source: String
    var readerErr: Int32
    var applyErr: Int32
    var origSubtype: UInt32?
    var origOccluded: UInt32?
    var regSubtype: DiagPropState
    var regOccluded: DiagPropState
    var regErr: Int32
    var gen: UInt32
}

enum StateSummary: String {
    case untrustedStateHierarchy = "untrusted_state_hierarchy"
    case unsupportedKernelUnconfigured = "unsupported_kernel_unconfigured"
    case unsupportedKernelStagedOn = "unsupported_kernel_staged_on"
    case unsupportedKernelStagedOff = "unsupported_kernel_staged_off"
    case unsupportedKernelBadState = "unsupported_kernel_bad_state"
    case kernelDiagInvalid = "kernel_diag_invalid"
    case kernelUninitialized = "kernel_uninitialized"
    case unsupportedDonor = "unsupported_donor"
    case kernelFault = "kernel_fault"
    case registryErrorOrMismatch = "registry_error_or_mismatch"
    case bootArgOverrideOn = "boot_arg_override_on"
    case bootArgOverrideOff = "boot_arg_override_off"
    case stateCorruptOrUnreadable = "state_corrupt_or_unreadable"
    case activeSynced = "active_synced"
    case pendingRebootChange = "pending_reboot_change"
}

struct DynamicIslandStatus {
    var kernelHealth: KernelHealth
    var rawSysctl: Int?
    var bootApplied: Int?
    var diag: KernelDiag?

    var regStatus: RegStatus
    var regSubtype: UInt32?
    var regOccluded: UInt32?

    var persistedStatus: PersistedStatus
    var ancestorTrusted: Bool
    var unreadableScope: UnreadableScope
    var unreadableErrno: Int32
    var desiredNextBoot: Int?

    var bootArgOverride: Bool
    var pendingReboot: Int
    var stateSummary: StateSummary
    var statusExitCode: Int
}

enum WriteVerb {
    case set(Int)
    case toggle(Int)
    case stage(Int)
    case reset

    var wireFrame: String {
        switch self {
        case .set(let v): return "V1 SET \(v)\n"
        case .toggle(let v): return "V1 TOGGLE \(v)\n"
        case .stage(let v): return "V1 STAGE \(v)\n"
        case .reset: return "V1 RESET\n"
        }
    }
}

struct CommitResponse {
    var persisted: String
    var desired: Int
    var bootApplied: Int
    var pendingReboot: Int
    var dirSyncWarn: Bool
}

enum ClientWriteResult {
    case ok(CommitResponse)
    case serverError(String)
    case precommitError(String)
    case outcomeUnknown
}

enum MenuBarPrefReadResult {
    case value(Bool)
    case syncFailed
    case maintenance
}

enum ExistingDirOpenResult {
    case opened(Int32)
    case absent
    case error(Int32)
}

enum ReadyWriteResult {
    case ok, maintenance, failed
}

enum MenuBarLockAttempt {
    case acquired(Int32)
    case absent
    case busy
    case failed(Int32)
    case maintenance
}

enum StaleReadyCleanupResult {
    case clean
    case contended
    case failed(NSError)
    case maintenance
}

enum LaunchctlQueryState {
    case loaded
    case absent
    case domainAbsent
    case indeterminate(Int32, String)
}

enum RestartDialogResult {
    case accepted
    case fallbackManual(OSStatus)
    case maintenanceAborted
}

final class SharedClient {
    static let logger = Logger(subsystem: "org.unixnu.dynamic-island", category: "ui")

    static let canonicalOuterAppPath = "/Applications/Dynamic Island.app"
    static let canonicalMenuBarAppPath = "/Applications/Dynamic Island.app/Contents/Helpers/DynamicIslandMenuBar.app"
    static let canonicalMenuBarExecPath = "/Applications/Dynamic Island.app/Contents/Helpers/DynamicIslandMenuBar.app/Contents/MacOS/DynamicIslandMenuBar"
    static let maintenancePath = "/private/var/db/unixnu/dynamic-island/.maintenance"
    static let sockPath = "/private/var/db/unixnu/dynamic-island/sock/control.sock"
    static let agentLabel = "org.unixnu.dynamic-island-menubar"
    static let agentPlistPath = "/Library/LaunchAgents/org.unixnu.dynamic-island-menubar.plist"
    static let prefDomain: CFString = "org.unixnu.dynamic-island.ui" as CFString
    static let prefShowInMenuBarKey: CFString = "ShowInMenuBar" as CFString

    static let reqMax = 64
    static let respMax = 256
    private static let eintrMaxRetries = 64
    private static let solLocal: Int32 = 0
    private static let localPeerCred: Int32 = 0x001
    private static let adminGid: gid_t = 80
    static let maintenanceErrorCode = 1001

    // MARK: - Maintenance & Canonical Path Gate (m3 bounded EINTR lstat)

    static func isMaintenancePresent() -> Bool {
        var st = stat()
        let rc = retryLstat(maintenancePath, &st)
        if rc != 0 && errno == ENOENT {
            return false
        }
        return true
    }

    // R5-m3: Literal Bundle.main.bundlePath equality per signed spec L421 (rejects symlink aliases).
    static func isCanonicalBundle(expectedPath: String) -> Bool {
        return Bundle.main.bundlePath == expectedPath
    }

    static func isMaintenanceOrNonCanonical(expectedBundlePath: String) -> Bool {
        return isMaintenancePresent() || !isCanonicalBundle(expectedPath: expectedBundlePath)
    }

    // MARK: - Monotonic Clock & Syscall Wrappers (m3 bounded EINTR + M11 strict deadline)

    static func monotonicMs() -> UInt64 {
        var ts = timespec()
        if clock_gettime(CLOCK_UPTIME_RAW, &ts) != 0 {
            if clock_gettime(CLOCK_MONOTONIC, &ts) != 0 {
                return 0
            }
        }
        return UInt64(ts.tv_sec) * 1000 + UInt64(ts.tv_nsec / 1_000_000)
    }

    private static func retryLstat(_ path: String, _ st: UnsafeMutablePointer<stat>) -> Int32 {
        for _ in 0..<eintrMaxRetries {
            let rc = path.withCString { lstat($0, st) }
            if rc == 0 || errno != EINTR {
                return rc
            }
        }
        errno = EINTR
        return -1
    }

    private static func retryFlock(_ fd: Int32, _ op: Int32) -> Int32 {
        for _ in 0..<eintrMaxRetries {
            let rc = flock(fd, op)
            if rc == 0 || errno != EINTR {
                return rc
            }
        }
        errno = EINTR
        return -1
    }

    private static func retryOpenAt(_ dirFD: Int32, _ path: String, _ oflag: Int32, _ mode: mode_t = 0) -> Int32 {
        for _ in 0..<eintrMaxRetries {
            let fd = path.withCString { openat(dirFD, $0, oflag, mode) }
            if fd >= 0 || errno != EINTR {
                return fd
            }
        }
        errno = EINTR
        return -1
    }

    private static func retryFstat(_ fd: Int32, _ st: UnsafeMutablePointer<stat>) -> Int32 {
        for _ in 0..<eintrMaxRetries {
            let rc = fstat(fd, st)
            if rc == 0 || errno != EINTR {
                return rc
            }
        }
        errno = EINTR
        return -1
    }

    private static func retryFstatAt(_ dirFD: Int32, _ path: String, _ st: UnsafeMutablePointer<stat>, _ flag: Int32) -> Int32 {
        for _ in 0..<eintrMaxRetries {
            let rc = path.withCString { fstatat(dirFD, $0, st, flag) }
            if rc == 0 || errno != EINTR {
                return rc
            }
        }
        errno = EINTR
        return -1
    }

    private static func retryRead(_ fd: Int32, _ buf: UnsafeMutableRawPointer, _ count: Int) -> Int {
        for _ in 0..<eintrMaxRetries {
            let r = read(fd, buf, count)
            if r >= 0 || errno != EINTR {
                return r
            }
        }
        errno = EINTR
        return -1
    }

    private enum MutationError: Error {
        case maintenance
        case io(Int32)
    }

    // A cancellation stays distinct even if maintenance ends during cleanup.
    @discardableResult
    private static func retryMutation<T: SignedInteger>(
        _ expectedBundlePath: String?, _ operation: () -> T
    ) throws -> T {
        for _ in 0..<eintrMaxRetries {
            if isMaintenanceActive(expectedBundlePath: expectedBundlePath) {
                throw MutationError.maintenance
            }
            let result = operation()
            if result >= 0 { return result }
            let err = errno
            if err != EINTR { throw MutationError.io(err) }
        }
        throw MutationError.io(EINTR)
    }

    // M8: Deadline-aware socket read/write so EINTR retries never cross absolute deadlines.
    private static func retryReadDeadline(_ fd: Int32, _ buf: UnsafeMutableRawPointer, _ count: Int, deadlineMs: UInt64) -> Int {
        for _ in 0..<eintrMaxRetries {
            if monotonicMs() >= deadlineMs {
                errno = ETIMEDOUT
                return -1
            }
            let r = read(fd, buf, count)
            if r >= 0 || errno != EINTR {
                return r
            }
        }
        errno = EINTR
        return -1
    }

    private static func retryWriteDeadline(_ fd: Int32, _ buf: UnsafeRawPointer, _ count: Int, deadlineMs: UInt64) -> Int {
        for _ in 0..<eintrMaxRetries {
            if monotonicMs() >= deadlineMs {
                errno = ETIMEDOUT
                return -1
            }
            let w = write(fd, buf, count)
            if w >= 0 || errno != EINTR {
                return w
            }
        }
        errno = EINTR
        return -1
    }

    // M11: Strict absolute deadline check BEFORE and AFTER poll().
    private static func pollDeadline(_ fd: Int32, events: Int16, deadlineMs: UInt64) -> Int32 {
        for _ in 0..<eintrMaxRetries {
            let now = monotonicMs()
            if now >= deadlineMs {
                errno = ETIMEDOUT
                return 0
            }
            let rem = deadlineMs - now
            let timeout = Int32(min(rem, UInt64(Int32.max)))
            var pfd = pollfd(fd: fd, events: events, revents: 0)
            let rc = poll(&pfd, 1, timeout)
            if rc > 0 {
                if monotonicMs() >= deadlineMs {
                    errno = ETIMEDOUT
                    return 0
                }
                return rc
            }
            if rc == 0 {
                errno = ETIMEDOUT
                return 0
            }
            if errno != EINTR {
                return rc
            }
        }
        errno = EINTR
        return -1
    }

    // MARK: - Parsers (100% Parity with DynamicIslandCore.c & m1 canonical ordering)

    static func parseStateBytes(_ data: [UInt8]) -> Int? {
        switch data {
        case [0x30], [0x30, 0x0A], [0x30, 0x0D, 0x0A]:
            return 0
        case [0x31], [0x31, 0x0A], [0x31, 0x0D, 0x0A]:
            return 1
        default:
            return nil
        }
    }

    private static func parseUInt32Strict(_ s: Substring) -> UInt32? {
        guard !s.isEmpty, s.count <= 10 else { return nil }
        if s.count > 1 && s.first == "0" { return nil }
        var acc: UInt64 = 0
        for ch in s.utf8 {
            guard ch >= 48 && ch <= 57 else { return nil }
            acc = acc * 10 + UInt64(ch - 48)
            if acc > UInt64(UInt32.max) { return nil }
        }
        return UInt32(acc)
    }

    private static func parseInt32Strict(_ s: Substring) -> Int32? {
        guard !s.isEmpty else { return nil }
        var neg = false
        var slice = s
        if slice.first == "-" {
            neg = true
            slice = slice.dropFirst()
            guard !slice.isEmpty, slice.first != "0" else { return nil }
        } else if slice.count > 1 && slice.first == "0" {
            return nil
        }
        guard slice.count <= 10 else { return nil }
        var acc: UInt64 = 0
        for ch in slice.utf8 {
            guard ch >= 48 && ch <= 57 else { return nil }
            acc = acc * 10 + UInt64(ch - 48)
            if !neg && acc > UInt64(Int32.max) { return nil }
            if neg && acc > UInt64(Int32.max) + 1 { return nil }
        }
        if neg {
            if acc == UInt64(Int32.max) + 1 { return Int32.min }
            return -Int32(acc)
        }
        return Int32(acc)
    }

    // m1: Enforce exact canonical 13-key order matching ShengDynamicIslandPolicy.h.
    static func parseDiag(_ raw: String) -> KernelDiag? {
        guard raw.utf8.count >= 2, raw.utf8.count <= 320, raw.hasSuffix("\n") else { return nil }
        let body = raw.dropLast()
        if body.isEmpty || body.first == " " || body.last == " " { return nil }
        for b in body.utf8 {
            if b == 0 || b == 0x0A || b == 0x0D { return nil }
        }

        let canonicalKeys = [
            "initialized", "supported", "faulted", "boot_applied", "source",
            "reader_err", "apply_err", "orig_subtype", "orig_occluded",
            "reg_subtype", "reg_occluded", "reg_err", "gen"
        ]
        let validSources: Set<String> = [
            "uninitialized", "default", "state_file", "boot_arg", "invalid_fallback", "unsupported"
        ]

        let parts = body.split(separator: " ", omittingEmptySubsequences: false)
        guard parts.count == 13 else { return nil }

        var initialized = 0, supported = 0, faulted = 0, bootApplied = -1
        var source = ""
        var readerErr: Int32 = 0, applyErr: Int32 = 0, regErr: Int32 = 0
        var origSubtype: UInt32? = nil
        var origOccluded: UInt32? = nil
        var regSubtype: DiagPropState = .unknown
        var regOccluded: DiagPropState = .unknown
        var gen: UInt32 = 0

        for (idx, tok) in parts.enumerated() {
            guard !tok.isEmpty, let eq = tok.firstIndex(of: "=") else { return nil }
            let k = tok[..<eq]
            let v = tok[tok.index(after: eq)...]
            guard k == canonicalKeys[idx], !v.isEmpty else { return nil }

            switch idx {
            case 0:
                if v == "0" { initialized = 0 } else if v == "1" { initialized = 1 } else { return nil }
            case 1:
                if v == "0" { supported = 0 } else if v == "1" { supported = 1 } else { return nil }
            case 2:
                if v == "0" { faulted = 0 } else if v == "1" { faulted = 1 } else { return nil }
            case 3:
                guard let iv = parseInt32Strict(v), iv == -1 || iv == 0 || iv == 1 else { return nil }
                bootApplied = Int(iv)
            case 4:
                let s = String(v)
                guard validSources.contains(s) else { return nil }
                source = s
            case 5:
                guard let iv = parseInt32Strict(v) else { return nil }
                readerErr = iv
            case 6:
                guard let iv = parseInt32Strict(v) else { return nil }
                applyErr = iv
            case 7:
                if v == "absent" { origSubtype = nil }
                else if let uv = parseUInt32Strict(v) { origSubtype = uv }
                else { return nil }
            case 8:
                if v == "absent" { origOccluded = nil }
                else if let uv = parseUInt32Strict(v) { origOccluded = uv }
                else { return nil }
            case 9:
                if v == "absent" { regSubtype = .absent }
                else if v == "unknown" { regSubtype = .unknown }
                else if let uv = parseUInt32Strict(v) { regSubtype = .value(uv) }
                else { return nil }
            case 10:
                if v == "absent" { regOccluded = .absent }
                else if v == "unknown" { regOccluded = .unknown }
                else if let uv = parseUInt32Strict(v) { regOccluded = .value(uv) }
                else { return nil }
            case 11:
                guard let iv = parseInt32Strict(v) else { return nil }
                regErr = iv
            case 12:
                guard let uv = parseUInt32Strict(v) else { return nil }
                gen = uv
            default:
                return nil
            }
        }

        return KernelDiag(
            initialized: initialized,
            supported: supported,
            faulted: faulted,
            bootApplied: bootApplied,
            source: source,
            readerErr: readerErr,
            applyErr: applyErr,
            origSubtype: origSubtype,
            origOccluded: origOccluded,
            regSubtype: regSubtype,
            regOccluded: regOccluded,
            regErr: regErr,
            gen: gen
        )
    }

    // M10 + m1: Shared kernel-branch semantic classifier matching DynamicIslandCore.c 100%.
    static func classifyKernelHealth(
        intRC: Int32,
        intVal: Int32,
        intLen: Int,
        intErr: Int32,
        diagRC: Int32,
        diagRawBytes: [UInt8]
    ) -> (KernelHealth, Int?, Int?, KernelDiag?) {
        if intRC != 0 {
            if intErr == ENOENT || intErr == ENOTSUP {
                return (.oldKernel, nil, nil, nil)
            }
            return (.diagInvalid, nil, nil, nil)
        }
        guard intLen == MemoryLayout<Int32>.size else {
            return (.diagInvalid, nil, nil, nil)
        }
        let iv = Int(intVal)
        guard iv == -1 || iv == 0 || iv == 1 else {
            return (.diagInvalid, iv, nil, nil)
        }
        // m1: Mandatory terminal NUL from Darwin CTLTYPE_STRING SYSCTL_OUT(req, text, len+1).
        guard diagRC == 0, diagRawBytes.count >= 2, diagRawBytes.count <= 321, diagRawBytes.last == 0 else {
            return (.diagInvalid, iv, nil, nil)
        }
        let textBytes = diagRawBytes.dropLast()
        guard let s = String(bytes: textBytes, encoding: .utf8),
              let parsed = parseDiag(s),
              parsed.bootApplied == iv else {
            return (.diagInvalid, iv, nil, nil)
        }

        if parsed.initialized == 0 {
            let regUnknown: Bool
            if case .unknown = parsed.regSubtype, case .unknown = parsed.regOccluded {
                regUnknown = true
            } else {
                regUnknown = false
            }
            let canonicalUninit =
                iv == -1 &&
                parsed.supported == 0 &&
                parsed.faulted == 0 &&
                parsed.bootApplied == -1 &&
                parsed.source == "uninitialized" &&
                parsed.readerErr == 0 &&
                parsed.applyErr == 0 &&
                parsed.origSubtype == nil &&
                parsed.origOccluded == nil &&
                regUnknown &&
                parsed.regErr == 0 &&
                parsed.gen == 0
            return canonicalUninit ? (.uninitialized, iv, nil, parsed) : (.diagInvalid, iv, nil, nil)
        }

        // initialized == 1: enforce complete kernel producer invariant matrix (R2 M7, 100% parity with C).
        guard parsed.source != "uninitialized", parsed.gen == 1, parsed.readerErr >= 0 else {
            return (.diagInvalid, iv, nil, nil)
        }

        let srcDefault = (parsed.source == "default")
        let srcStateFile = (parsed.source == "state_file")
        let srcBootArg = (parsed.source == "boot_arg")
        let srcInvalidFB = (parsed.source == "invalid_fallback")
        let srcUnsupported = (parsed.source == "unsupported")

        if (srcDefault || srcStateFile) && parsed.readerErr != 0 {
            return (.diagInvalid, iv, nil, nil)
        }
        if srcInvalidFB && parsed.readerErr <= 0 {
            return (.diagInvalid, iv, nil, nil)
        }

        let regSubUnk: Bool
        if case .unknown = parsed.regSubtype { regSubUnk = true } else { regSubUnk = false }
        let regOccUnk: Bool
        if case .unknown = parsed.regOccluded { regOccUnk = true } else { regOccUnk = false }

        if parsed.supported == 0 {
            guard regSubUnk, regOccUnk, parsed.regErr == ENODEV, iv == -1 else {
                return (.diagInvalid, iv, nil, nil)
            }
            if parsed.faulted == 0 {
                guard srcUnsupported,
                      parsed.applyErr == ENOTSUP,
                      (parsed.origSubtype == nil || parsed.origOccluded == nil) else {
                    return (.diagInvalid, iv, nil, nil)
                }
                return (.unsupportedDonor, iv, nil, parsed)
            }
            guard !srcUnsupported,
                  parsed.origSubtype == nil,
                  parsed.origOccluded == nil,
                  (parsed.applyErr == ENOMEM || parsed.applyErr == ENODEV || parsed.applyErr == EIO) else {
                return (.diagInvalid, iv, nil, nil)
            }
            return (.fault, iv, nil, parsed)
        }

        // supported == 1: live registry consistency with copy_diag / readLivePropertyAction.
        if parsed.regErr == 0 {
            guard !regSubUnk && !regOccUnk else {
                return (.diagInvalid, iv, nil, nil)
            }
        } else if parsed.regErr == ENODEV || parsed.regErr == EIO {
            guard regSubUnk && regOccUnk else {
                return (.diagInvalid, iv, nil, nil)
            }
        } else if parsed.regErr == EFTYPE {
            guard regSubUnk || regOccUnk else {
                return (.diagInvalid, iv, nil, nil)
            }
        } else {
            return (.diagInvalid, iv, nil, nil)
        }

        guard !srcUnsupported,
              parsed.origSubtype != nil,
              parsed.origOccluded != nil else {
            return (.diagInvalid, iv, nil, nil)
        }

        if parsed.faulted == 0 {
            guard parsed.applyErr == 0, (iv == 0 || iv == 1) else {
                return (.diagInvalid, iv, nil, nil)
            }
            if (srcDefault || srcInvalidFB) && iv != 1 {
                return (.diagInvalid, iv, nil, nil)
            }
            return (.ready, iv, iv, parsed)
        }

        // supported == 1 && faulted == 1: only targetEnabled==0 removal failure (state_file/boot_arg, EIO/EFAULT).
        guard iv == -1,
              (srcStateFile || srcBootArg),
              (parsed.applyErr == EIO || parsed.applyErr == EFAULT) else {
            return (.diagInvalid, iv, nil, nil)
        }
        return (.fault, iv, nil, parsed)
    }

    // m1 + R3-m5: Strict canonical ASCII 5-field V1 OK / V1 ERR parser (rejects all non-ASCII/control bytes BEFORE String decode).
    static func parseResponseFrame(_ bytes: [UInt8]) -> ClientWriteResult {
        guard bytes.count >= 8, bytes.count <= respMax,
              bytes.last == 0x0A else {
            return .outcomeUnknown
        }
        for i in 0..<(bytes.count - 1) {
            let b = bytes[i]
            if b < 0x20 || b > 0x7E {
                return .outcomeUnknown
            }
        }
        guard let body = String(bytes: bytes[0..<(bytes.count - 1)], encoding: .ascii) else {
            return .outcomeUnknown
        }
        if body.hasPrefix("V1 ERR ") {
            let code = String(body.dropFirst(7))
            let validErrs: Set<String> = [
                "EPROTO", "EPERM", "EPERM_NOT_CONSOLE", "EINTERNAL", "ENOTINSTALLED",
                "EUNTRUSTED_PATH", "EIO_PRECOMMIT", "UNSUPPORTED_KERNEL",
                "EAMBIGUOUS_STATE", "EBUSY_CONFLICT"
            ]
            return validErrs.contains(code) ? .serverError(code) : .outcomeUnknown
        }
        if body.hasPrefix("V1 OK ") {
            let rem = body.dropFirst(6)
            if rem.isEmpty || rem.first == " " || rem.last == " " {
                return .outcomeUnknown
            }
            let expectedKeys = ["persisted", "desired", "boot_applied", "pending_reboot", "dir_sync"]
            let parts = rem.split(separator: " ", omittingEmptySubsequences: false)
            guard parts.count == 5 else { return .outcomeUnknown }
            var vals: [String] = []
            for (idx, p) in parts.enumerated() {
                guard !p.isEmpty, let eq = p.firstIndex(of: "=") else { return .outcomeUnknown }
                let k = p[..<eq]
                let v = p[p.index(after: eq)...]
                guard k == expectedKeys[idx], !v.isEmpty else { return .outcomeUnknown }
                vals.append(String(v))
            }
            let persisted = vals[0]
            guard persisted == "0" || persisted == "1" || persisted == "default",
                  (vals[1] == "0" || vals[1] == "1"), let des = Int(vals[1]),
                  (vals[2] == "-1" || vals[2] == "0" || vals[2] == "1"), let ba = Int(vals[2]),
                  (vals[3] == "0" || vals[3] == "1"), let pr = Int(vals[3]),
                  (vals[4] == "ok" || vals[4] == "warn") else {
                return .outcomeUnknown
            }
            return .ok(CommitResponse(
                persisted: persisted,
                desired: des,
                bootApplied: ba,
                pendingReboot: pr,
                dirSyncWarn: (vals[4] == "warn")
            ))
        }
        return .outcomeUnknown
    }

    // m4: Alignment-safe 4-byte little-endian UInt32 decoder.
    private static func decodeLEUInt32(_ data: Data) -> UInt32? {
        guard data.count == 4 else { return nil }
        var b0: UInt8 = 0, b1: UInt8 = 0, b2: UInt8 = 0, b3: UInt8 = 0
        data.withUnsafeBytes { ptr in
            b0 = ptr[0]; b1 = ptr[1]; b2 = ptr[2]; b3 = ptr[3]
        }
        return UInt32(b0) | (UInt32(b1) << 8) | (UInt32(b2) << 16) | (UInt32(b3) << 24)
    }

    // MARK: - Passwordless In-Process Status Read

    static func readStatus() -> DynamicIslandStatus {
        var intVal: Int32 = -1
        var intLen = MemoryLayout<Int32>.size
        let intRC = sysctlbyname("kern.unixnu_dynamic_island", &intVal, &intLen, nil, 0)
        let intErr = errno

        var diagRC: Int32 = -1
        var diagBytes: [UInt8] = []
        if intRC == 0 && intLen == MemoryLayout<Int32>.size {
            var dbuf = [UInt8](repeating: 0, count: 322)
            var dlen = 322
            diagRC = dbuf.withUnsafeMutableBytes { ptr in
                sysctlbyname("kern.unixnu_dynamic_island_diag", ptr.baseAddress, &dlen, nil, 0)
            }
            if diagRC == 0 && dlen <= dbuf.count {
                diagBytes = Array(dbuf[0..<dlen])
            }
        }

        let (kh, rawSysctl, bootApplied, diag) = classifyKernelHealth(
            intRC: intRC,
            intVal: intVal,
            intLen: intLen,
            intErr: intErr,
            diagRC: diagRC,
            diagRawBytes: diagBytes
        )

        // 2. Live IORegistry check via IORegistryEntryCreateCFProperties
        var regStatus: RegStatus = .lookupErr
        var regSubtype: UInt32? = nil
        var regOccluded: UInt32? = nil
        var lookupOK = false
        var badType = false

        let prod = IORegistryEntryFromPath(kIOMainPortDefault, "IODeviceTree:/product")
        if prod != IO_OBJECT_NULL {
            var propsRef: Unmanaged<CFMutableDictionary>?
            let kr = IORegistryEntryCreateCFProperties(prod, &propsRef, kCFAllocatorDefault, 0)
            IOObjectRelease(prod)
            if kr == KERN_SUCCESS, let props = propsRef?.takeRetainedValue() as? [String: Any] {
                lookupOK = true
                if let subObj = props["artwork-device-subtype"] {
                    if let d = subObj as? Data, let v = decodeLEUInt32(d) {
                        regSubtype = v
                    } else {
                        badType = true
                    }
                }
                if let occObj = props["partially-occluded-display"] {
                    if let d = occObj as? Data, let v = decodeLEUInt32(d) {
                        regOccluded = v
                    } else {
                        badType = true
                    }
                }
            }
        }

        if !lookupOK || badType || (diag != nil && diag!.regErr != 0) {
            regStatus = .lookupErr
        } else if kh == .ready, let ba = bootApplied, let d = diag {
            if ba == 1 {
                let diagMatch: Bool
                if case .value(let rs) = d.regSubtype, case .value(let ro) = d.regOccluded,
                   let os = d.origSubtype, let oo = d.origOccluded {
                    diagMatch = (rs == os && ro == oo && regSubtype == os && regOccluded == oo)
                } else {
                    diagMatch = false
                }
                regStatus = diagMatch ? .ok : .mismatch
            } else {
                let diagMatch: Bool
                if case .absent = d.regSubtype, case .absent = d.regOccluded {
                    diagMatch = (regSubtype == nil && regOccluded == nil)
                } else {
                    diagMatch = false
                }
                regStatus = diagMatch ? .ok : .mismatch
            }
        } else {
            regStatus = .ok
        }

        // 3. Protected FS persisted state traversal (m3: capture errno BEFORE close!)
        var ps: PersistedStatus = .defaultState
        var ancestorTrusted = true
        var unreadableScope: UnreadableScope = .none
        var unreadableErrno: Int32 = 0
        var desiredNextBoot: Int? = 1

        func isTrustedPerms(_ st: stat) -> Bool {
            return st.st_uid == 0 && st.st_gid == 0 && (st.st_mode & 0o022) == 0
        }

        let steps: [(String, Bool)] = [
            ("/private", true),
            ("var", true),
            ("db", true),
            ("unixnu", false),
            ("dynamic-island", false)
        ]

        var curFD: Int32 = AT_FDCWD
        var reachedDI = true
        for (name, required) in steps {
            var st = stat()
            let src = retryFstatAt(curFD, name, &st, AT_SYMLINK_NOFOLLOW)
            if src != 0 {
                let err = errno
                if curFD != AT_FDCWD { _ = close(curFD) }
                reachedDI = false
                if err == ENOENT {
                    if required {
                        ps = .untrustedAncestor
                        ancestorTrusted = false
                        desiredNextBoot = 1
                    } else {
                        ps = .defaultState
                        ancestorTrusted = true
                        desiredNextBoot = 1
                    }
                } else if err == ELOOP || err == ENOTDIR {
                    ps = .untrustedAncestor
                    ancestorTrusted = false
                    desiredNextBoot = 1
                } else {
                    ps = .unreadable
                    ancestorTrusted = false
                    unreadableScope = .ancestor
                    unreadableErrno = err
                    desiredNextBoot = nil
                }
                break
            }
            if (st.st_mode & S_IFMT) != S_IFDIR || !isTrustedPerms(st) {
                if curFD != AT_FDCWD { _ = close(curFD) }
                reachedDI = false
                ps = .untrustedAncestor
                ancestorTrusted = false
                desiredNextBoot = 1
                break
            }
            let nextFD = retryOpenAt(curFD, name, O_RDONLY | O_DIRECTORY | O_NOFOLLOW | O_NONBLOCK | O_CLOEXEC)
            let openErr = errno
            if curFD != AT_FDCWD { _ = close(curFD) }
            if nextFD < 0 {
                reachedDI = false
                if openErr == ENOENT {
                    if required {
                        ps = .untrustedAncestor
                        ancestorTrusted = false
                        desiredNextBoot = 1
                    } else {
                        ps = .defaultState
                        ancestorTrusted = true
                        desiredNextBoot = 1
                    }
                } else if openErr == ELOOP || openErr == ENOTDIR {
                    ps = .untrustedAncestor
                    ancestorTrusted = false
                    desiredNextBoot = 1
                } else {
                    ps = .unreadable
                    ancestorTrusted = false
                    unreadableScope = .ancestor
                    unreadableErrno = openErr
                    desiredNextBoot = nil
                }
                break
            }
            var fst = stat()
            if retryFstat(nextFD, &fst) != 0 {
                let err = errno
                _ = close(nextFD)
                reachedDI = false
                ps = .unreadable
                ancestorTrusted = false
                unreadableScope = .ancestor
                unreadableErrno = err
                desiredNextBoot = nil
                break
            }
            if (fst.st_mode & S_IFMT) != S_IFDIR || !isTrustedPerms(fst) {
                _ = close(nextFD)
                reachedDI = false
                ps = .untrustedAncestor
                ancestorTrusted = false
                desiredNextBoot = 1
                break
            }
            curFD = nextFD
        }

        if reachedDI {
            defer { _ = close(curFD) }
            var lst = stat()
            if retryFstatAt(curFD, "state", &lst, AT_SYMLINK_NOFOLLOW) != 0 {
                let err = errno
                if err == ENOENT {
                    ps = .defaultState
                    ancestorTrusted = true
                    desiredNextBoot = 1
                } else {
                    ps = .unreadable
                    ancestorTrusted = true
                    unreadableScope = .leaf
                    unreadableErrno = err
                    desiredNextBoot = nil
                }
            } else if (lst.st_mode & S_IFMT) == S_IFDIR {
                ps = .untrustedAncestor
                ancestorTrusted = false
                desiredNextBoot = 1
            } else if (lst.st_mode & S_IFMT) != S_IFREG || !isTrustedPerms(lst) || lst.st_size < 1 || lst.st_size > 16 {
                ps = .corruptLeaf
                ancestorTrusted = true
                desiredNextBoot = 1
            } else {
                let lfd = retryOpenAt(curFD, "state", O_RDONLY | O_NOFOLLOW | O_NONBLOCK | O_CLOEXEC)
                if lfd < 0 {
                    let err = errno
                    if err == ENOENT {
                        ps = .defaultState; ancestorTrusted = true; desiredNextBoot = 1
                    } else if err == EISDIR {
                        ps = .untrustedAncestor; ancestorTrusted = false; desiredNextBoot = 1
                    } else if err == ELOOP {
                        ps = .corruptLeaf; ancestorTrusted = true; desiredNextBoot = 1
                    } else {
                        ps = .unreadable; ancestorTrusted = true; unreadableScope = .leaf
                        unreadableErrno = err; desiredNextBoot = nil
                    }
                } else {
                    defer { _ = close(lfd) }
                    var fst = stat()
                    if retryFstat(lfd, &fst) != 0 {
                        let err = errno
                        ps = .unreadable; ancestorTrusted = true; unreadableScope = .leaf
                        unreadableErrno = err; desiredNextBoot = nil
                    } else if (fst.st_mode & S_IFMT) == S_IFDIR {
                        ps = .untrustedAncestor; ancestorTrusted = false; desiredNextBoot = 1
                    } else if (fst.st_mode & S_IFMT) != S_IFREG || !isTrustedPerms(fst) || fst.st_size < 1 || fst.st_size > 16 {
                        ps = .corruptLeaf; ancestorTrusted = true; desiredNextBoot = 1
                    } else {
                        var buf = [UInt8](repeating: 0, count: 17)
                        var total = 0
                        var readFailed: Int32? = nil
                        while total < 17 {
                            let r = buf.withUnsafeMutableBytes { ptr -> Int in
                                retryRead(lfd, ptr.baseAddress!.advanced(by: total), 17 - total)
                            }
                            if r < 0 { readFailed = errno; break }
                            if r == 0 { break }
                            total += r
                        }
                        if let err = readFailed {
                            ps = .unreadable; ancestorTrusted = true; unreadableScope = .leaf
                            unreadableErrno = err; desiredNextBoot = nil
                        } else if total != Int(fst.st_size) || total > 16 {
                            ps = .corruptLeaf; ancestorTrusted = true; desiredNextBoot = 1
                        } else if let val = parseStateBytes(Array(buf[0..<total])) {
                            ps = (val == 1) ? .on : .off
                            ancestorTrusted = true
                            desiredNextBoot = val
                        } else {
                            ps = .corruptLeaf; ancestorTrusted = true; desiredNextBoot = 1
                        }
                    }
                }
            }
        }

        // 4. Finalize Layer-2 summary & single pending_reboot formula
        let bootArgOverride = (kh == .ready) && (diag?.source == "boot_arg")
        let pendingReboot: Int
        if kh == .ready && regStatus == .ok && !bootArgOverride && ps != .unreadable,
           let des = desiredNextBoot, let ba = bootApplied, des != ba {
            pendingReboot = 1
        } else {
            pendingReboot = 0
        }

        let summary: StateSummary
        let exitCode: Int
        if ps == .untrustedAncestor {
            summary = .untrustedStateHierarchy; exitCode = 1
        } else if kh == .oldKernel {
            switch ps {
            case .defaultState: summary = .unsupportedKernelUnconfigured; exitCode = 0
            case .on: summary = .unsupportedKernelStagedOn; exitCode = 0
            case .off: summary = .unsupportedKernelStagedOff; exitCode = 0
            default: summary = .unsupportedKernelBadState; exitCode = 1
            }
        } else if kh == .diagInvalid {
            summary = .kernelDiagInvalid; exitCode = 1
        } else if kh == .uninitialized {
            summary = .kernelUninitialized; exitCode = 1
        } else if kh == .unsupportedDonor {
            summary = .unsupportedDonor; exitCode = 0
        } else if kh == .fault {
            summary = .kernelFault; exitCode = 1
        } else if regStatus != .ok {
            summary = .registryErrorOrMismatch; exitCode = 1
        } else if bootArgOverride {
            summary = (bootApplied == 1) ? .bootArgOverrideOn : .bootArgOverrideOff
            exitCode = (ps == .corruptLeaf || ps == .unreadable) ? 1 : 0
        } else if ps == .corruptLeaf || ps == .unreadable {
            summary = .stateCorruptOrUnreadable; exitCode = 1
        } else if desiredNextBoot == bootApplied {
            summary = .activeSynced; exitCode = 0
        } else {
            summary = .pendingRebootChange; exitCode = 0
        }

        return DynamicIslandStatus(
            kernelHealth: kh,
            rawSysctl: rawSysctl,
            bootApplied: bootApplied,
            diag: diag,
            regStatus: regStatus,
            regSubtype: regSubtype,
            regOccluded: regOccluded,
            persistedStatus: ps,
            ancestorTrusted: ancestorTrusted,
            unreadableScope: unreadableScope,
            unreadableErrno: unreadableErrno,
            desiredNextBoot: desiredNextBoot,
            bootArgOverride: bootArgOverride,
            pendingReboot: pendingReboot,
            stateSummary: summary,
            statusExitCode: exitCode
        )
    }

    // MARK: - Daemon Socket Client (SO_NOSIGPIPE=1, SHUT_WR, M11 strict deadline)

    private static func verifySocketHierarchy() -> String? {
        func isTrusted(_ st: stat) -> Bool {
            return st.st_uid == 0 && st.st_gid == 0 && (st.st_mode & 0o022) == 0
        }
        let steps: [(String, Bool)] = [
            ("/private", true),
            ("var", true),
            ("db", true),
            ("unixnu", false),
            ("dynamic-island", false),
            ("sock", false)
        ]
        var curFD: Int32 = AT_FDCWD
        for (name, required) in steps {
            var st = stat()
            if retryFstatAt(curFD, name, &st, AT_SYMLINK_NOFOLLOW) != 0 {
                let err = errno
                if curFD != AT_FDCWD { _ = close(curFD) }
                if err == ENOENT { return required ? "EUNTRUSTED_PATH" : "ENOTINSTALLED" }
                if err == ELOOP || err == ENOTDIR || err == EACCES || err == EPERM { return "EUNTRUSTED_PATH" }
                return "EIO_PRECOMMIT"
            }
            if (st.st_mode & S_IFMT) != S_IFDIR || !isTrusted(st) {
                if curFD != AT_FDCWD { _ = close(curFD) }
                return "EUNTRUSTED_PATH"
            }
            let nextFD = retryOpenAt(curFD, name, O_RDONLY | O_DIRECTORY | O_NOFOLLOW | O_NONBLOCK | O_CLOEXEC)
            let openErr = errno
            if curFD != AT_FDCWD { _ = close(curFD) }
            if nextFD < 0 {
                if openErr == ENOENT { return required ? "EUNTRUSTED_PATH" : "ENOTINSTALLED" }
                if openErr == ELOOP || openErr == ENOTDIR || openErr == EACCES || openErr == EPERM { return "EUNTRUSTED_PATH" }
                return "EIO_PRECOMMIT"
            }
            var fst = stat()
            if retryFstat(nextFD, &fst) != 0 {
                let err = errno
                _ = close(nextFD)
                return (err == EACCES || err == EPERM) ? "EUNTRUSTED_PATH" : "EIO_PRECOMMIT"
            }
            if (fst.st_mode & S_IFMT) != S_IFDIR || !isTrusted(fst) {
                _ = close(nextFD)
                return "EUNTRUSTED_PATH"
            }
            curFD = nextFD
        }
        defer { _ = close(curFD) }

        var sst = stat()
        if retryFstatAt(curFD, "control.sock", &sst, AT_SYMLINK_NOFOLLOW) != 0 {
            return (errno == ENOENT) ? "ENOTINSTALLED" : "EIO_PRECOMMIT"
        }
        guard (sst.st_mode & S_IFMT) == S_IFSOCK,
              sst.st_uid == 0,
              sst.st_gid == adminGid,
              (sst.st_mode & 0o7777) == 0o660 else {
            return "EUNTRUSTED_PATH"
        }
        return nil
    }

    // Core non-blocking SO_NOSIGPIPE=1 + SHUT_WR + strict-deadline exchange on a connected socket.
    static func exchangeFrameOnConnectedSocket(
        fd: Int32,
        verb: WriteVerb,
        writeTimeoutMs: UInt64 = 2000,
        readTimeoutMs: UInt64 = 5000
    ) -> ClientWriteResult {
        let reqBytes = Array(verb.wireFrame.utf8)
        guard reqBytes.count >= 2 && reqBytes.count <= reqMax else {
            return .precommitError("EPROTO")
        }

        // Write full request frame under strict absolute deadline (R2 M8 + M11)
        let writeDeadline = monotonicMs() + writeTimeoutMs
        var bytesWritten = 0
        while bytesWritten < reqBytes.count {
            if monotonicMs() >= writeDeadline {
                return .precommitError("EIO_PRECOMMIT")
            }
            let w = reqBytes.withUnsafeBytes { ptr -> Int in
                retryWriteDeadline(fd, ptr.baseAddress!.advanced(by: bytesWritten), reqBytes.count - bytesWritten, deadlineMs: writeDeadline)
            }
            if w > 0 {
                bytesWritten += w
                continue
            }
            if w < 0 && (errno == EAGAIN || errno == EWOULDBLOCK) {
                guard pollDeadline(fd, events: Int16(POLLOUT), deadlineMs: writeDeadline) > 0 else {
                    return .precommitError("EIO_PRECOMMIT")
                }
                continue
            }
            return .precommitError("EIO_PRECOMMIT")
        }

        // Full request sent (bytesWritten == reqBytes.count): any subsequent failure is OUTCOME_UNKNOWN
        guard shutdown(fd, SHUT_WR) == 0 else {
            return .outcomeUnknown
        }

        var respBuf = [UInt8](repeating: 0, count: respMax + 1)
        var respLen = 0
        let readDeadline = monotonicMs() + readTimeoutMs
        while true {
            if monotonicMs() >= readDeadline || respLen > respMax {
                return .outcomeUnknown
            }
            let r = respBuf.withUnsafeMutableBytes { ptr -> Int in
                retryReadDeadline(fd, ptr.baseAddress!.advanced(by: respLen), ptr.count - respLen, deadlineMs: readDeadline)
            }
            if r > 0 {
                respLen += r
                if respLen > respMax || monotonicMs() >= readDeadline {
                    return .outcomeUnknown
                }
                continue
            }
            if r == 0 {
                if monotonicMs() >= readDeadline {
                    return .outcomeUnknown
                }
                break
            }
            if errno == EAGAIN || errno == EWOULDBLOCK {
                guard pollDeadline(fd, events: Int16(POLLIN), deadlineMs: readDeadline) > 0 else {
                    return .outcomeUnknown
                }
                continue
            }
            return .outcomeUnknown
        }

        return parseResponseFrame(Array(respBuf[0..<respLen]))
    }

    static func sendDaemonRequest(_ verb: WriteVerb, expectedBundlePath: String? = nil) -> ClientWriteResult {
        if let exp = expectedBundlePath {
            if isMaintenanceOrNonCanonical(expectedBundlePath: exp) {
                return .precommitError("EMAINTENANCE")
            }
        } else if isMaintenancePresent() {
            return .precommitError("EMAINTENANCE")
        }
        if let herr = verifySocketHierarchy() {
            return .precommitError(herr)
        }

        let fd = socket(AF_UNIX, SOCK_STREAM, 0)
        guard fd >= 0 else {
            return .precommitError("EIO_PRECOMMIT")
        }
        defer { _ = close(fd) }

        var one: Int32 = 1
        guard setsockopt(fd, SOL_SOCKET, SO_NOSIGPIPE, &one, socklen_t(MemoryLayout<Int32>.size)) == 0 else {
            return .precommitError("EIO_PRECOMMIT")
        }

        let fl = fcntl(fd, F_GETFL, 0)
        guard fl >= 0,
              fcntl(fd, F_SETFL, fl | O_NONBLOCK) == 0,
              fcntl(fd, F_SETFD, FD_CLOEXEC) == 0 else {
            return .precommitError("EIO_PRECOMMIT")
        }

        var addr = sockaddr_un()
        addr.sun_family = sa_family_t(AF_UNIX)
        let pathBytes = Array(sockPath.utf8)
        guard pathBytes.count < MemoryLayout.size(ofValue: addr.sun_path) else {
            return .precommitError("EIO_PRECOMMIT")
        }
        withUnsafeMutableBytes(of: &addr.sun_path) { raw in
            for i in 0..<pathBytes.count {
                raw[i] = pathBytes[i]
            }
            raw[pathBytes.count] = 0
        }

        let connDeadline = monotonicMs() + 2000
        var crc: Int32 = -1
        for _ in 0..<eintrMaxRetries {
            if monotonicMs() >= connDeadline {
                errno = ETIMEDOUT
                crc = -1
                break
            }
            crc = withUnsafePointer(to: &addr) { ptr in
                ptr.withMemoryRebound(to: sockaddr.self, capacity: 1) { sa in
                    connect(fd, sa, socklen_t(MemoryLayout<sockaddr_un>.size))
                }
            }
            if crc == 0 || errno != EINTR { break }
        }
        if crc != 0 {
            if errno == EINPROGRESS || errno == EAGAIN {
                guard pollDeadline(fd, events: Int16(POLLOUT), deadlineMs: connDeadline) > 0 else {
                    return .precommitError("EDAEMON_UNAVAILABLE")
                }
                var soErr: Int32 = 0
                var soLen = socklen_t(MemoryLayout<Int32>.size)
                guard getsockopt(fd, SOL_SOCKET, SO_ERROR, &soErr, &soLen) == 0, soErr == 0 else {
                    return .precommitError("EDAEMON_UNAVAILABLE")
                }
            } else {
                return .precommitError("EDAEMON_UNAVAILABLE")
            }
        }

        var cred = xucred()
        var credLen = socklen_t(MemoryLayout<xucred>.size)
        guard getsockopt(fd, solLocal, localPeerCred, &cred, &credLen) == 0,
              credLen == socklen_t(MemoryLayout<xucred>.size),
              cred.cr_version == UInt32(XUCRED_VERSION),
              cred.cr_uid == 0 else {
            return .precommitError("EUNTRUSTED_PATH")
        }

        // R3-M6: Final pre-send maintenance guard AFTER blocking connect + peer cred check, BEFORE writing bytes!
        if let exp = expectedBundlePath {
            if isMaintenanceOrNonCanonical(expectedBundlePath: exp) {
                return .precommitError("EMAINTENANCE")
            }
        } else if isMaintenancePresent() {
            return .precommitError("EMAINTENANCE")
        }

        return exchangeFrameOnConnectedSocket(fd: fd, verb: verb)
    }

    // MARK: - CFPreferences Checked Read/Write (Spec §4.4.2 + R3-M6)

    static func readShowInMenuBar(expectedBundlePath: String? = nil) -> MenuBarPrefReadResult {
        if let exp = expectedBundlePath {
            if isMaintenanceOrNonCanonical(expectedBundlePath: exp) { return .maintenance }
        } else if isMaintenancePresent() {
            return .maintenance
        }
        guard CFPreferencesAppSynchronize(prefDomain) else {
            logger.error("CFPreferencesAppSynchronize(read) failed for org.unixnu.dynamic-island.ui")
            return .syncFailed
        }
        // R3-M6: Recheck maintenance AFTER blocking CFPreferencesAppSynchronize BEFORE copying value.
        if let exp = expectedBundlePath {
            if isMaintenanceOrNonCanonical(expectedBundlePath: exp) { return .maintenance }
        } else if isMaintenancePresent() {
            return .maintenance
        }
        guard let val = CFPreferencesCopyAppValue(prefShowInMenuBarKey, prefDomain) else {
            return .value(true)
        }
        if CFGetTypeID(val) == CFBooleanGetTypeID() {
            return .value(CFBooleanGetValue((val as! CFBoolean)))
        }
        return .value(true)
    }

    private static func isMaintenanceActive(expectedBundlePath: String?) -> Bool {
        if let exp = expectedBundlePath {
            return isMaintenanceOrNonCanonical(expectedBundlePath: exp)
        }
        return isMaintenancePresent()
    }

    // R4-M2: Consistent user-lock metadata contract matching C di_user_lock_trusted.
    private static func isUserLockTrusted(_ st: stat) -> Bool {
        return (st.st_mode & S_IFMT) == S_IFREG &&
            st.st_uid == getuid() &&
            (st.st_mode & 0o7777) == 0o600 &&
            st.st_nlink == 1
    }

    static func writeShowInMenuBar(_ enabled: Bool, expectedBundlePath: String? = nil) -> Bool {
        if isMaintenanceActive(expectedBundlePath: expectedBundlePath) { return false }
        CFPreferencesSetAppValue(prefShowInMenuBarKey, enabled ? kCFBooleanTrue : kCFBooleanFalse, prefDomain)
        // R4-M6: Recheck maintenance AFTER preference setter right BEFORE CFPreferencesAppSynchronize!
        if isMaintenanceActive(expectedBundlePath: expectedBundlePath) { return false }
        guard CFPreferencesAppSynchronize(prefDomain) else {
            logger.error("CFPreferencesAppSynchronize(write) failed for org.unixnu.dynamic-island.ui")
            return false
        }
        if isMaintenanceActive(expectedBundlePath: expectedBundlePath) { return false }
        return true
    }

    // MARK: - menubar.lock & menubar.ready Helpers (Spec §4.4.2, m3 EINTR-safe, R3-M6/M7, R4-M2/M6/M7)

    static func openOrCreateUserSupportDirFD(expectedBundlePath: String? = nil) -> Int32? {
        if isMaintenanceActive(expectedBundlePath: expectedBundlePath) { return nil }
        let home = FileManager.default.homeDirectoryForCurrentUser.path
        guard !home.isEmpty else { return nil }
        let homeFD = retryOpenAt(AT_FDCWD, home, O_RDONLY | O_DIRECTORY | O_NOFOLLOW | O_CLOEXEC)
        guard homeFD >= 0 else { return nil }
        defer { _ = close(homeFD) }

        func stepDir(_ parentFD: Int32, _ name: String, createMode: mode_t?) -> Int32? {
            if isMaintenanceActive(expectedBundlePath: expectedBundlePath) { return nil }
            if let mode = createMode {
                do {
                    try retryMutation(expectedBundlePath) { name.withCString { mkdirat(parentFD, $0, mode) } }
                } catch MutationError.io(EEXIST) {
                    // The no-follow open below validates the existing directory.
                } catch { return nil }
            }
            let fd = retryOpenAt(parentFD, name, O_RDONLY | O_DIRECTORY | O_NOFOLLOW | O_CLOEXEC)
            guard fd >= 0 else { return nil }
            var st = stat()
            guard retryFstat(fd, &st) == 0, (st.st_mode & S_IFMT) == S_IFDIR, st.st_uid == getuid() else {
                _ = close(fd)
                return nil
            }
            if isMaintenanceActive(expectedBundlePath: expectedBundlePath) {
                _ = close(fd)
                return nil
            }
            return fd
        }

        guard let libFD = stepDir(homeFD, "Library", createMode: nil) else { return nil }
        defer { _ = close(libFD) }
        guard let appSupFD = stepDir(libFD, "Application Support", createMode: 0o700) else { return nil }
        defer { _ = close(appSupFD) }
        guard let diFD = stepDir(appSupFD, "org.unixnu.dynamic-island", createMode: 0o700) else { return nil }
        // R4-M6: Recheck maintenance right BEFORE fchmod(diFD, 0o700)!
        if isMaintenanceActive(expectedBundlePath: expectedBundlePath) {
            _ = close(diFD)
            return nil
        }
        do {
            try retryMutation(expectedBundlePath) { fchmod(diFD, 0o700) }
        } catch {
            _ = close(diFD)
            return nil
        }
        if isMaintenanceActive(expectedBundlePath: expectedBundlePath) {
            _ = close(diFD)
            return nil
        }
        return diFD
    }

    private static func sameInode(_ a: stat, _ b: stat) -> Bool {
        a.st_dev == b.st_dev && a.st_ino == b.st_ino
    }

    private static func matchesEntry(_ dir: Int32, _ name: String, _ created: stat,
                                     trusted: Bool = true, size: off_t? = nil) -> Bool {
        var entry = stat()
        return retryFstatAt(dir, name, &entry, AT_SYMLINK_NOFOLLOW) == 0 &&
            sameInode(entry, created) && (entry.st_mode & S_IFMT) == S_IFREG &&
            entry.st_nlink == 1 && (!trusted || isUserLockTrusted(entry)) &&
            (size == nil || entry.st_size == size)
    }

    // Return the still-open lock to its caller. Ready records use the same identity
    // checks, with a payload and a replacing rename instead of RENAME_EXCL.
    private static func publishUserFile(dir: Int32, payload: [UInt8]?, expected: String?) throws -> Int32 {
        let destination = payload == nil ? "menubar.lock" : "menubar.ready"
        var temp = ""
        var fd: Int32 = -1
        for _ in 0..<8 {
            let first = UInt64.random(in: .min ... .max)
            let second = UInt64.random(in: .min ... .max)
            temp = payload == nil ? String(format: ".menubar.lock.tmp.%016llx", first)
                                 : String(format: ".menubar.ready.tmp.%016llx%016llx", first, second)
            do {
                fd = try retryMutation(expected) {
                    temp.withCString { openat(dir, $0, O_RDWR | O_CREAT | O_EXCL | O_NOFOLLOW | O_CLOEXEC, 0o600) }
                }
                break
            } catch MutationError.io(EEXIST) { continue }
        }
        guard fd >= 0 else { throw MutationError.io(EEXIST) }
        var created = stat()
        var captured = retryFstat(fd, &created) == 0
        var published = false
        var success = false
        defer {
            if !success {
                if !captured { captured = retryFstat(fd, &created) == 0 }
                // Keep the original FD open through this comparison and unlink.
                let name = published ? destination : temp
                if captured && (!published || payload != nil) &&
                   matchesEntry(dir, name, created, trusted: false) {
                    _ = name.withCString { unlinkat(dir, $0, 0) }
                }
                _ = close(fd)
            }
        }
        guard captured, (created.st_mode & S_IFMT) == S_IFREG, created.st_nlink == 1 else {
            throw MutationError.io(EPERM)
        }
        try retryMutation(expected) { fchmod(fd, 0o600) }
        if let bytes = payload {
            var offset = 0
            while offset < bytes.count {
                let count = try retryMutation(expected) {
                    bytes.withUnsafeBytes { write(fd, $0.baseAddress!.advanced(by: offset), bytes.count - offset) }
                }
                guard count > 0 else { throw MutationError.io(EIO) }
                offset += count
            }
            try retryMutation(expected) { fsync(fd) }
        }
        var initialized = stat()
        guard retryFstat(fd, &initialized) == 0, sameInode(initialized, created),
              isUserLockTrusted(initialized) else { throw MutationError.io(EPERM) }
        let size = off_t(payload?.count ?? 0)
        try retryMutation(expected) { () -> Int32 in
            guard matchesEntry(dir, temp, created, size: size) else {
                errno = ESTALE
                return -1
            }
            if payload == nil {
                return renameatx_np(dir, temp, dir, destination, UInt32(RENAME_EXCL))
            }
            return renameat(dir, temp, dir, destination)
        }
        published = true
        guard matchesEntry(dir, destination, created, size: size) else { throw MutationError.io(ESTALE) }
        if payload != nil { try retryMutation(expected) { fsync(dir) } }
        if isMaintenanceActive(expectedBundlePath: expected) { throw MutationError.maintenance }
        success = true
        return fd
    }

    // R4-M2 + R4-M7 + R5-M2 + R5-M3 + R5-M6: Enforce exact uid/0600/nlink==1 user-lock contract,
    // crash-safe atomic temp-lock publication via RENAME_EXCL, contended-FD identity & inode rebinding checks,
    // and maintenance guards across creation & metadata initialization!
    static func tryAcquireMenuBarLock(
        dirFD: Int32,
        createIfMissing: Bool = true,
        expectedBundlePath: String? = nil
    ) -> MenuBarLockAttempt {
        for _ in 0..<8 {
            if isMaintenanceActive(expectedBundlePath: expectedBundlePath) {
                return .maintenance
            }
            var preSt = stat()
            let lrc = retryFstatAt(dirFD, "menubar.lock", &preSt, AT_SYMLINK_NOFOLLOW)
            let fd: Int32
            if lrc == 0 {
                guard isUserLockTrusted(preSt) else {
                    return .failed(EPERM)
                }
                let openFD = retryOpenAt(dirFD, "menubar.lock", O_RDONLY | O_NOFOLLOW | O_NONBLOCK | O_CLOEXEC, 0)
                if openFD < 0 {
                    let err = errno
                    if err == ENOENT {
                        if !createIfMissing { return .absent }
                        continue
                    }
                    return .failed(err)
                }
                fd = openFD
            } else if errno == ENOENT {
                if !createIfMissing {
                    return .absent
                }
                if isMaintenanceActive(expectedBundlePath: expectedBundlePath) {
                    return .maintenance
                }
                do {
                    fd = try publishUserFile(dir: dirFD, payload: nil, expected: expectedBundlePath)
                } catch MutationError.maintenance {
                    return .maintenance
                } catch MutationError.io(EEXIST) {
                    continue
                } catch MutationError.io(let err) {
                    return .failed(err)
                } catch {
                    return .failed(EIO)
                }
            } else {
                return .failed(errno)
            }

            if retryFlock(fd, LOCK_EX | LOCK_NB) == 0 {
                if isMaintenanceActive(expectedBundlePath: expectedBundlePath) {
                    _ = close(fd)
                    return .maintenance
                }
                var heldSt = stat()
                if retryFstat(fd, &heldSt) != 0 {
                    let err = errno
                    _ = close(fd)
                    return .failed(err)
                }
                guard isUserLockTrusted(heldSt) else {
                    _ = close(fd)
                    return .failed(EPERM)
                }
                var curSt = stat()
                if retryFstatAt(dirFD, "menubar.lock", &curSt, AT_SYMLINK_NOFOLLOW) != 0 {
                    let err = errno
                    _ = close(fd)
                    if err == ENOENT {
                        continue
                    }
                    return .failed(err)
                }
                if curSt.st_dev != heldSt.st_dev || curSt.st_ino != heldSt.st_ino {
                    _ = close(fd)
                    continue
                }
                return .acquired(fd)
            }
            let err = errno
            if err != EWOULDBLOCK && err != EAGAIN {
                _ = close(fd)
                return .failed(err)
            }
            // R5-M2: Keep contended fd OPEN, verify exact UID/0600/nlink==1 + fresh fstatat inode match!
            var heldSt = stat()
            if retryFstat(fd, &heldSt) != 0 {
                let ferr = errno
                _ = close(fd)
                return .failed(ferr)
            }
            guard isUserLockTrusted(heldSt) else {
                _ = close(fd)
                return .failed(EPERM)
            }
            var curSt = stat()
            let curRC = retryFstatAt(dirFD, "menubar.lock", &curSt, AT_SYMLINK_NOFOLLOW)
            let curErr = errno
            _ = close(fd)
            if curRC != 0 {
                if curErr == ENOENT { continue }
                return .failed(curErr)
            }
            guard isUserLockTrusted(curSt) else {
                return .failed(EPERM)
            }
            if !sameInode(curSt, heldSt) {
                return .failed(ESTALE)
            }
            if isMaintenanceActive(expectedBundlePath: expectedBundlePath) {
                return .maintenance
            }
            return .busy
        }
        return .failed(EAGAIN)
    }

    static func unlinkStaleMenuBarReady(dirFD: Int32) {
        _ = unlinkat(dirFD, "menubar.ready", 0)
    }

    static func writeMenuBarReadyAtomic(
        dirFD: Int32, pid: pid_t, expectedBundlePath: String? = nil
    ) -> ReadyWriteResult {
        do {
            let fd = try publishUserFile(dir: dirFD, payload: Array("pid=\(pid)\n".utf8),
                                         expected: expectedBundlePath)
            return close(fd) == 0 ? .ok : .failed
        } catch MutationError.maintenance {
            return .maintenance
        } catch {
            return .failed
        }
    }

    static func procPathForPID(_ pid: pid_t) -> String? {
        let maxPathBuf = 4 * Int(MAXPATHLEN)
        var buf = [CChar](repeating: 0, count: maxPathBuf)
        let n = c_proc_pidpath(pid, &buf, UInt32(buf.count))
        guard n > 0 else { return nil }
        return String(cString: buf)
    }

    // R2 M6 + R3-M7: Typed read-only support-dir opener distinguishing genuine absence vs inspection error!
    static func openExistingUserSupportDirFD() -> ExistingDirOpenResult {
        let home = FileManager.default.homeDirectoryForCurrentUser.path
        guard !home.isEmpty else { return .error(EINVAL) }
        let homeFD = retryOpenAt(AT_FDCWD, home, O_RDONLY | O_DIRECTORY | O_NOFOLLOW | O_CLOEXEC)
        guard homeFD >= 0 else {
            let err = errno
            return (err == ENOENT) ? .absent : .error(err)
        }
        defer { _ = close(homeFD) }

        func stepExisting(_ parentFD: Int32, _ name: String) -> ExistingDirOpenResult {
            var preSt = stat()
            if retryFstatAt(parentFD, name, &preSt, AT_SYMLINK_NOFOLLOW) != 0 {
                let err = errno
                return (err == ENOENT) ? .absent : .error(err)
            }
            if (preSt.st_mode & S_IFMT) != S_IFDIR {
                return .error(((preSt.st_mode & S_IFMT) == S_IFLNK) ? ELOOP : ENOTDIR)
            }
            let fd = retryOpenAt(parentFD, name, O_RDONLY | O_DIRECTORY | O_NOFOLLOW | O_CLOEXEC)
            guard fd >= 0 else {
                let err = errno
                return (err == ENOENT) ? .absent : .error(err)
            }
            var st = stat()
            guard retryFstat(fd, &st) == 0, (st.st_mode & S_IFMT) == S_IFDIR, st.st_uid == getuid() else {
                _ = close(fd)
                return .error(EPERM)
            }
            return .opened(fd)
        }

        let libFD: Int32
        switch stepExisting(homeFD, "Library") {
        case .opened(let fd): libFD = fd
        case .absent: return .absent
        case .error(let err): return .error(err)
        }
        defer { _ = close(libFD) }

        let appSupFD: Int32
        switch stepExisting(libFD, "Application Support") {
        case .opened(let fd): appSupFD = fd
        case .absent: return .absent
        case .error(let err): return .error(err)
        }
        defer { _ = close(appSupFD) }

        return stepExisting(appSupFD, "org.unixnu.dynamic-island")
    }

    // R2 M6: Strictly read-only readiness probe (zero mkdirat, zero unlinkat).
    static func checkMenuBarAliveAndReady() -> Bool {
        let dirFD: Int32
        switch openExistingUserSupportDirFD() {
        case .opened(let fd): dirFD = fd
        case .absent, .error: return false
        }
        defer { _ = close(dirFD) }

        let lfd = retryOpenAt(dirFD, "menubar.lock", O_RDONLY | O_NOFOLLOW | O_NONBLOCK | O_CLOEXEC)
        guard lfd >= 0 else { return false }
        defer { _ = close(lfd) }
        var lock = stat()
        guard retryFstat(lfd, &lock) == 0, isUserLockTrusted(lock) else { return false }
        func contended() -> Bool {
            if retryFlock(lfd, LOCK_EX | LOCK_NB) == 0 {
                _ = retryFlock(lfd, LOCK_UN)
                return false
            }
            return errno == EWOULDBLOCK || errno == EAGAIN
        }
        guard contended(), matchesEntry(dirFD, "menubar.lock", lock) else { return false }
        var beforeReady = stat()
        guard retryFstatAt(dirFD, "menubar.ready", &beforeReady, AT_SYMLINK_NOFOLLOW) == 0,
              isUserLockTrusted(beforeReady) else { return false }
        let rfd = retryOpenAt(dirFD, "menubar.ready", O_RDONLY | O_NOFOLLOW | O_NONBLOCK | O_CLOEXEC)
        guard rfd >= 0 else { return false }
        defer { _ = close(rfd) }
        var ready = stat()
        guard retryFstat(rfd, &ready) == 0, sameInode(ready, beforeReady), isUserLockTrusted(ready),
              ready.st_size > 5, ready.st_size < 32 else { return false }
        var buf = [UInt8](repeating: 0, count: 32)
        var n = 0
        while true {
            let got = buf.withUnsafeMutableBytes {
                retryRead(rfd, $0.baseAddress!.advanced(by: n), $0.count - n)
            }
            guard got >= 0 else { return false }
            if got == 0 { break }
            n += got
            guard n <= ready.st_size else { return false }
        }
        guard n == ready.st_size, let s = String(bytes: buf.prefix(n), encoding: .utf8),
              s.hasPrefix("pid="), s.hasSuffix("\n"),
              let pid = parseUInt32Strict(s.dropFirst(4).dropLast()),
              pid > 1, pid <= UInt32(Int32.max),
              procPathForPID(pid_t(pid)) == canonicalMenuBarExecPath else { return false }
        return matchesEntry(dirFD, "menubar.ready", ready, size: ready.st_size) &&
            matchesEntry(dirFD, "menubar.lock", lock) && contended()
    }

    // MARK: - Bounded Subprocess Runner & Reconciliation (R2 M6/M9 + R3-M6/M7/M8)

    private static func maintenanceAbortError() -> NSError {
        return NSError(domain: "DynamicIsland", code: maintenanceErrorCode, userInfo: [
            NSLocalizedDescriptionKey: "系统正在更新/维护组件，请稍候重试 / Maintenance in progress."
        ])
    }

    // R3-M8: Single-owner posix_spawn + nonblocking pipe + waitid(WNOWAIT) PGID reservation.
    // Eliminates async reader FD-recycling races, unchecked fcntl, and delayed duplicate numeric-PID kills!
    static func runSubprocessBounded(
        executablePath: String,
        arguments: [String],
        timeoutMs: UInt64
    ) -> (Int32, String) {
        if timeoutMs == 0 {
            return (-2, "timed out")
        }
        let deadline = monotonicMs() + timeoutMs
        let grace: UInt64 = (timeoutMs >= 50) ? min(timeoutMs / 5, 120) : 0
        let softDeadline = deadline - grace

        var pipeFds: [Int32] = [-1, -1]
        guard pipe(&pipeFds) == 0 else {
            return (-1, "pipe failed (errno=\(errno))")
        }
        var readFD: Int32 = pipeFds[0]
        var writeFD: Int32 = pipeFds[1]
        defer {
            if readFD >= 0 { _ = close(readFD) }
            if writeFD >= 0 { _ = close(writeFD) }
        }

        let rfl = fcntl(readFD, F_GETFL, 0)
        guard fcntl(readFD, F_SETFD, FD_CLOEXEC) == 0,
              fcntl(writeFD, F_SETFD, FD_CLOEXEC) == 0,
              rfl >= 0,
              fcntl(readFD, F_SETFL, rfl | O_NONBLOCK) == 0 else {
            return (-1, "fcntl pipe setup failed (errno=\(errno))")
        }

        var fileActions: posix_spawn_file_actions_t? = nil
        guard posix_spawn_file_actions_init(&fileActions) == 0 else {
            return (-1, "posix_spawn_file_actions_init failed")
        }
        defer { posix_spawn_file_actions_destroy(&fileActions) }

        guard posix_spawn_file_actions_addopen(&fileActions, STDIN_FILENO, "/dev/null", O_RDONLY, 0) == 0,
              posix_spawn_file_actions_adddup2(&fileActions, writeFD, STDOUT_FILENO) == 0,
              posix_spawn_file_actions_adddup2(&fileActions, writeFD, STDERR_FILENO) == 0 else {
            return (-1, "posix_spawn_file_actions setup failed")
        }

        var attr: posix_spawnattr_t? = nil
        guard posix_spawnattr_init(&attr) == 0 else {
            return (-1, "posix_spawnattr_init failed")
        }
        defer { posix_spawnattr_destroy(&attr) }

        let spawnFlags = Int16(POSIX_SPAWN_SETPGROUP | POSIX_SPAWN_CLOEXEC_DEFAULT)
        guard posix_spawnattr_setflags(&attr, spawnFlags) == 0,
              posix_spawnattr_setpgroup(&attr, 0) == 0 else {
            return (-1, "posix_spawnattr setup failed")
        }

        let allArgs = [executablePath] + arguments
        var cArgs: [UnsafeMutablePointer<CChar>?] = allArgs.map { strdup($0) }
        defer {
            for ptr in cArgs {
                if let p = ptr { free(p) }
            }
        }
        if cArgs.contains(where: { $0 == nil }) {
            return (-1, "strdup failed")
        }
        cArgs.append(nil)

        var pid: pid_t = -1
        let spawnErr: Int32 = executablePath.withCString { execCStr in
            cArgs.withUnsafeMutableBufferPointer { argvBuf in
                let envp = c_NSGetEnviron().pointee
                return posix_spawn(&pid, execCStr, &fileActions, &attr, argvBuf.baseAddress, envp)
            }
        }
        guard spawnErr == 0, pid > 0 else {
            return (-1, "posix_spawn failed (errno=\(spawnErr))")
        }

        // Parent closes write end immediately so EOF arrives as soon as child & descendants close stdout/stderr.
        _ = close(writeFD)
        writeFD = -1

        enum ChildLifecycleState {
            case running
            case exitedUnreaped
            case lost(Int32)
            case reaped(Int32)
        }

        var collected = Data()
        let maxRetainedBytes = 256 * 1024
        var chunk = [UInt8](repeating: 0, count: 4096)
        var eofSeen = false
        var pipeReadFailed = false
        var pipeReadErrno: Int32 = 0
        var childState: ChildLifecycleState = .running

        func pollChildExit() {
            guard case .running = childState else { return }
            var si = siginfo_t()
            let wrc = waitid(P_PID, id_t(pid), &si, WEXITED | WNOHANG | WNOWAIT)
            if wrc == 0 {
                if si.si_pid == pid {
                    childState = .exitedUnreaped
                }
                return
            }
            let err = errno
            if err == EINTR { return }
            childState = .lost(err)
        }

        func drainAvailable(until stopMs: UInt64) {
            while readFD >= 0 && !eofSeen && !pipeReadFailed && monotonicMs() < stopMs {
                let r = chunk.withUnsafeMutableBytes { ptr -> Int in
                    read(readFD, ptr.baseAddress!, ptr.count)
                }
                if r > 0 {
                    if collected.count < maxRetainedBytes {
                        let take = min(r, maxRetainedBytes - collected.count)
                        collected.append(contentsOf: chunk[0..<take])
                    }
                    continue
                }
                if r == 0 {
                    eofSeen = true
                    _ = close(readFD)
                    readFD = -1
                    return
                }
                let rerr = errno
                if rerr == EINTR { continue }
                if rerr == EAGAIN || rerr == EWOULDBLOCK { return }
                // R5-M8: Record unexpected pipe read error separately from clean EOF!
                pipeReadFailed = true
                pipeReadErrno = rerr
                _ = close(readFD)
                readFD = -1
                return
            }
        }

        while true {
            drainAvailable(until: softDeadline)
            pollChildExit()

            if case .lost(let err) = childState {
                if readFD >= 0 {
                    _ = close(readFD)
                    readFD = -1
                }
                return (-1, "waitid lost child ownership (errno=\(err))")
            }

            if case .exitedUnreaped = childState, (eofSeen || pipeReadFailed) {
                var status: Int32 = 0
                var wr: pid_t = -1
                for _ in 0..<eintrMaxRetries {
                    wr = waitpid(pid, &status, 0)
                    if wr >= 0 || errno != EINTR { break }
                }
                if wr != pid {
                    let err = errno
                    childState = .lost(err)
                    return (-1, "waitpid failed (errno=\(err))")
                }
                childState = .reaped(status)
                if monotonicMs() >= deadline {
                    return (-2, "subprocess output drain exceeded \(timeoutMs)ms")
                }
                if pipeReadFailed {
                    return (-1, "subprocess output pipe read failed (errno=\(pipeReadErrno))")
                }
                let text = String(data: collected, encoding: .utf8) ?? ""
                if (status & 0x7F) == 0 {
                    return ((status >> 8) & 0xFF, text)
                }
                return (128 + (status & 0x7F), text)
            }

            let now = monotonicMs()
            if now >= softDeadline {
                break
            }
            let rem = softDeadline - now
            let waitMs = Int32(min(rem, 10))
            if !eofSeen && !pipeReadFailed && readFD >= 0 {
                var pfd = pollfd(fd: readFD, events: Int16(POLLIN), revents: 0)
                _ = poll(&pfd, 1, waitMs)
            } else {
                usleep(useconds_t(min(rem, 5) * 1000))
            }
        }

        // Timed out (child alive OR descendant holding pipe open): childState is strictly .running or .exitedUnreaped,
        // so pid is STILL UNREAPED and PGID -pid is strictly reserved by kernel!
        if kill(-pid, SIGTERM) != 0 {
            _ = kill(pid, SIGTERM)
        }
        let termEnd = min(deadline, monotonicMs() + (grace / 2))
        while true {
            drainAvailable(until: termEnd)
            pollChildExit()
            if case .lost(let err) = childState {
                if readFD >= 0 {
                    _ = close(readFD)
                    readFD = -1
                }
                return (-1, "waitid lost child ownership during grace (errno=\(err))")
            }
            if case .exitedUnreaped = childState, (eofSeen || pipeReadFailed) {
                break
            }
            let now = monotonicMs()
            if now >= termEnd { break }
            let rem = termEnd - now
            let waitMs = Int32(min(rem, 5))
            if !eofSeen && !pipeReadFailed && readFD >= 0 {
                var pfd = pollfd(fd: readFD, events: Int16(POLLIN), revents: 0)
                _ = poll(&pfd, 1, waitMs)
            } else {
                usleep(useconds_t(min(rem, 5) * 1000))
            }
        }

        pollChildExit()
        if case .lost(let err) = childState {
            if readFD >= 0 {
                _ = close(readFD)
                readFD = -1
            }
            return (-1, "waitid lost child ownership before SIGKILL (errno=\(err))")
        }

        if kill(-pid, SIGKILL) != 0 {
            _ = kill(pid, SIGKILL)
        }
        if readFD >= 0 {
            _ = close(readFD)
            readFD = -1
        }

        var status: Int32 = 0
        while true {
            let w = waitpid(pid, &status, WNOHANG)
            if w == pid {
                childState = .reaped(status)
                break
            }
            if w < 0 && errno != EINTR {
                childState = .lost(errno)
                break
            }
            let now = monotonicMs()
            if now >= deadline { break }
            let rem = deadline - now
            usleep(useconds_t(min(rem, 5) * 1000))
        }
        switch childState {
        case .reaped, .lost:
            break
        case .running, .exitedUnreaped:
            // Single zombie-reaping owner ONLY — NEVER sends another kill() after returning!
            DispatchQueue.global(qos: .background).async {
                var bgStatus: Int32 = 0
                while waitpid(pid, &bgStatus, 0) < 0 && errno == EINTR {}
            }
        }
        return (-2, "subprocess timed out after \(timeoutMs)ms")
    }

    private static func runLaunchctl(_ args: [String], timeoutMs: UInt64) -> (Int32, String) {
        return runSubprocessBounded(executablePath: "/bin/launchctl", arguments: args, timeoutMs: timeoutMs)
    }

    static func queryMenuBarLoaded(uid: uid_t = getuid(), timeoutMs: UInt64 = 2000) -> LaunchctlQueryState {
        let target = "gui/\(uid)/\(agentLabel)"
        let (rc, out) = runLaunchctl(["print", target], timeoutMs: timeoutMs)
        if rc == 0 { return .loaded }
        if rc == 113 && out.contains("Could not find service") { return .absent }
        if rc == 112 && out.contains("Could not find domain for") { return .domainAbsent }
        return .indeterminate(rc, out)
    }

    private static func remainingMs(until deadline: UInt64) -> UInt64 {
        let now = monotonicMs()
        return (now >= deadline) ? 0 : (deadline - now)
    }

    // R3-M6 + R3-M7 + R4-M7 + R4-M8: Perform locked stale-ready cleanup, explicitly separating
    // verified absence (.clean), confirmed lock contention (.contended), inspection/cleanup failure (.failed),
    // and maintenance abort (.maintenance). Shared with MenuBarAgentMain for disabled/sync-failed cleanup!
    static func cleanStaleReadyIfSupportDirExists(
        expectedBundlePath: String
    ) -> StaleReadyCleanupResult {
        if isMaintenanceOrNonCanonical(expectedBundlePath: expectedBundlePath) {
            return .maintenance
        }
        let dirFD: Int32
        switch openExistingUserSupportDirFD() {
        case .absent:
            return .clean
        case .error(let err):
            return .failed(NSError(domain: "DynamicIsland", code: Int(err), userInfo: [
                NSLocalizedDescriptionKey: "无法安全检查用户支持目录 (errno=\(err)) / Support dir inspection failed."
            ]))
        case .opened(let fd):
            dirFD = fd
        }
        defer { _ = close(dirFD) }

        func unlinkReadyAndConfirmAbsent() -> StaleReadyCleanupResult {
            if isMaintenanceOrNonCanonical(expectedBundlePath: expectedBundlePath) {
                return .maintenance
            }
            if unlinkat(dirFD, "menubar.ready", 0) != 0 && errno != ENOENT {
                let err = errno
                return .failed(NSError(domain: "DynamicIsland", code: Int(err), userInfo: [
                    NSLocalizedDescriptionKey: "无法删除残留 menubar.ready (errno=\(err))"
                ]))
            }
            var vst = stat()
            if retryFstatAt(dirFD, "menubar.ready", &vst, AT_SYMLINK_NOFOLLOW) == 0 {
                return .failed(NSError(domain: "DynamicIsland", code: Int(EEXIST), userInfo: [
                    NSLocalizedDescriptionKey: "删除 menubar.ready 后文件仍存在 / menubar.ready persisted after unlink."
                ]))
            }
            let err = errno
            if err != ENOENT {
                return .failed(NSError(domain: "DynamicIsland", code: Int(err), userInfo: [
                    NSLocalizedDescriptionKey: "无法确认 menubar.ready 已移除 (errno=\(err))"
                ]))
            }
            return .clean
        }

        if isMaintenanceOrNonCanonical(expectedBundlePath: expectedBundlePath) {
            return .maintenance
        }
        switch tryAcquireMenuBarLock(dirFD: dirFD, createIfMissing: false, expectedBundlePath: expectedBundlePath) {
        case .maintenance:
            return .maintenance
        case .absent:
            var rst = stat()
            if retryFstatAt(dirFD, "menubar.ready", &rst, AT_SYMLINK_NOFOLLOW) != 0 {
                let rerr = errno
                if rerr != ENOENT {
                    return .failed(NSError(domain: "DynamicIsland", code: Int(rerr), userInfo: [
                        NSLocalizedDescriptionKey: "无法检查 menubar.ready 状态 (errno=\(rerr))"
                    ]))
                }
                var lst = stat()
                if retryFstatAt(dirFD, "menubar.lock", &lst, AT_SYMLINK_NOFOLLOW) != 0 {
                    let lerr = errno
                    if lerr == ENOENT {
                        return .clean
                    }
                    return .failed(NSError(domain: "DynamicIsland", code: Int(lerr), userInfo: [
                        NSLocalizedDescriptionKey: "无法确认 menubar.lock 缺失状态 (errno=\(lerr))"
                    ]))
                }
                // Lock appeared concurrently right after our absent check -> inspect it once explicitly.
                switch tryAcquireMenuBarLock(dirFD: dirFD, createIfMissing: false, expectedBundlePath: expectedBundlePath) {
                case .maintenance:
                    return .maintenance
                case .acquired(let lfd):
                    defer { _ = close(lfd) }
                    return unlinkReadyAndConfirmAbsent()
                case .busy:
                    return .contended
                case .absent:
                    return .failed(NSError(domain: "DynamicIsland", code: Int(EAGAIN), userInfo: [
                        NSLocalizedDescriptionKey: "menubar.lock 状态在检查过程中发生切换 / Lock identity transitioned."
                    ]))
                case .failed(let err):
                    return .failed(NSError(domain: "DynamicIsland", code: Int(err), userInfo: [
                        NSLocalizedDescriptionKey: "无法获取 menubar.lock (errno=\(err))"
                    ]))
                }
            }
            // Stale menubar.ready exists without lock -> recheck maintenance then lock-and-unlink.
            if isMaintenanceOrNonCanonical(expectedBundlePath: expectedBundlePath) {
                return .maintenance
            }
            switch tryAcquireMenuBarLock(dirFD: dirFD, createIfMissing: true, expectedBundlePath: expectedBundlePath) {
            case .maintenance:
                return .maintenance
            case .acquired(let lfd):
                defer { _ = close(lfd) }
                return unlinkReadyAndConfirmAbsent()
            case .busy:
                return .contended
            case .absent:
                return .failed(NSError(domain: "DynamicIsland", code: Int(EAGAIN), userInfo: [
                    NSLocalizedDescriptionKey: "创建 menubar.lock 后状态未稳定 / Lock identity transitioned."
                ]))
            case .failed(let err):
                return .failed(NSError(domain: "DynamicIsland", code: Int(err), userInfo: [
                    NSLocalizedDescriptionKey: "无法获取 menubar.lock (errno=\(err))"
                ]))
            }
        case .acquired(let lfd):
            defer { _ = close(lfd) }
            return unlinkReadyAndConfirmAbsent()
        case .busy:
            return .contended
        case .failed(let err):
            return .failed(NSError(domain: "DynamicIsland", code: Int(err), userInfo: [
                NSLocalizedDescriptionKey: "无法获取 menubar.lock (errno=\(err))"
            ]))
        }
    }

    private static func reconciliationTimeout() -> Result<Void, NSError> {
        .failure(NSError(domain: "DynamicIsland", code: Int(ETIMEDOUT), userInfo: [
            NSLocalizedDescriptionKey: "菜单栏状态确认超时 / Menu bar confirmation timed out."
        ]))
    }

    private static func sleepUntilNextProbe(_ deadline: UInt64) {
        let delay = min(50, remainingMs(until: deadline))
        if delay > 0 { usleep(useconds_t(delay * 1000)) }
    }

    static func reconcileEnableMenuBar() -> Result<Void, NSError> {
        if isMaintenanceOrNonCanonical(expectedBundlePath: canonicalOuterAppPath) {
            return .failure(maintenanceAbortError())
        }
        let initialDeadline = monotonicMs() + 3000
        let initiallyReady = checkMenuBarAliveAndReady()
        guard monotonicMs() < initialDeadline else { return reconciliationTimeout() }
        if initiallyReady {
            return .success(())
        }
        // R3-M6: Recheck maintenance AFTER initial readiness probe BEFORE invoking launchctl.
        if isMaintenanceOrNonCanonical(expectedBundlePath: canonicalOuterAppPath) {
            return .failure(maintenanceAbortError())
        }

        let uid = getuid()
        let target = "gui/\(uid)/\(agentLabel)"
        let queryBudget = monotonicMs() + 2000

        let q = queryMenuBarLoaded(uid: uid, timeoutMs: remainingMs(until: queryBudget))
        guard monotonicMs() < queryBudget else { return reconciliationTimeout() }
        if isMaintenanceOrNonCanonical(expectedBundlePath: canonicalOuterAppPath) {
            return .failure(maintenanceAbortError())
        }

        switch q {
        case .domainAbsent:
            return .failure(NSError(domain: "DynamicIsland", code: 112, userInfo: [
                NSLocalizedDescriptionKey: "当前 GUI 会话域不可用 (rc=112) / GUI launchd domain absent."
            ]))
        case .indeterminate(let rc, let out):
            return .failure(NSError(domain: "DynamicIsland", code: Int(rc), userInfo: [
                NSLocalizedDescriptionKey: "launchctl 查询失败 (rc=\(rc)): \(out)"
            ]))
        case .absent:
            let cleanupDeadline = monotonicMs() + 2000
            let initialCleanup = cleanStaleReadyIfSupportDirExists(expectedBundlePath: canonicalOuterAppPath)
            guard monotonicMs() < cleanupDeadline else { return reconciliationTimeout() }
            switch initialCleanup {
            case .maintenance:
                return .failure(maintenanceAbortError())
            case .failed(let err):
                return .failure(err)
            case .contended:
                return .failure(NSError(domain: "DynamicIsland", code: Int(EBUSY), userInfo: [
                    NSLocalizedDescriptionKey: "检测到残留菜单栏锁处于占用状态，请稍后重试 / Menu bar lock busy while service absent."
                ]))
            case .clean:
                break
            }
            if isMaintenanceOrNonCanonical(expectedBundlePath: canonicalOuterAppPath) {
                return .failure(maintenanceAbortError())
            }
            let bootBudget = monotonicMs() + 3000
            let (brc, bout) = runLaunchctl(["bootstrap", "gui/\(uid)", agentPlistPath], timeoutMs: remainingMs(until: bootBudget))
            guard monotonicMs() < bootBudget else { return reconciliationTimeout() }
            if brc != 0 {
                // R3-M7: Propagate indeterminate subprocess outcome (-2 timeout / -1 spawn error) immediately
                // WITHOUT issuing another mutating launchctl command!
                if brc < 0 {
                    return .failure(NSError(domain: "DynamicIsland", code: Int(brc), userInfo: [
                        NSLocalizedDescriptionKey: "launchctl bootstrap 超时或启动失败 (rc=\(brc)): \(bout)"
                    ]))
                }
                if isMaintenanceOrNonCanonical(expectedBundlePath: canonicalOuterAppPath) {
                    return .failure(maintenanceAbortError())
                }
                guard monotonicMs() < bootBudget else { return reconciliationTimeout() }
                let recheck = queryMenuBarLoaded(uid: uid, timeoutMs: remainingMs(until: bootBudget))
                guard monotonicMs() < bootBudget else { return reconciliationTimeout() }
                if case .loaded = recheck {
                    if isMaintenanceOrNonCanonical(expectedBundlePath: canonicalOuterAppPath) {
                        return .failure(maintenanceAbortError())
                    }
                    guard monotonicMs() < bootBudget else { return reconciliationTimeout() }
                    let (krc, kout) = runLaunchctl(["kickstart", "-k", target], timeoutMs: remainingMs(until: bootBudget))
                    guard monotonicMs() < bootBudget else { return reconciliationTimeout() }
                    if krc != 0 {
                        return .failure(NSError(domain: "DynamicIsland", code: Int(krc), userInfo: [
                            NSLocalizedDescriptionKey: "launchctl kickstart 失败 (rc=\(krc)): \(kout)"
                        ]))
                    }
                } else {
                    return .failure(NSError(domain: "DynamicIsland", code: Int(brc), userInfo: [
                        NSLocalizedDescriptionKey: "launchctl bootstrap 失败 (rc=\(brc)): \(bout)"
                    ]))
                }
            }
        case .loaded:
            let waitDeadline = monotonicMs() + 2000
            waitLoop: while monotonicMs() < waitDeadline {
                if isMaintenanceOrNonCanonical(expectedBundlePath: canonicalOuterAppPath) {
                    return .failure(maintenanceAbortError())
                }
                guard monotonicMs() < waitDeadline else { break }
                let ready = checkMenuBarAliveAndReady()
                guard monotonicMs() < waitDeadline else { return reconciliationTimeout() }
                if ready { return .success(()) }
                let cleanup = cleanStaleReadyIfSupportDirExists(expectedBundlePath: canonicalOuterAppPath)
                guard monotonicMs() < waitDeadline else { return reconciliationTimeout() }
                switch cleanup {
                case .maintenance:
                    return .failure(maintenanceAbortError())
                case .failed(let err):
                    return .failure(err)
                case .clean:
                    break waitLoop
                case .contended:
                    sleepUntilNextProbe(waitDeadline)
                    continue
                }
            }
            if isMaintenanceOrNonCanonical(expectedBundlePath: canonicalOuterAppPath) {
                return .failure(maintenanceAbortError())
            }
            let kickDeadline = monotonicMs() + 2000
            let (krc, kout) = runLaunchctl(["kickstart", "-k", target], timeoutMs: remainingMs(until: kickDeadline))
            guard monotonicMs() < kickDeadline else { return reconciliationTimeout() }
            if krc != 0 {
                return .failure(NSError(domain: "DynamicIsland", code: Int(krc), userInfo: [
                    NSLocalizedDescriptionKey: "launchctl kickstart 失败 (rc=\(krc)): \(kout)"
                ]))
            }
        }

        let readyDeadline = monotonicMs() + 3000
        while monotonicMs() < readyDeadline {
            if isMaintenanceOrNonCanonical(expectedBundlePath: canonicalOuterAppPath) {
                return .failure(maintenanceAbortError())
            }
            guard monotonicMs() < readyDeadline else { break }
            let ready = checkMenuBarAliveAndReady()
            guard monotonicMs() < readyDeadline else { break }
            if ready { return .success(()) }
            sleepUntilNextProbe(readyDeadline)
        }
        return .failure(NSError(domain: "DynamicIsland", code: 2, userInfo: [
            NSLocalizedDescriptionKey: "菜单栏图标未能在 3 秒内就绪 / Menu bar agent did not become ready within 3s."
        ]))
    }

    // R2 M6 + M9 + R3-M7 + R4-M7 + R5-m2: Single shared 3 s monotonic deadline + strict GUI 113 absence confirmation (Spec L431)!
    static func reconcileDisableMenuBar() -> Result<Void, NSError> {
        if isMaintenanceOrNonCanonical(expectedBundlePath: canonicalOuterAppPath) {
            return .failure(maintenanceAbortError())
        }
        let uid = getuid()
        let target = "gui/\(uid)/\(agentLabel)"
        let totalDeadline = monotonicMs() + 3000

        let initial = queryMenuBarLoaded(uid: uid, timeoutMs: remainingMs(until: totalDeadline))
        guard monotonicMs() < totalDeadline else { return reconciliationTimeout() }
        switch initial {
        case .domainAbsent:
            return .failure(NSError(domain: "DynamicIsland", code: 112, userInfo: [
                NSLocalizedDescriptionKey: "当前 GUI 会话域不可用 (rc=112)，无法确认菜单栏代理已卸载 / GUI domain absent."
            ]))
        case .indeterminate(let rc, let out):
            return .failure(NSError(domain: "DynamicIsland", code: Int(rc), userInfo: [
                NSLocalizedDescriptionKey: "launchctl 查询失败 (rc=\(rc)): \(out)"
            ]))
        case .absent:
            break
        case .loaded:
            if isMaintenanceOrNonCanonical(expectedBundlePath: canonicalOuterAppPath) {
                return .failure(maintenanceAbortError())
            }
            guard monotonicMs() < totalDeadline else { return reconciliationTimeout() }
            let (rc, out) = runLaunchctl(["bootout", target], timeoutMs: remainingMs(until: totalDeadline))
            guard monotonicMs() < totalDeadline else { return reconciliationTimeout() }
            let acceptable = (rc == 0) ||
                (rc == 113 && out.contains("Could not find service"))
            if !acceptable {
                return .failure(NSError(domain: "DynamicIsland", code: Int(rc), userInfo: [
                    NSLocalizedDescriptionKey: "launchctl bootout 失败 (rc=\(rc)): \(out)"
                ]))
            }
        }

        while monotonicMs() < totalDeadline {
            if isMaintenanceOrNonCanonical(expectedBundlePath: canonicalOuterAppPath) {
                return .failure(maintenanceAbortError())
            }
            let rem = remainingMs(until: totalDeadline)
            if rem == 0 { break }
            let confirmed = queryMenuBarLoaded(uid: uid, timeoutMs: rem)
            guard monotonicMs() < totalDeadline else { break }
            switch confirmed {
            case .domainAbsent:
                return .failure(NSError(domain: "DynamicIsland", code: 112, userInfo: [
                    NSLocalizedDescriptionKey: "GUI 会话域丢失 (rc=112)，未收到服务缺失确认 (113) / GUI domain absent."
                ]))
            case .indeterminate(let rc, let out):
                return .failure(NSError(domain: "DynamicIsland", code: Int(rc), userInfo: [
                    NSLocalizedDescriptionKey: "launchctl 退出确认查询失败 (rc=\(rc)): \(out)"
                ]))
            case .loaded:
                break
            case .absent:
                let cleanup = cleanStaleReadyIfSupportDirExists(expectedBundlePath: canonicalOuterAppPath)
                guard monotonicMs() < totalDeadline else { return reconciliationTimeout() }
                switch cleanup {
                case .maintenance:
                    return .failure(maintenanceAbortError())
                case .failed(let err):
                    return .failure(err)
                case .clean:
                    guard monotonicMs() < totalDeadline else { return reconciliationTimeout() }
                    return .success(())
                case .contended:
                    break
                }
            }
            sleepUntilNextProbe(totalDeadline)
        }
        return .failure(NSError(domain: "DynamicIsland", code: 3, userInfo: [
            NSLocalizedDescriptionKey: "无法确认菜单栏代理已完全退出 / Could not confirm menu bar agent unloaded."
        ]))
    }

    // MARK: - kAEShowRestartDialog ('rrst') AppleEvent Helper (Spec §4.4.3 + R3-M6)

    static func classifyRestartDialogReply(
        sendErr: OSStatus,
        paramErr: OSStatus,
        actualSize: Int,
        handlerErr: Int32
    ) -> Bool {
        guard sendErr == noErr else { return false }
        if paramErr == OSStatus(errAEDescNotFound) {
            return true
        }
        if paramErr == noErr && actualSize == MemoryLayout<Int32>.size && handlerErr == 0 {
            return true
        }
        return false
    }

    static func requestRestartDialog(
        expectedBundlePath: String = canonicalOuterAppPath,
        completion: @escaping (RestartDialogResult) -> Void
    ) {
        DispatchQueue.global(qos: .userInitiated).async {
            if isMaintenanceOrNonCanonical(expectedBundlePath: expectedBundlePath) {
                DispatchQueue.main.async { completion(.maintenanceAborted) }
                return
            }

            let bundleID = "com.apple.loginwindow"
            var targetDesc = AEAddressDesc()
            let createTargetErr = bundleID.withCString { cstr in
                AECreateDesc(
                    DescType(typeApplicationBundleID),
                    cstr,
                    strlen(cstr),
                    &targetDesc
                )
            }
            guard createTargetErr == noErr else {
                DispatchQueue.main.async { completion(.fallbackManual(OSStatus(createTargetErr))) }
                return
            }
            defer { AEDisposeDesc(&targetDesc) }

            let permErr = AEDeterminePermissionToAutomateTarget(
                &targetDesc,
                AEEventClass(kCoreEventClass),
                AEEventID(kAEShowRestartDialog),
                true
            )
            // R3-M6: Recheck maintenance AFTER blocking TCC prompt BEFORE sending AppleEvent!
            if isMaintenanceOrNonCanonical(expectedBundlePath: expectedBundlePath) {
                DispatchQueue.main.async { completion(.maintenanceAborted) }
                return
            }
            guard permErr == noErr else {
                DispatchQueue.main.async { completion(.fallbackManual(permErr)) }
                return
            }

            var event = AppleEvent()
            let createEvtErr = AECreateAppleEvent(
                AEEventClass(kCoreEventClass),
                AEEventID(kAEShowRestartDialog),
                &targetDesc,
                AEReturnID(kAutoGenerateReturnID),
                AETransactionID(kAnyTransactionID),
                &event
            )
            guard createEvtErr == noErr else {
                DispatchQueue.main.async { completion(.fallbackManual(OSStatus(createEvtErr))) }
                return
            }
            defer { AEDisposeDesc(&event) }

            var reply = AppleEvent()
            let sendErr = AESendMessage(
                &event,
                &reply,
                AESendMode(kAEWaitReply),
                120 /* 2.0s in ticks */
            )
            defer { AEDisposeDesc(&reply) }

            if isMaintenanceOrNonCanonical(expectedBundlePath: expectedBundlePath) {
                DispatchQueue.main.async { completion(.maintenanceAborted) }
                return
            }

            var actualType: DescType = 0
            var handlerErr: Int32 = 0
            var actualSize: Int = 0
            let paramErr: OSStatus
            if sendErr == noErr {
                paramErr = OSStatus(AEGetParamPtr(
                    &reply,
                    AEKeyword(keyErrorNumber),
                    DescType(typeSInt32),
                    &actualType,
                    &handlerErr,
                    MemoryLayout<Int32>.size,
                    &actualSize
                ))
            } else {
                paramErr = sendErr
            }

            let accepted = classifyRestartDialogReply(
                sendErr: sendErr,
                paramErr: paramErr,
                actualSize: actualSize,
                handlerErr: handlerErr
            )
            DispatchQueue.main.async {
                if isMaintenanceOrNonCanonical(expectedBundlePath: expectedBundlePath) {
                    completion(.maintenanceAborted)
                    return
                }
                if accepted {
                    completion(.accepted)
                } else {
                    let reportedErr: OSStatus
                    if sendErr != noErr {
                        reportedErr = sendErr
                    } else if paramErr != noErr && paramErr != OSStatus(errAEDescNotFound) {
                        reportedErr = paramErr
                    } else {
                        reportedErr = OSStatus(handlerErr != 0 ? handlerErr : -1)
                    }
                    completion(.fallbackManual(reportedErr))
                }
            }
        }
    }

    static func showManualRestartGuidance(
        on window: NSWindow?,
        statusCode: OSStatus,
        completion: (() -> Void)? = nil
    ) {
        let alert = NSAlert()
        alert.alertStyle = .informational
        alert.messageText = "设置已保存，请手动重启 / Saved — Please Restart Manually"
        alert.informativeText =
            "无法自动弹出系统重启确认框（代码 \(statusCode)）。你的灵动岛配置已保存，请点击屏幕左上角 Apple 菜单 () ->「重新启动…」以使新设置生效。\n\n" +
            "Could not invoke the system restart dialog (code \(statusCode)). Your configuration is saved; please choose Apple menu () -> Restart… to apply."
        alert.addButton(withTitle: "好的 / OK")
        if let w = window {
            alert.beginSheetModal(for: w) { _ in
                completion?()
            }
        } else {
            alert.runModal()
            completion?()
        }
    }
}
