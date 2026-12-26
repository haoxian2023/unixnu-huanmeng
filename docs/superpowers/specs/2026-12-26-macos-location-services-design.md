# `sheng`（SM8550）macOS 27.3 定位服务（Location Services / `locationd`）可用性修复设计文档

- 日期：2026-12-26
- 状态：实现已完成（待终审与上机验收；硬件现象标 `On hardware`，修复改动尚未上机均标 `Not run on hardware`）
- 适用平台：小米平板 6S Pro（`sheng`，SM8550，本机 12 GiB，macOS 27.3 `26C5035r`，默认 `NativeMetal`）
- 关联文档：[`HANDOFF.md`](../../../HANDOFF.md)、[`docs/superpowers/plans/2026-12-26-macos-location-services-plan.md`](../plans/2026-12-26-macos-location-services-plan.md)、[`docs/workflow.md`](../../workflow.md)
- 改动边界：全部改动收敛于 `UniXNU-sheng` 单仓（零 XNU 内核补丁改动、零全局 ADT/profile 变更）

---

## 1. 背景与实机现象

在 `sheng` 上运行 macOS 27.3（`26C5035r`）时，定位服务的实机表现如下（`On hardware`）：

1. **进程与权限表象正常**：`/usr/libexec/locationd` 处于运行状态（已应用 `UniXNU#366` `macos-locationd-state-deadlock.patch`，避免 `SCNetworkReachability` 与 `libsystem_trace` `os_state` 的 AB-BA 死锁）；`CLLocationManager.locationServicesEnabled == true`；客户端应用已获得位置服务授权。
2. **定位请求瞬时失败**：任意客户端调用 `startUpdatingLocation()` 时，仅观察到 `airportd` 收到被动状态读取（`[GET POWER]`、`[GET BSSID]`），随即在 **1–4 ms** 内以 `kCLErrorDomain Code=0`（`kCLErrorLocationUnknown`）返回失败。
3. **无主动扫描、无网络请求**：全程向 `airportd` 发起的 `[SCAN]` 主动扫描请求为 **0 次**，向 Apple 定位服务（`gs-loc.apple.com`）发起的出站 HTTPS 请求为 **0 次**。

---

## 2. 上游查重与下游健康度排除

### 2.1 上游与社区查重（查过，没有）

开工前按仓库规范核查了以下范围：
- 上游与本地 `UniXNU/*` 全部分支及提交历史（`git log --all -S`）；
- `CrossDarwin/*`、`rponeawa/*` 相关代码与记录；
- `gh search prs --owner UniXNU` 检索关键词 `locationd`、`CoreLocation`、`product-id`、`FairPlayIdentity`。

**结论（查过，没有）**：上游仅存在 `UniXNU#366`（`macos-locationd-state-deadlock.patch`，为 `/usr/libexec/locationd` 注入环境变量 `OS_ACTIVITY_MODE=off` 以规避死锁），**不存在**任何修复 macOS Location Services 硬件识别或 Wi-Fi 定位提供者可用性的提交或 PR。

### 2.2 下游依赖链路已实机验证健康（无需改造驱动）

在排查根因前，已在实机上独立核验了 Wi-Fi 扫描与 Apple 定位云端接口（`On hardware`）：

| 下游环节 | 实机验证结论 | 是否需要改造 |
| --- | --- | --- |
| `CoreWLAN` / `airportd` / `WifiNet.cpp` 主动扫描 | 2.7–4.8 s 内返回 30+ 个真实周边 AP，国家码 `cc=CN`，覆盖 38 个信道；具备 `com.apple.wifi.scan` 权限的 `locationd` 可拿到未脱敏的 BSSID 与 RSSI | 否（健康） |
| Apple WLOC 服务（`gs-loc.apple.com/clls/wloc`） | TLS 证书校验通过且网络可达 | 否（健康） |
| 中国区定位瓦片端点（`gspe85-cn-ssl.ls.apple.com/wifi_request_tile`） | TLS 证书校验通过且网络可达 | 否（健康） |

由此排除 Wi-Fi 驱动、扫描权限、监管域、TLS 信任链及云端可达性故障，问题完全聚焦在 `locationd` 自身的硬件判定与定位提供者使能路径。

---

## 3. 根因分析

综合实机诊断、供体 `DeviceTree.k114cap.im4p`、`/usr/libexec/locationd`（arm64e）反汇编、`libMobileGestalt.dylib` 与 XNU `IOUserClient.cpp` / `IORegistryEntry.cpp` 源码分析，定位到 1 个主根因与 2 个关联隐患。

### 3.1 主根因：缺失 `/product/product-id` 导致 `CLWifiLocationProvider` 被禁用

