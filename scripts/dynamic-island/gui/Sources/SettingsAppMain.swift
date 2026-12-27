// SPDX-License-Identifier: BSD-2-Clause-Patent
import AppKit
import Darwin
import Foundation

final class FlippedView: NSView {
    override var isFlipped: Bool { true }
}

final class SettingsWindowController: NSWindowController {
    private let workQueue = DispatchQueue(label: "org.unixnu.dynamic-island.settings.worker")
    private var busy = false
    private var currentStatus: DynamicIslandStatus?

    private let titleLabel = NSTextField(labelWithString: "灵动岛控制 / Dynamic Island")
    private let subtitleLabel = NSTextField(labelWithString: "小米平板 6S Pro (sheng) · 重启后生效 / Reboot-Applied")
    private let statusBadge = NSTextField(labelWithString: "—")
    private let currentBootLabel = NSTextField(labelWithString: "本次开机状态 / Current Boot: —")
    private let nextBootLabel = NSTextField(labelWithString: "下次开机配置 / Next Boot: —")
    private let detailLabel = NSTextField(wrappingLabelWithString: "")
    private let bannerLabel = NSTextField(wrappingLabelWithString: "")

    private let enableBtn = NSButton(title: "开启灵动岛 / Enable", target: nil, action: nil)
    private let disableBtn = NSButton(title: "关闭灵动岛 / Disable", target: nil, action: nil)
    private let resetBtn = NSButton(title: "恢复默认 / Reset", target: nil, action: nil)
    private let refreshBtn = NSButton(title: "刷新 / Refresh", target: nil, action: nil)
    private let restartBtn = NSButton(title: "请求系统重启确认… / Show Restart Dialog…", target: nil, action: nil)
    private let menuBarCheck = NSButton(checkboxWithTitle: "在菜单栏显示快捷图标 / Show in Menu Bar", target: nil, action: nil)

    init() {
        let win = NSWindow(
            contentRect: NSRect(x: 0, y: 0, width: 540, height: 390),
            styleMask: [.titled, .closable, .miniaturizable],
            backing: .buffered,
            defer: false
        )
        win.title = "Dynamic Island"
        win.center()
        win.isReleasedWhenClosed = false
        super.init(window: win)
        buildUI()
    }

    required init?(coder: NSCoder) {
        fatalError("init(coder:) not supported")
    }

