# 小米平板 6S Pro（`sheng`）macOS 27.3 灵动岛（Dynamic Island）用户可控开关架构设计规范（R9 修订定稿）

- **日期**：2026-12-27
- **目标设备**：小米平板 6S Pro 12.4（`sheng`，SM8550，本机 12 GiB LPDDR5X，物理无挖孔 `3048×2032` 3:2 120 Hz LCD 面板）
- **目标系统**：macOS 27.3（`26C5035r`，基于 `Mac17,11` / `K114cAP` OS profile，默认 `NativeMetal` + `GopFramebuffer` + `dpu-layers=1`）
- **代码与镜像基线**（全部 40 位 SHA 与分支见 §1.3）：
  - `UniXNU-sheng` `upstream/main`（`U`）：`82b9ecf61bb4509fd69581cc8e160cc4a2e81272`
  - `UniXNU` `upstream/main`：`ef97191f9624513d043f72de91f778d8e3f4f3d3`
  - `LLM-Docs` `upstream/main`：`90f1a318c1b2115baa73c440e25f8c87bf5b1868`
  - 本机 `0.0.4` 集成树 `sync-20261226/UniXNU-sheng`（`S`，分支 `feat/sync-20261226`）：`5d7e0169a590a2a2e0c372d93ad194b24d2e4f6c`（平板当前实机运行 `0.0.3`；本地 `0.0.4` OTA 已构建暂存）
- **当前阶段**：只读取证与架构设计定稿（尚未修改任何生产仓库代码；实机状态：**Not run on hardware**）

---

## 1. 背景、架构收敛决策与基线对照

### 1.1 硬件与已暂存 ADT 属性背景

小米平板 6S Pro（`sheng`）采用物理上**无任何摄像头挖孔或刘海遮挡**的 12.4 英寸 `3048×2032`（2x HiDPI 逻辑分辨率 `1524×1016`）LCD 面板，前置摄像头位于横屏状态下的物理外边框内。

对 `26C5035r` 原始 `DeviceTree.k114cap.im4p`（LZFSE 解码后 `897,420` 字节）与 `sheng` 实际打包的 `EFI/UniXNU/Payloads/kernel.macho.adt`（`19,384` 字节）对比核实表明：`UniXNU/profiles/os/macos-27.3-26C5035r/profile.toml` 继承了 `K114cAP`（`Mac17,11`）的 `IODeviceTree:/product` 外观属性并移除了全局 20 字节 `product-id`，同时 `UniXNU-sheng/board.toml:174–181` 将显示色域覆写为 `"sRGB"`：

| `IODeviceTree:/product` 属性键 | `K114cAP` 原始 IM4P | `sheng` 实际暂存 `kernel.macho.adt` | 本方案在 OFF 模式下的处理 |
| --- | --- | --- | --- |
| `"artwork-device-subtype"` | `1986` (`0x07c2`, 4B LE) | `1986` (`<c2070000>`) | **移除属性键**（ON 模式保留原始 `OSData`） |
| `"partially-occluded-display"` | `1` (4B LE) | `1` (`<01000000>`) | **移除属性键**（ON 模式保留原始 `OSData`） |
| `"artwork-scale-factor"` | `2` (4B LE) | `2` (`<02000000>`) | **保持原样不变** |
| `"has-round-cornered-mac-display"` | `1` (4B LE) | `1` (`<01000000>`) | **保持原样不变** |
| `"oled-display"` | `1` (4B LE) | `1` (`<01000000>`) | **保持原样不变** |
| `"artwork-device-idiom"` | `"mac"` | `"mac"` | **保持原样不变** |
| `"artwork-display-gamut"` | `"Rec2020"` | **`"sRGB"`**（`board.toml` 覆写） | **保持原样不变（保留 `"sRGB"`）** |
| `"product-id"` | 20 字节 SHA-1 | **全局不存在** | **保持全局不存在**（保护 `Photos.app` HDR） |

对 `26C5035r` `dyld_shared_cache_arm64e*` 与 `Assets.car` 的静态逆向（§3）证实：macOS 27.3 内置了原生顶部孔径/灵动岛几何机制（内部符号 `CenterHUD` / `inner-bezel-island` / `Sarlacc`），由 `/product` 的 `"artwork-device-subtype"` 与 `"partially-occluded-display"` 驱动（此前 `LLM-Docs/en/native-metal/reviews/NM04A_FINAL_AUDIT.md:70` 桌面实机报告亦记录过顶部居中遮挡形态 `"centered notch"`）。由于 `sheng` 物理屏幕无挖孔，用户既可能希望保留默认开启的顶部悬浮胶囊（**ON**），也可能希望彻底关闭顶部黑色胶囊与居中菜单栏避让区（**OFF**）。具体视觉细节、菜单栏高度与实时活动行为均以 §6.4 实机测量闭环为准，不在未上机前作超出静态二进制分支证据的承诺。

### 1.2 核心架构收敛：开机 `launchd` 前单次原子生效（Reboot-Applied）

结合本仓实机记录（[`HANDOFF.md`](../../../HANDOFF.md) 第 `1977–1982`、`2069` 行）与目标系统二进制核查，本方案**不在运行期重启 `WindowServer`，也不在运行期半程修改 `/product`**：

1. **实机已证伪运行期重启 `WindowServer` 与注销重登**（`HANDOFF.md:1977–1982`）：
   - `sudo launchctl kickstart -k system/com.apple.WindowServer` 被 SIP 拒绝（`1: Operation not permitted`）；
   - 普通图形会话注销重登**不会重启 `WindowServer` 进程**（PID 保持不变，启动期缓存的屏幕孔径与进程内 `MobileGestalt` 不会重算）；
   - `sudo kill -9 <WindowServer>` 会强制中断整个图形会话并曾引发后续会话菜单栏电池图标丢失与守护进程异常（`HANDOFF.md:2069`）。
2. **开机单次锁定 `/product` + 标准重启确认对话框**：
   - `IODeviceTree:/product` 仅在每次开机挂载可写 Data 卷并建立 `/private` firmlink 之后、**PID 1 `/sbin/launchd` `exec` 之前单次原子应用，并在该次开机全生命周期内保持只读不可变**（二次调用被幂等门控拒绝）。
   - 用户态开关操作仅通过原子文件替换更新 Data 卷 `/private/var/db/unixnu/dynamic-island/state`。当存在待重启生效的变更时，GUI 提供可选的**「请求系统重启确认…（Show Restart Dialog…）」**按钮，通过 `kCoreEventClass` (`'aevt'`) + **`kAEShowRestartDialog` (`'rrst'`)** 请求 `com.apple.loginwindow` 弹出带确认/取消按钮的原生重启对话框（严禁使用跳过确认界面的 `kAERestart` `'rest'`），并在未授予 Automation TCC 权限或投递失败时优雅引导用户通过左上角 Apple 菜单手动重启。

### 1.3 本地仓库与工作树精确基线对照表

| 树标识 | 仓库路径 | 当前检出分支 / Ref | 完整 40 位 HEAD Commit SHA | `PE_builtin_boot_args`（macOS 含 `\0`） | 外部 `kernel_args` 实测字节数 | `FairPlayIdentity` `product-id` 实现范围 |
| --- | --- | --- | --- | --- | --- | --- |
| **`U`** | `UniXNU-sheng`（远端基准） | `upstream/main` | `82b9ecf61bb4509fd69581cc8e160cc4a2e81272` | `757 / 1024 B` | `930 / 1000 B`（上游 macOS `board.toml`） | 已含 `package/FairPlayIdentity.{cpp,h}`：仅向内核 `com.apple.driver.FairPlayIOKit` kext 暴露 `product-id`，**不向任何用户态进程暴露** |
| **`M`** | `UniXNU-sheng/` | `feat/macos-hyperos-dualboot` | `8cd648c065e54a51aae2f940f28fca2f9c5e34b2` | `821 / 1024 B` | `914 B`（`board.toml` 原始值；打包后含本地附加项） | 同 `U`（仅内核 `FairPlayIOKit` kext 命中，`FairPlayIdentity.h:61–85`） |
| **`S`** | `sync-20261226/UniXNU-sheng/` | `feat/sync-20261226` | `5d7e0169a590a2a2e0c372d93ad194b24d2e4f6c` | `821 / 1024 B` | **`992 / 1000 B`**（`0.0.4` `payload.json` 与 `unixnu.toml`） | 同 `U`/`M`（仅内核 `FairPlayIOKit` kext 命中） |
| **`L`** | `UniXNU-sheng-pr-macos-locationd/` | `feat/macos-locationd` | `fe4187c9833e04228e483ef484c6b2321c878a9b` | `831 / 1024 B`（`vmm-hide` 增 `,locationd`） | 同目标树 | 在 `FairPlayIdentity.h:64–80` 与 `.cpp:289–321` 新增用户态 `product-id-procs` 白名单（默认 `"locationd"`）：**硬编码永久排除** `Photos`、`WindowServer`、`ioreg`；默认白名单同时排除 `MenuBarAgent` 与 `ControlCenter` |

- **跨仓关联上游基准**：
  - `UniXNU`：`upstream/main` @ `ef97191f9624513d043f72de91f778d8e3f4f3d3`（`sync-20261226/UniXNU` @ `ea5c9467c1eba20b6065a8d263f3dfb33a2b89f7`）；
  - `LLM-Docs`：`upstream/main` @ `90f1a318c1b2115baa73c440e25f8c87bf5b1868`。

### 1.4 硬性工程约束

1. **绝不触碰 `product-id` 暴露边界**：零修改 `profile.toml` 与 `FairPlayIdentity.*`，保护 `Photos.app` HDR 不变量。
2. **绝不触碰显示扫描输出、外接屏、睡眠与合盖锁屏代码**：保持 `locationd`、`dpu-layers`、`GopFramebuffer`、`ShengDp`、`ShengSleep` 与 `sheng-lid-lock` 源码零改动。
3. **零生产启动参数膨胀**：`S` 树打包外部 `kernel_args` 已达 **`992 / 1000 B`**（若追加 `" dynamic-island=1"` 共 `17 B` 将达 `1,009 B`，直接触发 `UniXNU/scripts/unixnu/payload.py:45–54` 拒绝 `> 1000` 与 `UniXNU/scripts/unixnu/pipeline.py:12,59–61` 拒绝 `>= 1000`）。本方案向生产 `board.toml` / `unixnu.toml` `kernel_args` 及 `PE_builtin_boot_args` 新增 **`0 B`**，且**严禁在任何用户文档或排障指南中建议修改 ESP `unixnu.toml`**。
4. **严格零 ESP 访问与零系统缓存删除**：本功能内核控制器、特权守护进程、CLI 与 GUI 全程**绝不挂载、打开、读取或修改 `WINESP` 分区**（外部只读验收审计 `ota-esp-check.py` 与本功能运行路径严格分离），且**绝不删除任何 Apple `MobileGestalt` 或系统缓存文件**。

---

## 2. 上游与本地代码库查重记录

### 2.1 本地仓库检索范围与结果

- **检索范围**：根工作区（`HANDOFF.md`、`TODO.md`、`README*.md`、`docs/`、`scripts/`、`ota-system/`、`sheng-feat-launcher-20261225/`）、`UniXNU/`、`UniXNU-sheng/`、`UniXNU-sm8550-common/`、`uefi-sheng/`、`sync-20261226/{UniXNU,UniXNU-sheng,UniXNU-sm8550-common,GopFramebuffer,NativeMetal}/`、`UniXNU-sheng-pr-macos-locationd/`、`NativeMetal/`（全部分支）、`LLM-Docs/`（`main`、`m2v/`、`native-metal/`、`en/`）。
- **关键词**：`Dynamic Island`、`DynamicIsland`、`灵动岛`、`Jindo`、`SystemAperture`、`LiveActivities`、`CenterHUD`、`Sarlacc`、`Campo`、`Eraserhead`、`cutout`、`notch`、`safe-area`、`housing`、`bezel`、`artwork-device-subtype`、`partially-occluded-display`、`Xiaomi Pen`、`Focus Pen`、`capsule`、`launcher`。
- **结论**：本地全部检出中**查过，没有**任何面向 macOS 原生灵动岛（`CenterHUD` / `inner-bezel-island`）的开关实现、设计规范或控制工具。
- **正交现存组件区分**：① `UniXNU/UniXNU-sheng#163`（`Xiaomi Pen.app` 触控笔吸附充电状态胶囊）为独立第三方窗口，与系统 `CenterHUD` 正交；② `sheng-feat-launcher-20261225/` 为刷机 HTML 向导与 UEFI 启动菜单；③ `ota-system/gui/` 与 `scripts/lid-lock/` 为本方案复用的成熟 AppKit GUI 与硬化 C 部署范式。

### 2.2 上游 GitHub 检索范围与结果

- **检索范围与出处边界**：2026-12-27 在已认证开发主机会话中通过 `gh search prs`、`gh search issues`、`gh search code` 按上述关键词检索了 `UniXNU/*`（含 `UniXNU`、`UniXNU-sheng`、`UniXNU-sm8550-common`、`GopFramebuffer`、`NativeMetal`、`LLM-Docs`）、`CrossDarwin/*`、`rponeawa/*`、`steelbrain/metal2vulkan` 与 `rponeawa/metal2vulkan`。在该次查询快照与本地已同步的远端引用中，除正交的 `UniXNU/UniXNU-sheng#163`、固件文本 `UniXNU/uefi-sheng#10` 及 iPadOS `liveactivitiesd` 启动日志外，**查过，没有**命中 macOS 灵动岛开关或内建屏孔径切换相关的公开 PR、issue 或提交（注：该结论受限于 2026-12-27 查询时刻的公开可见索引，离线只读环境仅能复核本地缓存的 git 远端对象）。

---

## 3. macOS 27.3（`26C5035r`）原生灵动岛二进制逆向取证

以下证据全部取自本地缓存 `26C5035r` IPSW 解包镜像（`DeviceTree.k114cap.im4p`、`OS.raw.dmg`、`SystemOS.raw.dmg` 内 `dyld_shared_cache_arm64e*`、`Assets.car`、`MenuBarAgent.app`、`ControlCenter.app`、`loginwindow.app`、`/sbin/launchd`）与生成 XNU 源码树 `tree/.cache/xnu-work/`（所有临时只读挂载均已卸载清理）。

### 3.1 完整调用链总览

```mermaid
flowchart TD
    ADT["IODeviceTree:/product (IOPlatformDevice)<br/>ON: 保留原始 artwork-device-subtype (1986) 与 partially-occluded-display (1)<br/>OFF: 同时 removeProperty 移除上述两个属性键"]
    MG["libMobileGestalt.dylib (0x186e73000)<br/>1) HasPartiallyOccludedDisplay (0x186e88930 -> 0x186e9cd7c -> 存在性判定 0x186e79b20)<br/>2) ArtworkTraits ('oPeik/9e8lQWMszEjbPzng': 0x186e808a4 -> 0x186ea5a74)<br/>常规返回 CFDictionary；subtype 缺失时跳过插入 'ArtworkDeviceSubType' 成员"]
    CUI["CoreUI.framework<br/>_CUICreateDisplayShapeAndComputeCornerRadius (0x18f3cd0f8)<br/>0x18f3cd148..0x18f3cd174: 查询 ArtworkTraits 字典中的 'ArtworkDeviceSubType' (0x1e2ed60f0)<br/>ON: 命中 'Eraserhead_1986' part 9 = 'inner-bezel-island'<br/>OFF: 字典成员缺失 -> 返回 NULL"]
    WS["WindowServer / SkyLight.framework (0x1826af000)<br/>Display::create_bezel_physical_path (0x18286bbb4, 内建屏走 CoreUI)<br/>Display::evaluate_display_parts (0x18286c100: 先请求 part 2/3/9, 再评估刘海 0x18286c5bc 与 CenterHUD 0x18286c618)<br/>Display::current_mode_has_centerhud (0x18286bed0..0x18286bf24)"]
    MBA["MenuBarAgent.app<br/>0x10031dcd8 查询部件矩形推导 hardwareApertureStyle<br/>控制 CenterHUDInertPrimaryPill 与菜单栏分段布局"]

    ADT --> MG --> CUI --> WS --> MBA
```

### 3.2 第一层：`libMobileGestalt.dylib` 精确对象类型与失败区分契约

1. **`HasPartiallyOccludedDisplay` —— 属性存在性判定与 `_MGGetBoolAnswer` 假阴性陷阱**：
   - 导出包装器 `_MobileGestalt_get_hasPartiallyOccludedDisplay`（`0x186e88930`）加载 `CFSTR("HasPartiallyOccludedDisplay")`（`0x1e2618a20`）跳转 `_MGGetBoolAnswer`（`0x186e745c0`）；对应混淆键 `"yf309VokHnvuZ4SyOixR5A"` 在 `0x186e9cd7c..0x186e9cd90` 以 `x0 = "IODeviceTree:/product"`（`0x186ee915d`）、`x1 = CFSTR("partially-occluded-display")`（`0x1e261e600`）跳转**属性存在性辅助函数 `0x186e79b20..0x186e79b54`**（非空即返回 `1`）。因此 OFF 模式必须彻底移除 `"partially-occluded-display"`。
   - **验收关键发现与精确私有 ABI 契约**：`_MGGetBoolAnswer` 在 `0x186e74610: cbz x20, 0x186e74634 -> mov w19, #0x0` 处遇到底层查询失败返回 `NULL` 时也会返回 `false (0)`！而反汇编答案分发器（`0x186e96a0c–0x186e96a34`，类型码 `0xb`）证实：在正常属性移除路径下，`MGCopyAnswer` 会将布尔提供器返回的 `0` 装箱为非空单例 **`kCFBooleanFalse`（`0x1e24084f0`）**（存在时装箱为 `kCFBooleanTrue` `0x1e24084e0`；注：若底层 `/product` 注册表节点自身查找失败也会返回 `0`，故必须同时配对独立的 `IORegistry` 核验）。因此，`sheng-dynamic-island --verify-gestalt` 采用如下精确 C ABI 与所有权契约：
     - 通过 `dlopen("/usr/lib/libMobileGestalt.dylib", RTLD_LAZY | RTLD_LOCAL)` 与 `dlsym(handle, "MGCopyAnswer")` 解析函数指针 `typedef CFTypeRef (*MGCopyAnswerFn)(CFStringRef question, CFDictionaryRef options);`（任一为空立即报失败退出 `1`；不检查磁盘实体文件存在性）；
     - 遮挡查询：调用 `CFTypeRef occ = mgCopy(CFSTR("HasPartiallyOccludedDisplay"), NULL)`，强制校验 `occ != NULL && CFGetTypeID(occ) == CFBooleanGetTypeID()`，ON 要求 `occ == kCFBooleanTrue`，OFF 要求 `occ == kCFBooleanFalse`；
     - 外观特征查询：调用 `CFTypeRef traits = mgCopy(CFSTR("oPeik/9e8lQWMszEjbPzng"), NULL)`，强制校验 `traits != NULL && CFGetTypeID(traits) == CFDictionaryGetTypeID()`，随后通过 `CFTypeRef sub = CFDictionaryGetValue((CFDictionaryRef)traits, CFSTR("ArtworkDeviceSubType"))` 获取借用成员指针：ON 要求 `sub != NULL && CFGetTypeID(sub) == CFNumberGetTypeID()` 且 **`int32_t subVal = 0; CFNumberGetValue((CFNumberRef)sub, kCFNumberSInt32Type, &subVal) == true && (uint32_t)subVal == expected_orig_subtype`**（必须检查 `CFNumberGetValue` 返回布尔值，因转换失败仍可能改写输出缓冲）；OFF 要求 `sub == NULL`；
     - 引用释放：仅对顶层拷贝所得的 `occ` 与 `traits` 各执行一次 `CFRelease`，**绝不对 `CFDictionaryGetValue` 返回的借用指针 `sub` 调用 `CFRelease`**。
2. **`"oPeik/9e8lQWMszEjbPzng"`（`ArtworkTraits`）—— 字典成员存在性语义**：
   - 导出包装器 `_MobileGestalt_copy_artworkTraits_obj`（`0x186e808a4`，表项 `0x1e26000d8`）调用生成器 `0x186ea5a74`：在 `0x186ea5abc..0x186ea5ac4` 分配字典 `x19`（仅在字典分配自身失败时跳转 `0x186ea5b00` 返回空），在 `0x186ea5b98..0x186ea5bac` 读取 `"artwork-device-subtype"` 至 `x27`，在 `0x186ea5cd0: cbz x27, 0x186ea5cf0` 遇到属性移除时仅跳过插入 `"ArtworkDeviceSubType"` 键，随后继续填充其余外观特征并在 `0x186ea5fd4` 返回该 `CFDictionaryRef`。
   - `CoreUI` 在 `0x18f3cd148..0x18f3cd174` 从该字典查找 `CFSTR("ArtworkDeviceSubType")`（`0x1e2ed60f0`）。