1. `libMobileGestalt.dylib`（`device_map.c:58`）在识别设备硬件型号时，通过 IOKit 从 `IODeviceTree:/product` 读取 20 字节属性 `"product-id"`。
2. `/usr/libexec/locationd` 的 `CLPlatformInfo::queryMacHardware()` 通过 `MGIsDeviceOfType` / `MGIsDeviceOneOfType` 查询硬件表（引用点 VA `0x10014a4ec`，表项 `[60]` 位于 VA `0x1006ccbbc`）：
   - `Mac17,11`（`K114cAP`）对应的 20 字节型号常量摘要为：
     `d7d8c529da92e037b5c4ef4d7b51765b657f1de5`
   - 该值与供体 `DeviceTree.k114cap.im4p` 以及 `UniXNU-sheng/package/FairPlayIdentity.h` 中已有的 `sheng_fp_product_id[20]` 逐字节一致。
   - 匹配成功后，`queryMacHardware()` 返回 `Hardware = 0x138`，进而确定定位提供者位掩码 **`0x02002106`**（其中 bit 1 = `0x2` 控制 Wi-Fi 定位提供者）。
3. 在当前 `sheng` 系统中，`/product` 节点不公开 `"product-id"`，导致完整失败链如下：
   - `CLPlatformInfo::queryMacHardware()` 返回 `0`（`unknown`）；
   - `getProviders()` 产出位掩码 `0x0`；
   - `+[CLWifiLocationProviderAdapter isSupported]` 检查位掩码 bit 1（`0x2`）返回 `NO`；
   - `CLLocationController` 禁用 `CLWifiLocationProvider`，后续所有定位请求在 1–4 ms 内直接以 `kCLErrorLocationUnknown`（`Code=0`）返回，从不向 `airportd` 下发 `[SCAN]`。

### 3.2 次级潜伏陷阱：`locationd` 读到 `kern.hv_vmm_present == 1`

反汇编 `/usr/libexec/locationd` 显示：
- **VA `0x100272724`**：存在分支 `if (!isMac() || isVirtualDevice())`。此前因 `product-id` 缺失导致 `isMac() == false`，`isVirtualDevice()` 的分支差异被掩盖；一旦 `product-id` 生效使 `isMac()` 变为 `true`，若 `locationd` 继续读到 `kern.hv_vmm_present == 1`（`isVirtualDevice() == true`），会落入缺失标识符的 `containermanagerd` 查询路径，引入新的失败点。
- **VA `0x100028948`（`_CLDaemonGetLocationServicesCapable`）**：同样检查虚拟化状态，隐藏 VMM 标志可使其按真实物理 Mac 语义判定定位服务能力。

### 3.3 纵深防御缺口：`ShengEthernet` 沙箱授权列表未包含 `locationd`

- `locationd` 自身携带 `IO80211APIUserClient` 及 `com.apple.wlan.authentication` entitlement。
- 在 `sheng` 上，`en0` / `awdl0` 使用 `ShengEthernet.cpp` 的 `ShengWifiUserClient`（不能占用预链接集合中的类名 `IO80211APIUserClient`），依赖接口属性 `NativeSandboxGrantProcess`（由 XNU 补丁 `zzw-native-adreno-sandbox-grant.patch` 在 `IOUserClient.cpp:native_sandbox_grant()` 中通过 `proc_selfname(name, 17)` 从 `p_name` 拷贝至 17 字节缓冲并按逗号词条比对，超过 16 字节的词条按前 16 字节前缀比对）放行原版沙箱配置仅允许 `IO80211APIUserClient` 的无线守护进程。
- 当前列表为 `"airportd,sharingd,wifivelocityd,wifip2pd,rapportd,eapolclient"`，未包含 `locationd`；将其纳入可避免 `locationd` 在直连 Wi-Fi UserClient 路径上遭遇沙箱拦截。

---

## 4. 关键架构约束与方案权衡

### 4.1 为何否决全局 `profile.toml` / ADT 写入 `product-id`

`UniXNU-sheng/package/FairPlayIdentity.h` 已明确记录一条不可违背的平台不变量：

> `K114cAP` 的 `product-id` 是型号常量而非设备身份；若写入全局设备树，`MobileGestalt` 会向所有用户态进程上报 MacBook Pro 14-inch PROLED XDR 显示屏能力，导致 `Photos.app` 开启完整 HDR 渲染并在当前 Metal 实现下失败（`CAMetalLayerInvalid`，实机历史记录 `cd42`）。

同理，不能在内核启动时通过 `setProperty("product-id", ...)` 将其持久化写入 `IODeviceTree:/product` 的真实属性字典，否则 `Photos.app`、`WindowServer`、`ioreg` 与全部应用均可读到。

### 4.2 为什么无需修改任何 XNU 补丁