    private func buildUI() {
        guard let content = window?.contentView else { return }
        let root = FlippedView(frame: content.bounds)
        root.autoresizingMask = [.width, .height]
        window?.contentView = root

        titleLabel.font = NSFont.systemFont(ofSize: 20, weight: .bold)
        titleLabel.frame = NSRect(x: 24, y: 20, width: 492, height: 26)
        root.addSubview(titleLabel)

        subtitleLabel.font = NSFont.systemFont(ofSize: 12, weight: .regular)
        subtitleLabel.textColor = .secondaryLabelColor
        subtitleLabel.frame = NSRect(x: 24, y: 48, width: 492, height: 18)
        root.addSubview(subtitleLabel)

        let card = NSBox(frame: NSRect(x: 24, y: 76, width: 492, height: 124))
        card.boxType = .custom
        card.titlePosition = .noTitle
        card.cornerRadius = 10
        card.borderWidth = 1
        card.borderColor = .separatorColor
        card.fillColor = .controlBackgroundColor
        root.addSubview(card)

        let cv = FlippedView(frame: card.contentView!.bounds)
        cv.autoresizingMask = [.width, .height]
        card.contentView?.addSubview(cv)

        statusBadge.font = NSFont.systemFont(ofSize: 14, weight: .semibold)
        statusBadge.frame = NSRect(x: 16, y: 12, width: 460, height: 22)
        cv.addSubview(statusBadge)

        currentBootLabel.font = NSFont.systemFont(ofSize: 13)
        currentBootLabel.frame = NSRect(x: 16, y: 40, width: 460, height: 20)
        cv.addSubview(currentBootLabel)

        nextBootLabel.font = NSFont.systemFont(ofSize: 13)
        nextBootLabel.frame = NSRect(x: 16, y: 64, width: 460, height: 20)
        cv.addSubview(nextBootLabel)

        detailLabel.font = NSFont.monospacedSystemFont(ofSize: 11, weight: .regular)
        detailLabel.textColor = .secondaryLabelColor
        detailLabel.frame = NSRect(x: 16, y: 90, width: 460, height: 26)
        cv.addSubview(detailLabel)

        bannerLabel.font = NSFont.systemFont(ofSize: 12, weight: .medium)
        bannerLabel.textColor = .systemOrange
        bannerLabel.frame = NSRect(x: 24, y: 208, width: 492, height: 42)
        root.addSubview(bannerLabel)

        enableBtn.bezelStyle = .rounded
        enableBtn.target = self
        enableBtn.action = #selector(onEnable)
        enableBtn.frame = NSRect(x: 24, y: 258, width: 158, height: 32)
        root.addSubview(enableBtn)

        disableBtn.bezelStyle = .rounded
        disableBtn.target = self
        disableBtn.action = #selector(onDisable)
        disableBtn.frame = NSRect(x: 190, y: 258, width: 158, height: 32)
        root.addSubview(disableBtn)

        resetBtn.bezelStyle = .rounded
        resetBtn.target = self
        resetBtn.action = #selector(onReset)
        resetBtn.frame = NSRect(x: 356, y: 258, width: 160, height: 32)
        root.addSubview(resetBtn)

        restartBtn.bezelStyle = .rounded
        restartBtn.target = self
        restartBtn.action = #selector(onRestartDialog)
        restartBtn.frame = NSRect(x: 24, y: 300, width: 324, height: 32)
        restartBtn.isEnabled = false
        root.addSubview(restartBtn)

        refreshBtn.bezelStyle = .rounded
        refreshBtn.target = self
        refreshBtn.action = #selector(onRefresh)
        refreshBtn.frame = NSRect(x: 356, y: 300, width: 160, height: 32)
        root.addSubview(refreshBtn)

        menuBarCheck.target = self
        menuBarCheck.action = #selector(onMenuBarToggle)
        menuBarCheck.frame = NSRect(x: 24, y: 346, width: 492, height: 24)
        root.addSubview(menuBarCheck)
    }

    private func checkMaintenanceGuard() -> Bool {
        if SharedClient.isMaintenanceOrNonCanonical(expectedBundlePath: SharedClient.canonicalOuterAppPath) {
            bannerLabel.textColor = .systemOrange
            bannerLabel.stringValue = "系统正在更新/维护组件，请稍候重试 / System component maintenance in progress; please retry shortly."
            setButtonsEnabled(false)
            menuBarCheck.isEnabled = false
            return true
        }
        return false
    }

    private func setButtonsEnabled(_ enabled: Bool) {
        enableBtn.isEnabled = enabled
        disableBtn.isEnabled = enabled
        resetBtn.isEnabled = enabled
        refreshBtn.isEnabled = enabled
        if !enabled {
            restartBtn.isEnabled = false
        }
    }