3. **macOS `26C5035r` 启动顺序与缓存事实**：
   - XNU `bsd/kern/kern_exec.c:10913–10936, 11128–11155` 在 macOS 下先调用 `native_owner_macos_data_prepare(p, (user_addr_t)scratch_addr)`（第 `11132` 行），紧接着在第 `11143` 行（`XNU_BOOT_PROGRESS=1`，失败将 `panic("sheng watchdog launch policy failed: %d", policy_error)`）或第 `11151` 行（`XNU_BOOT_PROGRESS=0`，弱引用非致命路径）调用 `sheng_boot_watchdog_policy(p, (uint64_t)scratch_addr)`，随后才启动 PID 1 `/sbin/launchd`。
   - `libMobileGestalt.dylib`（位于 `dyld_shared_cache` `0x186e73000`，磁盘 `/usr/lib/libMobileGestalt.dylib` 无独立实体文件，由 `dlopen` 直接从共享缓存加载）导出 `_MGCopyAnswer`（`0x186e74580`）与 `_MGGetBoolAnswer`（`0x186e745c0`）；`_MGGetGlobalCache`（`0x186eb2008`）返回描述符 `0x1ed972850`（`+0x20` 指向 `0x186ef3c0e` `"/var/root/Library/Caches/com.apple.MobileGestalt/cache.plist"`），`__MGWriteCache`（`0x186eb2684`）为单条 `ret`，`__MGCacheValid`（`0x186eb2430` -> `0x186eb2468`）报告无持久化缓存。本方案**绝不删除任何系统缓存**，并在 `V5` 中实机核验跨重启结果。

### 3.3 第二层：`CoreUI.framework` 与 `Assets.car` 全部 7 个 `Eraserhead_*` 精确测量表

`_CUICreateDisplayShapeAndComputeCornerRadius`（`0x18f3cd0f8..0x18f3cd390`）在 `"ArtworkDeviceSubType"` 缺失时（且 `K114` 机型哈希不等于旧机型回退常量 `0x5fa96328`）在 `0x18f3cd1e4` 返回 `NULL`。下表完整列出内嵌 SVG 原始 `viewBox` 与 `CoreSVG` 实测各部件精确尺寸（精确保留左右圆角 `0.001` 级实测差异）：

| `ArtworkDeviceSubType` | `Assets.car` 矢量名 | 内嵌 SVG 精确 `viewBox` (`W × H`) | `CoreSVG` `part 2,3` 刘海包围盒 | `CoreSVG` `part 9` 灵动岛包围盒 | `CoreSVG` 圆角遮罩实测尺寸 (`W × H`) | 对应形态 |
| --- | --- | --- | --- | --- | --- | --- |
| **`1986` (`0x07c2`)** | `Eraserhead_1986` | **`855.0545 × 561.5536`** | `NONE` | **`(410.844, 4.510, 33.365, 18.124)`** | 四角均为 `32.503 × 32.503` | 14" `K114cAP` 悬浮灵动岛（当前默认） |
| `2266` (`0x08da`) | `Eraserhead_2266` | `981.7295 × 640.7255` | `NONE` | `(474.182, 4.509, 33.365, 18.125)` | 左上/左下 `32.503 × 32.503`；右上/右下 `32.502 × 32.503` | 16" `K116` 悬浮灵动岛 |
| `1864` (`0x0748`) | `Eraserhead_1864` | `925.7724 × 599.1804` | `(408.886, -0.011, 108.000, 18.034)` | `NONE` | 左上/右上均为 `20.898 × 20.898`；下两角 `NONE` | 贴顶刘海笔电 |
| `1964` (`0x07ac`) | `Eraserhead_1964` | `855.0556 × 555.3346` | `(371.366, 0.002, 112.327, 18.210)` | `NONE` | 左上 `20.967 × 20.967`；右上 `20.968 × 20.967`；下两角 `NONE` | 14" 贴顶刘海笔电 |
| `2234` (`0x08ba`) | `Eraserhead_2234` | `977.2069 × 631.6786` | `(432.438, -0.022, 112.327, 18.170)` | `NONE` | 左上 `20.968 × 20.967`；右上 `20.967 × 20.967`；下两角 `NONE` | 16" 贴顶刘海笔电 |
| `1665` (`0x0681`) | `Eraserhead_1665` | `822.9096 × 535.2205` | `(357.455, -0.015, 107.999, 18.073)` | `NONE` | 左上/右上均为 `20.898 × 20.898`；下两角 `NONE` | 13.6" 贴顶刘海笔电 |
| `1506` (`0x05e2`) | `Eraserhead_1506` | `790.4304 × 494.3472` | `NONE` | `NONE` | 左上/右上均为 `18.213 × 18.214`；下两角 `NONE` | 旧款无刘海笔电 |
| **属性移除（OFF）** | `Eraserhead_0`（不存在） | — | `NULL` | **`NULL`** | `NULL` | 无 `CoreUI` 矢量孔径与黑角遮罩路径 |

### 3.4 第三层：`SkyLight.framework`、`loginwindow.app` 与纯用户态捷径证伪

1. **`SkyLight.framework`（`0x1826af000`）**：
   - `Display::create_bezel_physical_path`（`0x18286bbb4`）：在 `0x18286bca8` 检查 `is_built_in()`。内建屏走 `_CUICreateDisplayShapeAndComputeCornerRadius(0, part, outRadius)`；非内建外接屏跳转 `0x18286bcec`：其中 Apple 厂商号（`vendor == 0x610`）且带专属外接屏子类型元数据的显示器走独立外接形状分支，普通第三方 USB-C DP/HDMI 外接显示器在 `0x18286bd2c` 条件跳转至 `0x18286bd68` 建立零返回值（`NULL`）。
   - `Display::evaluate_display_parts`（`0x18286c100..0x18286cb5c`）：按指令顺序**先请求各部件几何**（`0x18286c288` 请求 `part 2`、`0x18286c2d4` 请求 `part 3`、`0x18286c528` 请求 `part 9` `inner-bezel-island`），**随后再评估模式孔径条件**（`0x18286c5bc` 评估刘海条件，`0x18286c618` 评估 `CenterHUD` 条件，内部 `current_mode_has_centerhud` `0x18286bed0..0x18286bf24` 在矩形非空检查后还评估附加虚拟/模式条件）；无遮挡时 `0x18286c640` 回退加载默认菜单栏高度 `[0x1eb1b713c]`（由 `0x18286daa8..0x18286dacc` 调用 `0x182b2fdd4` 按 `SwiftUI`/`Solarium` 特性条件在 `24.0` 与 `30.0` pt 间选取）。
2. **`loginwindow.app` 重启对话框事件验证**：
   - `26C5035r` `loginwindow` 对 `kAERestart` (`'rest'`) 在 `0x1000977f8` 传 `w4 = 0`（`0x10011efee` `"Calling to start a logout with NO UI"`）；对 **`kAEShowRestartDialog` (`'rrst'`)** 在 `0x10009735c` 传 **`w4 = 1`**（`0x10011edd2` 带 UI 确认对话框路径）。
3. **纯用户态捷径不可行证据表**：

| 候选纯用户态手段 | 二进制反汇编实证位置 | 在零售版 `26C5035r` 上不可行的确切原因 |
| --- | --- | --- |
| `defaults write com.apple.MenuBarAgent DisableCenterHUD -bool true` | `MenuBarAgent` `0x10057a134`、`0x10057fd94` | `0x10057fd94` 先调用 `_IsAppleInternalBuild`（`0x1005a7288`），返回 `0` 时直接跳过 `DisableCenterHUD` 读取 |
| `SLSSetDebugOptions(0x8000020b)` 动态屏蔽 `[Display+0x2f5]` | `SkyLight` `0x18293f3e4`、`0x18293f514..0x18293f5a8`、`0x18273678c..0x1827367b0` | 双重硬门控：① `0x18293f3e4` 校验私有 entitlement `com.apple.private.CoreGraphics.debugging`（`0x182c9b958`）；② `0x18293f514..0x18293f5a8`（`and w8, w0, #0xbfffffff` 加位掩码分类）将 `0x80000209..0x8000020c` 归为内部调试项，当 `[0x1eb1b61a8] == 0`（由 `0x18273678c..0x1827367b0` 调用 `libsystem_darwin.dylib` `_os_variant_allows_internal_security_policies("com.apple.skylight")` `0x181eecb70`、参数串 `0x182c7ff39` 初始化）时返回 `kCGErrorIllegalArgument (0x3e9)` |
| `/Library/Preferences/FeatureFlags/Domain/MenuBar.plist` | `com.apple.MenuBarAgent.plist` + `SkyLight` `0x18286c100` | 禁 `MenuBarQFA` 会停用整个 `MenuBarAgent`，且 `WindowServer` 仍保留孔径几何与禁区；仅禁 `LiveActivitiesQFA` 不消除孔径胶囊 |
| 用户态 `root` `IORegistryEntrySetCFProperties(IODeviceTree:/product, ...)` | XNU `IODeviceTreeSupport.cpp:436`、`IOPlatformExpert.cpp:1654–1665` | `/product` 是 `IOPlatformDevice` nub，未重写 `IORegistryEntry::setProperties()`，恒返回 `kIOReturnUnsupported (0xe00002c7)` |

---

## 4. 完整解决方案架构设计

### 4.1 端到端架构图与受保护文件系统契约

```mermaid
flowchart LR
    subgraph UserSession["用户态会话 (支持多用户 FUS 独立窗口与独立菜单栏代理)"]
        APP["Dynamic Island.app<br/>(org.unixnu.dynamic-island, 无跨会话禁止标志)<br/>纯设置窗口 (.regular) + CFPreferencesAppSynchronize + launchctl 对账"]
        MBAR["Contents/Helpers/DynamicIslandMenuBar.app<br/>(独立 Bundle: org.unixnu.dynamic-island.menubar, LSUIElement=true)<br/>仅由 gui/<uid> LaunchAgent 监管"]
        CLI["/private/var/ngpu/bin/sheng-dynamic-island<br/>--status [--json] / --verify-gestalt (直读)<br/>--on / --off / --toggle / --reset [--stage-only]"]
    end

    subgraph ProtectedTree["Data 卷受保护目录树 (/private/var/db & /private/var/db/unixnu, 0755 root:wheel)"]
        DLOCK["/private/var/db/.sheng-dynamic-island-deploy.lock<br/>0600 root:wheel (lockf -k 持久部署锁)"]
        LOCK["unixnu/dynamic-island/lock<br/>0600 root:wheel (保留既有 inode, 校验 st_dev/st_ino + st_nlink==1)"]
        STATE["unixnu/dynamic-island/state<br/>0644 root:wheel ('0\\n' 或 '1\\n')"]
        SOCK["unixnu/dynamic-island/sock/control.sock<br/>父目录 0755 root:wheel, 套接字 0660 root:admin"]
    end

    subgraph SystemDomain["system 域按需特权写服务 (org.unixnu.dynamic-islandd)"]
        DAEMON["sheng-dynamic-islandd<br/>客户端 SHUT_WR 半关闭帧边界 (请求 <=64B, 响应 <=256B)<br/>V1 SET / TOGGLE / RESET / STAGE, 15s 空闲退出"]
    end

    subgraph Kernel["UniXNU-sheng 内核 (仅开机 launchd 前单次写 /product, 运行期只读)"]
        BOOT["BootWatchdogPolicy.c (#if KERNEL && XNU_TARGET_OS_OSX 门控调用点)<br/>vnode_lookup + vnode_lookupat + 先验 vnode_vtype() == VREG + vn_rdwr"]
        CTRL["ShengDynamicIsland.cpp<br/>全出口确定性发布 + gen 递增 + runPropertyAction(PLOCK)"]
        SYSCTL["BootDiagExport.c (CTLFLAG_RD | CTLFLAG_LOCKED)<br/>kern.unixnu_dynamic_island ('I') & kern.unixnu_dynamic_island_diag ('A')"]
    end

    APP -- "直读" --> SYSCTL
    APP -- "直读" --> STATE
    MBAR -- "直读" --> SYSCTL
    MBAR -- "直读" --> STATE
    CLI -- "直读" --> SYSCTL
    CLI -- "直读" --> STATE
    APP -- "SHUT_WR 写" --> SOCK
    MBAR -- "SHUT_WR 写" --> SOCK
    CLI -- "非 root 写" --> SOCK
    CLI -- "root 直写" --> LOCK
    SOCK --> DAEMON
    DAEMON --> LOCK
    DAEMON --> STATE
    BOOT --> STATE
    BOOT --> CTRL
    SYSCTL --> CTRL
```

#### 文件系统元数据与类型/权限解耦校验规则

- **对象类型与权限位严格解耦（跨 VFS 可移植性）**：尽管 `26C5035r` APFS `_apfs_vnop_getattr` 会在 `va_mode` 中填入文件类型位，XNU `<sys/vnode.h>:713,735` 将 `va_mode` 定义为权限掩码（如 `mockfs` 仅填权限位）。因此策略头 `ShengDynamicIslandPolicy.h` 的权限校验函数 `sheng_di_validate_perms_trust(uint32_t mode_bits, uint32_t uid, uint32_t gid)` **仅检查 `(mode_bits & 07777)` 权限位**（`uid == 0 && gid == 0 && (mode_bits & 0022u) == 0`），而目录/常规文件类型判定在内核态**唯一由 `vnode_vtype(vp) == VDIR` / `VREG` 完成**，在用户态由 `S_ISDIR(st.st_mode)` / `S_ISREG(st.st_mode)` 完成。
- **共享 `/private/var/db/unixnu` 处理与公开可读性**：初始 `scratch-data.img` 中 `/private/var/db/unixnu` 与 `/private/var/ngpu` 不存在，而实机上 `/private/var/db/unixnu/icon-cache-build` 可能已存在。安装脚本先校验既有 `/private/var/db/unixnu` 满足非符号链接、目录、`0:0` 且无 `0022` 写位（否则拒绝安装），若缺少 `0005` 遍历位则 `chmod 0755` 补齐（不触碰 `icon-cache-build`），确保普通用户免密直读 `state`（`0644`）。
- **持久套接字与对端凭据语义**：`26C5035r` `/sbin/launchd`（`0x10000e8ec–0x10000ea2c`）在绑定前自动校验并 `unlinkat` 旧 `uid==0` `S_ISSOCK` 节点，守护进程退出时仅 `close` 监听副本不 `unlink`。客户端连接后通过 `LOCAL_PEERCRED` 验证 `cr_uid == 0 && cr_version == XUCRED_VERSION`（注：在 `launchd` 代管监听套接字模型下，该凭据反映 `launchd` 缓存的 `root` 监听者身份，结合全链 `0:0` `0755` 目录校验共同保证端点由系统 `root` 服务创建）。

---

### 4.2 内核层详细设计

#### 4.2.1 纯策略与诊断头文件：`package/ShengDynamicIslandPolicy.h`

- **唯一 6 序列状态解析器 `sheng_di_parse_state_bytes`**：内核与用户态共用，仅接受 `"0"`、`"0\n"`、`"0\r\n"`（`0`）与 `"1"`、`"1\n"`、`"1\r\n"`（`1`）。
- **16 字节防截断启动参数解析 `sheng_di_parse_boot_arg_str`**：传入 `char arg_buf[16]` 调用 `PE_parse_boot_arg_str("dynamic-island", arg_buf, sizeof(arg_buf))`（防止 2 字节缓冲把 `"10"` 截断为 `"1"`；裸参数 `dynamic-island` 会被 XNU 归一化为 `"1"`，文档要求开发调试显式写 `dynamic-island=0` 或 `dynamic-island=1`）。
- **诊断格式串 `sheng_di_format_diag_text`（固定上限 `320 B`）**：
  `initialized=<0|1> supported=<0|1> faulted=<0|1> boot_applied=<0|1|-1> source=<uninitialized|default|state_file|boot_arg|invalid_fallback|unsupported> reader_err=<int> apply_err=<int> orig_subtype=<u32|absent> orig_occluded=<u32|absent> reg_subtype=<u32|absent|unknown> reg_occluded=<u32|absent|unknown> reg_err=<int> gen=<u32>\n`。

#### 4.2.2 零驱动入口的 `launchd` 前 VFS `vnode` 读取器：`package/ShengDynamicIslandBootReader.h`

完全不调用 `open`、`openat` 或 `vnode_open`，杜绝 `spec_vnops.c:364–469` 字符/块设备驱动 `d_open()` 入口：

1. `vfs_context_t ctx = vfs_context_current();`，调用 `vnode_lookup("/private", VNODE_LOOKUP_NOFOLLOW | VNODE_LOOKUP_NOFOLLOW_ANY, &cur, ctx)`（自动跨越 `/private` `VDIR` firmlink 至 Data 卷）。
2. 逐分量遍历 `{"var", "db", "unixnu", "dynamic-island"}`：每跳先核验 `vnode_vtype(cur) == VDIR` 及 `vnode_getattr` 的 `va_uid`/`va_gid`/`va_mode` 支持位与 `sheng_di_validate_perms_trust`（`0:0` 且无 `0022`），再调用 `vnode_lookupat(comp, VNODE_LOOKUP_NOFOLLOW | VNODE_LOOKUP_NOFOLLOW_ANY, &next, ctx, cur)` 并 `vnode_put(cur)`（注：按 `bsd/vfs/vfs_lookup.c:607–610,1244–1252,2259–2265`，中间分量符号链接返回 `ELOOP`，而末尾无斜杠的符号链接在不跟随时可能直接返回 `VLNK` vnode 并被随后的 `vnode_vtype != VDIR` / `!= VREG` 拦截为 `ENOTDIR`/`EFTYPE`，两种拒绝路径均安全无驱动调用；`"unixnu"` 或 `"dynamic-island"` `ENOENT` 视为正常未配置 `file_status = 0, reader_err = 0`）。
3. 在通过校验的 `dynamic-island` 目录 `vnode` 上调用 `vnode_lookupat("state", VNODE_LOOKUP_NOFOLLOW | VNODE_LOOKUP_NOFOLLOW_ANY, &leaf, ctx, cur)` 并 `vnode_put(cur)`（`ENOENT` => `file_status = 0, reader_err = 0`）：
   - **先验 `VREG` 门控**：立即检查 `if (vnode_vtype(leaf) != VREG)`，对任何 `VCHR`、`VBLK`、`VFIFO`、`VSOCK`、`VDIR`、`VLNK` 立即 `vnode_put(leaf)` 并返回 `file_status = -1, reader_err = EFTYPE`；
   - 校验 `vnode_getattr`（`0:0`、无 `0022`、`1 <= va_data_size <= 16`），以 `vn_rdwr(UIO_READ, leaf, (caddr_t)kbuf, 17, 0, UIO_SYSSPACE, IO_NOAUTH, vfs_context_ucred(ctx), &resid, vfs_context_proc(ctx))` 读入内核栈缓冲后 `vnode_put(leaf)`，核验 `err == 0 && resid >= 1 && (uint64_t)(17 - resid) == lva.va_data_size` 并解析。全程 **`scratch` 页零字节触碰**。

#### 4.2.3 IOKit `/product` 控制器启动决策表、原子发布序、全有或全无对象持有与主机析构：`package/ShengDynamicIsland.cpp`

1. **启动目标与来源精确决策表（`sheng_di_resolve_boot_policy` 完整定义，消除未定义占位词）**：

| 可选开发 `boot-arg` (`dynamic-island`) 解析结果 | VFS 读取器 `file_status` | `file_enabled` | 选定 `target_enabled` | 初始候选 `resolved_source`（若后续检测到 donor 缺 4B `OSData`，覆写为 `"unsupported"`） |
| --- | --- | --- | --- | --- |
| 精确匹配 `"0"`（`arg_mode == 0`） | 任意（`0` / `1` / `-1`） | 任意 | **`0`** | `"boot_arg"` |
| 精确匹配 `"1"`（`arg_mode == 1`） | 任意（`0` / `1` / `-1`） | 任意 | **`1`** | `"boot_arg"` |
| 未提供或非法值（`arg_mode == -1`，非法值记内核日志） | `1`（合法常规文件且匹配 6 序列） | `0` 或 `1` | **`file_enabled`** | `"state_file"` |
| 未提供或非法值（`arg_mode == -1`） | `0`（`"unixnu"` / `"dynamic-island"` / `"state"` `ENOENT`） | — | **`1`（默认 ON）** | `"default"` |
| 未提供或非法值（`arg_mode == -1`） | `-1`（`EFTYPE` / 权限违规 / 超长 / 损坏 / `EIO`） | — | **`1`（fail-closed 回退 ON）** | `"invalid_fallback"` |