经查 XNU `IOUserClient.cpp` / `IORegistryEntry.cpp` 与既有补丁 `UniXNU/profiles/os/macos-27.3-26C5035r/patches/xnu-12377/iokit-dt-property-miss-report.patch`，并在实机 `kern.unixnu_dt_miss` 中已观测到 `IODeviceTree:/product` 上 `"product-id"` 的 miss 记录，确认用户态查询的完整调用栈为：

1. 用户态 `libMobileGestalt` 调用 `IORegistryEntryCreateCFProperty(productEntry, CFSTR("product-id"), kCFAllocatorDefault, 0)`；
2. 经 MIG 进入核心内核 `is_io_registry_entry_get_property_bin_buf` → `IOCopyPropertyCompatible` → `IORegistryEntry::copyProperty(const char *)`；
3. `IORegistryEntry::copyProperty(const char *)` 在持有该节点递归 `PLOCK` 的前提下调用 `IORegistryEntry::getProperty(const char *)`；
4. 查找未命中后，补丁钩子调用板级强定义 `unixnu_dt_property_fallback(entry, "product-id", caller)`。

当调用方地址不在已加载 kext 中时，`OSKextGetLoadedKextSummaryForAddress(caller, &summary)` 返回 `KERN_NOT_FOUND`（区别于已加载 kext 的 `KERN_SUCCESS` 及早启未就绪时的 `KERN_FAILURE`）；结合非内核任务检查（`current_task() != nullptr && current_task() != kernel_task`）与当前进程名上下文，即可将「用户进程上下文触发的核心内核属性查询」与「`FairPlayIOKit` kext 查询」自然分离。需说明的是，核心内核返回地址本身仅表明调用方位于核心内核而非 kext，具体隔离依靠进程上下文作用域（非内核任务 + 进程名兼容性策略）与节点约束共同建立。因此无需改动 XNU 补丁，全部控制面均可在 `UniXNU-sheng` 内完成。

### 4.3 最小白名单范围的符号审计依据

对 macOS 27.3 定位链路及典型消费应用的系统二进制执行导入符号审计（覆盖 `locationd`、`routined`、`findmydeviced`、`searchpartyd`、`com.apple.geod`、`Weather`、`Maps`、`FindMy`）：
- **仅 `/usr/libexec/locationd`** 导入 `MGIsDeviceOfType` / `MGIsDeviceOneOfType`。
- 其余守护进程与前端应用均通过 `locationd` / CoreLocation 消费结果，不直接通过 `product-id` 查 `MobileGestalt` 设备表。

因此默认用户态白名单严格收敛为单进程 **`"locationd"`**，并保留 `product-id-procs` 启动参数用于排障覆盖或一键关闭。

---

## 5. 外科手术式修复设计（`UniXNU-sheng` 单仓）

### 5.1 控制流与隔离架构

```mermaid
flowchart TD
  U["用户进程上下文 IORegistryEntryCreateCFProperty(productEntry, CFSTR('product-id'), kCFAllocatorDefault, 0)"] --> M["核心内核 MIG: is_io_registry_entry_get_property_bin_buf -> copyProperty(const char *) (持有递归 PLOCK)"]
  K["内核 kext: FairPlayIOKit::_getDeviceProperty"] --> G["IORegistryEntry::getProperty(const char *) 未命中 -> unixnu_dt_property_fallback(entry, key, caller)"]
  M --> G
  G --> F1{"key 在 4 个目标键内且 fp-identity != 0?"}
  F1 -- 否 --> N0["返回 NULL"]
  F1 -- 是 --> F2{"isRoot 且 platform-serial=1 的 serial/mlb?"}
  F2 -- 是 --> R1["返回派生 serial / mlb (早启无锁路径)"]
  F2 -- 否 --> F3{"preemption_enabled()?"}
  F3 -- 否 --> N0
  F3 -- 是 --> F4{"OSKextGetLoadedKextSummaryForAddress(caller) 返回码?"}
  F4 -- "KERN_SUCCESS" --> K1{"summary.name == com.apple.driver.FairPlayIOKit?"}
  K1 -- 是 --> R2["按既有规则返回 serial / mlb / unique-device-id / product-id"]
  K1 -- 否 --> N0
  F4 -- "KERN_FAILURE / 其他" --> N0
  F4 -- "KERN_NOT_FOUND" --> U1{"!isRoot 且 key == 'product-id' 且 current_task != NULL/kernel_task?"}
  U1 -- 否 --> N0
  U1 -- 是 --> U2{"锁安全 /product 检查: IOPlatformDevice 且 copyProperty(sym) == OSData('product\\0', 8B) + OSSafeReleaseNULL"}
  U2 -- 否 --> N0
  U2 -- 是 --> U3{"current_proc()/proc_best_name() 非空 且 5态 product-id-procs 未超长拒收(状态4) 且 策略命中(非 Photos/WindowServer/ioreg 永久排除)?"}
  U3 -- 否 --> N1["返回 NULL (严格隔离)"]
  U3 -- 是 --> A1{"answer(SHENG_FP_PRODUCT_ID) 返回非空 OSData?"}
  A1 -- 否 --> N0
  A1 -- 是 --> R3["原子递增 sheng_fp_product_id_proc_hits 并返回 20B K114cAP product-id"]
```