    func refreshAndReconcile(allowSelfHeal: Bool) {
        if checkMaintenanceGuard() {
            return
        }
        workQueue.async {
            // M9: Recheck maintenance inside async worker IMMEDIATELY before CFPreferences access.
            if SharedClient.isMaintenanceOrNonCanonical(expectedBundlePath: SharedClient.canonicalOuterAppPath) {
                DispatchQueue.main.async { _ = self.checkMaintenanceGuard() }
                return
            }
            let st = SharedClient.readStatus()
            if SharedClient.isMaintenanceOrNonCanonical(expectedBundlePath: SharedClient.canonicalOuterAppPath) {
                DispatchQueue.main.async { _ = self.checkMaintenanceGuard() }
                return
            }
            let prefRead = SharedClient.readShowInMenuBar(expectedBundlePath: SharedClient.canonicalOuterAppPath)
            var syncWarn: String? = nil
            var menuBarOn = false

            if SharedClient.isMaintenanceOrNonCanonical(expectedBundlePath: SharedClient.canonicalOuterAppPath) {
                DispatchQueue.main.async { _ = self.checkMaintenanceGuard() }
                return
            }

            switch prefRead {
            case .maintenance:
                DispatchQueue.main.async { _ = self.checkMaintenanceGuard() }
                return
            case .syncFailed:
                menuBarOn = SharedClient.checkMenuBarAliveAndReady()
                syncWarn = "偏好同步异常 (cfprefsd)，已暂停自动调整菜单栏图标 / Preference sync failed; skipping auto-reconciliation."
            case .value(let wanted):
                if allowSelfHeal && wanted {
                    if !SharedClient.checkMenuBarAliveAndReady() {
                        if SharedClient.isMaintenanceOrNonCanonical(expectedBundlePath: SharedClient.canonicalOuterAppPath) {
                            DispatchQueue.main.async { _ = self.checkMaintenanceGuard() }
                            return
                        }
                        if case .failure(let err) = SharedClient.reconcileEnableMenuBar() {
                            if err.code == SharedClient.maintenanceErrorCode {
                                DispatchQueue.main.async { _ = self.checkMaintenanceGuard() }
                                return
                            }
                            syncWarn = err.localizedDescription
                        }
                    }
                    if SharedClient.isMaintenanceOrNonCanonical(expectedBundlePath: SharedClient.canonicalOuterAppPath) {
                        DispatchQueue.main.async { _ = self.checkMaintenanceGuard() }
                        return
                    }
                    menuBarOn = SharedClient.checkMenuBarAliveAndReady()
                } else {
                    menuBarOn = SharedClient.checkMenuBarAliveAndReady()
                }
            }

            if SharedClient.isMaintenanceOrNonCanonical(expectedBundlePath: SharedClient.canonicalOuterAppPath) {
                DispatchQueue.main.async { _ = self.checkMaintenanceGuard() }
                return
            }

            DispatchQueue.main.async {
                self.currentStatus = st
                self.applyStatusToUI(st, menuBarOn: menuBarOn, extraBanner: syncWarn)
            }
        }
    }