2. **四态 CAS 独占锁初始化状态机、无锁降级单赢家发布序与同步读取契约**：
   - 全局唯一锁序：外层 `gDynamicIslandLock` -> 内层 `/product` `PLOCK`（`product->runPropertyAction`）；`IORegistryEntry::fromPath("/product", gIODTPlane)` 始终在锁外获取并配对 `product->release()`。
   - **四态 CAS 独占锁初始化门控与零丢唤醒等待原语（消除竞态覆盖与 `assert_wait` 丢唤醒窗口）**：
     - 统一定义内核/主机双端睡眠等待辅助函数 `sheng_di_wait_while_eq(volatile uint32_t *gate, uint32_t busy_val)`（本模块全部调用方——`sheng_boot_watchdog_policy` `launchd` 前内核线程及两个 `SYSCTL_PROC` 处理函数——均运行在可睡眠普通内核线程上下文，零中断上下文调用）：在 `#ifdef KERNEL` 下严格遵循 XNU `osfmk/kern/sched_prim.c:1736–1746` 与 `UniXNU-sheng/package/BluetoothProbe.cpp:102–108` 的**「先 `assert_wait` 入队 -> 再 Acquire 复核条件 -> 若已越过 `busy_val` 则 `clear_wait(current_thread(), THREAD_AWAKENED)` 取消等待、否则 `thread_block(THREAD_CONTINUE_NULL)`」**标准循环；在 `#ifndef KERNEL`（`SHENG_DI_HOST_TEST`）下循环执行 `sched_yield()`。该原语同时供 `gLockState` 与 `gLocklessApplyState` 两个原子门复用，彻底消除「先读到 `1`、赢家发布并 `thread_wakeup`、输家随后才 `assert_wait` + `thread_block` 导致永久睡眠」的窗口。
     - 维护单调原子状态 `gLockState`（`0 = UNINIT 未初始化`，`1 = INITIALIZING 独占初始化中`，`2 = LOCK_READY 锁已就绪`，`3 = LOCKLESS_FALLBACK 锁分配失败永久无锁降级`）。`ensureLock()` 在循环中先以 `__atomic_load_n(&gLockState, __ATOMIC_ACQUIRE)` 读取当前态：
       - 若为 `2`：直接返回已发布的非空 `gDynamicIslandLock`；
       - 若为 `3`：**立即返回 `nullptr` 且绝不再尝试后续分配新锁**（防止后续 getter 另建新锁撕裂无锁发布序）；
       - 若为 `0`：以 `__atomic_compare_exchange_n(&gLockState, &expected_zero, 1u, false, __ATOMIC_ACQ_REL, __ATOMIC_ACQUIRE)` 竞争**全局唯一初始化权**——**整个生命周期内至多只有唯一赢得 `0 -> 1` 的线程会调用一次 `IOLockAlloc()`**（XNU `IOLocks.cpp:54–56` / `lock_mtx.c:253–279` 正常路径下非空，保留 `nullptr` 分支供主机故障注入单测验证）：分配成功时先写入 `gDynamicIslandLock = lk`，再执行 `__atomic_store_n(&gLockState, 2u, __ATOMIC_RELEASE)` **并调用 `thread_wakeup((event_t)&gLockState)`**；分配失败时执行 `__atomic_store_n(&gLockState, 3u, __ATOMIC_RELEASE)` **并同样调用 `thread_wakeup((event_t)&gLockState)`** 唤醒所有等待者后返回 `nullptr`（**两个终态 `2` 与 `3` 均强制触发 `thread_wakeup`**）；
       - 若观察到 `1`：竞争输家绝不调用 `IOLockAlloc()`，而是调用 `sheng_di_wait_while_eq(&gLockState, 1u)` 安全等待终态 `2` 或 `3` 发布。
   - **无锁降级态（`gLockState == 3`）下的单次 `boot_apply` 仲裁、唤醒与发布序**：当 `ensureLock()` 返回 `nullptr` 时，`boot_apply` 通过独立三态原子门 `gLocklessApplyState`（`0 = 未开始`，`1 = 写入中`，`2 = 已发布`）执行 `__atomic_compare_exchange_n(&gLocklessApplyState, &zero, 1u, false, __ATOMIC_ACQ_REL, __ATOMIC_ACQUIRE)`：若未赢得 `0 -> 1`（并发重复调用 `boot_apply`），调用 `sheng_di_wait_while_eq(&gLocklessApplyState, 1u)` 等待终态 `2u` 发布后直接返回 `-EALREADY`（绝不并发写字段或二次递增 `gGeneration`）；唯一赢得 `0 -> 1` 的 `boot_apply` 线程依次写入只读降级快照（`gBootApplyDone = 1`, `gSupported = 0`, `gFaulted = 1`, `gBootApplied = -1`, `gBootSource = resolved_source`, `gReaderErr = reader_err`, `gApplyErr = ENOMEM`, `gGeneration = 1`），随后以 **`__atomic_store_n(&gInitialized, 1, __ATOMIC_RELEASE)` 完成快照发布**，再执行 `__atomic_store_n(&gLocklessApplyState, 2u, __ATOMIC_RELEASE)` **并调用 `thread_wakeup((event_t)&gLocklessApplyState)`**，返回 `-ENOMEM`。
   - **整数与诊断读取同步（预初始化常量快照严格遵循 §4.2.1 唯一语法并带末尾 `\n`）**：`sheng_dynamic_island_get_boot_applied(void)` 与 `sheng_dynamic_island_copy_diag(char *out, size_t cap)` 调用 `ensureLock()`，且 `copy_diag` 全路径统一通过 `ShengDynamicIslandPolicy.h` 的 `sheng_di_format_diag_text` 序列化：
     - 返回非空锁（`gLockState == 2`）时：在持有 `gDynamicIslandLock` 下读取一致快照（若 `gInitialized == 0`，`get_boot_applied()` 返回 `-1`，`copy_diag()` 通过 `sheng_di_format_diag_text` 输出下述规范预初始化串）；
     - 返回 `nullptr`（`gLockState == 3`）时：先执行 `int init = __atomic_load_n(&gInitialized, __ATOMIC_ACQUIRE)`——**若 `init == 0`（`boot_apply` 尚未运行或仍处于 `gLocklessApplyState == 1` 发布窗口内），getter 严禁读取任何可变降级全局字段，`get_boot_applied()` 立即返回 `-1`，`copy_diag()` 立即输出严格符合 §4.2.1 语法且带末尾换行符 `\n` 的规范未初始化串：`initialized=0 supported=0 faulted=0 boot_applied=-1 source=uninitialized reader_err=0 apply_err=0 orig_subtype=absent orig_occluded=absent reg_subtype=unknown reg_occluded=unknown reg_err=0 gen=0\n`**（直通用户态状态解析器稳定判定为 `KH_UNINITIALIZED`，绝不触发 `KH_DIAG_INVALID`）；仅当 `init == 1` 时，因唯一赢家写完的所有降级字段已建立 happens-before 且永不再变，getter 无竞态读取该不可变降级快照。
   - **诊断实时注册表查询失败区分**：`sheng_dynamic_island_copy_diag` 在 `product == nullptr`（`fromPath` 失败）或符号未创建时，置 `reg_err = ENODEV` 并输出 **`reg_subtype=unknown reg_occluded=unknown`**，严格区分「注册表节点查询失败（`unknown` + `reg_err != 0`）」与「节点存在且属性已确认移除（`absent` + `reg_err == 0`）」。
3. **`sheng_dynamic_island_boot_apply` 全路径确定性出口发布表（每个首次执行出口均递增 `gen`）**：

| 执行路径 | `gInitialized` | `gSupported` | `gFaulted` | `gBootApplied` | `gBootSource` | `gApplyErr` | `gGeneration` | 常驻持有对象数 | 函数返回值 |
| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |
| 重复调用（锁内 `gBootApplyDone == 1` 或无锁 `gLocklessApplyState != 0`） | 保持原值 | 保持原值 | 保持原值 | 保持原值 | 保持原值 | 保持原值 | **不变** | 保持 `0` 或 `4` | `-EALREADY` |
| `IOLockAlloc()` 失败（`gLockState=3` + `gInitialized=1` Release 发布） | `1` | `0` | `1` | `-1` | `resolved_source` | `ENOMEM` | **`+1` (`1`)** | **`0`** | `-ENOMEM` |
| 临时 `OSSymbol::withCString` 失败 | `1` | `0` | `1` | `-1` | `resolved_source` | `ENOMEM` | **`+1` (`1`)** | **`0`** | `-ENOMEM` |
| `fromPath("/product")` 返回空 | `1` | `0` | `1` | `-1` | `resolved_source` | `ENODEV` | **`+1` (`1`)** | **`0`** | `-ENODEV` |
| Donor 缺原始 4B `OSData`（原样透传） | `1` | `0` | `0` | `-1` | `"unsupported"` | `ENOTSUP` | **`+1` (`1`)** | **`0`** | `-ENOTSUP` |
| `target == 1`（初始 ON 零冗余写入） | `1` | `1` | `0` | **`1`** | `resolved_source` | `0` | **`+1` (`1`)** | **`4`** | `0` |
| `target == 0`（OFF 双属性移除并核验为空） | `1` | `1` | `0` | **`0`** | `resolved_source` | `0` | **`+1` (`1`)** | **`4`** | `0` |
| `target == 0` 移除核验未空，回滚恢复两属性并核验成功 | `1` | `1` | **`1`** | `-1` | `resolved_source` | **`EIO`** | **`+1` (`1`)** | **`4`** | `-EIO` |
| `target == 0` 移除核验未空，回滚恢复自身亦核验失败 | `1` | `1` | **`1`** | `-1` | `resolved_source` | **`EFAULT`** | **`+1` (`1`)** | **`4`** | `-EFAULT` |

4. **全有或全无（All-or-Nothing）对象所有权转移与主机显式析构钩子**：
   - `boot_apply` 在验证阶段先将 `OSSymbol::withCString` 产物存入局部变量 `localSymSub` / `localSymOcc`：若任一符号创建失败、`/product` 查找返回空或 donor 缺少任一 4 字节 `OSData`（即全部 `gSupported == 0` 分支），**在函数返回前将已创建的局部符号全部 `release()` 归零，绝不转入静态全局变量**；仅当确认 `gSupported == 1` 时，才一次性将 `localSymSub`、`localSymOcc` 及 `retain()` 后的 `gOrigSubtypeData`、`gOrigOccludedData` 共 **`4` 个对象**原子移交静态全局持有！这严格保证了常驻对象基线在任何时刻**只能是精确的 `0`（未支持/失败出口）或 `4`（支持态出口）**，绝无 `1` 或 `2` 个半初始化残留。
   - 在 `#ifdef SHENG_DI_HOST_TEST` 下提供显式清理函数 `sheng_di_controller_reset_for_test(void)`（完整释放持有的 `OSObject` 与 `gDynamicIslandLock`，并将 `gLockState`、`gLocklessApplyState`、`gInitialized`、`gBootApplyDone` 等全部静态状态归零）：主机测试在每次操作后断言 `live_osobjects == (supported ? 4 : 0)`，并在调用 `sheng_di_controller_reset_for_test()` 后强制断言 **`live_osobjects == 0`、`live_iolocks == 0`、`live_iocounts == 0`**。

#### 4.2.4 `BootWatchdogPolicy.c` 调用点门控、静态 `arm64e` 隐藏弱回退桩与三归档溯源

1. **`BootWatchdogPolicy.c` 双重同构宏门控（确保四棵树 8 遍主机测试 100% 编译通过）**：
   由于 `UniXNU-sheng/scripts/check-boot-watchdog-policy.py` 从 `static const char policy` 开始切片源文件（丢弃顶部声明），并在不定义 `KERNEL` 的条件下编译常规遍与 `-DXNU_TARGET_OS_OSX=1` 遍，且 `sheng_boot_watchdog_policy` 原有 `#ifdef KERNEL` 在 `proc_t p = process;` 之前已闭合（第 `151–156` 行），**顶部定义与函数体内调用点必须包裹完全相同的三级宏**：

```c
int sheng_boot_watchdog_policy(void *process, uint64_t scratch) {
#ifdef KERNEL
 extern void sheng_wait_display_ready(uint32_t timeout_ms) __attribute__((weak_import));
 if (&sheng_wait_display_ready) sheng_wait_display_ready(3000u);
#endif
 proc_t p=process;
#if defined(KERNEL) && defined(XNU_TARGET_OS_OSX) && XNU_TARGET_OS_OSX
 sheng_boot_dynamic_island_sync();
#endif
```

2. **适配 XNU `-arch arm64e -Wl,-pie -Wl,-static` 静态链接的隐藏弱回退桩（`__attribute__((weak, visibility("hidden")))`）**：
   XNU 内核以 `-arch arm64e -Wl,-pie -Wl,-static` 静态链接（见 `X/makedefs/MakeInc.def:1037–1041`），未解析的 `weak_import` 指针认证引用会导致静态链接器直接报错（`UniXNU/scripts/build-sheng-source-storage.py:31–53` 与 `build-fileset-release-reference.py:151–166` 已记录该机制）。因此本设计不依赖未定义 `weak_import` 归零，而是沿用项目成熟的**同签名隐藏弱回退定义**（经 Xcode `clang -arch arm64e -mkernel -Wl,-pie -Wl,-static` 实测验证）：
   - 在 `BootWatchdogPolicy.c` 的 `#if defined(KERNEL) && defined(XNU_TARGET_OS_OSX) && XNU_TARGET_OS_OSX` 块内定义：
     `__attribute__((weak, visibility("hidden"))) int sheng_dynamic_island_boot_apply(int s, int e, int r) { (void)s; (void)e; (void)r; return -ENOTSUP; }`
   - 在 `BootDiagExport.c` 中定义（`SHENG_DI_CONTROLLER_ABSENT = -2`）：
     - `__attribute__((weak, visibility("hidden"))) int sheng_dynamic_island_get_boot_applied(void) { return SHENG_DI_CONTROLLER_ABSENT; }`（`unixnu_dynamic_island` handler 检测到返回值 `== SHENG_DI_CONTROLLER_ABSENT` 时立即返回 `ENOTSUP`）；
     - `__attribute__((weak, visibility("hidden"))) size_t sheng_dynamic_island_copy_diag(char *out, size_t cap) { (void)out; (void)cap; return 0; }`（`unixnu_dynamic_island_diag` handler 检测到返回长度 `== 0` 时立即返回 `ENOTSUP`）。
   - **双重链接效果**：① 生产 macOS 构建通过 `-Wl,-force_load` 链入 `libNativeLegacyDisplay.late.a(ShengDynamicIsland.o)` 时，其 3 个**强外部定义**自动覆盖隐藏弱桩（`llvm-nm -m kernel.macho` 显示 `(__TEXT_EXEC,__text) external`、`llvm-nm -gU` 显示 `S`）；② 在故意省略 `ShengDynamicIsland.o` 的 macOS 静态内核链接测试（§6.3.2 ⑤）中，链接器零错误绑定至隐藏弱桩（`llvm-nm -m` 显示 `non-external (was a private external)`），`sheng_boot_watchdog_policy` 返回值保持不变且两个 `sysctl` 精确返回 `ENOTSUP`。
3. **编译证据落盘与三处归档哈希登记**：
   - `UniXNU-sheng/scripts/build-gop-legacy-display-27.py` 默认 `compile_cpp`（第 `324–342` 行）剥离了 `-MJ` 且不写出逐源文件日志；在编译 `ShengDynamicIsland.cpp` 时显式在 `OUT` 目录落盘 **`ShengDynamicIsland.command.json` 与 `ShengDynamicIsland.log`**（对齐 `build-sheng-source-storage.py:286–297`），并将 3 个新增头/源文件加入 `sources` SHA-256 清单；
   - `UniXNU-sheng/scripts/build-boot-progress.py` 与 `UniXNU/scripts/build-sheng-source-storage.py:309` 同步记录 `ShengDynamicIslandPolicy.h` 与 `ShengDynamicIslandBootReader.h` 的 SHA-256。

---

### 4.3 用户态两阶段正交状态机、半关闭帧协议与未知结果分类

#### 4.3.1 两阶段正交事实求值 + 零矛盾 15 态展示表

状态引擎严格按**「第一阶段：独立采集四组正交事实并由唯一公式计算 `pending_reboot` -> 第二阶段：按序映射主展示摘要 `state_summary`（同时在 JSON/CLI 中完整保留全部正交事实标志）」**运行，从结构上杜绝行间覆盖公式导致的自相矛盾：

1. **第一阶段：四组正交事实完备穷举定义（零漏分类分支）**
   - **① 内核健康度 `kernel_health`**：
     - `KH_OLD_KERNEL`：`kern.unixnu_dynamic_island` 返回 `ENOENT` 或 `ENOTSUP`（JSON `"boot_applied": null, "raw_sysctl": null`，wire 协议编码 `-1`）。
     - `KH_DIAG_INVALID`：
       - 整数 `sysctl` 返回除 `ENOENT`/`ENOTSUP` 外的任何错误（如 `EPERM`、`EIO`、`ENOMEM` 或返回字节数异常）；**或**
       - 整数 `sysctl` 成功返回，但 `kern.unixnu_dynamic_island_diag` 失败（`ENOENT`/`ENOTSUP`/`EPERM`/`EIO`/缓冲错误）、未以 `\n` 结尾或字段解析不完整、`int_sysctl` 不属于 `{-1, 0, 1}`、`diag.boot_applied != int_sysctl`，或存在语义自相矛盾（如 `diag.initialized == 0` 却伴随 `supported != 0`、`faulted != 0`、`boot_applied != -1`、`source != "uninitialized"`、`reader_err != 0`、`apply_err != 0`、`orig_subtype != "absent"`、`orig_occluded != "absent"` 或 `gen != 0`）。
     - `KH_UNINITIALIZED`：两 `sysctl` 均成功且严格匹配规范预初始化快照（`int_sysctl == -1 && diag.initialized == 0 && diag.supported == 0 && diag.faulted == 0 && diag.boot_applied == -1 && strcmp(diag.source, "uninitialized") == 0 && diag.reader_err == 0 && diag.apply_err == 0 && strcmp(diag.orig_subtype, "absent") == 0 && strcmp(diag.orig_occluded, "absent") == 0 && diag.gen == 0`；主机测试显式将内核预初始化输出喂入用户态解析器做端到端回归断言）。
     - `KH_UNSUPPORTED_DONOR`：两 `sysctl` 均成功且一致满足 `initialized == 1 && supported == 0 && faulted == 0 && source == "unsupported" && boot_applied == -1`。
     - `KH_FAULT`：两 `sysctl` 均成功解析且 `initialized == 1`，其他一切非就绪态（`faulted == 1 || apply_err != 0 || supported == 0 || (boot_applied != 0 && boot_applied != 1)`）。
     - **`KH_READY`（`kernel_ready == true` 的精确充要定义）**：`int_sysctl` 为 `0` 或 `1`、`diag` 解析完整、`diag.boot_applied == int_sysctl`、`initialized == 1`、`supported == 1`、`faulted == 0` 且 `apply_err == 0`。
   - **② 实时 IORegistry 核验 `reg_status`（区分属性表拉取失败与确认属性移除）**：
     - 通过 `IORegistryEntryFromPath(kIOMainPortDefault, "IODeviceTree:/product")` 获取节点后，调用 **`IORegistryEntryCreateCFProperties(product, &propsDict, kCFAllocatorDefault, kNilOptions)`**（`<IOKit/IOKitLib.h>:1161–1175`，配对 `CFRelease(propsDict)` 与 `IOObjectRelease(product)`）：
     - `REG_LOOKUP_ERR`：`product == MACH_PORT_NULL`、`IORegistryEntryCreateCFProperties` 返回非 `KERN_SUCCESS`、`propsDict == NULL`、`diag.reg_err != 0`，或两目标键存在非 4 字节 `CFData` 的异常类型（绝不把单独 `CreateCFProperty` 失败返回 `NULL` 误判为属性已移除）；
     - `REG_MISMATCH`：`KH_READY` 且 `propsDict` 获取成功，但字典中两键的存在性/4 字节值与 `boot_applied` 不一致；
     - `REG_OK`：`propsDict` 获取成功且与 `boot_applied` 完全一致（非 `KH_READY` 时仅原样报告实测字典成员）。
   - **③ 持久化状态 `persisted_status` 与祖先信任标志 `ancestor_trusted`**（逐跳校验 `/private` -> `var` -> `db` -> `unixnu` -> `dynamic-island` -> `state`；所有可中断系统调用 `open`/`openat`/`fstat`/`fstatat`/`lstat`/`read`/`write`/`fsync`/`flock`/`connect`/`poll` 遇 `errno == EINTR` 均自动有界重试，而 `close()` 遵循 XNU/POSIX 语义绝不在 `EINTR` 上重调以防误关复用 FD）：
     - `PS_UNTRUSTED_ANCESTOR`（`ancestor_trusted = false`）：系统必需基目录 `/private`、`/private/var` 或 `/private/var/db` 缺失（`ENOENT`），或任一已存在的祖先目录为符号链接（`ELOOP`/`ENOTDIR`）、非目录、非 `0:0`、含 `0022` 写位，**或 `dynamic-island/state` 路径被一个目录（`S_ISDIR`）占据**（因 XNU `vfs_subr.c:8385–8392, 8697–8705` 禁止常规文件 `renameat` 覆盖目录及普通 `unlinkat` 删除目录，故与不可信祖先一并归入拒绝自动覆写的 `EUNTRUSTED_PATH` 类）-> `desired_next_boot = 1`；
     - `PS_UNREADABLE`（携带显式布尔标志 **`ancestor_trusted = false | true`**、`unreadable_scope = "ancestor" | "leaf"` 与原始 `unreadable_errno`）：覆盖除结构性违规、`ENOENT`、`PS_CORRUPT_LEAF` 与合法 `0`/`1` 之外的**一切文件系统探查与读取错误（含 `EACCES`、`EPERM`、`EIO` 及 `bsd/vfs/vfs_syscalls.c:4991–4994` 的 `EMFILE`、`ENFILE`、`ENOMEM` 等任意残余 `errno`）**——① 若错误发生在尚未正验完所有已存在祖先目录的 `0:0` 信任链之前，标记 **`ancestor_trusted = false`**（`unreadable_scope = "ancestor"`，**写路径一律禁止任何自动修复或目录变更**）；② 仅当全部已存在祖先均已正验为 `0:0` 安全目录而错误仅发生在非目录叶子 `state` 的打开/元数据/读取阶段时，才标记 **`ancestor_trusted = true`**（`unreadable_scope = "leaf"`）-> 两种情形下均设 `desired_next_boot = null`；
     - `PS_CORRUPT_LEAF`（`ancestor_trusted = true`）：全部已存在祖先目录均正验通过 `0:0` 信任校验，且 `state` 叶子存在但为非目录非常规节点（FIFO/socket/symlink/device）、非 `0:0`、含 `0022` 写位、超 `16 B` 或内容不匹配 6 种规范序列 -> `desired_next_boot = 1`（可由 `root` 守护进程以常规临时文件 `renameat` 原子替换或 `unlinkat(..., 0)` 修复）；
     - `PS_DEFAULT`（`ancestor_trusted = true`）：`/private`、`/private/var`、`/private/var/db` 全部存在且正验可信，而可选子级 `"unixnu"` / `"dynamic-island"` / `"state"` 返回 `ENOENT` -> `desired_next_boot = 1`；
     - `PS_ON` / `PS_OFF`（`ancestor_trusted = true`）：全链正验可信且常规文件 `state` 解析为 `1` / `0` -> `desired_next_boot = 1` / `0`。
   - **④ 覆盖标志与全局唯一 `pending_reboot` 公式（适用于全部状态行，零例外覆写）**：
     - `boot_arg_override = (kernel_health == KH_READY) && (strcmp(diag.source, "boot_arg") == 0)`；
     - **`pending_reboot = (kernel_health == KH_READY && reg_status == REG_OK && !boot_arg_override && persisted_status != PS_UNREADABLE && desired_next_boot != boot_applied) ? 1 : 0`**。