### 5.2 模块 1：按进程受控 `product-id` 回退（`FairPlayIdentity.h` / `FairPlayIdentity.cpp`）

#### 纯逻辑层（`package/FairPlayIdentity.h`）
- 保持 `sheng_fp_product_id[SHENG_FP_PRODUCT_ID_BYTES]`（20 字节 `K114cAP` 常量）不变，绝不写入全局 ADT。
- 新增默认白名单常量：
  ```c
  static const char sheng_fp_default_product_id_procs[] = "locationd";
  ```
- 新增纯函数 `sheng_fp_product_id_proc_allowed(const char *key, int entry_is_product, const char *list, const char *pname)`：
  - **永久无条件排除名单（独立于 `list`）**：在检查白名单之前，先无条件拒绝 `"Photos"`、`"WindowServer"` 与 `"ioreg"`——即便启动参数 `product-id-procs` 显式写入这些进程名，函数仍返回 `0`（内核 `FairPlayIOKit` kext 路径独立于该函数，不受影响）。
  - 仅当满足全部条件时返回 `1`，否则返回 `0`：
    1. `key != NULL && strcmp(key, "product-id") == 0`；
    2. `entry_is_product != 0`；
    3. `pname != NULL && pname[0] != '\0'`，且不属于上述 3 个永久排除进程；
    4. `list != NULL && list[0] != '\0' && strcmp(list, "0") != 0 && strcmp(list, "none") != 0`；
    5. 按逗号 `','` 遍历 `list`，存在非空词条满足 `token_len == strlen(pname) && memcmp(token, pname, token_len) == 0`。
  - **安全语义边界**：按进程名匹配属于**兼容性隔离策略**，用于避免非目标系统进程误读 XDR 型号常量，不构成经代码签名认证的可执行身份证明。
  - 严格边界行为：空词条（如 `",locationd,"` 或 `"a,,b"`）安全跳过；前缀/子串不匹配（`"location"`、`"locationdX"` 均不匹配 `"locationd"`）；只读取到 NUL 终止符，无越界访问。

#### 内核钩子层（`package/FairPlayIdentity.cpp`）
- **维持快速路径顺序与并发安全**：`!entry || !caller || !sheng_fp_key_wanted(key) || !enabled()` → `sheng_fp_public_serial` / `sheng_fp_public_mlb` → `preemption_enabled()` → `OSKextGetLoadedKextSummaryForAddress(caller, &summary)`。其中 `enabled()` 与 `platformSerialEnabled()` 的标量缓存采用 `__atomic_load_n` / `__atomic_store_n`（`__ATOMIC_RELAXED`）读写，消除首次并发访问的 C++ 数据竞争；`gAnswer[]` 与 `gNameSym` 采用 `__ATOMIC_ACQUIRE` 读取与 `OSCompareAndSwapPtr` 原子发布。
- **区分三种 kext 摘要返回码**：
  - `KERN_SUCCESS`（调用方位于已加载 kext）：维持既有 `sheng_fp_answer_for` 逻辑，不改变 `FairPlayIOKit` 对 `serial-number` / `mlb-serial-number` / `unique-device-id` / `product-id` 的行为；
  - `KERN_FAILURE` 或其他错误（例如早启阶段 kext 摘要尚未就绪）：直接返回 `nullptr`；
  - `KERN_NOT_FOUND`（调用方位于核心内核，不在任何已加载 kext 内）：进入进程上下文作用域的 `/product` `product-id` 判定路径。