    private func applyStatusToUI(_ st: DynamicIslandStatus, menuBarOn: Bool, extraBanner: String?) {
        if checkMaintenanceGuard() { return }

        menuBarCheck.isEnabled = !busy
        menuBarCheck.state = menuBarOn ? .on : .off
        refreshBtn.isEnabled = !busy

        let curStr: String
        if let ba = st.bootApplied {
            curStr = (ba == 1) ? "已开启 / ON (1)" : "已关闭 / OFF (0)"
        } else {
            curStr = "不可用 / Unavailable (\(st.kernelHealth.rawValue))"
        }
        currentBootLabel.stringValue = "本次开机状态 / Current Boot: \(curStr)"

        let nextStr: String
        switch st.persistedStatus {
        case .defaultState: nextStr = "默认开启 / Default ON (1)"
        case .on: nextStr = "开启 / ON (1)"
        case .off: nextStr = "关闭 / OFF (0)"
        case .corruptLeaf: nextStr = "状态文件损坏，回退开启 / Corrupt (fallback ON)"
        case .unreadable: nextStr = "状态文件不可读 / Unreadable (\(st.unreadableScope.rawValue), errno=\(st.unreadableErrno))"
        case .untrustedAncestor: nextStr = "路径权限不可信 / Untrusted Path"
        }
        nextBootLabel.stringValue = "下次开机配置 / Next Boot: \(nextStr)"

        let regStr = "IORegistry=\(st.regStatus.rawValue)"
        let genStr = st.diag.map { "source=\($0.source) gen=\($0.gen)" } ?? "diag=none"
        detailLabel.stringValue = "summary=\(st.stateSummary.rawValue) · \(regStr) · \(genStr)"

        var banner = ""
        var bannerColor: NSColor = .secondaryLabelColor
        switch st.stateSummary {
        case .activeSynced:
            statusBadge.stringValue = "状态正常（已同步） / Active & Synced"
            statusBadge.textColor = .systemGreen
            banner = "当前配置与本次开机一致。修改后重启生效。 / Current setting matches this boot."
        case .pendingRebootChange:
            statusBadge.stringValue = "待重启生效 / Pending Reboot"
            statusBadge.textColor = .systemOrange
            banner = "新配置已保存，请重启平板使灵动岛状态生效。 / Saved; restart required to apply."
            bannerColor = .systemOrange
        case .unsupportedKernelUnconfigured, .unsupportedKernelStagedOn, .unsupportedKernelStagedOff, .unsupportedKernelBadState:
            statusBadge.stringValue = "当前内核不支持切换 / Unsupported Kernel"
            statusBadge.textColor = .systemOrange
            banner = "当前运行内核尚不支持灵动岛控制，可先预存配置（Stage）供升级后生效。 / Kernel lacks toggle support; you can stage for next upgrade."
            bannerColor = .systemOrange
        case .unsupportedDonor:
            statusBadge.stringValue = "设备树无孔径属性 / Unsupported Donor"
            statusBadge.textColor = .secondaryLabelColor
            banner = "当前设备树 /product 不含灵动岛孔径属性，无需切换。 / DeviceTree /product has no aperture properties."
        case .kernelUninitialized:
            statusBadge.stringValue = "内核控制器未初始化 / Kernel Uninitialized"
            statusBadge.textColor = .systemRed
            banner = "内核灵动岛控制器尚未完成启动期初始化。 / Kernel controller has not initialized."
            bannerColor = .systemRed
        case .kernelFault, .kernelDiagInvalid:
            statusBadge.stringValue = "内核应用异常 / Kernel Fault"
            statusBadge.textColor = .systemRed
            banner = "内核启动期应用灵动岛属性时报告错误 (\(st.stateSummary.rawValue))。 / Kernel reported an apply/diag fault."
            bannerColor = .systemRed
        case .registryErrorOrMismatch:
            statusBadge.stringValue = "IORegistry 核验异常 / Registry Mismatch"
            statusBadge.textColor = .systemRed
            banner = "实时 IORegistry 状态与内核诊断不符，请检查系统日志。 / Live IORegistry differs from kernel diag."
            bannerColor = .systemRed
        case .bootArgOverrideOn, .bootArgOverrideOff:
            statusBadge.stringValue = "启动参数覆盖生效中 / Boot-Arg Override"
            statusBadge.textColor = .systemBlue
            banner = "本次开机由调试启动参数 dynamic-island 强制覆盖，不会触发待重启提示。 / Overridden by dynamic-island boot-arg."
            bannerColor = .systemBlue
        case .stateCorruptOrUnreadable:
            statusBadge.stringValue = "配置文件异常 / State File Issue"
            statusBadge.textColor = .systemOrange
            banner = st.ancestorTrusted
                ? "状态文件损坏或不可读，可点击开启/关闭或恢复默认以修复。 / State file damaged; click Enable/Disable/Reset to repair."
                : "祖先目录不可读，已禁止自动修复。 / Ancestor unreadable; auto-repair blocked."
            bannerColor = .systemOrange
        case .untrustedStateHierarchy:
            statusBadge.stringValue = "目录权限不安全 / Untrusted Hierarchy"
            statusBadge.textColor = .systemRed
            banner = "状态目录权限或结构不可信，所有写操作已禁止。 / State directory hierarchy untrusted; writes blocked."
            bannerColor = .systemRed
        }

        if let extra = extraBanner, !extra.isEmpty {
            banner = extra
            bannerColor = .systemOrange
        }
        bannerLabel.stringValue = banner
        bannerLabel.textColor = bannerColor

        let canSet = !busy && st.ancestorTrusted && (st.kernelHealth == .ready)
        let canStage = !busy && st.ancestorTrusted && (st.kernelHealth == .oldKernel)
        let canReset = !busy && st.ancestorTrusted

        if canStage {
            enableBtn.title = "预存开启 / Stage ON"
            disableBtn.title = "预存关闭 / Stage OFF"
        } else {
            enableBtn.title = "开启灵动岛 / Enable"
            disableBtn.title = "关闭灵动岛 / Disable"
        }

        enableBtn.isEnabled = canSet || canStage
        disableBtn.isEnabled = canSet || canStage
        resetBtn.isEnabled = canReset
        restartBtn.isEnabled = !busy && (st.pendingReboot == 1)
    }

