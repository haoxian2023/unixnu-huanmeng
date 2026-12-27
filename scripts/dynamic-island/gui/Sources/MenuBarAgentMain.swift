// SPDX-License-Identifier: BSD-2-Clause-Patent
import AppKit
import Darwin
import Foundation

final class MenuBarAgentDelegate: NSObject, NSApplicationDelegate, NSMenuDelegate {
    private let supportDirFD: Int32
    private var lockFD: Int32
    private var statusItem: NSStatusItem?
    private let menu = NSMenu()
    private let workQueue = DispatchQueue(label: "org.unixnu.dynamic-island.menubar.worker")
    private var termSource: DispatchSourceSignal?
    private var currentStatus: DynamicIslandStatus?
    private var busy = false
    private var publishedReady = false

    init(supportDirFD: Int32, lockFD: Int32) {
        self.supportDirFD = supportDirFD
        self.lockFD = lockFD
        super.init()
    }

    // R2 m2: Withdraw menubar.ready FIRST while holding lockFD, THEN remove NSStatusItem, THEN close lockFD.
    private func cleanupAndExit(_ code: Int32, useRawExit: Bool = false) -> Never {
        if lockFD >= 0 && publishedReady {
            SharedClient.unlinkStaleMenuBarReady(dirFD: supportDirFD)
        }
        if let item = statusItem {
            NSStatusBar.system.removeStatusItem(item)
            statusItem = nil
        }
        if lockFD >= 0 {
            let fd = lockFD
            lockFD = -1
            _ = close(fd)
        }
        _ = close(supportDirFD)
        if useRawExit {
            _exit(code)
        } else {
            exit(code)
        }
    }

    private func makeCapsuleTemplateImage() -> NSImage {
        let img = NSImage(size: NSSize(width: 22, height: 14), flipped: false) { _ in
            NSColor.labelColor.setFill()
            let pill = NSBezierPath(roundedRect: NSRect(x: 2, y: 3, width: 18, height: 8), xRadius: 4, yRadius: 4)
            pill.fill()
            NSGraphicsContext.current?.compositingOperation = .clear
            let dot = NSBezierPath(ovalIn: NSRect(x: 13.5, y: 5.2, width: 3.6, height: 3.6))
            dot.fill()
            return true
        }
        img.isTemplate = true
        return img
    }

    private func isToggleEligible(_ st: DynamicIslandStatus) -> Bool {
        return st.ancestorTrusted &&
            st.kernelHealth == .ready &&
            (st.persistedStatus == .defaultState || st.persistedStatus == .on || st.persistedStatus == .off) &&
            st.desiredNextBoot != nil
    }

    private func presentOutcomeAlert(style: NSAlert.Style, title: String, detail: String) {
        NSApp.activate(ignoringOtherApps: true)
        let alert = NSAlert()
        alert.alertStyle = style
        alert.messageText = title
        alert.informativeText = detail
        alert.addButton(withTitle: "好的 / OK")
        alert.runModal()
    }

    func applicationDidFinishLaunching(_ notification: Notification) {
        if SharedClient.isMaintenanceOrNonCanonical(expectedBundlePath: SharedClient.canonicalMenuBarAppPath) {
            cleanupAndExit(0, useRawExit: true)
        }

        _ = signal(SIGTERM, SIG_IGN)
        let src = DispatchSource.makeSignalSource(signal: SIGTERM, queue: .main)
        src.setEventHandler { [weak self] in
            self?.cleanupAndExit(0, useRawExit: false)
        }
        src.resume()
        termSource = src

        // M7: Explicitly disable autoenablesItems so manual isEnabled flags take effect.
        menu.autoenablesItems = false
        menu.delegate = self

        let item = NSStatusBar.system.statusItem(withLength: NSStatusItem.squareLength)
        item.button?.image = makeCapsuleTemplateImage()
        item.button?.toolTip = "Dynamic Island"
        item.menu = menu
        statusItem = item

        // R4-M6: Recheck maintenance AFTER status-item creation right BEFORE publishing menubar.ready!
        if SharedClient.isMaintenanceOrNonCanonical(expectedBundlePath: SharedClient.canonicalMenuBarAppPath) {
            cleanupAndExit(0, useRawExit: true)
        }

        switch SharedClient.writeMenuBarReadyAtomic(
            dirFD: supportDirFD,
            pid: getpid(),
            expectedBundlePath: SharedClient.canonicalMenuBarAppPath
        ) {
        case .ok:
            publishedReady = true
        case .maintenance:
            cleanupAndExit(0, useRawExit: true)
        case .failed:
            SharedClient.logger.error("Failed to publish menubar.ready")
            cleanupAndExit(1, useRawExit: false)
        }
    }