- **核心内核进程上下文回退路径（`kr == KERN_NOT_FOUND`）**：
  1. **键、节点与任务初筛**：要求 `!isRoot && !strcmp(key, "product-id")`，并且 `current_task() != nullptr && current_task() != kernel_task`（排除内核线程任务，`unique-device-id` 等其余键一律返回 `nullptr`）。
  2. **锁安全 `/product` 节点验证（`isProductEntry`）**：
     - **严禁调用 `getName()`、`fromPath()` 或任何会申请全局注册表锁 `RLOCK` 的方法**：`IORegistryEntry::copyProperty(const char *)` 在调用 `getProperty(const char *)` 前已持有对象递归 `PLOCK`，此时若再获取 `RLOCK` 会破坏锁序（其他路径持有 `RLOCK` 后再取 `PLOCK`）引发内核死锁。
     - **严禁调用 `getProperty(const char *)`**：会导致递归重入 `unixnu_dt_property_fallback`。
     - **严禁调用 `IOLog(`**：保持 `FairPlayIdentity.cpp` 无日志、无额外锁依赖。
     - **安全判定实现**：
       - 检查 `OSDynamicCast(IOPlatformDevice, entry) != nullptr`；
       - 通过懒初始化缓存 `const OSSymbol *`（`OSSymbol::withCString("name")` + `OSCompareAndSwapPtr` 原子发布、竞争失败者 `release()`，全局常驻）调用 `entry->copyProperty(sym)`（封装 `getProperty(const OSSymbol *)`，仅重入当前节点的递归 `PLOCK`、不触发 `const char *` 钩子，并返回持有引用的 `OSObject *`），校验完成后通过 `OSSafeReleaseNULL(prop)` 配对释放；
       - 确认返回对象是 `OSData`，且 `data->getLength() == sizeof("product")`（`8` 字节）并且 `memcmp(bytes, "product", sizeof("product")) == 0`（已核对 `UniXNU/scripts/unixnu/devicetree.py:13` 的 `node()` 将所有 ADT 节点 `"name"` 编码为 `name.encode() + b"\0"`，`/product` 固定为 8 字节 `"product\0"`）；
       - **板级 ADT 唯一性前提与回归门禁（结构化判定边界）**：该谓词基于类与属性结构判定，而非在回调内查询注册表父路径，其正确性依赖 `sheng` 解析后的 macOS 27.3 ADT 中全树仅在 `/product` 位置存在唯一一个 `name == "product\0"` 节点（`FairPlayIdentity.cpp` 注释显式记录此假设；`scripts/check-fairplay-identity-host.py` 读取 `feeds.toml` 固定的 SoC 提交并核对 `unixnu.lock` 一致性——当前 `sm8550 @ 507be685956d29a7e0f256f44547b732618c5375`，优先通过生产 `feeds.resolve_soc(ctx, soc_name, allow_fetch=False)` 校验干净的缓存固定检出，或在 `--soc-dir` `HEAD != pin` / 脏工作区时以 `git archive <pin>` 生成不可变临时树，完整调用 `UniXNU/scripts/unixnu/profiles.py` 解析 macOS 27.3 配置并生成 ADT，验证唯一 `/product` 节点、解析后的 macOS 属性、无重复属性键及全局不含 `product-id` / `unique-device-id`，并包含版本失配、脏检出与缺失固定提交的负向校验）。
  3. **当前进程名读取（先于启动参数缓存初始化）**：
     - 判空保护：`struct proc *p = current_proc(); const char *pname = p ? proc_best_name(p) : nullptr; if (!pname || !pname[0]) return nullptr;`。
     - `proc_best_name(p)` 在当前 XNU 中优先返回 `p_name[33]`（最多 **32** 个有效字节加独立 NUL），`p_name` 为空时回退 16 字节 `p_comm`；`"locationd"`（9 字节）无截断，且内核任务已由 `current_task() != kernel_task` 提前拦下。
  4. **`product-id-procs` 5 态原子解析与超长拒收**：
     - XNU `PE_parse_boot_arg_str()` 在值长度超出缓冲区时会静默截断并返回 `TRUE`，导致末尾逗号词条失真。主缓存初始化路径与状态 `1` 并发 `noinline` 回退路径共用同一 `parseProductIdProcs()` 辅助函数，使用 **257 字节**缓冲（`SHENG_FP_PRODUCT_ID_PROCS_MAX + 2`）调用 `PE_parse_boot_arg_str("product-id-procs", out, 257)` 并显式置 `out[256] = '\0'`，维护 **5 个原子状态**：
       - `0 = unread`（未读取）；
       - `1 = reading`（初始化中；并发读经 `noinline` 私有 257 B 缓冲调用同一解析函数）；
       - `2 = absent`（未设置启动参数，回退默认列表 `sheng_fp_default_product_id_procs` = `"locationd"`）；
       - `3 = present`（参数存在且 `strlen(out) <= 255`，缓存其内容并交由 `sheng_fp_product_id_proc_allowed()` 策略评估；显式空串 `""`、`"0"`、`"none"` 落入状态 `3` 后由策略层拒绝，与超长解析拒收区分）；
       - `4 = disabled`（参数存在且 `strlen(out) > 255`，超长拒收并直接 fail-closed，绝不使用被截断的词条）。
  5. **成功分配后计数并返回**：
     - 校验 `sheng_fp_product_id_proc_allowed(key, 1, active_list, pname)` 通过后，先调用 `answer(SHENG_FP_PRODUCT_ID)` 获取常驻借用 `OSData *`（固定 20 字节 `K114cAP` 型号常量，区别于由芯片 ID 经 SHA-256 派生的 `serial-number`/`mlb-serial-number`/`unique-device-id`）；**仅当返回值非空时**原子递增 `extern "C" volatile uint32_t sheng_fp_product_id_proc_hits`（成功进程上下文应答的汇总计数），再返回该对象（分配失败返回 `nullptr` 且不误增计数）。