2. **直接基于第一阶段正交事实的写操作准入矩阵与全局唯一错误优先级序（守护进程、`root` CLI 与 GUI 完全共用）**

   当多个拒绝条件同时成立时（例如 `KH_UNSUPPORTED_DONOR + PS_CORRUPT_LEAF + TOGGLE`），所有入口严格按以下 **6 级全序优先级**返回首个命中的错误码与 CLI 退出码，彻底消除多重拒绝下的外部观测歧义：
   - **优先级 1（路径结构失信）**：`persisted_status == PS_UNTRUSTED_ANCESTOR` -> 全部动词统一返回 **`EUNTRUSTED_PATH`（CLI 退出码 `1`）**；
   - **优先级 2（祖先信任未确立的探查失败，禁止自动修复）**：`persisted_status == PS_UNREADABLE && !ancestor_trusted` -> 全部动词统一拒绝自动修复，其中 `EACCES`/`EPERM` 返回 **`EUNTRUSTED_PATH`（退出码 `1`）**，其余（`EMFILE`/`ENFILE`/`ENOMEM`/`EIO` 等）返回 **`EIO_PRECOMMIT`（退出码 `1`）**；
   - **优先级 3（内核支持度门禁，先于叶子状态歧义求值）**：
     - 对 `SET` 与 `TOGGLE`：`kernel_health` 属于 `{KH_OLD_KERNEL, KH_UNSUPPORTED_DONOR}` 返回 **`UNSUPPORTED_KERNEL`（退出码 `3`）**；属于 `{KH_DIAG_INVALID, KH_UNINITIALIZED, KH_FAULT}` 返回 **`EINTERNAL`（退出码 `1`）**；
     - 对 `STAGE`：`kernel_health == KH_UNSUPPORTED_DONOR` 返回 **`UNSUPPORTED_KERNEL`（退出码 `3`）**；属于 `{KH_DIAG_INVALID, KH_UNINITIALIZED, KH_FAULT}` 返回 **`EINTERNAL`（退出码 `1`）**；
     - 对 `RESET`：不受 `kernel_health` 限制，跳过本级；
   - **优先级 4（`TOGGLE` 叶子状态明确性门禁）**：对 `TOGGLE <0|1>`，若 `persisted_status` 属于 `{PS_CORRUPT_LEAF, PS_UNREADABLE}`（此时优先级 1–3 已通过，例如第 10 行 `KH_READY + REG_LOOKUP_ERR + PS_CORRUPT_LEAF`）-> 返回 **`EAMBIGUOUS_STATE`（退出码 `1`）**；
   - **优先级 5（`TOGGLE` 锁内 CAS 期望值门禁）**：对 `TOGGLE <0|1>`，锁内重读 `desired_next_boot != <0|1>` -> 返回 **`EBUSY_CONFLICT`（退出码 `4`）**；
   - **优先级 6（提交执行期门禁）**：第 6 步提交前复核 `/dev/console` 失配返回 **`EPERM_NOT_CONSOLE`（退出码 `1`）**；`EISDIR` 返回 **`EUNTRUSTED_PATH`（退出码 `1`）**；其余提交前 I/O 失败返回 **`EIO_PRECOMMIT`（退出码 `1`）**。

| 操作动词 | 允许执行的精确第一阶段充要条件 | 按 6 级全序优先级决定的拒绝错误码 -> CLI 退出码 |
| --- | --- | --- |
| **`SET 0\|1`** | `ancestor_trusted == true`（即非 `PS_UNTRUSTED_ANCESTOR` 且非祖先级 `PS_UNREADABLE`）**且** `kernel_health == KH_READY` | P1 `EUNTRUSTED_PATH`(`1`) -> P2 `EUNTRUSTED_PATH`/`EIO_PRECOMMIT`(`1`) -> P3 `UNSUPPORTED_KERNEL`(`3`)/`EINTERNAL`(`1`) -> P6 |
| **`TOGGLE <0\|1>`** | `ancestor_trusted == true`、`persisted_status` 属于 **`{PS_DEFAULT, PS_ON, PS_OFF}`**、`kernel_health == KH_READY` **且**锁内重读 `desired_next_boot == <0\|1>` | P1 `EUNTRUSTED_PATH`(`1`) -> P2 `EUNTRUSTED_PATH`/`EIO_PRECOMMIT`(`1`) -> P3 `UNSUPPORTED_KERNEL`(`3`)/`EINTERNAL`(`1`) -> P4 **`EAMBIGUOUS_STATE`(`1`)** -> P5 **`EBUSY_CONFLICT`(`4`)** -> P6 |
| **`STAGE 0\|1`** | `ancestor_trusted == true` **且** `kernel_health` 属于 `{KH_OLD_KERNEL, KH_READY}` | P1 `EUNTRUSTED_PATH`(`1`) -> P2 `EUNTRUSTED_PATH`/`EIO_PRECOMMIT`(`1`) -> P3 `UNSUPPORTED_KERNEL`(`3`)/`EINTERNAL`(`1`) -> P6 |
| **`RESET`** | `ancestor_trusted == true`（不限 `kernel_health`；`state` 已不存在 `ENOENT` 时幂等返回 `V1 OK persisted=default ... dir_sync=ok`） | P1 `EUNTRUSTED_PATH`(`1`) -> P2 `EUNTRUSTED_PATH`/`EIO_PRECOMMIT`(`1`) -> P6 `EPERM_NOT_CONSOLE`/`EUNTRUSTED_PATH`/`EIO_PRECOMMIT`(`1`) |

3. **第二阶段：完备 15 态 `state_summary` 优先级映射表（15 行 = 15 个唯一状态名，操作准入均引用上表）**

| 优先级 | `state_summary` | 命中条件（按序取首个命中） | `pending_reboot` | 操作准入（由第一阶段矩阵唯一决定） | `--status` 退出码 |
| --- | --- | --- | --- | --- | --- |
| 1 | `untrusted_state_hierarchy` | `persisted_status == PS_UNTRUSTED_ANCESTOR` | 按唯一公式计算 | **全部拒绝**（`EUNTRUSTED_PATH`，退出码 `1`） | `1` |
| 2 | `unsupported_kernel_unconfigured` | `KH_OLD_KERNEL` 且 `PS_DEFAULT` | `0` | 仅 `STAGE`、`RESET`（`SET`/`TOGGLE` 报 `UNSUPPORTED_KERNEL` `3`） | `0` |
| 3 | `unsupported_kernel_staged_on` | `KH_OLD_KERNEL` 且 `PS_ON` | `0` | 仅 `STAGE`、`RESET` | `0` |
| 4 | `unsupported_kernel_staged_off` | `KH_OLD_KERNEL` 且 `PS_OFF` | `0` | 仅 `STAGE`、`RESET` | `0` |
| 5 | `unsupported_kernel_bad_state` | `KH_OLD_KERNEL` 且（`PS_CORRUPT_LEAF` 或 `PS_UNREADABLE`） | `0` | **`!ancestor_trusted` 时按 P2 全部拒绝**；`ancestor_trusted`（可信祖先下叶子损坏/不可读）时仅允许 `STAGE`、`RESET`（`SET`/`TOGGLE` 按 P3 报 `UNSUPPORTED_KERNEL` `3`） | `1` |
| 6 | `kernel_diag_invalid` | `KH_DIAG_INVALID` | `0` | **`!ancestor_trusted` 按 P2 全部拒绝**；`ancestor_trusted` 时仅 `RESET`（其余按 P3 报 `EINTERNAL` `1`） | `1` |
| 7 | `kernel_uninitialized` | `KH_UNINITIALIZED` | `0` | **`!ancestor_trusted` 按 P2 全部拒绝**；`ancestor_trusted` 时仅 `RESET`（GUI 不提示升级 0.0.5） | `1` |
| 8 | `unsupported_donor` | `KH_UNSUPPORTED_DONOR` | `0` | **`!ancestor_trusted` 按 P2 全部拒绝**；`ancestor_trusted` 时仅 `RESET`（其余按 P3 报 `UNSUPPORTED_KERNEL` `3`；GUI 说明设备树无孔径属性） | `0` |
| 9 | `kernel_fault` | `KH_FAULT` | `0` | **`!ancestor_trusted` 按 P2 全部拒绝**；`ancestor_trusted` 时仅 `RESET`（其余按 P3 报 `EINTERNAL` `1`；GUI 提示内核应用错误） | `1` |
| 10 | `registry_error_or_mismatch` | `KH_READY` 且 `reg_status != REG_OK` | `0` | **`!ancestor_trusted` 按 P2 全部拒绝（`EUNTRUSTED_PATH`/`EIO_PRECOMMIT` `1`）**；`ancestor_trusted` 时允许 `SET`、`STAGE`、`RESET`，而 `TOGGLE` 仅在 `{PS_DEFAULT,PS_ON,PS_OFF}` 下允许（`PS_CORRUPT_LEAF`/叶子 `PS_UNREADABLE` 按 P4 报 `EAMBIGUOUS_STATE` `1`） | `1` |
| 11 | `boot_arg_override_on` | `KH_READY`、`REG_OK`、`boot_arg_override` 且 `boot_applied == 1` | **`0`** | 同第 10 行（按第一阶段 6 级全序表唯一决定：`!ancestor_trusted` 按 P2 全部拒绝；叶子损坏/不可读按 P4 拒 `TOGGLE`） | `persisted` 异常为 `1`，否则 `0` |
| 12 | `boot_arg_override_off` | `KH_READY`、`REG_OK`、`boot_arg_override` 且 `boot_applied == 0` | **`0`** | 同第 10 行（按第一阶段 6 级全序表唯一决定） | `persisted` 异常为 `1`，否则 `0` |
| 13 | `state_corrupt_or_unreadable` | `KH_READY`、`REG_OK`、`!boot_arg_override` 且（`PS_CORRUPT_LEAF` 或 `PS_UNREADABLE`） | `PS_UNREADABLE` 为 `0`；`PS_CORRUPT_LEAF` 为 `boot_applied != 1` | **`!ancestor_trusted`（祖先级 `PS_UNREADABLE`）按 P2 全部拒绝（`EUNTRUSTED_PATH`/`EIO_PRECOMMIT` `1`）**；`ancestor_trusted`（`PS_CORRUPT_LEAF` 或叶子级 `PS_UNREADABLE`）允许 `SET`、`STAGE`、`RESET` 修复，按 P4 拒绝 `TOGGLE`（`EAMBIGUOUS_STATE` `1`） | `1` |
| 14 | `active_synced` | `KH_READY`、`REG_OK`、`!boot_arg_override`、合法 `persisted` 且 `desired_next_boot == boot_applied` | **`0`** | 允许 `SET`、`TOGGLE <0\|1>`、`STAGE`、`RESET` | `0` |
| 15 | `pending_reboot_change` | `KH_READY`、`REG_OK`、`!boot_arg_override`、合法 `persisted` 且 `desired_next_boot != boot_applied` | **`1`** | 允许 `SET`、`TOGGLE <0\|1>`、`STAGE`、`RESET` | `0` |

#### 4.3.2 `SOCK_STREAM` 写半关闭（`SHUT_WR`）帧协议、守护进程鉴权与 8 步持久化提交序列

1. **确定性流式帧边界与读写容量分离**：
   - 请求最大长度 **`SHENG_DI_REQ_MAX = 64` 字节**；响应最大长度 **`SHENG_DI_RESP_MAX = 256` 字节**（遍历全部 72 种合法 `V1 OK ...` 组合的精确字节长度为 **`72–81` 字节**，`256` 字节上限留有充足余量）。
   - **客户端 `SO_NOSIGPIPE` 强制防护与写半关闭定界**：**所有 C 客户端（`DynamicIslandCore.c`）与 Swift 客户端（`SharedClient.swift`）在创建 `AF_UNIX` `SOCK_STREAM` 套接字后、执行任何 `connect()` 或 `write()` 之前，必须显式设置并校验 `int one = 1; setsockopt(fd, SOL_SOCKET, SO_NOSIGPIPE, &one, sizeof(one)) == 0`**（CLI `main()` 同步置 `signal(SIGPIPE, SIG_IGN)`，Swift GUI 库严守逐套接字 `SO_NOSIGPIPE = 1` 以保证服务端断开时写操作平顺返回 `EPIPE` 而绝不触发信号 `13` 杀死 CLI 或 GUI 进程；`setsockopt` 失败则立即关闭 FD 并以提交前错误 `EIO_PRECOMMIT` 退出码 `1` 终止）。随后客户端逐级 `O_NOFOLLOW` 核验 `/private/.../sock` 为 `0:0` 且 `control.sock` 为 `0660 root:admin` `S_ISSOCK`，非阻塞 `connect()`（`2,000 ms` `SO_ERROR`）并验证服务端 `LOCAL_PEERCRED` `cr_uid == 0 && cr_version == XUCRED_VERSION`，循环写满单行请求（含末尾 `'\n'`）后**立即调用 `shutdown(fd, SHUT_WR)`**。
   - **服务端读至 `EOF` 校验与 `SIGPIPE` 防护**：守护进程启动即设置 `signal(SIGPIPE, SIG_IGN)`，调用 `launch_activate_socket("Listeners", &fds, &cnt)` 拷贝监听 FD 后 `free(fds)`；每个 `accept()` 连接置 `FD_CLOEXEC | O_NONBLOCK | SO_NOSIGPIPE`（确保对已断开客户端回写响应仅返回 `EPIPE` 而绝不杀死守护进程）；在 `2,000 ms` 内读入 `65` 字节缓冲直至 `EOF`（`read() == 0`），要求 `1 <= total <= 64`、**唯一 `'\n'` 位于末字节 `buf[total - 1] == '\n'`**、无 `'\0'` 或 `'\r'`，否则在任何变更前返回 `V1 ERR EPROTO\n`。
   - **服务端对端凭据与 `<membership.h>` 规范鉴权契约**：
     - 对已连接客户端调用 `getsockopt(client_fd, SOL_LOCAL, LOCAL_PEERCRED, &cred, &cred_len)`，强制要求 `rc == 0 && cred_len == sizeof(struct xucred) && cred.cr_version == XUCRED_VERSION`（否则返回 `V1 ERR EPERM\n`）；
     - 若 `cred.cr_uid != 0`：
       1. 依次调用 `mbr_uid_to_uuid(cred.cr_uid, user_uuid)`、`mbr_gid_to_uuid(80, admin_uuid)`、`mbr_check_membership(user_uuid, admin_uuid, &is_admin)`：**严格区分目录服务 API 调用失败（任一返回码 `!= 0` -> 记录 `os_log_error` 并返回 `V1 ERR EINTERNAL\n`，退出码 `1`）与非 `admin` 成员（`rc == 0 && is_admin == 0` -> 返回 `V1 ERR EPERM\n`，退出码 `1`）**；
       2. 校验 `lstat("/dev/console", &cst) == 0 && S_ISCHR(cst.st_mode) && cst.st_uid == cred.cr_uid`（否则返回 `V1 ERR EPERM_NOT_CONSOLE\n`，退出码 `1`），**并在下方第 2 步获锁后快速预检、以及第 6 步 `fsync(tmp_fd)` 完成后即将执行原子提交 `renameat`/`unlinkat` 的前一刻再次作最终权威复核**。