    private func performWrite(_ verb: WriteVerb) {
        if checkMaintenanceGuard() { return }
        guard !busy else { return }
        busy = true
        setButtonsEnabled(false)
        menuBarCheck.isEnabled = false
        bannerLabel.textColor = .secondaryLabelColor
        bannerLabel.stringValue = "正在写入配置… / Applying change…"

        workQueue.async {
            if SharedClient.isMaintenanceOrNonCanonical(expectedBundlePath: SharedClient.canonicalOuterAppPath) {
                DispatchQueue.main.async {
                    self.busy = false
                    _ = self.checkMaintenanceGuard()
                }
                return
            }
            let result = SharedClient.sendDaemonRequest(verb, expectedBundlePath: SharedClient.canonicalOuterAppPath)
            // R2 M6: Recheck maintenance AFTER blocking daemon request before readiness probe / UI update.
            if SharedClient.isMaintenanceOrNonCanonical(expectedBundlePath: SharedClient.canonicalOuterAppPath) {
                DispatchQueue.main.async {
                    self.busy = false
                    _ = self.checkMaintenanceGuard()
                }
                return
            }
            let updated = SharedClient.readStatus()
            let menuBarOn = SharedClient.checkMenuBarAliveAndReady()
            DispatchQueue.main.async {
                self.busy = false
                if self.checkMaintenanceGuard() { return }
                self.currentStatus = updated
                switch result {
                case .ok(let resp):
                    let warn = resp.dirSyncWarn ? "配置已提交，但目录 fsync 警告 (dir_sync=warn)。" : nil
                    self.applyStatusToUI(updated, menuBarOn: menuBarOn, extraBanner: warn)
                case .serverError(let code):
                    self.applyStatusToUI(updated, menuBarOn: menuBarOn, extraBanner: "写入被拒绝 / Rejected: \(code)")
                case .precommitError(let code):
                    self.applyStatusToUI(updated, menuBarOn: menuBarOn, extraBanner: "连接守护进程失败 / Pre-commit error: \(code)")
                case .outcomeUnknown:
                    self.applyStatusToUI(
                        updated,
                        menuBarOn: menuBarOn,
                        extraBanner: "结果未知 (OUTCOME_UNKNOWN)：请求已发出，后台可能仍在提交，请勿重复翻转，稍后点击刷新核对。"
                    )
                }
            }
        }
    }

    @objc private func onEnable() {
        guard let st = currentStatus else { return }
        performWrite(st.kernelHealth == .oldKernel ? .stage(1) : .set(1))
    }

    @objc private func onDisable() {
        guard let st = currentStatus else { return }
        performWrite(st.kernelHealth == .oldKernel ? .stage(0) : .set(0))
    }

    @objc private func onReset() {
        performWrite(.reset)
    }

    @objc private func onRefresh() {
        refreshAndReconcile(allowSelfHeal: false)
    }

    @objc private func onRestartDialog() {
        if checkMaintenanceGuard() { return }
        guard !busy else { return }
        busy = true
        setButtonsEnabled(false)
        menuBarCheck.isEnabled = false

        SharedClient.requestRestartDialog(expectedBundlePath: SharedClient.canonicalOuterAppPath) { [weak self] res in
            guard let self = self else { return }
            if self.checkMaintenanceGuard() {
                self.busy = false
                return
            }
            let finishRestartUI: () -> Void = {
                self.busy = false
                if self.checkMaintenanceGuard() { return }
                if let st = self.currentStatus {
                    self.applyStatusToUI(st, menuBarOn: SharedClient.checkMenuBarAliveAndReady(), extraBanner: nil)
                } else {
                    self.refreshBtn.isEnabled = true
                }
            }
            switch res {
            case .maintenanceAborted:
                self.busy = false
                _ = self.checkMaintenanceGuard()
            case .accepted:
                finishRestartUI()
            case .fallbackManual(let code):
                SharedClient.showManualRestartGuidance(on: self.window, statusCode: code) {
                    finishRestartUI()
                }
            }
        }
    }