### 5.3 模块 2：`kern.unixnu_fairplay_diag` 遥测导出（`FairPlayDiagExport.h` / `BootDiagExport.c`）

- `package/FairPlayDiagExport.h`：
  - 在 `struct sheng_fairplay_diag` 末尾新增 `uint32_t product_id_hits;`；
  - 在 `sheng_fairplay_diag_text()` 中、保持既有字段顺序不变的前提下，在 `bad_requests=` 之后、`vmm_hide=` 之前输出 ` product_id_hits=<u32>`；
  - 缓冲上限复核：全部 `uint32_t` 取最大值 `4294967295` / `0xffffffff` 且 `vmm_hide` 占满 `255` 字节时，完整输出为 `635` 字节文本（含 `\n`）+ 1 字节 NUL 共 **`636` 字节**（此前为 `609` 字节），低于 `SHENG_FAIRPLAY_DIAG_TEXT = 768`（余量 `132` 字节）。
- `package/BootDiagExport.c`：
  - 新增 `extern volatile uint32_t sheng_fp_product_id_proc_hits __attribute__((weak_import));`；
  - 在 `unixnu_fairplay_diag` 中将 `vmm-hide` 读取从 `PE_parse_boot_argn()` 统一改为 `PE_parse_boot_arg_str("vmm-hide", hide, sizeof hide)` 并显式置 `hide[sizeof hide - 1] = '\0'`，与内核 `macos-vmm-present-proc-filter.patch` 的字符串解析语义一致（避免数字形态值被按数值解析），保留空串回退 `"none"`；
  - 填充 `.product_id_hits = SHENG_FAIRPLAY_LOAD(sheng_fp_product_id_proc_hits)`（未链接该符号时自动归零），并更新 sysctl 描述字符串 `d_fp_diag` 纳入 `product_id_hits`。

### 5.4 模块 3：macOS `vmm-hide` 纳入 `locationd`（`BootWatchdogPolicy.c`）

- 仅修改 `package/BootWatchdogPolicy.c` 中 `#if defined(XNU_TARGET_OS_OSX) && XNU_TARGET_OS_OSX` 分支下的 `PE_builtin_boot_args`：
  - 修改前（16 项，`184` 字节）：
    `vmm-hide=adid,fairplayd,fairplaydeviceidentityd,akd,corebrightnessd,apsd,identityservicesd,imagent,AirPlayXPCHelper,AirPlayUIAgent,sharingd,rapportd,ControlCenter,wifip2pd,Weather,WeatherWidget`
  - 修改后（17 项，**`194` / `255` 字节**，余 `61` 字节）：
    `vmm-hide=adid,fairplayd,fairplaydeviceidentityd,akd,corebrightnessd,apsd,identityservicesd,imagent,AirPlayXPCHelper,AirPlayUIAgent,sharingd,rapportd,ControlCenter,wifip2pd,Weather,WeatherWidget,locationd`
- 字节预算校验：
  - macOS `PE_builtin_boot_args`：`strlen` `820 → 830` 字节，`sizeof` **`821 → 831` / `1024` 字节**（余 `193` 字节）；
  - iPadOS 分支保持不变，仍不含 `vmm-hide`；
  - 不影响 `WindowServer`、`watchdogd`、`AMFI`、`Photos` 等任何其他进程。

### 5.5 模块 4：Wi-Fi UserClient 沙箱纵深防御（`ShengEthernet.cpp`）

- 在 `package/ShengEthernet.cpp` 的 `ShengEthernet::start()` 中更新接口属性：
  ```cpp
  interface->setProperty("NativeSandboxGrantProcess",
                         "airportd,sharingd,wifivelocityd,wifip2pd,rapportd,eapolclient,locationd");
  ```
- 匹配语义（已核对 `UniXNU/patches/xnu-12377/zzw-native-adreno-sandbox-grant.patch`）：`native_sandbox_grant()` 调用 `proc_selfname(name, 17)`（在 XNU 中从 `p_name` 拷贝最多 **16** 个有效字节加独立 NUL 至 17 字节输出缓冲）并按逗号比对词条——长度 `< 16` 字节的词条做整词匹配，长度 `>= 16` 字节的词条仅比对前 16 字节前缀。`"locationd"`（9 字节）短于 16 字节，可精确匹配而不受截断影响；同时 `ShengWifiUserClient::initWithTask()` 仍严格校验 `kIOClientPrivilegeAdministrator` 或 `com.apple.wlan.authentication` entitlement 才允许执行写请求。

---

## 6. 安全不变量、风险与回退机制

### 6.1 核心不变量