2. **规范化 8 步持久化写提交序列（守护进程与 `root` 直写共用）**：
   - **第 1 步（锁获取与完整 inode 身份核验）**：逐跳 `open`/`openat(O_RDONLY | O_DIRECTORY | O_NOFOLLOW | O_NONBLOCK)` + `fstat` 验证 `/private` -> `var` -> `db` -> `unixnu` -> `dynamic-island` 均为 `0:0` 且无 `0022`（结构失信返回 `EUNTRUSTED_PATH`；`EMFILE`/`ENOMEM`/`EIO` 等无法建立祖先信任的探查错误按优先级 2 返回 `EIO_PRECOMMIT`）；`fstatat(di_fd, "lock", &pre_st, AT_SYMLINK_NOFOLLOW)` 后不带 `O_CREAT` 打开 `lock_fd` 并获取 `flock(lock_fd, LOCK_EX)`，获锁后同时核验 `fstat(lock_fd, &held_st)` 与 `fstatat(di_fd, "lock", &cur_st, AT_SYMLINK_NOFOLLOW)` 满足 `S_ISREG(held_st.st_mode)`、`0:0`、`(held_st.st_mode & 0077) == 0`、**`held_st.st_nlink == 1`** 且 **`held_st.st_dev == cur_st.st_dev && held_st.st_ino == cur_st.st_ino`**（否则返回 `ENOTINSTALLED`；安装/升级时若该锁文件已合法存在则原地保留既有 inode 不重建）。
   - **第 2 步（锁内快速预检与目录叶子防卫）**：对非 `root` 请求做一次快速 `/dev/console` 预检以省去已切换会话下的无谓写盘；清理 `di_fd` 下崩溃遗留的 `.state.tmp.*` 常规文件；权威重读 `kernel_health` 与 `state`（若 `fstatat(di_fd, "state", ...)` 为 `S_ISDIR` 目录，立即返回 `EUNTRUSTED_PATH`）。
   - **第 3 步（6 级全序准入与锁内 CAS 比较）**：严格按 §4.3.1 的 6 级全序优先级检查动词资格；对 `TOGGLE <expected>` 在优先级 1–3 通过后依次验证 `persisted_status` 属于 `{PS_DEFAULT, PS_ON, PS_OFF}`（否则返回 `EAMBIGUOUS_STATE`）及 `desired_next_boot == expected`（否则返回 `EBUSY_CONFLICT`）。
   - **第 4 步（独占随机临时文件创建与 `tmp_fd` 单次所有权跟踪）**：对 `SET`/`TOGGLE`/`STAGE`，初始化 `int tmp_fd = -1;`，用 16 字节 `arc4random_buf` 生成 `.state.tmp.<32hex>`，以 `openat(di_fd, tmp_name, O_WRONLY | O_CREAT | O_EXCL | O_NOFOLLOW, 0600)` 打开（`EEXIST` 最多重试 8 次），检查 `fchown(tmp_fd, 0, 0) == 0` 与 `fchmod(tmp_fd, 0644) == 0`（目录缺失 `0005` 时同步修复 `fchmod(di_fd, 0755)`）。
   - **第 5 步（完整写盘、文件级同步与单次 `close` 立即置 `-1` 契约）**：循环 `write(tmp_fd, payload, 2)` 写满 `"0\n"` 或 `"1\n"`，检查 `fsync(tmp_fd) == 0`，随后执行 **`int fd_to_close = tmp_fd; tmp_fd = -1; int close_rc = close(fd_to_close);` 并检查 `close_rc == 0`**——因 XNU `bsd/kern/kern_descrip.c:1818–1830` 在返回底层关闭错误前已释放描述符表项，**发起 `close` 的同一刻必须无条件先将 `tmp_fd` 置为 `-1`**；第 4–5 步统一错误清理出口**仅在 `tmp_fd >= 0`（尚未发起过 `close`）时才执行一次 `{ int fd = tmp_fd; tmp_fd = -1; (void)close(fd); }`**，随后 `unlinkat(di_fd, tmp_name, 0)` 并返回 `EIO_PRECOMMIT`，彻底杜绝 `close()` 失败后的二次 `close` 误关复用 FD。
   - **第 6 步（提交前最终控制台归属复核与唯一原子命名空间提交点）**：**在 `fsync(tmp_fd)` 落盘等待结束、即将改变命名空间的前一刻，若 `cred.cr_uid != 0`，必须再次执行 `lstat("/dev/console", &cst) == 0 && S_ISCHR(cst.st_mode) && cst.st_uid == cred.cr_uid` 最终复核（彻底封闭第 4–5 步 `fsync` 阻塞期间 FUS 切换活跃控制台用户的陈旧授权窗口）——若失配，立即对 `SET`/`TOGGLE`/`STAGE` 执行 `unlinkat(di_fd, tmp_name, 0)` 丢弃未提交临时文件，不做任何提交并返回 `V1 ERR EPERM_NOT_CONSOLE\n`**；复核通过后，`SET`/`TOGGLE`/`STAGE` 调用 `renameat(di_fd, tmp_name, di_fd, "state")`（失败则清理 `tmp_name`，`EISDIR` 报 `EUNTRUSTED_PATH`、其余报 `EIO_PRECOMMIT`）；`RESET` 调用 `unlinkat(di_fd, "state", 0)`（`ENOENT` 视为幂等成功跳过第 7 步直接报 `dir_sync=ok`；`EISDIR` 报 `EUNTRUSTED_PATH`；其余失败报 `EIO_PRECOMMIT`）。
   - **第 7 步（目录级持久化同步分类）**：第 6 步变更成功后调用 `fsync(di_fd)`——返回 `0` 记 `dir_sync=ok`；返回非 `0` 时因新状态已在命名空间生效，记录 `os_log_error` 并标记 **`dir_sync=warn`**。
   - **第 8 步（锁释放与响应回写）**：在锁内汇总最新 `(persisted, desired, boot_applied, pending_reboot)`，关闭 `lock_fd` 与目录 FD，向客户端循环写满 `V1 OK persisted=<0|1|default> desired=<0|1> boot_applied=<0|1|-1> pending_reboot=<0|1> dir_sync=<ok|warn>\n`（忽略 `EPIPE`）并 `close(client_fd)`。
3. **未完整发送（确定未提交）与已发出请求丢失响应（`OUTCOME_UNKNOWN`，退出码 `5`）的精确分界**：
   - 因服务端严格要求读满以 `'\n'` 结尾的单帧并见到 `EOF` 后才开始解析与执行：若客户端在 `connect()`、`LOCAL_PEERCRED` 校验阶段失败，**或在 `write()` 循环尚未写完完整请求字节（`bytes_written < req_len`，末尾 `'\n'` 未送入内核套接字缓冲）前即收到 `EPIPE`/`ECONNRESET`/超时**，服务端必定因帧不完整以 `EPROTO` 拒绝而绝不可能提交，客户端将其确定性归类为**提交前传输失败**（`EDAEMON_UNAVAILABLE` / `EIO_PRECOMMIT`，CLI 退出码 `1`）；
   - 一旦完整请求行（`bytes_written == req_len`，含末尾 `'\n'`）已写入套接字，此后无论 `shutdown(fd, SHUT_WR)` 返回 `ENOTCONN`/`EPIPE` 还是在 `5,000 ms` 响应读取截止时间内遇到超时、`EOF` 或连接重置（后台守护进程可能已读到 `...\n` + `EOF` 并正阻塞在 `flock(F_WAIT)` 或 `fsync` 上即将提交），客户端仅读取当前快照供参考，统一归类为 **`OUTCOME_UNKNOWN`（CLI 退出码 `5`）**，明确提示后台写入可能仍在排队完成、绝不自动重发翻转，亦不将超时瞬间的旧状态谎报为失败。

---

### 4.4 用户交互层：独立嵌套菜单栏 `.app`、多用户 FUS 兼容与确定性偏好对账

#### 4.4.1 嵌套 Helper `.app` Bundle 与跨用户会话（FUS）兼容（`M5` + `m2`）

1. **移除 `LSMultipleInstancesProhibited` 支持多用户快速切换（FUS）**：
   - `LSMultipleInstancesProhibited = true` 会阻止不同登录用户会话同时打开该应用（`LSConstants.h:53` `kLSMultipleSessionsNotSupportedErr = -10829`）。因此外层 `/Applications/Dynamic Island.app/Contents/Info.plist` **不设置 `LSMultipleInstancesProhibited`**，依靠 LaunchServices 默认的「每个 Aqua 用户会话单实例激活并回调 `applicationShouldHandleReopen`」机制，使同一用户不产生重复设置窗口，同时允许用户 A 与用户 B 在多用户会话中各自独立打开设置面板。
2. **独立嵌套 Helper Bundle 提供原生 `LSUIElement` 身份**：
   - 将菜单栏代理封装为拥有独立 `Info.plist` 与独立 `CFBundleIdentifier` 的嵌套应用包：
     `/Applications/Dynamic Island.app/Contents/Helpers/DynamicIslandMenuBar.app`
   - 其 `Contents/Info.plist`（源码 `scripts/dynamic-island/gui/MenuBarInfo.plist`）声明 `CFBundleIdentifier = "org.unixnu.dynamic-island.menubar"`、`CFBundleExecutable = "DynamicIslandMenuBar"`、**`LSUIElement = true`**（进程诞生起即为系统级 `.accessory` 身份，零程序坞图标闪现，同时在代码内检查 `NSApp.setActivationPolicy(.accessory) == true`）；
   - **由内而外显式签名（不使用已弃用的 `codesign --deep` 写入签名）**：`build.sh` 先对内层 `DynamicIslandMenuBar.app` 执行 `codesign --force --sign -` 并 `--verify --strict`，再对外层 `Dynamic Island.app` 执行 `codesign --force --sign -`，最后以 `codesign --verify --deep --strict` 校验完整嵌套签名链。

#### 4.4.2 显式校验的 `CFPreferences` 同步与正向 Helper 就绪回执协议

由于 `NSDistributedNotificationCenter` 在应用非活跃时会被挂起且通知可被丢弃（`NSDistributedNotificationCenter.h:64,129`），`NSUserDefaults` 跨进程落盘存在异步延迟（`NSUserDefaults.h:187`），且 `launchctl(1):269–276` 声明 `launchctl print` 文本格式非稳定 API（`state = running` 也不证明辅助进程已赢得 `menubar.lock` 并创建了状态栏图标），菜单栏显隐采用**校验返回值的 `CFPreferences` 读写 + `menubar.lock`/`menubar.ready` 正向就绪握手**作为权威对账机制：

1. **严格区分 `CFPreferences` 读取、写入与双端同步失败闭环策略（`CFPreferences.h:44–55,67–82`）**：
   - **读取（显式定义设置窗口与独立 `DynamicIslandMenuBar` 各自的读侧 `CFPreferencesAppSynchronize` 失败行为）**：先调用 `let syncOK = CFPreferencesAppSynchronize("org.unixnu.dynamic-island.ui" as CFString)`：
     - **若 `syncOK == false`（`cfprefsd` 同步失败）**：记录 `os_log_error`，严禁将同步失败当作未配置默认值 `true`——① 在外层设置应用中，展示非阻塞告警提示并**跳过启动期自动 `bootstrap`/`bootout` 自愈变更**（直接按当前 `menubar.lock`+`menubar.ready` 实测运行态呈现复选框）；② **在受 `launchd` 托管独立启动的 `DynamicIslandMenuBar` 中，采取 fail-closed 干净退出策略：尝试非阻塞获取 `menubar.lock`（获锁则顺带 `unlinkat` 清理陈旧 `menubar.ready` 并释放锁），不创建 `NSStatusItem` 图标，并以退出码 `0` 退出（`exit(0)` 满足 `KeepAlive = { SuccessfulExit = false }` 的正常成功退出条件，既杜绝在用户先前已关闭菜单栏时因 `cfprefsd` 异常误造图标，又避免非零退出引发 `launchd` 10 秒节流重拉循环；待下次登录、用户在设置窗口切换或显式 `kickstart` 时重新评估）**；
     - **仅当 `syncOK == true` 时**：调用 **`CFPreferencesCopyAppValue("ShowInMenuBar" as CFString, "org.unixnu.dynamic-island.ui" as CFString)`**（返回 `nil` 或非 `CFBoolean` 类型时默认 `true`，并配对释放非空拷贝引用）；
   - **写入**：调用 **`CFPreferencesSetAppValue("ShowInMenuBar" as CFString, kCFBooleanTrue/False, "org.unixnu.dynamic-island.ui" as CFString)`**，随后**强制检查 `CFPreferencesAppSynchronize("org.unixnu.dynamic-island.ui" as CFString)` 返回的 `Boolean` 值**——若返回 `false`，立即回退复选框 UI 并弹窗报错，绝不继续调用 `launchctl`。
2. **零 `KeepAlive` 重拉的维护屏障（`_exit(0)` + 运行期对账门禁）、正向就绪回执与陈旧 `menubar.ready` 清理**：
   - **维护期与非规范路径零重拉门禁（避免非零退出码触发 `SuccessfulExit=false` 重拉）**：
     - 实证 `26C5035r` `launchd`（`0x10001ea7c`、`0x100045670` 及 `launchd.plist(5):299–303`）对 `KeepAlive = { SuccessfulExit = false }` 的服务会在**任何非零退出码（含 `75`）**下触发重拉，仅在退出码 **`0`** 时保持静默直至后续显式 `bootstrap` 或 `kickstart`！
     - 因此内层 `MenuBarAgentMain.swift` 与外层 `SettingsAppMain.swift` 在 `main()` 入口第一时间（创建任何 UI 或读写 `CFPreferences` 之前）检查 `isMaintenanceOrNonCanonical()`（即 `lstat("/private/var/db/unixnu/dynamic-island/.maintenance")` 不为 `ENOENT` **或** `Bundle.main.bundlePath` 不等于规范路径 `/Applications/Dynamic Island.app[...]`）：命中时**统一调用 `_exit(0)` 干净静默退出**（零 `KeepAlive` 重拉风暴、零偏好或目录触碰，维护结束后由部署脚本显式执行 `kickstart`/`bootstrap` 重新激活）；
     - **已运行设置窗口的运行期维护拦截**：对在维护开始前已打开的设置应用进程，在每次执行菜单栏对账（启动自愈、`applicationDidBecomeActive`、用户点击菜单栏复选框）及发起状态变更前均先复核 `isMaintenanceOrNonCanonical()`——若处于维护期，**立即中止一切 `launchctl`/`CFPreferences` 调用**并展示只读提示「系统正在更新/维护组件，请稍候重试」。
   - `DynamicIslandMenuBar.app` 通过上述检查后，在 `~/Library/Application Support/org.unixnu.dynamic-island/`（`0700` 目录，`O_NOFOLLOW`）中：
     ① 按上方规则在 `syncOK == true` 下读取 `ShowInMenuBar`（若为 `false`，先尝试非阻塞独占锁 `flock(lock_fd, LOCK_EX | LOCK_NB)`，获锁成功时顺带 `unlinkat` 清理可能残留的陈旧 `menubar.ready` 后解锁 `exit(0)`）；
     ② 在 `menubar.lock`（`0600`，`O_NOFOLLOW`）上获取非阻塞独占锁 `flock(lock_fd, LOCK_EX | LOCK_NB)`（若 `EWOULDBLOCK` 则输家立即 `exit(0)`），**获锁成功后第一时间先执行 `unlinkat(dir_fd, "menubar.ready", 0)`（忽略 `ENOENT`）清除前任进程异常崩溃/`SIGKILL` 遗留的陈旧就绪文件**；
     ③ 在主线程完成 `NSStatusItem` 创建并挂载至系统菜单栏后，**才将当前 `"pid=<pid>\n"` 通过临时文件 `renameat` 原子写入 `menubar.ready`（`0600`）**；收到 `SIGTERM` 退出前先在持有独占锁下 `unlinkat` 移除 `menubar.ready`、移除 `NSStatusItem`，再释放 `menubar.lock` `exit(0)`。
   - **开启对账（含 Finder 首次启动且非维护期、读侧 `syncOK == true`、`ShowInMenuBar == true` 自愈）**：
     - 设置应用先确认非维护期，再非阻塞尝试获取 `menubar.lock` 独占锁 `flock(LOCK_EX | LOCK_NB)`：**若获锁成功（证明当前无任何存活持锁代理），立即在持锁状态下 `unlinkat` 清理任何异常遗留的陈旧 `menubar.ready` 并立刻释放锁**；若返回 `EWOULDBLOCK`，则读取 `menubar.ready` 中 PID 并以 `proc_pidpath` 核验其匹配 `DynamicIslandMenuBar`；
     - 若未就绪：查询服务加载态（`rc == 113` 未加载则执行 `launchctl bootstrap gui/<uid> /Library/LaunchAgents/org.unixnu.dynamic-island-menubar.plist`，已加载则执行 `launchctl kickstart gui/<uid>/org.unixnu.dynamic-island-menubar`；若旧实例正处于退出过渡期则以 `50 ms` 间隔等待锁释放最多 `2.0 s` 后再拉起），随后轮询最多 `3.0 s` **直至同时确认 `menubar.lock` 已被占用（`EWOULDBLOCK`）且 `menubar.ready` 记录的存活 PID `proc_pidpath` 匹配 `DynamicIslandMenuBar`** 方才确认开启成功（超时未就绪则向用户明确报错）。
   - **关闭对账（区分 `bootout` 返回 `0` 与 `query_loaded` 返回 `113`，并在独占锁下清理陈旧 `menubar.ready`）**：
     - 确认非维护期且 `CFPreferencesAppSynchronize` 写入 `false` 成功后，若 `query_loaded` 显示服务已加载（`0`），执行 `/bin/launchctl bootout gui/<uid>/org.unixnu.dynamic-island-menubar`（接受成功返回码 **`0`** 或并发已退出的 `113`+匹配文本），随后轮询最多 `3.0 s` **通过独立的 `query_loaded`（`launchctl print`）确认服务缺席返回 `113` 且可在 `menubar.lock` 上成功取得非阻塞独占锁 `flock(LOCK_EX | LOCK_NB)`**；在持有该验证独占锁期间，若磁盘上仍残留前次 `SIGKILL` 遗留的陈旧 `menubar.ready` 则立即 `unlinkat` 清除并校验 `ENOENT`，最后释放并关闭 `menubar.lock`，主设置窗口自身全程保持打开。

#### 4.4.3 `kAEShowRestartDialog` 异步呈现验证与完备回执参数错误分类

对 `26C5035r` `loginwindow`（`0x100097078 -> 0x100089698 -> 0x10009c178 _dispatch_async -> 0x10009c1e0 _showAlert`）的追踪证实：`loginwindow` 在异步派发重启确认弹窗后立即从 AppleEvent handler（`0x100097804`）返回 `0`（不等待用户点击确认或倒计时结束），且正常成功回执中 `AE.framework`（`0x18e5730b0–0x18e5730f0`）**不会写入 `keyErrorNumber` (`'errn'`) 参数**。因此客户端后台发送 `AESendMessage(&event, &reply, kAEWaitReply, 120 /* 2.0s */)` 并以 `AEGetParamPtr(&reply, keyErrorNumber, typeSInt32, &actualType, &handlerErr, sizeof(handlerErr), &actualSize)` 提取可选错误码（配对 `AEDisposeDesc`）后严格二分处理：

- **确认已接收（仅限以下两种结果）**：`AESendMessage == noErr (0)`，且 `AEGetParamPtr` 返回 **`errAEDescNotFound (-1701)`（可选 `'errn'` 参数缺省，代表 handler 返回 `0`）**，或返回 **`noErr (0)` 且 `actualSize == sizeof(SInt32) && handlerErr == 0`**；
- **回退手动重启指引（其余一切结果）**：凡 `AESendMessage != noErr`（含 `-1743`、`-1744`、`-600`、`errAETimeout = -1712`），或 `AEGetParamPtr` 解出非零 `handlerErr` / 异常字节长度，**或 `AEGetParamPtr` 返回除 `-1701` 外的任何提取/转型错误（显式涵盖 `MacErrors.h:675–678` 的 `errAECoercionFail = -1700`、`errAECorruptData = -1702`、`errAEWrongDataType = -1703` 等畸形回执）**，一律切回主线程展示配置已保存确认与手动 Apple 菜单重启指引（实际弹窗可见性在 `V4` 目视验证）。

---

### 4.5 `umask 077 -> 022` 权限契约、完备交换对账回滚与带维护屏障的无竞态卸载

1. **`umask 077` 建锁后立即恢复子 Shell `umask 022` 与全产物显式属主/权限核验契约**：
   - 反汇编 `26C5035r` `/usr/bin/lockf`（`0x100000ae4`）证实其内部以 `_open(..., O_CREAT, 0666)` 创建锁文件且不改 `umask`，同时 `/bin/bash -s` 子进程会继承外层进程掩码（XNU `kern_descrip.c:898,2857`；若子 shell 保持 `077`，未带显式 `-m` 的拷贝/建目录会退化为 `0700`/`0600` 导致普通用户无法执行 CLI 或打开 `.app`）。
   - 因此 `deploy-to-tablet.sh` 严格采用**两段式掩码与显式权限强制**：
     ① 在 `root` 入口先设 `umask 077`，校验 `/private/var/db/.sheng-dynamic-island-deploy.lock` 非符号链接（已存在时须为 `0:0 0600` 常规文件），执行 `exec /usr/bin/lockf -k -t 30 "$DEPLOY_LOCK" /bin/bash -s -- ...`；
     ② **进入加锁 `/bin/bash -s` 子 shell 的第一条动作立即复核 `$DEPLOY_LOCK` 为常规文件、`0:0` 且权限精确为 `0600`，第二条动作立即执行 `umask 022` 恢复标准系统安装掩码**；
     ③ 所有私有暂存与备份目录（`ROOT_BIN_STAGE`、`ROOT_PLIST_STAGE`、`APP_STAGE_DIR`、`BK`、`UNINST_STAGE`）均显式通过 `mktemp -d` + `chown 0:0` + `chmod 0700`（或 `install -d -o root -g wheel -m 0700`）创建并校验 `0:0:700`；
     ④ **全产物显式属主与八进制模式强制及安装后逐项 `stat` 复核表**（对齐 `scripts/lid-lock/deploy-to-tablet.sh:473–492`）：
       - 系统目录（`/private/var/db/unixnu`、`.../dynamic-island`、`.../dynamic-island/sock`、`/private/var/ngpu`、`/private/var/ngpu/bin`）：`install -d -o root -g wheel -m 0755` -> 复核 `0:0 0755` 及非 root 用户 `test -x /private/var/ngpu/bin`；
       - 持久锁文件（`$DEPLOY_LOCK` 与 `dynamic-island/lock`）：复核 `0:0 0600`；
       - CLI 与守护进程（`/private/var/ngpu/bin/sheng-dynamic-island`、`sheng-dynamic-islandd`）：`install -o root -g wheel -m 0755` -> 复核 `0:0 0755`；
       - `LaunchDaemon` 与 `LaunchAgent` `plist`：`install -o root -g wheel -m 0644` -> 复核 `0:0 0644`；
       - `/Applications/Dynamic Island.app` 整包（在 `APP_STAGE_DIR` 内完成递归规整并通过 `codesign --verify --deep --strict`，原子交换后再复核）：整棵目录树无符号链接、全部属主为 `0:0`（`root:wheel`），外层 `.app` 与嵌套 `Contents/Helpers/DynamicIslandMenuBar.app` 的**全部目录及两个 Mach-O 可执行文件（`DynamicIsland`、`DynamicIslandMenuBar`）精确为 `0755`**，全部非可执行资源文件（两份 `Info.plist`、`AppIcon.icns`、两份 `_CodeSignature/CodeResources`）**精确为 `0644`**。
   - **区分 `launchctl bootout` 返回码与 `query_loaded` 缺席查询（`26C5035r` `launchctl` `0x100002194–0x100002d60` 实证）**：
     - `query_loaded <target>`（调用 `/bin/launchctl print <target>`）：`0` 为已加载；`113` 且输出含 `"Could not find service"` 为服务未加载；`112` 且输出含 `"Could not find domain for"` 为 GUI 域不存在；其余返回 `2`（不确定态中止）；
     - `bootout_and_confirm_absent <target>`（安装静默、回滚卸载与 `--uninstall` 共用）：先调 `query_loaded`，若已为 `113`/`112` 则直接确认缺席；若为 `0`，执行 `/bin/launchctl bootout <target>`——**成功卸载时 `bootout` 自身返回 `0`（并发刚退出时可返回带匹配文本的 `113`/`112`，其余非零码均视为错误）**，随后必须通过**独立的后续 `query_loaded <target>` 轮询（最多 `3.0 s`）确认返回 `113`（或 `gui/<uid>` 域 `112`）**。