    @objc private func onMenuBarToggle() {
        if checkMaintenanceGuard() { return }
        let wantOn = (menuBarCheck.state == .on)
        guard !busy else {
            menuBarCheck.state = wantOn ? .off : .on
            return
        }
        busy = true
        setButtonsEnabled(false)
        menuBarCheck.isEnabled = false

        // M9 + R3-M6: Recheck maintenance immediately before CFPreferences write.
        if checkMaintenanceGuard() {
            busy = false
            menuBarCheck.state = wantOn ? .off : .on
            return
        }

        // Strictly check CFPreferencesAppSynchronize return value BEFORE touching launchctl (Spec §4.4.2)
        guard SharedClient.writeShowInMenuBar(wantOn, expectedBundlePath: SharedClient.canonicalOuterAppPath) else {
            menuBarCheck.state = wantOn ? .off : .on
            if checkMaintenanceGuard() {
                busy = false
                return
            }
            let alert = NSAlert()
            alert.alertStyle = .warning
            alert.messageText = "无法保存菜单栏偏好 / Failed to Save Preference"
            alert.informativeText = "CFPreferencesAppSynchronize 写入失败，已恢复原选项且未更改后台代理。"
            alert.addButton(withTitle: "好的 / OK")
            let finishPrefErr: () -> Void = {
                self.busy = false
                if self.checkMaintenanceGuard() { return }
                if let st = self.currentStatus {
                    self.applyStatusToUI(st, menuBarOn: SharedClient.checkMenuBarAliveAndReady(), extraBanner: nil)
                } else {
                    self.menuBarCheck.isEnabled = true
                    self.refreshBtn.isEnabled = true
                }
            }
            if let w = window {
                alert.beginSheetModal(for: w) { _ in finishPrefErr() }
            } else {
                alert.runModal()
                finishPrefErr()
            }
            return
        }

        workQueue.async {
            // M9: Recheck maintenance inside worker immediately before service reconciliation.
            if SharedClient.isMaintenanceOrNonCanonical(expectedBundlePath: SharedClient.canonicalOuterAppPath) {
                DispatchQueue.main.async {
                    self.busy = false
                    _ = self.checkMaintenanceGuard()
                }
                return
            }
            let res: Result<Void, NSError> = wantOn
                ? SharedClient.reconcileEnableMenuBar()
                : SharedClient.reconcileDisableMenuBar()
            if case .failure(let err) = res, err.code == SharedClient.maintenanceErrorCode {
                DispatchQueue.main.async {
                    self.busy = false
                    _ = self.checkMaintenanceGuard()
                }
                return
            }
            // R2 M6: Recheck maintenance AFTER reconciliation before probing readiness.
            if SharedClient.isMaintenanceOrNonCanonical(expectedBundlePath: SharedClient.canonicalOuterAppPath) {
                DispatchQueue.main.async {
                    self.busy = false
                    _ = self.checkMaintenanceGuard()
                }
                return
            }
            let actualOn = SharedClient.checkMenuBarAliveAndReady()
            DispatchQueue.main.async {
                self.busy = false
                if self.checkMaintenanceGuard() { return }
                let errBanner: String? = {
                    if case .failure(let err) = res { return err.localizedDescription }
                    return nil
                }()
                if let st = self.currentStatus {
                    self.applyStatusToUI(st, menuBarOn: actualOn, extraBanner: errBanner)
                } else {
                    self.menuBarCheck.isEnabled = true
                    self.menuBarCheck.state = actualOn ? .on : .off
                    self.refreshBtn.isEnabled = true
                    if let msg = errBanner {
                        self.bannerLabel.textColor = .systemOrange
                        self.bannerLabel.stringValue = msg
                    }
                }
            }
        }
    }
}

final class SettingsAppDelegate: NSObject, NSApplicationDelegate {
    private var controller: SettingsWindowController?

    func applicationDidFinishLaunching(_ notification: Notification) {
        if SharedClient.isMaintenanceOrNonCanonical(expectedBundlePath: SharedClient.canonicalOuterAppPath) {
            _exit(0)
        }
        let wc = SettingsWindowController()
        controller = wc
        wc.showWindow(nil)
        NSApp.activate(ignoringOtherApps: true)
        wc.refreshAndReconcile(allowSelfHeal: true)
    }

    func applicationDidBecomeActive(_ notification: Notification) {
        controller?.refreshAndReconcile(allowSelfHeal: false)
    }

    func applicationShouldHandleReopen(_ sender: NSApplication, hasVisibleWindows flag: Bool) -> Bool {
        if !flag {
            controller?.showWindow(nil)
        }
        controller?.window?.makeKeyAndOrderFront(nil)
        return true
    }

    func applicationShouldTerminateAfterLastWindowClosed(_ sender: NSApplication) -> Bool {
        return true
    }
}

@main
struct SettingsAppMain {
    static func main() {
        // Immediate maintenance/non-canonical gate BEFORE any UI or CFPreferences access (Spec §4.4.2)
        if SharedClient.isMaintenanceOrNonCanonical(expectedBundlePath: SharedClient.canonicalOuterAppPath) {
            _exit(0)
        }
        _ = signal(SIGPIPE, SIG_IGN)
        let app = NSApplication.shared
        app.setActivationPolicy(.regular)
        let delegate = SettingsAppDelegate()
        app.delegate = delegate
        app.run()
    }
}