| 编号 | 不变量 | 保障机制 |
| --- | --- | --- |
| **I1** | `Photos`、`WindowServer`、`ioreg` 无条件永久不可见 `product-id`，且非白名单进程默认不可见 | 不写入全局 ADT、不写回 IORegistry 属性表；`sheng_fp_product_id_proc_allowed()` 独立于 `product-id-procs` 永久排除 `Photos`/`WindowServer`/`ioreg`，其余进程仅在精确命中白名单时按进程上下文兼容性策略放行 |
| **I2** | `unique-device-id` 严格保持 `FairPlayIOKit` 独占 | `KERN_NOT_FOUND` 核心内核分支硬限定 `!isRoot && !strcmp(key, "product-id")` 与 `current_task() != kernel_task` |
| **I3** | 零 IOKit 锁序死锁与零递归 | 不调用 `getName()` / `fromPath()`（禁止取 `RLOCK`），经缓存 `OSSymbol` 调用 `entry->copyProperty(sym)`（重入递归 `PLOCK` 且不触发 `const char *` 补丁点）并配对 `OSSafeReleaseNULL`，禁止 `IOLog`；`/product` 结构化判定的板级唯一性前提由完整解析 macOS 配置后的生成 ADT 回归检查守护 |
| **I4** | 并发、早启与边界安全 | `preemption_enabled()` 守卫、区分 `KERN_SUCCESS`/`KERN_NOT_FOUND`/`KERN_FAILURE`、原子读写 `enabled()`/`platformSerialEnabled()`、原子 CAS 发布 `gNameSym`/`gAnswer[]`、5 态原子缓存 + 257 B 共享解析器拒收超长 `>255` B `product-id-procs`（状态 4）、`current_task()`/`current_proc()` 判空、仅在非空返回后递增计数 |
| **I5** | 启动参数与遥测缓冲不越界 | `vmm-hide` `194 < 256`、`PE_builtin_boot_args` `831 < 1024`、`FairPlayDiagExport` 最宽 `636 < 768`，均有主机 ASan/UBSan 静态与动态断言 |

### 6.2 回退开关与命令行预算边界

- **`product-id-procs=0` 或 `product-id-procs=none`（短命令行回退，无需重编，下次重启生效）**：含前置空格分隔符分别占用 **`+19` B**（追加到默认 `914 B` 命令行后总计 **`933 B`**）与 **`+22` B**（总计 **`936 B`**），均远低于 1,000 B 载荷命令行上限；因内核在首次访问时缓存解析结果，修改引导命令行后在**下次重启**生效，关闭进程上下文 `product-id` 回退且不影响 `FairPlayIOKit` 内核路径；
- **`fp-identity=0`（命令行总开关，下次重启生效）**：全局关闭 `FairPlayIdentity` 全部合成属性；
- **回退 `vmm-hide` 中的 `locationd`（与 `product-id` 回退独立，注意外部命令行 1,000 B 上限）**：当前默认 macOS `board.toml` 命令行已占 **914 B**，若把完整旧版 16 项 `vmm-hide=...`（含键名与空格共 `194 B`）直接拼到外部命令行将达到 **1,108 B（超出 1,000 B 上限）**。因此，若仅做排障隔离可传短参数（如 `vmm-hide=0` 或在腾出命令行空间后传精简列表），而要完整还原全部 16 项旧版 `vmm-hide` 列表则须留足外部命令行空间或重编 `BootWatchdogPolicy.c` 中的内置 `PE_builtin_boot_args`。

### 6.3 已知边界与残余风险

1. **未上机声明（`Not run on hardware`）**：本设计基于实机诊断与静态二进制/源码分析得出，代码修复尚未在 `sheng` 真机实测。
2. **潜在二次拦截风险**：一旦 `CLWifiLocationProvider` 解锁并开始触发扫描与 WLOC 请求，仍需实机确认 `locationd` 是否还会受其他平台缺失项（例如状态目录权限、监管域同步或 Apple 服务端风控）影响。`product-id-procs` 的可配置设计允许后续排障时无需重编内核即可做最小范围 A/B 试验。
3. **进程名长度与兼容性策略边界**：在当前 XNU 中，`proc_best_name()` 优先从 `p_name[33]` 读取最多 **32** 个有效字节（含独立 NUL；`p_name` 为空时回退 16 字节 `p_comm`），而 `ShengEthernet` 沙箱补丁使用的 `proc_selfname(name, 17)` 从 `p_name` 拷贝最多 **16** 个有效字节加独立 NUL 且对 `>= 16` 字节词条按前 16 字节前缀比对；默认值 `"locationd"` 仅 9 字节，在两处接口中均精确匹配且无截断歧义。对于超过上述宽度的任意更长进程名，内核缓冲本身存在截断，不作无碰撞承诺；同时进程名匹配属于兼容性策略而非签名身份认证。

---

## 7. 验证标准概览