2. **变更前全状态初始化、三态服务变更对账（`0`/`1`/`2`）、全程维护屏障与单次恢复流水线**：
   - **第 0 步（首处磁盘/服务变更前显式初始化全部回滚簿记与基线采样标志）**：在挂载 `trap rollback EXIT` 及执行任何目录/服务操作之前，一次性显式初始化 **`BASELINE_CAPTURED=0`**（严格区分「阶段 ② 尚未完成原始基线采样」与「阶段 ② 已完成且确认 `HAD_APLIST==0`」）、`COMMITTED=0; restore_ok=1; HAD_APP=0; APP_STATE=untouched; HAD_CLI=0; HAD_DAEMON=0; HAD_DPLIST=0; HAD_APLIST=0; MUTATED_CLI=0; MUTATED_DAEMON=0; MUTATED_DPLIST=0; MUTATED_APLIST=0`，并将守护进程及各活跃 `<uid>` 的服务变更状态初始化为三态跟踪变量（`0 = not_attempted`，`1 = confirmed`，`2 = attempted_uncertain`）：`DAEMON_QUIESCE_STATE=0; NEW_DAEMON_BOOT_STATE=0; WAS_DAEMON_LOADED=0` 及关联表 **`BASELINE_ENUM_UID[<uid>]=0`**、`WAS_AGENT_LOADED[<uid>]=0; AGENT_QUIESCE_STATE[<uid>]=0; NEW_AGENT_BOOT_STATE[<uid>]=0`。
   - **完整正向安装步骤**：
     ① 按上述权限表创建/复核目录与 `dynamic-island/lock`（既有合法锁原地保留 inode），写入 `0:0 0644` 维护哨兵 `/private/var/db/unixnu/dynamic-island/.maintenance`（**该哨兵一直保留至阶段 ⑤ 所有 `bootstrap` 全部成功之后，或在回滚确认完全成功后才移除**）；
     ② **先完成基线采样与备份并置 `BASELINE_CAPTURED=1`，再发起任何 `bootout`**：完整探测记录 `HAD_*`、`WAS_DAEMON_LOADED`，枚举当前全部活跃 `gui/<uid>` 域逐一置 **`BASELINE_ENUM_UID[<uid>]=1`** 与 **`WAS_AGENT_LOADED[<uid>]=0|1`**，将既有 CLI、daemon 与两份 `plist` 备份至 `0700` `BK`，**在确认上述基线全部落账后置 `BASELINE_CAPTURED=1`**；随后**在旧 `.app` 仍存在于磁盘时**：若 `WAS_DAEMON_LOADED==1`，先置 `DAEMON_QUIESCE_STATE=2` 再调用 `bootout_and_confirm_absent` 确认 `113` 后升为 `1`；对每个 `WAS_AGENT_LOADED[<uid>]==1` 的基线会话，先逐 UID 置 `AGENT_QUIESCE_STATE[<uid>]=2` 再调用 `bootout_and_confirm_absent` 确认 `113`/`112` 后升为 `1`；最后调用 `"${ROOT_BIN_STAGE}/sheng-dynamic-island" --internal-quiesce-procs "/Applications/Dynamic Island.app"` 终止全部旧 GUI 进程；
     ③ 记录暂存新包 `(new_dev, new_ino)` 与（`HAD_APP==1` 时）目标旧包 `(orig_dev, orig_ino)`，**紧接在调用辅助器前将 `APP_STATE` 从 `untouched` 切换为 `uncertain`**，再执行 `"${ROOT_BIN_STAGE}/sheng-dynamic-island" --internal-atomic-swap`：
       - 退出码 **`0`** -> `APP_STATE=swapped`：`renameatx_np` 与交换后双槽 `(st_dev, st_ino)` 核验均成功；
       - 退出码 **`10`** -> `APP_STATE=untouched`：`renameatx_np` 调用前校验失败，或 `renameatx_np` 返回 `-1` 且辅助器立即 `fstatat` 复核确认双槽 inode 均未改变（复核有变动则改退 `20`）；
       - 退出码 **`20`** -> `APP_STATE=post_swap_verify_failed`：`renameatx_np` 已执行（或错后复核发现槽位已变），但交换后校验异常；
       - 任何其他退出码/信号中断：`APP_STATE` 保持 **`uncertain`**；
     ④ 对 CLI、daemon 与两份 `plist`，**在每一项执行原子 `mv -f` 覆盖目标路径之前先将对应 `MUTATED_CLI=1` / `MUTATED_DAEMON=1` / `MUTATED_DPLIST=1` / `MUTATED_APLIST=1` 落账**（确保替换中途中断或替换后校验失败时回滚必从 `BK` 恢复或按 `HAD_*==0` 清理），并逐项复核 SHA-256、`0:0` 与 `0755`/`0644`；
     ⑤ **在 `.maintenance` 仍保持生效期间**完成服务注册，随后以 **`kickstart -k` + 就绪对账**担保激活：先置 `NEW_DAEMON_BOOT_STATE=2` 再执行 `launchctl bootstrap system` 并核验 `query_loaded == 0` 升为 `1`；对各活跃 Aqua 会话先逐 UID 置 `NEW_AGENT_BOOT_STATE[<uid>]=2` 再执行 `launchctl bootstrap gui/<uid>` 并核验 `query_loaded == 0` 升为 `1`（此时 `RunAtLoad` 触发的 `DynamicIslandMenuBar` 见 `.maintenance` 干净 `_exit(0)` 不重拉，且任何用户尝试打开新 `Dynamic Island.app` 亦立即 `_exit(0)`）；**待所有 `bootstrap` 全部确认成功后**，原子移除 `.maintenance` 哨兵，并对当前系统内全部已加载该代理的活跃 `gui/<uid>` 执行统一激活与核验例程 `reactivate_menubar_agents`——① 调用 **`/bin/launchctl kickstart -k gui/<uid>/org.unixnu.dynamic-island-menubar`**（`launchctl(1):111–124`：`-k` 强制终止仍在执行维护期 `_exit(0)` 尾声的旧实例并启动全新进程重新求值，彻底消除普通 `kickstart` 把正在退出的维护实例误判为已运行而令 `SuccessfulExit=false` 永久停摆的竞态；接受 `0` 或会话已注销 `112`+匹配文本）；② 按 §4.4.2 协议在 `3.0 s` 窗口内核验激活结果：对该用户读侧同步成功且 `ShowInMenuBar == true`（含默认 `true`）的会话，必须确认 **`menubar.lock` 已被独占持有（`EWOULDBLOCK`）且 `menubar.ready` 记录的存活 PID `proc_pidpath` 精确匹配新包 `DynamicIslandMenuBar`**（若首次受节流未就绪则重试一次 `kickstart -k` + `3.0 s` 轮询，仍未就绪判激活失败转入回滚）；对显式配置 `ShowInMenuBar == false` 或读侧 `CFPreferencesAppSynchronize` 失败（已定义的 fail-closed `exit(0)` 结果）的会话，确认 `menubar.lock` 未被占用且无残留 `menubar.ready`。全部通过后置 `COMMITTED=1` 并清理暂存与 `BK` 目录。
   - **先断新域自加载、全域 `gui/<uid>` 收敛清理、全程维持 `.maintenance` 至服务重注册完成的回滚流水线**：
     当 `COMMITTED != 1` 进入 `EXIT` 回滚时，按以下顺序线性执行（全程至多恢复一次先前服务）：
     - **回滚阶段 A0（重立 `.maintenance` -> 按 `MUTATED_APLIST` 门控新 `plist` 摘除与全域收敛卸载 -> 排空新版 GUI）**：
       1. **第一步立即确保 `/private/var/db/unixnu/dynamic-island/.maintenance`（`0:0 0644`）存在**；
       2. **按 `MUTATED_APLIST` 严格分流，杜绝在阶段 ② 采样前误卸载既有工作代理**：
          - **当 `MUTATED_APLIST == 1` 时**（阶段 ④ 已向 `/Library/LaunchAgents` 发布过新版 `plist`，存在新登录会话自动加载逃逸的可能）：先立即执行 `rm -f /Library/LaunchAgents/org.unixnu.dynamic-island-menubar.plist` 阻断后续自加载（`HAD_APLIST == 1` 时 `BK` 内原版备份保留至阶段 C 恢复），随即对系统当前**全部**候选与活跃 `gui/<uid>` 域执行最多 3 轮独立于账本的收敛式 `query_loaded` + `bootout_and_confirm_absent` 直至全域均为 `113`/`112`（遇 `query_loaded == 2` 或未收敛则置 `restore_ok=0`）；
          - **当 `MUTATED_APLIST == 0` 时**（失败发生在阶段 ④ 写入新 `plist` 之前，含阶段 ① `BASELINE_CAPTURED == 0` 早期中断及阶段 ②–③ 失败，此时绝不可能发生新版 `plist` 自加载）：**绝不触碰磁盘既有 `plist`，亦绝不执行无差别全域 `gui/<uid>` 扫除**，仅对已记录 `NEW_AGENT_BOOT_STATE[<uid>]` 为 `1`/`2` 的项做精确三态对账卸载（从而 100% 保护阶段 ① 采样前原有的已加载工作代理不被误摘除）；
       3. 对 `NEW_DAEMON_BOOT_STATE` 为 `1` 或 `2` 的守护进程以 `query_loaded` 实测对账并执行 `bootout_and_confirm_absent`（异常置 `restore_ok=0`）；
       4. 若 `/Applications/Dynamic Island.app` 存在且 `APP_STATE != untouched`，立即调用 `"${ROOT_BIN_STAGE}/sheng-dynamic-island" --internal-quiesce-procs "/Applications/Dynamic Island.app"` 排空任何已启动的新版 GUI 进程；
     - **回滚阶段 B（`uncertain` 与 `post_swap_verify_failed` 统一经双槽 inode 对账后再恢复 `.app`）**：
       1. **凡 `APP_STATE == uncertain` 或 `APP_STATE == post_swap_verify_failed`（退出码 `20`）**，统一先对 `/Applications/Dynamic Island.app` 与 `stage_rel` 执行双槽 `(st_dev, st_ino)` 实测身份对账（涵盖 `renameatx_np` 报错后槽位异常变动或交换后校验失败等全部情形）：`HAD_APP==0` 下目标 `ENOENT`+`stage_rel==(new_dev,new_ino)` 归类为 `untouched`、目标 `==(new_dev,new_ino)`+`stage_rel` `ENOENT` 归类为 `swapped`；`HAD_APP==1` 下目标 `==(orig_dev,orig_ino)`+`stage_rel==(new_dev,new_ino)` 归类为 `untouched`、目标 `==(new_dev,new_ino)`+`stage_rel==(orig_dev,orig_ino)` 归类为 `swapped`；其余任何状态一律判对账失败置 `restore_ok=0`；
       2. 对账确立后：`untouched` 保留原目标；`HAD_APP==0` 且确认为 `swapped` 时核实目标 `== (new_dev, new_ino)` 后以 `RENAME_EXCL` 移回暂存父目录；`HAD_APP==1` 且确认为 `swapped` 时**同时核实目标 `== (new_dev, new_ino)` 且 `stage_rel == (orig_dev, orig_ino)`** 后执行 `RENAME_SWAP` 换回原版 `.app`（任一不符均禁调 `RENAME_SWAP` 并置 `restore_ok=0`）；
     - **回滚阶段 C（CLI / 守护进程 / `plist` 恢复，继续保持 `.maintenance` 生效）**：对所有 `MUTATED_* == 1` 的项从 `BK` 原子恢复（`HAD_* == 0` 项确认 `rm -f`）并复核 SHA-256 与 `0755`/`0644`（任一失败置 `restore_ok=0`）；
     - **回滚阶段 D（在 `.maintenance` 保护下按基线区分恢复服务，严守原未加载会话不被误注册）**：
       - **仅当 `restore_ok == 1` 时（全程仅此一处恢复先前服务）**：
         1. **保持 `.maintenance` 生效期间完成旧服务 `bootstrap` 注册**：
            - **若 `BASELINE_CAPTURED == 0`**（阶段 ② 完成基线采样前即中断，此前零服务被卸载、零文件被替换）：不做任何 `bootstrap` 或 `bootout`，直接进入下方步骤 2 移除 `.maintenance` 并对当前 `query_loaded == 0` 的既有已加载会话执行 `reactivate_menubar_agents`（唤醒阶段 ① 短暂 `.maintenance` 窗口内若恰巧自退出过的既有代理，同时绝不注册任何原本未加载的会话）；
            - **若 `BASELINE_CAPTURED == 1`**：① 守护进程：当 `WAS_DAEMON_LOADED==1` 且（`DAEMON_QUIESCE_STATE` 为 `1`/`2` 或被 A0 卸载）时，实测 `query_loaded == 113` 则 `bootstrap` 原守护进程并确认 `0`（异常置 `restore_ok=0`）；② 菜单栏代理：当 `HAD_APLIST == 0` 时不注册任何代理（核实全部活跃 `gui/<uid>` 均为 `113`/`112`）；当 **`HAD_APLIST == 1`** 时，严格区分**已采样基线会话（`BASELINE_ENUM_UID[<uid>] == 1`）**与**阶段 ② 采样后新登录的活跃会话（`BASELINE_ENUM_UID[<uid>] == 0`）**——对 `BASELINE_ENUM_UID[<uid>] == 1` 的会话，**严格遵守捕获的 `WAS_AGENT_LOADED[<uid>]`**：仅当 **`WAS_AGENT_LOADED[<uid>] == 1`**（且 `AGENT_QUIESCE_STATE[<uid>]` 为 `1`/`2` 或 `MUTATED_APLIST == 1`）且实测 `query_loaded == 113` 时才 `bootstrap` 原代理并确认 `0`（`112` 已注销跳过，异常置 `restore_ok=0`），而对 **`WAS_AGENT_LOADED[<uid>] == 0`（升级前用户已关闭/未加载）的基线会话绝不重新 `bootstrap`（保持 `113` 未加载原状，即使阶段 ⑤ 曾临时注册并被 A0 扫除）**；对 `BASELINE_ENUM_UID[<uid>] == 0` 的升级期新登录活跃会话（原本即会从 `/Library/LaunchAgents` 自动加载原 `plist`），若实测 `query_loaded == 113` 则 `bootstrap` 恢复后的原 `plist` 并确认 `0`；
         2. **仅当上述注册全部成功（`restore_ok == 1`）后**，移除 `.maintenance` 哨兵并对当前全部实测 `query_loaded == 0` 的活跃 `gui/<uid>` 执行 `reactivate_menubar_agents`（`launchctl kickstart -k` + 启用态 `menubar.lock`/`menubar.ready` 就绪核验）：全部成功则清理暂存与 `BK`；**若激活任何一步失败，立即重建 `.maintenance`（`0:0 0644`）、调用 `--internal-quiesce-procs "/Applications/Dynamic Island.app"` 排空刚放行的 GUI 进程，并置 `restore_ok=0` 转入下方现场保留分支**；
       - **一旦 `restore_ok == 0`（任何对账、恢复或重激活失败）**：**全程保留 `.maintenance` 哨兵不移除，同时完整保留 `BK` 与可能持有原版 `.app` 的 `stage_dir` 绝不删除**，输出精确人工恢复与哨兵清理路径并以非 `0` 退出码告警。
3. **先摘除 `LaunchAgent` `plist` 阻断新会话自加载、多轮收敛 `bootout` 与全程维护屏障的卸载（`--uninstall`）**：
   - 为同时满足 XNU `proc_pidpath` 依赖磁盘路径存活（`bsd/kern/proc_info.c:1450–1518`）、大幅消除 POSIX PID 寻址 `kill(2)` 下的 PID 复用误杀风险、阻断卸载期间新登录 `gui/<uid>` 域自动加载 `/Library/LaunchAgents` 下的 `plist`（`launchctl(1):90–104`），以及封闭隔离包删除前的执行窗口，`--uninstall`（外层 `umask 077` `lockf -k`、子 shell `umask 022`、`0700` `UNINST_HELPER`）按以下 **6 步收敛顺序**执行：
     1. **写入 `.maintenance` -> 先删两份 `plist` 断绝新域自加载 -> 多轮收敛 `bootout`**：① 先创建 `0:0 0644` `/private/var/db/unixnu/dynamic-island/.maintenance`（已运行的代理若被拉起立即 `_exit(0)`，已打开的设置窗口停止一切运行期对账）；② **在枚举 `bootout` 之前先 `rm -f` 移除 `/Library/LaunchAgents/org.unixnu.dynamic-island-menubar.plist` 与 `/Library/LaunchDaemons/org.unixnu.dynamic-islandd.plist`**（彻底阻断此后新激活的 `gui/<uid>` 域从预定义目录自动加载代理！）；③ 以服务目标名（`gui/<uid>/org.unixnu.dynamic-island-menubar`，不依赖磁盘 `plist`）对全部候选/活跃 `gui/<uid>` 域执行**最多 3 轮收敛式枚举 + `bootout_and_confirm_absent` 循环**（直至一整轮重扫确认所有当前活跃 `gui/<uid>` 域全部返回 `113`/`112` 且零新加载实例），再对 `system/org.unixnu.dynamic-islandd` 执行 `bootout_and_confirm_absent` 确认 `113`，随后移除 `/private/var/ngpu/bin/sheng-dynamic-island` 与 `sheng-dynamic-islandd`；
     2. **删包前捕获身份并在每次发信号前重验三元组**：**在 `/Applications/Dynamic Island.app` 仍位于原路径且 `.maintenance` 持续生效时**，调用 `"$UNINST_HELPER" --internal-quiesce-procs "/Applications/Dynamic Island.app"`——匹配外层 `DynamicIsland` 与内层 `DynamicIslandMenuBar` 路径并记录 `(pid, pbi_start_tvsec, pbi_start_tvusec)`；**紧接在 `SIGTERM` 与 `2.0 s` 延迟 `SIGKILL` 每次 `kill(2)` 调用前**重新调用 `proc_pidinfo(PROC_PIDTBSDINFO)` + `proc_pidpath` 核验 PID 存活、双启动时间戳未变且路径仍匹配目标可执行文件（在普通 PID 寻址信号语义边界内最大限度收窄复用窗口；遇 `ESRCH` 或启动时间戳变化立即视为原进程已退不发信号），轮询确认全部退出；
     3. **原子隔离改名 + 内核级 `fchmod 0000` 剥夺双可执行位 + 终次清零删除**：校验 `CFBundleIdentifier` 后以 `renameatx_np(..., RENAME_EXCL)` 移至 `/Applications/.DynamicIsland.removing.<pid>.<hex>`，**立即以 `openat(O_RDONLY | O_NOFOLLOW)` 对隔离包内外层 `DynamicIsland` 与内层 `DynamicIslandMenuBar` 两个常规可执行文件执行 `fchmod(fd, 0000)`**（XNU `bsd/kern/kern_exec.c:7856–7867` 内核强制拒绝任何路径或文件引用书签的 `execve`），随即对该隔离路径再跑一次 `--internal-quiesce-procs` 确认 **0 个受管进程存活**，最后以 `openat(O_NOFOLLOW)` + `unlinkat` 递归彻底删除隔离包；
     4. 此时磁盘上已无任何 `.app` 或 CLI/daemon 可执行体，获取 `dynamic-island/lock` 的 `flock(LOCK_EX)` 排空残余 root 写者，用 `unlinkat` 精确删除 `.maintenance`、`sock/control.sock`、`sock`、`state`、`.state.tmp.*`、`lock` 并 `rmdir dynamic-island`；
     5. **多用户偏好与握手工件清理及显式四项 `ENOENT` 复核**：按 `dscl` 枚举全部非系统本地账号（`NFSHomeDirectory` 在 `/Users/*` 及所有非 `0` 活跃 GUI UID），以 `launchctl asuser`（活跃会话）+ `sudo -u "#<uid>" -H env -i HOME="<home>" USER="<u_name>" LOGNAME="<u_name>" PATH="/usr/bin:/bin" defaults delete org.unixnu.dynamic-island.ui` 及 `"$UNINST_HELPER" --internal-clean-user-home`（`O_NOFOLLOW`，对 `menubar.lock` 先锁后删）执行清理，并**显式逐项复核以下路径全部不存在（`ENOENT`）且 `cfprefsd` 域已清空**：
        - `~/Library/Preferences/org.unixnu.dynamic-island.ui.plist`（及 `defaults read org.unixnu.dynamic-island.ui` 返回非零缺席）；
        - `~/Library/Application Support/org.unixnu.dynamic-island/menubar.ready`；
        - `~/Library/Application Support/org.unixnu.dynamic-island/menubar.lock`；
        - `~/Library/Application Support/org.unixnu.dynamic-island/` 目录本体；
     6. **终态服务收敛核验**：再次扫描全部活跃 `gui/<uid>` 域与 `system` 域——若发现任何残余已加载项则再次执行 `bootout_and_confirm_absent` 并重扫确认全部返回 `113`/`112`（仍未收敛则以非 `0` 报错退出），调用 `"$UNINST_HELPER" --status` 输出最终内核/重启提示，在 `EXIT` 中删除 `UNINST_HELPER`（保留 `0600` `/private/var/db/.sheng-dynamic-island-deploy.lock`）。