    // M7 + R4-M6: Rebuild menu inside menuNeedsUpdate(_:) per AppKit NSMenu.h:279-281 contract,
    // rechecking maintenance right after blocking readStatus() before modifying menu items!
    func menuNeedsUpdate(_ menu: NSMenu) {
        if SharedClient.isMaintenanceOrNonCanonical(expectedBundlePath: SharedClient.canonicalMenuBarAppPath) {
            cleanupAndExit(0, useRawExit: true)
        }
        let st = SharedClient.readStatus()
        if SharedClient.isMaintenanceOrNonCanonical(expectedBundlePath: SharedClient.canonicalMenuBarAppPath) {
            cleanupAndExit(0, useRawExit: true)
        }
        currentStatus = st
        rebuildMenu(for: st)
    }

    private func rebuildMenu(for st: DynamicIslandStatus) {
        menu.removeAllItems()

        let curText: String
        if let ba = st.bootApplied {
            curText = (ba == 1) ? "当前开机：已开启 / Current: ON" : "当前开机：已关闭 / Current: OFF"
        } else {
            curText = "当前状态：\(st.stateSummary.rawValue)"
        }
        let header = NSMenuItem(title: curText, action: nil, keyEquivalent: "")
        header.isEnabled = false
        menu.addItem(header)

        if st.pendingReboot == 1 {
            let pend = NSMenuItem(title: "待重启生效 / Pending Reboot", action: nil, keyEquivalent: "")
            pend.isEnabled = false
            menu.addItem(pend)
        }

        menu.addItem(NSMenuItem.separator())

        let canToggle = !busy && isToggleEligible(st)
        if let des = st.desiredNextBoot {
            let toggleTitle = (des == 1)
                ? "下次重启关闭灵动岛 / Disable on Next Reboot"
                : "下次重启开启灵动岛 / Enable on Next Reboot"
            let toggleItem = NSMenuItem(title: toggleTitle, action: #selector(onToggle(_:)), keyEquivalent: "")
            toggleItem.target = self
            // R2 M5: Bind the displayed CAS expectation to the menu item so concurrent changes fail CAS!
            toggleItem.tag = des
            toggleItem.isEnabled = canToggle
            menu.addItem(toggleItem)
        }

        if st.pendingReboot == 1 {
            let restartItem = NSMenuItem(
                title: "请求系统重启确认… / Show Restart Dialog…",
                action: #selector(onRestartDialog),
                keyEquivalent: ""
            )
            restartItem.target = self
            restartItem.isEnabled = !busy
            menu.addItem(restartItem)
        }

        menu.addItem(NSMenuItem.separator())

        let openItem = NSMenuItem(title: "打开设置窗口… / Open Settings…", action: #selector(onOpenSettings), keyEquivalent: "")
        openItem.target = self
        openItem.isEnabled = true
        menu.addItem(openItem)
    }

    @objc private func onToggle(_ sender: NSMenuItem) {
        if SharedClient.isMaintenanceOrNonCanonical(expectedBundlePath: SharedClient.canonicalMenuBarAppPath) {
            cleanupAndExit(0, useRawExit: true)
        }
        guard !busy else { return }
        let displayedExpected = sender.tag
        guard displayedExpected == 0 || displayedExpected == 1 else { return }

        busy = true

        // R2 M5 + m3 + R3-M6: Re-verify eligibility, recheck maintenance right after readStatus() BEFORE modal alert,
        // preserve displayedExpected CAS value, and keep busy=true through any modal alert presentation.
        let fresh = SharedClient.readStatus()
        if SharedClient.isMaintenanceOrNonCanonical(expectedBundlePath: SharedClient.canonicalMenuBarAppPath) {
            cleanupAndExit(0, useRawExit: true)
        }
        currentStatus = fresh
        guard isToggleEligible(fresh) else {
            presentOutcomeAlert(
                style: .warning,
                title: "当前状态不可翻转 / Toggle Unavailable",
                detail: "当前状态 (\(fresh.stateSummary.rawValue)) 不允许直接翻转，请打开设置窗口查看详情。"
            )
            busy = false
            return
        }

        workQueue.async {
            if SharedClient.isMaintenanceOrNonCanonical(expectedBundlePath: SharedClient.canonicalMenuBarAppPath) {
                DispatchQueue.main.async { self.cleanupAndExit(0, useRawExit: true) }
                return
            }
            // Submit the EXACT displayed CAS expectation so concurrent changes return EBUSY_CONFLICT.
            let result = SharedClient.sendDaemonRequest(.toggle(displayedExpected), expectedBundlePath: SharedClient.canonicalMenuBarAppPath)
            if SharedClient.isMaintenanceOrNonCanonical(expectedBundlePath: SharedClient.canonicalMenuBarAppPath) {
                DispatchQueue.main.async { self.cleanupAndExit(0, useRawExit: true) }
                return
            }
            let updated = SharedClient.readStatus()
            DispatchQueue.main.async {
                if SharedClient.isMaintenanceOrNonCanonical(expectedBundlePath: SharedClient.canonicalMenuBarAppPath) {
                    self.cleanupAndExit(0, useRawExit: true)
                }
                self.currentStatus = updated
                defer { self.busy = false }
                // M8 + m3: Visibly surface errors, OUTCOME_UNKNOWN, and dirSyncWarn while holding busy=true.
                switch result {
                case .ok(let resp):
                    if resp.dirSyncWarn {
                        self.presentOutcomeAlert(
                            style: .warning,
                            title: "配置已保存（目录同步警告） / Saved with Dir-Sync Warning",
                            detail: "配置已提交（persisted=\(resp.persisted)），但目录 fsync 返回告警 (dir_sync=warn)。重启前请确认状态。"
                        )
                    }
                case .serverError(let code):
                    SharedClient.logger.error("MenuBar toggle rejected: \(code, privacy: .public)")
                    self.presentOutcomeAlert(
                        style: .warning,
                        title: "切换被拒绝 / Toggle Rejected (\(code))",
                        detail: "守护进程拒绝了本次切换请求：\(code)。当前状态：\(updated.stateSummary.rawValue)。"
                    )
                case .precommitError(let code):
                    SharedClient.logger.error("MenuBar toggle pre-commit error: \(code, privacy: .public)")
                    self.presentOutcomeAlert(
                        style: .warning,
                        title: "无法连接后台服务 / Pre-Commit Error (\(code))",
                        detail: "在提交前发生传输或校验错误（\(code)），配置未被修改。当前状态：\(updated.stateSummary.rawValue)。"
                    )
                case .outcomeUnknown:
                    SharedClient.logger.error("MenuBar toggle OUTCOME_UNKNOWN; not retrying")
                    self.presentOutcomeAlert(
                        style: .warning,
                        title: "结果未知 / Outcome Unknown",
                        detail: "切换请求已发送，后台守护进程可能仍在提交中，已停止自动重试以避免二次翻转。\n当前快照：state_summary=\(updated.stateSummary.rawValue), persisted=\(updated.persistedStatus.rawValue)。"
                    )
                }
            }
        }
    }

    @objc private func onRestartDialog() {
        if SharedClient.isMaintenanceOrNonCanonical(expectedBundlePath: SharedClient.canonicalMenuBarAppPath) {
            cleanupAndExit(0, useRawExit: true)
        }
        guard !busy else { return }
        busy = true
        SharedClient.requestRestartDialog(expectedBundlePath: SharedClient.canonicalMenuBarAppPath) { [weak self] res in
            guard let self = self else { return }
            if SharedClient.isMaintenanceOrNonCanonical(expectedBundlePath: SharedClient.canonicalMenuBarAppPath) {
                self.cleanupAndExit(0, useRawExit: true)
            }
            defer { self.busy = false }
            switch res {
            case .maintenanceAborted:
                self.cleanupAndExit(0, useRawExit: true)
            case .accepted:
                break
            case .fallbackManual(let code):
                NSApp.activate(ignoringOtherApps: true)
                SharedClient.showManualRestartGuidance(on: nil, statusCode: code)
            }
        }
    }

    @objc private func onOpenSettings() {
        if SharedClient.isMaintenanceOrNonCanonical(expectedBundlePath: SharedClient.canonicalMenuBarAppPath) {
            cleanupAndExit(0, useRawExit: true)
        }
        let url = URL(fileURLWithPath: SharedClient.canonicalOuterAppPath)
        NSWorkspace.shared.openApplication(at: url, configuration: NSWorkspace.OpenConfiguration(), completionHandler: nil)
    }
}

@main
struct MenuBarAgentMain {
    static func main() {
        if SharedClient.isMaintenanceOrNonCanonical(expectedBundlePath: SharedClient.canonicalMenuBarAppPath) {
            _exit(0)
        }
        _ = signal(SIGPIPE, SIG_IGN)

        // R2 M6 + R3-M6 + R4-M8: Read preference BEFORE creating any support directory,
        // and on disabled/sync-failed reuse SharedClient's locked stale-ready cleanup (including missing lock + stale ready!).
        switch SharedClient.readShowInMenuBar(expectedBundlePath: SharedClient.canonicalMenuBarAppPath) {
        case .maintenance:
            _exit(0)
        case .syncFailed, .value(false):
            switch SharedClient.cleanStaleReadyIfSupportDirExists(expectedBundlePath: SharedClient.canonicalMenuBarAppPath) {
            case .maintenance:
                _exit(0)
            case .clean, .contended, .failed:
                exit(0)
            }
        case .value(true):
            break
        }

        if SharedClient.isMaintenanceOrNonCanonical(expectedBundlePath: SharedClient.canonicalMenuBarAppPath) {
            _exit(0)
        }
        guard let supportDirFD = SharedClient.openOrCreateUserSupportDirFD(expectedBundlePath: SharedClient.canonicalMenuBarAppPath) else {
            if SharedClient.isMaintenanceOrNonCanonical(expectedBundlePath: SharedClient.canonicalMenuBarAppPath) {
                _exit(0)
            }
            exit(0)
        }
        if SharedClient.isMaintenanceOrNonCanonical(expectedBundlePath: SharedClient.canonicalMenuBarAppPath) {
            _ = close(supportDirFD)
            _exit(0)
        }

        let lockFD: Int32
        switch SharedClient.tryAcquireMenuBarLock(
            dirFD: supportDirFD,
            createIfMissing: true,
            expectedBundlePath: SharedClient.canonicalMenuBarAppPath
        ) {
        case .acquired(let fd):
            lockFD = fd
        case .maintenance:
            _ = close(supportDirFD)
            _exit(0)
        case .absent, .busy, .failed:
            _ = close(supportDirFD)
            if SharedClient.isMaintenanceOrNonCanonical(expectedBundlePath: SharedClient.canonicalMenuBarAppPath) {
                _exit(0)
            }
            exit(0)
        }

        if SharedClient.isMaintenanceOrNonCanonical(expectedBundlePath: SharedClient.canonicalMenuBarAppPath) {
            _ = close(lockFD)
            _ = close(supportDirFD)
            _exit(0)
        }
        SharedClient.unlinkStaleMenuBarReady(dirFD: supportDirFD)

        // R4-M6: Recheck maintenance AFTER initial stale-ready unlink right BEFORE AppKit init & setActivationPolicy!
        if SharedClient.isMaintenanceOrNonCanonical(expectedBundlePath: SharedClient.canonicalMenuBarAppPath) {
            _ = close(lockFD)
            _ = close(supportDirFD)
            _exit(0)
        }
        let app = NSApplication.shared
        if SharedClient.isMaintenanceOrNonCanonical(expectedBundlePath: SharedClient.canonicalMenuBarAppPath) {
            _ = close(lockFD)
            _ = close(supportDirFD)
            _exit(0)
        }
        guard app.setActivationPolicy(.accessory) else {
            _ = close(lockFD)
            _ = close(supportDirFD)
            if SharedClient.isMaintenanceOrNonCanonical(expectedBundlePath: SharedClient.canonicalMenuBarAppPath) {
                _exit(0)
            }
            exit(1)
        }
        if SharedClient.isMaintenanceOrNonCanonical(expectedBundlePath: SharedClient.canonicalMenuBarAppPath) {
            _ = close(lockFD)
            _ = close(supportDirFD)
            _exit(0)
        }
        let delegate = MenuBarAgentDelegate(supportDirFD: supportDirFD, lockFD: lockFD)
        app.delegate = delegate
        app.run()
    }
}