1. **主机单测（ASan/UBSan）**：
   - 扩展 `check-fairplay-identity-host.py`（支持 `--require-adt` 严格模式、`--out-dir`/`--unixnu-dir`/`--soc-dir` 及 `CXX`/`c++` 回退）：除 `FairPlayIdentity.h` 纯逻辑单测（含永久排除名单、`15/16/17` 与 `31/32/33` 字节边界）与源码静态补充检查外，新增**真实 C++ 主机测试夹具**直接编译执行 `FairPlayIdentity.cpp`（配受控内核 API 桩：精确 `kSuccess=1` 常量、有界 `p_name[33]`/`p_comm[17]` `proc_best_name()` 模拟、类型安全 CAS 重载，覆盖 `KERN_SUCCESS`/`KERN_NOT_FOUND`/`KERN_FAILURE`、抢占关闭、`kernel_task`、`current_proc()==NULL`、空进程名、`platform-serial=0` 根 kext 路径、属性类型/长度/内容失配、分配失败与成功计数、全部 **9 组输入**（`absent`/`empty`/`zero`/`none`/`custom`/`254`/`255`/`256`/`300`）的强制状态 1 并发争用——保持 T1 阻塞于独立完成标志 `gT2ContentionDone` 直至 T2 完成全部状态 1 争用查询并在释放前校验回退解析次数、join 后校验总解析次数且发布后零重复解析——以及借用缓存对象 `refCount()==1` 及每模式存活对象核验、永久排除及 `254/255/256/300` 字节超长 `product-id-procs`），并新增按 `feeds.toml`/`unixnu.lock` 固定 SoC 版本（优先 `--out-dir`/缓存 `feeds.resolve_soc()`，否则回退校验 `--soc-dir` 或 `git archive <pin>`，剥离继承 `GIT_*` 环境且仅解包常规文件/目录）完整解析 macOS 27.3 配置后的**生成 ADT 回归检查**（含 `os_overrides`、重复属性键、SoC 版本失配/脏检出/缺失固定提交、污染 `GIT_*` 环境与 tar 链接成员负向用例，并在 `PASS` 行打印解析后的固定 SHA 与来源）；
   - 更新并通过 `check-vmm-hide-policy-host.py --require-kernel-matcher`、`check-fairplay-diag-export-host.py`（参数化覆盖 `kBusy` 与 `kAllMax`、容量 `0/1/2/635/636/768`、启用 `-fno-sanitize-recover=all`），并复跑 `check-dt-miss-export-host.py`、`check-boot-watchdog-policy.py`、`check-log-formats.py`。
   - **当前 WSL CI 边界说明**：本任务保持根仓 `scripts/wsl-ci/*` 不动；当前远端 `unixnu-sheng-host` 枚举 17 项检查（含 `check-vmm-hide-policy-host.py`，暂不含两项 FairPlay 脚本且未同步 `UniXNU-sm8550-common`），因此在集成工作区本地强制补跑 `check-fairplay-identity-host.py --require-adt`、`check-fairplay-diag-export-host.py` 与 `check-vmm-hide-policy-host.py --require-kernel-matcher` 作为提 PR 前必过项。
2. **真实内核头文件编译验证**：按 `scripts/build-gop-legacy-display-27.py` 的真实 arm64e XNU/SDK 标志编译 4 个修改目标至独立临时目录，要求相对基线 `5d7e016` **零新增警告、零错误**（其中 `FairPlayIdentity.cpp` 与 `ShengEthernet.cpp` 为 **0 警告**；`BootWatchdogPolicy.c` 与 `BootDiagExport.c` 保持 **0 新增警告**，明确记录基线 `5d7e016` 既有 7 条 `-Wshadow` 继承警告——局部 `total` 与 `bsd/sys/vmmeter.h:139` 冲突，1 条在 `BootWatchdogPolicy.c`、6 条在 `BootDiagExport.c` / `TouchDiagExport.h`）。
3. **独立只读交叉审查**：由独立只读审查者逐轮核查代码、主机测试与文档，直至达到**零未解决阻断项（Blocker）、零主要缺陷（Major）且零未处理可执行次要缺陷（actionable Minor）**。
4. **上机验收与上游 PR**：主线稳定后经用户确认合入 OTA 镜像实机验证（受控非白名单 `/product` 正向 `"name"` 对照 + 4 参数 `IORegistryEntryCreateCFProperty` + `kern.unixnu_dt_miss` 缺失核验 + `ioreg` 字典检查、`product_id_hits` 增量与核心定位、Maps/Weather/时区、`Photos.app` HDR 零回归、必选 `product-id-procs=0` 对照），并在用户确认后按 `docs/workflow.md` 经 `porting-record.py check`、`./scripts/pr-ci-gate.sh` 及本地严格模式主机检查门禁向 `UniXNU-sheng` 提 PR。详细步骤见对应实施计划文档。