---

## 5. 工程不变量设计层核验与实机待证边界矩阵

> **验证状态声明**：当前全部代码尚未上机运行（**Not run on hardware**）。下表区分「静态代码/属性边界上已确立的设计层不变量」与「必须通过 §6.4 实机验收方能宣称闭环的运行时行为」。

| 编号 | 工程不变量 / 红线约束 | 设计层静态保障机制 | 实机闭环验收门禁 |
| --- | --- | --- | --- |
| **I1** | **`Photos.app` HDR 不变量** | 设计层零修改 `profile.toml` 与 `FairPlayIdentity.*`，不新增任何 `product-id` 暴露路径（`U`/`M`/`S` 仅内核 kext 可见；`L` 硬编码永久排除 `Photos`/`WindowServer`/`ioreg`） | 待 **V7a / V7b** 实机浏览普通与 HDR 图像确认零崩溃 |
| **I2** | **`locationd` 定位服务不变量** | 设计层零修改 `PE_builtin_boot_args`、`FairPlayIdentity.*` 与 `ShengEthernet.cpp` | 待 **V7b**（`S+L` 树）实机确认定位命中、`kern.unixnu_dt_miss` 隔离与负对照 |
| **I3** | **多图层合成、外接屏、休眠唤醒与合盖锁屏** | 设计层零修改显示/DP/电源/合盖源码；运行期不杀 `WindowServer`、不半程改 `/product` | 待 **V8** 按受控策略前置条件与逐层计数器增量实机验证 |
| **I4** | **2x HiDPI 缩放与 `"sRGB"` 色域保留** | 设计层 OFF 仅移除 `artwork-device-subtype` 与 `partially-occluded-display`，保留暂存 ADT 的 `artwork-scale-factor = 2` 与 `artwork-display-gamut = "sRGB"` | 待 **V4 / V6** 实机核对 `ioreg` 与缩放分辨率 |
| **I5** | **启动参数 `1,000 B` / `1,024 B` 预算** | 生产外部 `kernel_args` 零字节增长（`U` `930 B`、`S` `992 B`）；`PE_builtin_boot_args` 零字节增长（`757`/`821`/`831 B`） | 待 **§6.3.2 ⑥** 构建产物 `payload.json` 字节数精确核验 |
| **I6** | **零 ESP 访问与 OTA 完整性** | 本功能内核与用户态组件全程**零挂载、零读取、零写入 `WINESP`**，零删除系统缓存 | 待 **V0 / V9** 外部独立只读审计 `ota-esp-check.py` 验证 |
| **I7** | **早期启动零驱动入口、零静态构造、零 AI 署名** | `vnode_lookupat` + 先验 `vnode_vtype == VREG` 杜绝 `spec_open`；`#if defined(KERNEL) && defined(XNU_TARGET_OS_OSX) && XNU_TARGET_OS_OSX` 门控调用点 | 待 **§6.3** 主机单测、符号段检查与三仓 CI 门禁验证 |

---

## 6. 目标仓库、工作树、精确文件清单与验证门禁计划

### 6.1 目标仓库与隔离工作树布局

1. **`UniXNU-sheng`（`UniXNU-sheng-pr-dynamic-island`，基于 `U` `82b9ecf61bb4509fd69581cc8e160cc4a2e81272`，分支 `feat/macos-dynamic-island-toggle`）**：设备内核实现、主机单测与 `porting.toml` 记录；本机 `0.0.5` 集成在 `S`（`5d7e0169a590a2a2e0c372d93ad194b24d2e4f6c`）上 cherry-pick。
2. **`UniXNU`（`UniXNU-pr-dynamic-island`，基于 `ef97191f9624513d043f72de91f778d8e3f4f3d3`，分支 `build/track-dynamic-island-headers`）**：`scripts/build-sheng-source-storage.py` 可选头文件哈希溯源登记。
3. **根工作区 `macos_on_mipad6spro`**：`scripts/dynamic-island/` 用户态组件、`.gitignore`、`scripts/pr-ci-gate.sh` 与 `scripts/wsl-ci/ci_server.py`。
4. **`UniXNU/LLM-Docs`（`LLM-Docs-pr-dynamic-island`，基于 `90f1a318c1b2115baa73c440e25f8c87bf5b1868`，分支 `docs/sheng-macos-dynamic-island-toggle`）**：完整遵循 `LLM-Docs/CONTRIBUTING.md:22–25,60–80,124–130` 闭环规范——① 进度状态与分项验证结果（构建/单测/实机）分开如实记录，标注证据类型（源码审查 / 构建单测 / 实机）；② 在 `GPU_BOOT_ARGS_REFERENCE.md` 中专门新设 `UniXNU-sheng` macOS 显示孔径控制参数小节（不混入 CPU/GPU DVFS 温控表）；③ 将本次逆向已确认的负结果（`launchctl kickstart WindowServer` SIP 拒绝、注销不重启 `WindowServer`、`DisableCenterHUD` `_IsAppleInternalBuild` 门控、`SLSSetDebugOptions` 私有 entitlement + `_os_variant_allows_internal_security_policies("com.apple.skylight")` 内部安全策略门控）一并归档防重复踩坑；④ 自测通过前保持 `Draft` 并与代码 PR 双向互链，代码 PR 合并后回填实际合并 commit SHA 完成跨仓闭环。

### 6.2 精确文件清单（总计 32 个文件：19 个新增 + 13 个修改）

#### A. `UniXNU-sheng`（共 9 个文件：4 个新增文件 + 5 个修改文件）

| 序号 | 文件路径 | 类型 | 职责与改动要点 |
| --- | --- | --- | --- |
| 1 | `package/ShengDynamicIslandPolicy.h` | **新增** | 纯权限位校验 `sheng_di_validate_perms_trust`（与对象类型解耦）、唯一 6 序列状态解析、16 字节防截断启动参数解析与 `320 B` 诊断串格式化 |
| 2 | `package/ShengDynamicIslandBootReader.h` | **新增** | 可注入 `sheng_di_vfs_ops` 的启动读取器：`vnode_lookup("/private")` + `vnode_lookupat(NOFOLLOW)` + 先验 `vnode_vtype == VREG` + `vn_rdwr`（零驱动入口、零 `scratch` 占用） |
| 3 | `package/ShengDynamicIsland.cpp` | **新增** | IOKit `/product` 控制器：四态 CAS 独占锁初始化（`0->1->2\|3`，双终态 `thread_wakeup` + `assert_wait`/复核/`clear_wait` 零丢唤醒等待）+ 无锁单赢家 `gLocklessApplyState`、9 条出口发布与 `gen` 递增、符合 §4.2.1 语法的预初始化快照、`runPropertyAction` 双属性原子操作与测试析构钩子 |
| 4 | `scripts/check-dynamic-island-host.py` | **新增** | macOS/Linux 双端 ASan+UBSan 测试：覆盖 `ELOOP`/`VLNK` 与 `VCHR`/`VBLK`/`VFIFO` 先验拒绝、9 条控制器出口、预初始化快照语法直通用户态解析器回归、常驻 `0`/`4` 基线与析构归零、**混合 `IOLockAlloc` 成败竞态 + 并发重复 `boot_apply` + 发布窗口期并发 getter 测试** |
| 5 | `package/BootWatchdogPolicy.c` | **修改** | 顶部声明、隐藏弱回退定义与 `proc_t p = process;` 后的调用点**全部包裹 `#if defined(KERNEL) && defined(XNU_TARGET_OS_OSX) && XNU_TARGET_OS_OSX`**，确保 4 棵树 8 遍主机测试零错误零新增警告 |
| 6 | `package/BootDiagExport.c` | **修改** | 导出只读 `kern.unixnu_dynamic_island`（`"I"`）与 `kern.unixnu_dynamic_island_diag`（`"A"`），配备 `__attribute__((weak, visibility("hidden")))` 隐藏弱回退桩兼容静态 `arm64e` 省略链接 |
| 7 | `scripts/build-gop-legacy-display-27.py` | **修改** | `MACOS` 下编译 `ShengDynamicIsland.o`、**显式写出 `OUT / 'ShengDynamicIsland.command.json'` 与 `OUT / 'ShengDynamicIsland.log'`**，并登记 3 个新增头/源文件至 `sources` SHA-256 清单 |
| 8 | `scripts/build-boot-progress.py` | **修改** | 在 `build-report.json` 中记录 `ShengDynamicIslandPolicy.h` 与 `ShengDynamicIslandBootReader.h` 的 SHA-256 |
| 9 | `porting.toml` | **修改** | `display.paths` 新增 `"package/ShengDynamicIsland*"`，更新 `display`/`diagnostics`/`keyboard`/`usb` 4 个 `area`，代码提交后另起 `docs(porting):` 提交填入 40 位小写 commit SHA `revision` |

#### B. `UniXNU`（共 1 个文件：0 个新增文件 + 1 个修改文件）

| 序号 | 文件路径 | 类型 | 职责与改动要点 |
| --- | --- | --- | --- |
| 1 | `scripts/build-sheng-source-storage.py` | **修改** | 第 `309` 行可选头文件哈希循环新增 `'ShengDynamicIslandPolicy.h'` 与 `'ShengDynamicIslandBootReader.h'`（带 `if diag_header:` 向后兼容守卫） |

#### C. 根工作区 `macos_on_mipad6spro`（共 18 个文件：15 个新增文件 + 3 个修改文件）

| 序号 | 文件路径 | 类型 | 职责与改动要点 |
| --- | --- | --- | --- |
| 1 | `scripts/dynamic-island/DynamicIslandCore.h` | **新增** | 两阶段正交状态结构体（15 态摘要）、分离的 `64 B` 请求 / `256 B` 响应常量、`OUTCOME_UNKNOWN`（退出码 `5`）枚举与内部维护子命令声明 |
| 2 | `scripts/dynamic-island/DynamicIslandCore.c` | **新增** | 免密直读（含 `EINTR` 有界重试与 `ancestor_trusted` 残余 `errno` 分类）、6 级全序错误优先级、**客户端显式 `SO_NOSIGPIPE=1`** + `SHUT_WR` 半关闭帧、`tmp_fd` 单次 `close` 立即置 `-1`、提交前 `/dev/console` 最终复核、双槽 `renameatx_np` 交换、**每次发信号前重验 `(pid,start_time,proc_pidpath)`** 与 `O_NOFOLLOW` 清理原语 |
| 3 | `scripts/dynamic-island/sheng-dynamic-islandd.c` | **新增** | `launch_activate_socket("Listeners", ...)` 守护进程：读至客户端 `SHUT_WR` `EOF` 严格单帧校验、完整操作准入矩阵、15 秒空闲关闭监听副本退出 |
| 4 | `scripts/dynamic-island/sheng-dynamic-island.c` | **新增** | CLI 与部署原生辅助器：`--status [--json]`、`--verify-gestalt`（`MGCopyAnswer` `CFBoolean` 类型强校验）、`--on`/`--off`/`--toggle`/`--reset`、`--stage-only` 及 `--internal-{atomic-swap,quiesce-procs,remove-bundle,clean-user-home}` |
| 5 | `scripts/dynamic-island/org.unixnu.dynamic-islandd.plist` | **新增** | `LaunchDaemon`：绑定 `/private/var/db/unixnu/dynamic-island/sock/control.sock`（`0660 root:admin`） |
| 6 | `scripts/dynamic-island/org.unixnu.dynamic-island-menubar.plist` | **新增** | `LaunchAgent`：指向 `.../Contents/Helpers/DynamicIslandMenuBar.app/Contents/MacOS/DynamicIslandMenuBar`，`Aqua` 会话，`RunAtLoad = true`，`SuccessfulExit = false` |
| 7 | `scripts/dynamic-island/gui/Info.plist` | **新增** | 外层 `Dynamic Island.app` 元数据（`CFBundleIdentifier = "org.unixnu.dynamic-island"`，**不设 `LSMultipleInstancesProhibited` 支持 FUS**，含 `NSAppleEventsUsageDescription`） |
| 8 | `scripts/dynamic-island/gui/MenuBarInfo.plist` | **新增** | 嵌套 `DynamicIslandMenuBar.app` 独立元数据（`CFBundleIdentifier = "org.unixnu.dynamic-island.menubar"`，**`LSUIElement = true`**） |
| 9 | `scripts/dynamic-island/gui/make-icon.py` | **新增** | 纯 Python 标准库生成胶囊 `.icns` 图标 |
| 10 | `scripts/dynamic-island/gui/Sources/SharedClient.swift` | **新增** | Swift 状态直读、**逐套接字校验 `SO_NOSIGPIPE=1`** 的 `SHUT_WR` 客户端、`OUTCOME_UNKNOWN` 提示模型、**读写双侧返回值均核验的 `CFPreferencesAppSynchronize`** 封装、`isMaintenanceOrNonCanonical()` 启动/运行期对账门禁及独占锁下陈旧 `menubar.ready` 清理 |
| 11 | `scripts/dynamic-island/gui/Sources/SettingsAppMain.swift` | **新增** | 外层设置窗口进程（`.regular`）：`.maintenance`/规范路径 `_exit(0)` 启动与运行期对账拦截、读侧同步降级保护、正向 `menubar.ready` 握手、`bootout` (`0`) + `query_loaded` (`113`) + 独占锁陈旧就绪清理、后台 `kAEWaitReply`（仅 `-1701`/`0` 判定接收，`-1700`/`-1703` 等走手动重启指引） |
| 12 | `scripts/dynamic-island/gui/Sources/MenuBarAgentMain.swift` | **新增** | 嵌套 `DynamicIslandMenuBar.app` 可执行体（`LSUIElement` `.accessory`）：`.maintenance`/规范路径 **`_exit(0)` 零 `KeepAlive` 重拉门禁**、读侧同步失败 **fail-closed `exit(0)` 不建图标**、`menubar.lock` 获锁先清陈旧 `menubar.ready`、待 `NSStatusItem` 创建后写新 `menubar.ready`、`SIGTERM` 持锁清理退出 |
| 13 | `scripts/dynamic-island/build.sh` | **新增** | 编译 C 二进制、外层 `Dynamic Island.app` 与嵌套 `Contents/Helpers/DynamicIslandMenuBar.app`，**先签内层再签外层**（不用 `--deep` 签名），最后 `--verify --deep --strict` 与敏感词扫描 |
| 14 | `scripts/dynamic-island/deploy-to-tablet.sh` | **新增** | 外层 `umask 077` 建 `0600` 锁后子 shell 切回 `umask 022` 并逐项复核 `0755`/`0644`、`BASELINE_CAPTURED` 基线采样门控、`uncertain`/`20` 双槽对账、**按 `MUTATED_APLIST==1` 门控回滚先删新 `plist` 与全域收敛卸载**、**严格区分 `WAS_AGENT_LOADED==0` 未加载基线与新登录会话**、维持 `.maintenance` 至注册完成后 `kickstart -k` 激活及收敛卸载 |
| 15 | `scripts/dynamic-island/check-dynamic-island-userland-host.py` | **新增** | 用户态 ASan+UBSan + Python 集成测试：覆盖预初始化串语法解析、残余 `EMFILE`/`EINTR` 与 6 级错误全序、`close` 失败零二次关闭、客户端断连零 `SIGPIPE`、`fsync` 控制台切换拦截、`OUTCOME_UNKNOWN`（退出码 `5`）、`umask 077->022`、**阶段 ② 采样前中断保留既有代理 + `WAS_AGENT_LOADED==0` 原未加载会话不误重装 + 新域自加载逃逸收敛 + `kickstart -k` 激活 + `20`/`uncertain` 对账**与无竞态卸载测试 |
| 16 | `.gitignore` | **修改** | 新增 `/scripts/dynamic-island/build/` |
| 17 | `scripts/pr-ci-gate.sh` | **修改** | `[4/6]` 新增 `elif [ "$REPO" = "UniXNU-sheng" ]` 分支运行 `$WT/scripts/check-dynamic-island-host.py` 并校验 `PASS:` |
| 18 | `scripts/wsl-ci/ci_server.py` | **修改** | `SUITES["unixnu-sheng-host"]`（更新为 `18 checks`）注册 `check-dynamic-island-host.py` |

#### D. `UniXNU/LLM-Docs`（独立文档 PR 工作树 `LLM-Docs-pr-dynamic-island`，共 4 个修改文件）

| 序号 | 文件路径 | 类型 | 职责与改动要点 |
| --- | --- | --- | --- |
| 1 | `native-metal/TODO_TRACKER.md` | **修改** | 记录 `sheng` macOS 27.3 内建屏灵动岛孔径控制进度、分项验证结果、证据分类、已证伪纯用户态/强杀 `WindowServer` 负结果及合并后 SHA 回填槽位（零长破折号） |
| 2 | `en/native-metal/TODO_TRACKER.md` | **修改** | 同步英文镜像并与代码 Draft PR 双向互链 |
| 3 | `m2v/GPU_BOOT_ARGS_REFERENCE.md` | **修改** | 新增独立小节记录 `UniXNU-sheng` macOS 内建屏孔径调试覆盖参数 `dynamic-island=0\|1` `[待合入]`（不混入 DVFS/温控小节） |
| 4 | `en/m2v/GPU_BOOT_ARGS_REFERENCE.md` | **修改** | 同步英文启动参数参考镜像 |

---

### 6.3 主机验证与本地 CI 硬门禁清单

1. **覆盖全部 4 棵树（`U`、`M`、`S`、`L`）的 8 遍 `BootWatchdogPolicy` 编译与内核主机单测**：
   - 显式在 **`U`（`UniXNU-sheng-pr-dynamic-island`）、`M`（`UniXNU-sheng`）、`S`（`sync-20261226/UniXNU-sheng`）与 `L`（或 `S+L` 合并树）全部 4 个变体**上验证 `check-boot-watchdog-policy.py`（4 棵树 × 常规/macOS 2 遍 = **全部 8 遍主机编译** `0` 错误 `0` 新增警告），并在目标树上通过 `check-dynamic-island-host.py`、`check-dt-miss-export-host.py`、`check-fairplay-diag-export-host.py`、`check-fairplay-identity-host.py`、`check-vmm-hide-policy-host.py`、`check-log-formats.py`（仅在含 `L` 的树上附加 `--require-adt` 与 `--require-kernel-matcher`）。
2. **分项可执行的真实 XNU arm64e 编译、逐文件记录、强符号与静态隐藏弱回退链接门禁**：
   - **① 逐源文件 `.command.json` 与 `.log` 零新增警告核验**：单独检查 `build-gop-legacy-display-27.py` 新增产出的 `build/native-legacy-display/ShengDynamicIsland.command.json` / `.log`（`0` 警告 `0` 错误），以及 `BootWatchdogPolicy.command.json` / `.log`（`0` 新增警告）、`BootDiagExport.command.json` / `.log`（`0` 新增警告）；
   - **② 归档级宏与标志核验**：执行 `python3 scripts/check-kernel-archive-flags.py "$TREE"` 退出码 `0`；
   - **③ 目标文件零静态构造段检查**：`/opt/homebrew/opt/llvm/bin/llvm-objdump -h "$TREE/build/native-legacy-display/ShengDynamicIsland.o"` 无 `__mod_init_func` / `__mod_term_func`；
   - **④ 生产 `kernel.macho` 三符号独立强定义检查**：以 `/opt/homebrew/opt/llvm/bin/llvm-nm` 对 `_sheng_dynamic_island_boot_apply`、`_sheng_dynamic_island_get_boot_applied`、`_sheng_dynamic_island_copy_diag` 分别执行 3 条独立检查，确认 `llvm-nm -gU` 为 `S` 且 `llvm-nm -m` 为 `(__TEXT_EXEC,__text) external`（证明强定义已覆盖隐藏弱桩）；
   - **⑤ macOS 省略控制器的 `-arch arm64e -Wl,-pie -Wl,-static` 隐藏弱回退链接测试**：在保留 `XNU_TARGET_OS_OSX=1` 与 `KERNEL=1` 的 **macOS** 静态内核链接中故意不链入 `ShengDynamicIsland.o`，验证静态链接器绑定至 `BootWatchdogPolicy.o` 与 `BootDiagExport.o` 中的 `__attribute__((weak, visibility("hidden")))` 回退桩零错误完成链接（`llvm-nm -m` 显示 `non-external (was a private external)`），且对应运行时语义保持 `sheng_boot_watchdog_policy` 返回 `0`、两 `sysctl` 返回 `ENOTSUP`（另附 iPadOS `24A446` 构建作跨系统回归检查）；
   - **⑥ 内置与外部启动参数全项零字节增长核验**：核验 4 棵树 `PE_builtin_boot_args` 实测含 NUL 字节数维持不变（`U` `757 B`、`M` `821 B`、`S` `821 B`、`L` `831 B`，均 `<= 1024 B`）；核验上游 `U` 构建 `payload.json` 外部 `kernel_args` 维持 `930 -> 930 B`（`+0 B`），本机 `S` 打包 `payload.json` 及暂存 `EFI/UniXNU/unixnu.toml` 的 **`xnu` 与 `install` 两个启动项**均维持 `992 -> 992 B`（`+0 B`）。
3. **用户态构建签名与全场景单测**：`./scripts/dynamic-island/build.sh` 与 `python3 scripts/dynamic-island/check-dynamic-island-userland-host.py` 退出码 `0`。
4. **WSL CI 同步与三仓 PR 门禁**：`bash scripts/wsl-ci/wsl-ci.sh sync-server` + 重启 `unixnu-ci.service` 并确认远端日志实际执行 `== check-dynamic-island-host.py ==`（非 `SKIP:`），随后依次通过 `porting-record.py check` 及 `UniXNU-sheng`、`UniXNU`、`LLM-Docs` 三仓 `./scripts/pr-ci-gate.sh ... --fetch` 与 `git log -p` 脱敏复核。

---

### 6.4 自包含可执行实机硬件验收序列（`V0–V10`，须经用户当次明确同意后方可执行）

> **平板安全红线**：未经用户当次明确授权，严禁向平板发送任何文件、SSH 指令或 `fastboot` 命令；严禁将槽位 `b` 设为活动槽位；严禁执行 `fastboot flash userdata`。

| 步骤 | 验收维度 | 自包含前置条件、执行步骤与预期实机证据 |
| --- | --- | --- |
| **V0** | **`0.0.4 -> 0.0.5`（`version_epoch >= 1`）真实回滚历史建立与持久审计工具暂存** | ① 先确认平板处于干净的 **`0.0.4` 已安装 OTA 基线**（`version="0.0.4"`, `version_epoch=1`，解决 `0.0.3` 历史 `unixnu.toml` 手工修改差异，确保 `/Volumes/WINESP/EFI/UniXNU/ota-version.json` 校验退出码 `0`）；② 将独立审计版 `sheng-dynamic-island` 放入**不受 `launchd` `dirs_cleaner`（清空 `/tmp`、`/var/run`、`/var/boot`）影响且不在受管卸载清单内的持久目录 `/private/var/db/unixnu-di-audit/sheng-dynamic-island`**（`0700 root:wheel`，校验签名与 SHA-256）；③ 构建 `0.0.5-private-full`（**显式带 `version_epoch=1` 满足对已装 `0.0.4` `version_epoch=1` 的纪元单调校验**），通过标准 OTA 客户端从 **`0.0.4` 正式升级至 `0.0.5`**，核验 `/Volumes/WINESP/EFI/UniXNU/ota-version.json`（`version="0.0.5"`, `version_epoch=1`, `previous_version="0.0.4"`）、`EFI/UniXNU/Payloads.prev/ota-backup.json`（`previous_version="0.0.4"`, `previous_version_file.version_epoch=1`）及 `EFI/UniXNU/ota-state.json`（`phase="complete"`，且 `tx_id`/`target_version`/`manifest_sha256`/`backup_sha256` 与 `Payloads.prev/ota-backup.json` 的内容及文件 SHA-256 精确绑定）。 |
| **V1** | **默认启动基线（安装用户态前，ON 几何与视觉正向确认）** | 无 `state` 文件启动 `0.0.5`：① `sysctl -n kern.unixnu_dynamic_island` 为 `1`；`kern.unixnu_dynamic_island_diag` 为 `initialized=1 supported=1 faulted=0 boot_applied=1 source=default reader_err=0 apply_err=0 orig_subtype=1986 orig_occluded=1 reg_subtype=1986 reg_occluded=1 reg_err=0 gen=1`；② 运行 `/private/var/db/unixnu-di-audit/sheng-dynamic-island --verify-gestalt` 确认 `kCFBooleanTrue` 与 `CFNumber`（`kCFNumberSInt32Type`）`1986`；③ **正向视觉与桌面实测**：截图并记录顶部居中黑色悬浮灵动岛胶囊存在、菜单栏项目在胶囊左右两侧自动分栏避让、逻辑分辨率 `1524×1016`（2x `3048×2032`）、ON 态菜单栏高度、光标移入胶囊区隐藏行为及胶囊交互响应。 |
| **V2** | **`umask 077 -> 022` 权限复核、重复部署、正向 `menubar.ready` 就绪与多会话 GUI 验收** | ① 连续执行两次 `deploy-to-tablet.sh --host <tablet>`（验证首次 `RENAME_EXCL` 与第二次 `RENAME_SWAP` 升级均退出码 `0`），**逐项 `stat` 复核 `/private/var/db/.sheng-dynamic-island-deploy.lock` 与 `dynamic-island/lock` 精确为 `0:0 0600`，而 CLI、daemon、外层与嵌套 `.app` 全部目录及两个 Mach-O 可执行文件精确为 `0:0 0755`、两份 `plist` 与包内资源精确为 `0:0 0644`**；② 空闲时 `org.unixnu.dynamic-islandd` 监听套接字存在且无运行 `pid`，**以普通非 root 用户直接执行 `/private/var/ngpu/bin/sheng-dynamic-island --status --json` 与启动 `Dynamic Island.app` 均无权限拒绝**，免密返回 `active_synced` 且不唤醒守护进程；③ `DynamicIslandMenuBar` 零程序坞图标（`LSUIElement = true`）；覆盖 (a) 取消勾选菜单栏确认 `bootout` (`0`) 后独立 `launchctl print` 返回 `113`、`menubar.lock` 释放、`menubar.ready`（含模拟 `SIGKILL` 遗留的陈旧文件）被独占清理、图标移除且设置窗口不关、(b) 重新勾选及 Finder 首次启动均通过 `menubar.lock` + `menubar.ready` 握手确认真实图标就绪、(c) 第二测试用户会话快速用户切换（FUS）同时打开各自设置窗口无 `-10829` 报错。 |
| **V3** | **非 root 激活写守护进程、暂存 OFF、`ON -> OFF -> ON` 往返与空闲退出** | 以普通控制台管理员（非 `sudo`）执行 `--off`（确认按需拉起 `sheng-dynamic-islandd` 写盘成功）：当前桌面无中断，`boot_applied=1, persisted=0, desired_next_boot=0, pending_reboot=1, state_summary=pending_reboot_change`；拨回 `--on` 后 `pending_reboot` 归 `0`（`active_synced`）；再次设为 `--off`，等待 16 秒确认 `Listeners` 套接字仍由 `launchd` 持有而守护进程 `pid` 已空闲退出。 |
| **V4** | **`kAEShowRestartDialog` 异步弹窗确认/取消、TCC 回退与 OFF 视觉消除测量** | ① 在 GUI 点击「请求系统重启确认…」：确认 `AESendMessage` 不阻塞等待用户点击即返回成功（仅 `errn` 缺省 `-1701` 或整数 `0` 计为接收成功），目视确认 `loginwindow` 弹出重启确认框，点「取消」验证会话保留且 `pending_reboot=1` 不变；再验证 TCC 拒绝（`-1743`）、重签 CDHash 变化或畸形回执参数（`-1700`/`-1703` 主机单测注入）时弹出手动 Apple 菜单重启指引且配置保留；② 重启进入桌面后：`kern.unixnu_dynamic_island` 为 `0`，`diag` 显示 `boot_applied=0 source=state_file reg_subtype=absent reg_occluded=absent reg_err=0 gen=1`；`ioreg` 确认两属性已移除且 `artwork-scale-factor = 2`、`artwork-display-gamut = "sRGB"`、逻辑分辨率 `1524×1016`（2x）保留；③ **OFF 视觉对比实测**：截图确认顶部黑色胶囊与居中避让死区两者均已消失、菜单栏全宽连续排布、记录 OFF 菜单栏高度（`24` 或 `30` pt）、四角截图及顶边中央光标全程可见不隐藏。 |
| **V5** | **跨重启 `CFBoolean` / `ArtworkTraits` 强类型 `MobileGestalt` 验收** | 在 OFF 启动态结合 `V4` 已确认的独立 `IORegistry` 属性缺失结果，运行 `sheng-dynamic-island --verify-gestalt`：确认 ① `MGCopyAnswer(CFSTR("HasPartiallyOccludedDisplay"), NULL)` 返回非 `NULL`、`CFBooleanGetTypeID()` 且等于 `kCFBooleanFalse`；② `MGCopyAnswer(CFSTR("oPeik/9e8lQWMszEjbPzng"), NULL)` 返回非 `NULL` `CFDictionary` 且其中 `CFSTR("ArtworkDeviceSubType")` 键为 `NULL`；记录 `/var/root/Library/Caches/com.apple.MobileGestalt/` 目录实际内容。 |
| **V6** | **重新开启（`OFF -> ON` 几何与视觉完整恢复往返）** | 执行 `--on` 并重启：确认 `boot_applied=1, pending_reboot=0, gen=1`，`/product` 恢复 `<c2070000>` 与 `<01000000>`，`--verify-gestalt` 恢复 `kCFBooleanTrue` 与 `CFNumber(1986)`；**正向视觉复核**顶部悬浮黑色灵动岛胶囊、左右分栏菜单栏避让、ON 菜单栏高度、逻辑分辨率 `1524×1016`（2x）与顶边中央光标隐藏行为均与 `V1` 一致完整恢复。 |
| **V7** | **`Photos.app` HDR 与 `locationd` 分树完备验收** | **V7a（`S` 树）**：ON 与 OFF 下 `Photos.app` 浏览普通与 HDR 照片零 `CAMetalLayerInvalid` 崩溃，`ioreg -n product -p IODeviceTree` 无 `product-id`。<br/>**V7b（`S+L` 树）**：在 ON 与 OFF 下 ① **同样完整执行 `Photos.app` 普通与 HDR 照片浏览确认零崩溃**；② 验证 `locationd` 定位成功且 `sysctl -n kern.unixnu_fairplay_diag` 中 `product_id_hits` 正向递增；③ 从非白名单测试进程对同一 `IODeviceTree:/product` 节点配对执行已知存在属性正对照（`IORegistryEntryCreateCFProperty(..., CFSTR("artwork-scale-factor"), ...)` 返回非空 `2`）与受保护属性查询（`IORegistryEntryCreateCFProperty(..., CFSTR("product-id"), ...)` 返回 `NULL`），核对操作前后 **`product_id_hits` 增量为 `0`**（同时记录 `kern.unixnu_dt_miss` 作为设备树缺省进入 fallback 前的辅助计数，不单独以 `dt_miss` 充当拒绝证明）；④ 以单独腾出 `>=19 B` 参数余量的开发镜像验证 `product-id-procs=0` 负对照（测毕恢复标准生产 `0.0.5` 镜像并保持 `0.0.4` 回滚备份链路）。 |
| **V8** | **实时 `unixnu_disp_diag` 推进、经校验 `983 B` `log=1 diag=1 build-tag=` + Linux 读取器 `kernel.rings.txt` 采集、分档 `[dpu9 layers]`、双混音器 DMA4/5 与 `sheng-lid-lock` 全矩阵** | 在 ON、OFF 及 `pending_reboot=1` 下：① **生产镜像实时遥测（`0.0.5` 默认 `dpu-layers=1`，`kernel_args` 维持 `992 B` 零变动）**：采集负载前后 `sysctl -n kern.unixnu_disp_diag`（`BootDiagExport.c:1521–1826`），验证 `[swap stats]` 中 `validated`/`flips`/`latches`/`retires` 持续正向推进、零画面凝滞且 `max_depth` 有界（注：因 `NativeLegacyDisplay.cpp` 允许已跟踪请求重验递增 `validated` 并独立修剪槽位，不以 `validated - retires` 差值充当瞬时队深；`in_flight` 为累计拒绝踢帧计数器，核对无失控暴涨）、`[direct scanout]` `mapfail == 0`、`[disp underrun]` 活跃接口 `Δi1 == 0, Δi2 == 0`、`[dpu9 ubwc]` `Δuerr == 0`，以及 **`dpu-layers=1` 下 `[dpu9 layers]` 的 `n=1` `present`/`latched` 正向递增且 `n=2,3,4` 增量为 `0`**；② **开发参数轮次分档多层与两阶段 `diag/files/kernel.rings.txt` 完整交接采集**（必须**保留 `log=1` 与各自 `aks-data-identity=1\|2`** 以满足 `BootLog.c:3485` 写盘前提，并使用内核与读取器实际识别的 6 字符 **`build-tag=<6char>`** 参数 `BootLog.c:633–638,3146–3149` / `run-sheng-unattended.sh:735–749` / `read-sheng-log.py:357–360`：基于暂存 `S` `xnu` 与 `install` 两条真实 `992 B` 参数基线 `board.toml:323`，精确移除其中实际存在的 `" bluetooth=1"` `-12 B`、`" awdl=1"` `-7 B`、`" fingerprint=1"` `-14 B` 共 `-33 B`，追加 `" diag=1"` `+7 B` 与当次唯一 `" build-tag=<6char>"` `+17 B` 如 `build-tag=s1ab23`，使 **`xnu` 与 `install` 两启动项均为精确的 `983 B` 并通过 `repack-sheng-boot.py`、`unixnu-ota.py` 与 `payload.py`/`pipeline.py` 双重长度校验**；显式记录该开发显示专测轮次期间蓝牙、AWDL 与指纹功能处于预期关闭态，分别验证 `dpu-layers=2` 与 `dpu-layers=4`，测毕立即恢复标准生产 `0.0.5` `992 B` 镜像与 `0.0.4` 备份链）：在 **`dpu-layers=2`** 受控双层负载下验证 **`Δpresent[2] > 0 && Δlatched[2] > 0`**，在 **`dpu-layers=4`** 多层负载下验证 **`n>=2` 分桶产生正向 `present`/`latched` 增量并记录实测最高层数 `max_active_n`（`2..4`）**；随后按 `macos-lab/daemon.sh:160–175` 与 `run-sheng-unattended.sh:804–825` 执行两阶段导出交接——(a) 平板 macOS 内执行 `sudo sysctl -w kern.unixnu_diag_request=1`，每 `2 s` 轮询 `kern.unixnu_diag_status`（遇负值 `-*` 立即判导出失败；达 `2` 后**强制等待 `10 s` 让 `BootLog.c:3269,3298–3300` 完成至少一轮 UFS 头块 `(diag_first, diag_bytes)` 写入与 `native_ufs_log_sync()`**，再 `/bin/sync` 重启至 `fastboot`）；(b) 经用户当次授权后从主机启动独立 Linux USB CDC ACM 日志读取器镜像并在**主机侧**运行 `python3 UniXNU-sheng/scripts/read-sheng-log.py --wait 120 --out <dir> --expected-tag <6char> [--partition <part>]`，核验 `header.txt`/`startup-checkpoint.txt` 携带匹配 `tag=<6char>`（防止标签失配清零 `diag_bytes`）且 `<dir>/<slot>/diag/files/kernel.rings.txt` 存在并含负载期 `S <us> <event> <slot> <validated depth> <fences out> <tag>` 记录：以 `<validated depth>` 采样有界回归稳态且无异常 `>100 ms` 卡死快照作为队列健康主判据；对 `<fences out>`（因 `NativeLegacyDisplay.cpp:1110–1116` / `0xfffffff00c38307c` 使用 `IOLockTryLock` 失败时留 `0` 且正值在 `255` 饱和），**必须先观测到活跃提交期 `1..254` 的非零有效采样再随 `6=retire` 推进方可作 fence 采样佐证，若全程全 `0` 或恒饱和 `255` 则如实归类为 `fence sampling inconclusive` 而绝不误判为已排空证明**；③ 外接 USB-C DP/HDMI 覆盖开机带线、热插拔、拔线与重插（含 `width > 2560` 或 `pclk > 300 MHz` 双混音器 DMA4+DMA5 模式）；④ 受控前置条件下验证单内建屏合盖锁屏唤醒及外接屏活跃合盖 `skip (external display active)` 不锁屏。 |
| **V9** | **外部只读 ESP 8 键审计、`Payloads.prev/ota-backup.json` 事务绑定核验与真实 `0.0.5 -> 0.0.4 -> 0.0.5` 闭环** | （注：读取 `/Volumes/WINESP` 属外部操作员只读审计，本功能代码不触碰 ESP；且明确区分文件摘要完整性与访问审计）① 核查 `/Volumes/WINESP/EFI/UniXNU/ota-state.json`（`ota-system/client/unixnu-ota.py:64,2891–2904,3824–3863,4009–4025,4490–4506`）处于 `phase == "complete"` 终态，核验其 `(tx_id, target_version="0.0.5", manifest_sha256, backup_sha256)` 与 **`/Volumes/WINESP/EFI/UniXNU/Payloads.prev/ota-backup.json` 的文件 SHA-256 及内部字段精确一致**，并从 `Payloads.prev/ota-backup.json` 读取确认 `previous_version == "0.0.4"` 且 `previous_version_file.version_epoch == 1`；同时核对开关切换前后执行 `python3 scripts/ota-esp-check.py --esp /Volumes/WINESP`（8 键 `ota-version.json` + `scratch-data.img`）退出码恒为 `0`（全 `OK` 零 `DIFF`）；② 先将灵动岛设为 `--off`（`persisted=0`），执行**基于 `Payloads.prev/ota-backup.json` 事务绑定的真实 OTA 回滚 `0.0.5 -> 0.0.4`**，重启进入 `0.0.4` 后验证 `--status` 报告 `unsupported_kernel_staged_off`、普通 `--on`/`--off` 返回退出码 `3`；③ 在 `0.0.4` 上实测 `sheng-dynamic-island --reset`（状态变为 `unsupported_kernel_unconfigured`），再**显式执行 `sheng-dynamic-island --off --stage-only` 重新预存 `persisted=0`**；④ 执行**标准 OTA 升级 `0.0.4 -> 0.0.5`（`version_epoch=1`）**，重启后确认 Data 卷 `state=0` 跨 OTA 完好保留且 `0.0.5` 直接以 **OFF 生效态（`boot_applied=0`）**进入桌面。 |
| **V10** | **OFF 态带维护硬屏障的无竞态多用户卸载、四路径清理核验与持久审计收尾** | 承接 `V9` 末尾的 `0.0.5` OFF 生效态（`boot_applied=0`），打开设置窗口保持运行以实测进程静默，执行 `deploy-to-tablet.sh --host <tablet> --uninstall`：① 确认 `.maintenance` 哨兵生效、`launchctl bootout` 返回 `0`（或已退 `113`）后由独立 `launchctl print` 确认全部 `gui/<uid>` 代理与 `system` 守护进程返回 `113` 缺席；② 确认在 `.app` 移除前通过 `proc_pidpath` + 每次发信号前重验 `(pid, start_time, proc_pidpath)` 准确终止全部受管 GUI 进程，且隔离包 `fchmod 0000` 双可执行位硬屏障期间无法重拉；③ 逐用户显式核验 **`~/Library/Preferences/org.unixnu.dynamic-island.ui.plist`（及 `defaults read org.unixnu.dynamic-island.ui` 缺席）、`~/Library/Application Support/org.unixnu.dynamic-island/menubar.ready`、`.../menubar.lock` 与 `.../org.unixnu.dynamic-island/` 四项全部 `ENOENT`**，6 项系统受管路径全部移除，且 `0600` `/private/var/db/.sheng-dynamic-island-deploy.lock`、`/private/var/db/unixnu/icon-cache-build`、`/private/var/ngpu/bin`（`0755`）完好保留；④ 重启平板后运行持久保留的 **`/private/var/db/unixnu-di-audit/sheng-dynamic-island --verify-gestalt`** 与 `sysctl` 确认完全恢复至 `V1` 默认 ON 状态（含视觉胶囊恢复），最后手动执行 `sudo rm -rf /private/var/db/unixnu-di-audit` 完成测试环境清理。 |
