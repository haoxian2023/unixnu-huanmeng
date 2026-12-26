# `sheng`（SM8550）macOS 27.3 定位服务（Location Services）实施与验证计划

- 日期：2026-12-26
- 对应设计文档：[`docs/superpowers/specs/2026-12-26-macos-location-services-design.md`](../specs/2026-12-26-macos-location-services-design.md)
- 参考流程：[`docs/workflow.md`](../../workflow.md)、[`HANDOFF.md`](../../../HANDOFF.md)
- 当前验证边界：所有实现改动均为 **`Not run on hardware`**（实机基线诊断与下游扫描/WLOC 健康核验为 `On hardware`）

---

## 0. 工作树布局与纪律红线

- **隔离工作树**：从 `UniXNU-sheng` 的 `5d7e016`（`feat/sync-20261226`）切出独立工作树与分支：
  - 路径：`UniXNU-sheng-pr-macos-locationd/`（根仓库 `.gitignore` 已忽略 `UniXNU-sheng-pr-*`）
  - 分支：`feat/macos-locationd`
  - 理由：保持与当前主线 `BootDiagExport.c` 精确对齐，既可随后干净 cherry-pick 到 `feat/sync-20261226` 参与 OTA 打包，也可从最新 `upstream/main` 独立提取提交发起上游 PR。
- **严禁触碰的目录**：
  - `UniXNU-sheng/`（含本机 9 个根卷策略文件，不可污染）；
  - `sync-20261226/UniXNU-sheng/`（当前承载其他显示/睡眠收口任务）；
  - `UniXNU/`（本方案零 XNU 补丁改动）；
  - `ota-system/`（待主线稳定并获用户批准后再打包）。
- **硬性红线**：
  - **零 AI 署名**：所有代码注释、提交说明、文档与 PR 说明中禁止任何 AI 署名；
  - **零私密泄露**：禁止写入局域网 IP、SSID、BSSID、MAC 地址、真实定位坐标、SSH 凭据、芯片号（`unique_chip_id`）、fastboot 序列号或根卷策略文件；
  - **先审批再动作**：不经用户当次明确确认，禁止 `git push`、开 PR、向平板发包/刷机或修改平板 ESP 配置；
  - **开工查重结论**：已查 `UniXNU/*`、`CrossDarwin/*`、`rponeawa/*` 及 `gh search prs --owner UniXNU`，上游仅存在 `UniXNU#366` 死锁补丁，无 Location Services 硬件可用性修复（查过，没有）。

---

## 阶段 1：代码实现与主机单测（`UniXNU-sheng-pr-macos-locationd/`）

### Task 1.1：`package/FairPlayIdentity.h` — 纯逻辑进程白名单

- 保留 `sheng_fp_product_id[20]`（`K114cAP` 型号常量 `d7d8c529da92e037b5c4ef4d7b51765b657f1de5`）及既有 `sheng_fp_key_wanted` / `sheng_fp_public_serial` / `sheng_fp_public_mlb` / `sheng_fp_answer_for` 契约不变。
- 新增默认白名单常量：
  `static const char sheng_fp_default_product_id_procs[] = "locationd";`
- 新增纯函数：
  `static inline int sheng_fp_product_id_proc_allowed(const char *key, int entry_is_product, const char *list, const char *pname)`
  - 独立于 `list` 无条件永久排除 `"Photos"`、`"WindowServer"`、`"ioreg"`（即便显式写入 `product-id-procs` 亦返回 `0`）；
  - 校验 `key != NULL && strcmp(key, "product-id") == 0`、`entry_is_product != 0`、`pname != NULL && pname[0] != '\0'`；
  - 校验 `list != NULL && list[0] != '\0' && strcmp(list, "0") != 0 && strcmp(list, "none") != 0`；
  - 按 `','` 切分词条执行长度 + `memcmp` 精确整词比对，安全跳过空词条（首尾/连续逗号），杜绝前缀/子串误匹配与越界读（并明确该进程名匹配属于兼容性隔离策略，而非签名可执行身份验证）。

### Task 1.2：`package/FairPlayIdentity.cpp` — 锁安全 `/product` 判定与进程上下文回退

在 `unixnu_dt_property_fallback(const IORegistryEntry *entry, const char *key, const void *caller)` 内：
1. **保持既有快速门控顺序与并发安全**：
   `sheng_fp_key_wanted(key)` → `enabled()` → `sheng_fp_public_serial` → `sheng_fp_public_mlb` → `preemption_enabled()` → `OSKextGetLoadedKextSummaryForAddress(caller, &summary)`。将 `enabled()` 与 `platformSerialEnabled()` 的静态标量缓存改为 `__atomic_load_n`/`__atomic_store_n`（`__ATOMIC_RELAXED`），`gAnswer[]` 与 `gNameSym` 使用 `__ATOMIC_ACQUIRE` 读取与 CAS 发布。
2. **显式区分三种返回码**：
   - `KERN_SUCCESS`：维持既有 `sheng_fp_answer_for`（`FairPlayIOKit` 专用）；
   - `KERN_FAILURE` 或其他错误：直接返回 `nullptr`；
   - `KERN_NOT_FOUND`（调用方不在已加载 kext 内）：进入进程上下文作用域回退路径。
3. **进程上下文作用域回退路径（`kr == KERN_NOT_FOUND`）**：
   - 仅放行 `!isRoot && !strcmp(key, "product-id")`，且在 `productIdProcAllowed()` 中按以下顺序依次执行门控：
     1. **任务过滤**：校验 `current_task() != nullptr && current_task() != kernel_task`；
     2. **锁安全 `/product` 判定（`isProductEntry`）**：
        - 校验 `OSDynamicCast(IOPlatformDevice, entry) != nullptr`；
        - 通过原子 `OSCompareAndSwapPtr` 懒缓存一次 `const OSSymbol *`（`OSSymbol::withCString("name")`，竞争失败立即 `release()`），调用 `entry->copyProperty(sym)`（封装 `getProperty(const OSSymbol *)`，只重入当前对象的递归 `PLOCK`，不触碰 `RLOCK`，不递归 `getProperty(const char *)`），检查结束后配对调用 `OSSafeReleaseNULL(prop)`；
        - 校验返回值为 `OSData`，长度为 `sizeof("product")`（8 字节）且内容逐字节等于 `"product\0"`（对齐 `UniXNU/scripts/unixnu/devicetree.py` ADT 节点名编码），并在 `FairPlayIdentity.cpp` 中显式注释说明该结构化判定依赖 `sheng` 板级 ADT 仅在 `/product` 存在唯一匹配节点的前提；
     3. **当前进程名读取**：对 `current_proc()` 判空；通过 `proc_best_name(p)`（`p_name[33]` 最多 32 有效字节加 NUL，为空时回退 16 字节 `p_comm`）取得非空进程名；
     4. **启动参数 `product-id-procs` 5 态原子解析（超长拒收）**：
        - 主缓存路径与状态 `1` 并发 `noinline` 回退路径共用 `parseProductIdProcs()` 辅助函数：使用 **257 字节**缓冲调用 `PE_parse_boot_arg_str("product-id-procs", out, 257)` 并置 `out[256] = '\0'`；维护 5 个状态：`0=unread`、`1=reading`、`2=absent`（回退默认 `"locationd"`）、`3=present`（长度 `<= 255` B，含空串/`"0"`/`"none"`，交由 `sheng_fp_product_id_proc_allowed()` 策略拒绝或匹配）、`4=disabled`（超长 `> 255` B 直接 fail-closed 拒收）；
     5. **策略评估与非空返回记账**：将进程名与活跃白名单传入 `sheng_fp_product_id_proc_allowed(key, 1, active_list, pname)`；命中后先调用 `answer(SHENG_FP_PRODUCT_ID)`，仅当返回非空 `OSData *` 时原子递增 `extern "C" volatile uint32_t sheng_fp_product_id_proc_hits`（成功进程上下文应答的汇总计数）并返回该对象。
   - **硬禁忌**：全文件禁止出现 `IOLog(`、`fromPath(`、`getName(`。

### Task 1.3：`package/FairPlayDiagExport.h` & `package/BootDiagExport.c` — 遥测导出

- `package/FairPlayDiagExport.h`：
  - 在 `struct sheng_fairplay_diag` 增设 `uint32_t product_id_hits;`；
  - 在 `sheng_fairplay_diag_text()` 中、位于 `bad_requests=` 与 `vmm_hide=` 之间追加 ` product_id_hits=<u32>`；
  - 更新顶部最宽行注释：`609 -> 636` 字节（`635 B` 文本含 `\n` + `1 B` NUL，`< SHENG_FAIRPLAY_DIAG_TEXT (768)`）。
- `package/BootDiagExport.c`：
  - 声明 `extern volatile uint32_t sheng_fp_product_id_proc_hits __attribute__((weak_import));`；
  - 将 `vmm-hide` 读取从 `PE_parse_boot_argn()` 改为 `PE_parse_boot_arg_str("vmm-hide", hide, sizeof hide)` 并显式置 `hide[sizeof hide - 1] = '\0'`（与内核策略一致）；
  - 在 `unixnu_fairplay_diag` 中通过 `SHENG_FAIRPLAY_LOAD(sheng_fp_product_id_proc_hits)` 写入 `.product_id_hits`，并更新 `d_fp_diag` 描述以包含 `product_id_hits`。

### Task 1.4：`package/BootWatchdogPolicy.c` — macOS 内置 `vmm-hide` 追加 `locationd`

- 在 `#if defined(XNU_TARGET_OS_OSX) && XNU_TARGET_OS_OSX` 块内的 `PE_builtin_boot_args` 将 `vmm-hide=` 末尾追加 `,locationd`（`184 → 194 / 255 B`；`PE_builtin_boot_args` `sizeof 821 → 831 / 1024 B`）。
- 补充简洁英文注释，说明 `locationd` 在 `product-id` 解锁 `Mac 0x138` 后需通过 `vmm-hide` 规避 VA `0x100272724`（`!isMac() || isVirtualDevice()`）的 `containermanagerd` 分支冲突并对齐 VA `0x100028948`。
- iPadOS 分支保持零变更。

### Task 1.5：`package/ShengEthernet.cpp` — `NativeSandboxGrantProcess` 纵深防御

- 在 `ShengEthernet::start()` 将 `NativeSandboxGrantProcess` 更新为：
  `"airportd,sharingd,wifivelocityd,wifip2pd,rapportd,eapolclient,locationd"`。
- **沙箱进程名匹配语义（区别于 `proc_best_name()`）**：XNU 补丁 `zzw-native-adreno-sandbox-grant.patch` 的 `native_sandbox_grant()` 调用 `proc_selfname(name, 17)` 从 `p_name` 拷贝最多 **16** 字节（加独立 NUL 存储至 17 字节缓冲）并按逗号比对词条——长度 `< 16` 字节的词条要求整词精确匹配，长度 `>= 16` 字节的词条仅比对前 16 字节。9 字节 `"locationd"` 短于 16 字节，可精确匹配且不受截断影响。

### Task 1.6：主机 ASan/UBSan 单元测试更新

1. `scripts/check-fairplay-identity-host.py`：
   - **C 纯逻辑单测（`FairPlayIdentity.h`）**：覆盖 `sheng_fp_product_id_proc_allowed` 正反例——默认 `"locationd"`、多词条列表、首尾/连续逗号、空/NULL 参数、`"0"`/`"none"` 禁用、前缀与超串拒判（`"location"`、`"locationdX"`）、**永久排除进程在默认及自定义列表中均拒判**（`"Photos"`、`"WindowServer"`、`"ioreg"`）、`"kernel_task"`、`entry_is_product=0`、非 `"product-id"` 键（`"unique-device-id"`、`"serial-number"`、`"mlb-serial-number"`），以及 **`15/16/17` 与 `31/32/33` 字节**进程名长度边界；
   - **C++ 动态主机夹具（直接编译运行 `FairPlayIdentity.cpp`）**：提供受控内核 API 桩（精确 XNU 状态枚举 `kError=-1, kIterationDone=0, kSuccess=1`、类型安全 `OSCompareAndSwapPtr` 重载、有界 `p_name[33]`/`p_comm[17]` `proc_best_name()` 模拟）并在 ASan/UBSan（`-fno-sanitize-recover=all`）下执行真实 `unixnu_dt_property_fallback()`，覆盖：`KERN_SUCCESS` / `KERN_NOT_FOUND` / `KERN_FAILURE`；抢占关闭、`kernel_task`、`current_proc() == NULL`、空进程名；`platform-serial=0` 独立进程模式验证 `FairPlayIOKit` 根 serial/MLB 路径；属性类型/长度/内容失配（`OSString`、7/8/9 B、错误字节）；`OSData::withBytes` 返回 `nullptr` 时不递增 `sheng_fp_product_id_proc_hits`；覆盖全部 **9 组输入**（`absent`/`empty`/`zero`/`none`/`custom`/`254`/`255`/`256`/`300`，含非默认单进程白名单验证默认 `"locationd"` 拒判——T1 等待独立完成标志 `gT2ContentionDone`，直到 T2 完成全部状态 `1` 争用查询并在释放 T1 前断言 `gConcurrentBootArgReads == expectedFallbackParses`，随后在双线程 join 后断言 `boot_arg_str_calls == 1 + expectedFallbackParses`，且在 join 后复测期间保持不变、发布后零重复解析）的强制状态 `1` 并发争用与 CAS 失败释放；每模式结束校验存活对象数及借用缓存答案 `refCount() == 1`；永久排除进程；以及截断 33 字节 `p_name` 与空 `p_name` 回退 `p_comm` 边界；
   - **按固定 SoC 版本完整解析配置的生成 macOS ADT 唯一性回归检查**：读取 `feeds.toml` 固定的 SoC 提交并断言与 `unixnu.lock` 一致（当前 `sm8550 @ 507be685956d29a7e0f256f44547b732618c5375`）。来源优先级：当传入 `--out-dir`（即使同时指定 `--soc-dir`）或未显式指定 `--soc-dir` 时，优先尝试生产 `feeds.resolve_soc(ctx, soc_name, allow_fetch=False)`（查找 `--out-dir`、`UNIXNU_OUT` 或 `<unixnu-dir>/out`，无 `local_module` 覆盖，并校验 `HEAD == pin` 且工作区干净；存在有效缓存检出时并不强制要求同级 SoC 仓库存在）；若缓存源不可用且允许回退至显式或默认 `--soc-dir`（`../UniXNU-sm8550-common`），则校验其为 git 仓库，若 `HEAD == pin` 且干净则直接使用，若 `HEAD != pin` 或工作区脏但仓库内包含 `<pin>` 提交，则经 `git archive <pin>` 物化不可变精确固定树（可恢复的检出版本偏差仍能以精确固定提交通过）；仅当无法取得或物化精确固定提交内容（如 `<pin>` 缺失或源无效）时在 `--require-adt` 模式下硬失败。全部跨仓库 git 调用与 `feeds.resolve_soc()` 均剥离继承的 `GIT_*` 环境变量并隔离用户签名/hook 配置，`git archive` 解包经 `safe_extract_tar()` 在所有支持的 Python 版本上显式拒绝非常规文件/目录成员（阻断符号链接、硬链接及特殊设备，Python 3.12+ 同步保留 `filter='data'`）。通过 `UniXNU/scripts/unixnu/profiles.py` 按生产优先级解析 `macos-27.3-26C5035r` 配置（以合成非设备测试夹具映射通过关键字解包传参，避免字面芯片号赋值触发私密门禁），核验解析后的 macOS 属性、ADT walker 拒收重复属性键及越界长度、校验全树仅在 `/product` 路径存在唯一 `name == "product\0"` 节点且全局无 `product-id` / `unique-device-id`，包含 `os_overrides` 注入 `product-id`、重复 `"name"` 属性、SoC 版本失配（`HEAD != pin`）、脏检出、缺失固定提交、污染 `GIT_DIR`/`GIT_WORK_TREE`/`GIT_INDEX_FILE` 隔离（确认不触动调用方仓库/索引）及 tar symlink/hardlink 成员负向用例，并在 `PASS` 摘要输出固定 SHA 与来源；支持 `--require-adt`（可选 `--out-dir`、`--unixnu-dir`、`--soc-dir`）严格模式；
   - **源码补充静态检查**：核验门控顺序、禁止 `IOLog(` / `fromPath(` / `getName(`，并将 `PASS` 摘要限定在实测验证范围内。
2. `scripts/check-vmm-hide-policy-host.py`：
   - `REQUIRED` 加入 `'locationd'`；
   - `NOT_HIDDEN` 加入 `'location'`、`'Photos'`，与 `macos-vmm-present-proc-filter.patch` 内核匹配器联合验证精确匹配与预算约束，并支持 `--require-kernel-matcher` 严格模式（缺上游补丁直接失败）。
3. `scripts/check-fairplay-diag-export-host.py`：
   - 验证 `product_id_hits=` 在正常、零值/NULL 回退下的格式及字段顺序；
   - 将 `check_bounded()` 按诊断结构体参数化，同时覆盖 `kBusy` 与 `kAllMax`，测试容量 `0`（非空输出缓冲）、`1`、`2`、`635`、`636`、`768` 叠加 `255`/`300`/`480` 字节 `vmm_hide` 边界，并启用 `-fno-sanitize-recover=all`。

---

## 阶段 2：本地主机测试、内核头编译验证与提交

在 `UniXNU-sheng-pr-macos-locationd/` 中依次执行并确认全部退出码为 `0`：

1. **主机 ASan/UBSan 回归套件（集成工作区强制严格模式）**：
   ```bash
   python3 scripts/check-fairplay-identity-host.py --require-adt
   python3 scripts/check-vmm-hide-policy-host.py --require-kernel-matcher
   python3 scripts/check-fairplay-diag-export-host.py
   python3 scripts/check-dt-miss-export-host.py
   python3 scripts/check-boot-watchdog-policy.py
   python3 scripts/check-log-formats.py
   ```
   - 说明：`--require-adt` 要求同级 `UniXNU`、`dtc` 以及可用的精确固定 SoC 内容（`--out-dir` 缓存 `feeds.resolve_soc()` 在提供时优先，否则可回退至显式或默认 `--soc-dir`；当存在有效缓存检出时并不要求同级 SoC 仓库存在；若同级 SoC 检出 `HEAD != pin` 或脏但包含固定提交，可经 `git archive <pin>` 物化精确固定树通过；仅在缺依赖或无法取得/物化精确固定提交内容时硬失败）；`--require-kernel-matcher` 要求 `UniXNU` `macos-vmm-present-proc-filter.patch` 就绪并运行真实内核匹配器（缺补丁直接失败）。无上述参数时保留明确标注的独立开发降级模式；在集成工作区及提 PR 前**必须**执行严格模式。
   - **为何本阶段本地严格执行不可省略（WSL CI 覆盖边界）**：本任务保持根仓 `scripts/wsl-ci/*` 不动；当前远端 WSL CI 的 `unixnu-sheng-host` 套件固定枚举 **17** 个板级测试脚本（包含 `check-vmm-hide-policy-host.py`，但**未纳入** `check-fairplay-identity-host.py` 与 `check-fairplay-diag-export-host.py`），且 `scripts/wsl-ci/wsl-ci.sh` 当前未同步 `UniXNU-sm8550-common`。因此必须在本阶段于集成工作区本地严格执行上述全部检查。
   - 同时确认主机测试脚本支持 `CXX` 环境变量及 `clang++` 缺失时回退 `c++`（保持跨编译器可移植性）。
2. **真实 XNU/内核头文件编译校验**：
   - 参照 `scripts/build-gop-legacy-display-27.py` 的实际 arm64e 编译参数（XNU 头文件与 macOS SDK 路径），将修改后的 `FairPlayIdentity.cpp`、`BootDiagExport.c`、`BootWatchdogPolicy.c`、`ShengEthernet.cpp` 编译到独立临时目录（**严禁**覆写 `/Volumes/UniXNUBuild` 既有构建产物）。
   - **编译门禁标准**：相对基线 `5d7e016` **零错误、零新增警告**，且 `FairPlayIdentity.o` 符号导入在 `kernel.macho` 中 0 缺失、`_sheng_fp_product_id_proc_hits` 强导出并被 `BootDiagExport.o` 弱导入：
     - `FairPlayIdentity.cpp`、`ShengEthernet.cpp`：**0 警告**；
     - `BootWatchdogPolicy.c`、`BootDiagExport.c`：**0 新增警告**（基线 `5d7e016` 既有 7 条 `-Wshadow` 继承警告——局部 `total` 与 `bsd/sys/vmmeter.h:139` 冲突，1 条在 `BootWatchdogPolicy.c`、6 条在 `BootDiagExport.c` / `TouchDiagExport.h`）。
3. **提交纪律与 PR 卫生门禁预检**：
   - 逐个文件 `git add`（禁 `git add .`），按上游英文风格提交（如 `feat(macos): scope /product product-id and vmm-hide for locationd`），严禁任何 AI 署名；
   - 运行 `git status -sb`、`git diff --check 5d7e016..HEAD` 与 `git log 5d7e016..HEAD` 确认工作区干净且零私密/零 AI 署名；
   - 显式运行 `scripts/pr-ci-gate.sh` 新增行私密正则预检（覆盖芯片号赋值、私钥头与 GitHub token 模式），确认 `git diff 5d7e016..HEAD` 命中数为 `0`。

---

## 阶段 3：独立只读交叉审查门禁

1. 由独立只读审查者针对 `UniXNU-sheng-pr-macos-locationd` 的完整 `git diff 5d7e016..HEAD`、相关修改文件以及本计划/设计文档执行逐轮只读审查（不修改仓库文件）。
2. 审查重点覆盖：
   - IOKit 锁安全与防递归（`PLOCK` 持有期禁 `RLOCK`/禁 `getName()`/禁 `fromPath()`/禁递归 `getProperty(const char *)`、`copyProperty(sym)` + `OSSafeReleaseNULL`、`KERN_SUCCESS`/`KERN_NOT_FOUND`/`KERN_FAILURE`、早启与 `current_task()`/`current_proc() == NULL` 安全）；
   - ADT `/product/name` 8 字节 `"product\0"` `OSData` 语义、板级唯一性前提注释及生成 ADT 回归检查；
   - 懒缓存 `OSSymbol`、标量原子缓存与 `product-id-procs` 5 态共享 257 B 解析器的并发内存序、超长拒收（状态 4 vs 策略禁用状态 3）与内核栈开销；
   - 隔离不变量（`Photos`/`WindowServer`/`ioreg` 无条件永久排除，`unique-device-id` 严格隔离，进程名 `p_name[33]`/`p_comm[17]` 截断边界准确且 9 字节 `"locationd"` 无截断，回退开关 `0`/`none` 有效）；
   - 缓冲区与字节预算（`vmm-hide < 256 B`、`PE_builtin_boot_args < 1024 B`、`SHENG_FAIRPLAY_DIAG_TEXT = 768 B`、`BootDiagExport.c` `PE_parse_boot_arg_str`）与 `NativeSandboxGrantProcess` 匹配语义（`proc_selfname(name, 17)` 从 `p_name` 拷贝最多 16 B，`< 16` B 词条精确匹配、`>= 16` B 词条比对前 16 B，9 字节 `"locationd"` 精确匹配）；
   - 真实内核头编译门禁、主机 C++ 夹具与 ASan/UBSan 覆盖度、隐私红线与零 AI 署名。
3. **放行标准**：
   - 若发现任意阻断项（Blocker）、主要缺陷（Major）或可执行次要缺陷（actionable Minor），修复后复跑阶段 2 全部测试与编译校验并重新提交下一轮审查；
   - 直至独立只读交叉审查达到**零未解决阻断项、零主要缺陷且零未处理可执行次要缺陷**，且全部主机测试、编译校验与文档隐私/准确性审计均通过；
   - 审查收口后再统一更新 `HANDOFF.md` 并在根仓库提交设计文档、计划文档与交接记录。

---

## 阶段 4：主线稳定后的整合与 OTA 打包（须经用户批准）

1. 待当前 `sync-20261226` 主线与平板 `0.0.4` / `dpu-layers` 验收稳定后，将 `feat/macos-locationd` 审定提交 cherry-pick 至 `sync-20261226/UniXNU-sheng`（`feat/sync-20261226`）。
2. 如外置构建盘未挂载，先挂载 `/Volumes/12873/UniXNU-build.sparsebundle`。
3. 在独立输出目录构建新版 macOS 27.3 RELEASE 内核与 payload（`--os macos-27`、`SHENG_RAM_GB=12`，保留既有运行库，遵循 `payload.py` 1,000 B 命令行上限及 OTA 995 B / 1,016 B 约束，构建结束后立即还原临时拷入的本机根卷策略文件并验证 `git status` 干净，不覆盖历史版本基线）。
4. **离线二进制审计**：
   - 检查 `kernel.macho` 符号与字符串：`sheng_fp_product_id_proc_hits`、`product-id-procs`、含 `,locationd` 的 `vmm-hide`、含 `,locationd` 的 `NativeSandboxGrantProcess`；
   - 解析 `unixnu.toml`（TOML 解析而非整文件字节上限），核验：`[boot].default == "xnu"`、每个普通条目 `args` `<= 995` UTF-8 字节且不含裸 `data-reset` 词条与 `data-reset=` 赋值、`data-reset` / `data-reset=` 仅出现在明确需确认安装条目的 `confirm_args` 内、且每条合并确认命令行 `<= 1,016` 字节（同时满足 `payload.py` 普通命令行 `<= 1,000` B 上限）；
   - 打包并通过 `ota-publish.py verify`（Ed25519 签名 + SHA-256 校验）；
   - 仅在用户明确批准后再切换局域网 OTA 服务。

---

## 阶段 5：上机验收矩阵（`Not run on hardware` — 仅在用户授权后执行）

> 采集与记录规则：所有实机日志仅在本地核验，**严禁**将真实地理坐标、周边 SSID、BSSID、MAC 地址、局域网 IP 或 SSH 凭据写入文档、提交说明或 PR。

| 序号 | 验收维度 | 实机核查方式 | 通过标准 | 失败回退手段 |
| --- | --- | --- | --- | --- |
| **V1** | 遥测与双路径隔离校验 | ① 受控非白名单测试进程解析并校验 `IODeviceTree:/product` 节点，先读取已知 `"name"` 属性作为正向对照并记录其 registry ID，再调用完整 4 参数 `IORegistryEntryCreateCFProperty(productEntry, CFSTR("product-id"), kCFAllocatorDefault, 0)`，前后比对 `kern.unixnu_dt_miss` 与 `kern.unixnu_fairplay_diag`；② 单独执行 `ioreg -p IODeviceTree -n product` 核验序列化属性字典无全局写入；③ 尽量在 `locationd` 首次相关查询前开始采样 `kern.unixnu_fairplay_diag`，同轮记录 `product_id_hits` 增量与 `locationd` 扫描/定位行为（若遇已预热缓存或并发无关活动则判为未决并在受控条件下复测） | 非白名单正向对照读 `"name"` 成功、完整 4 参数 `IORegistryEntryCreateCFProperty` 返回 `NULL`、同时 `kern.unixnu_dt_miss` 新增该 registry ID 的 `"product-id"` 缺失记录且 `product_id_hits` 增量为 `0`；`ioreg` 字典不含 `product-id`；`vmm_hide` 含 `locationd`；受控触发定位同轮 `product_id_hits` 增量 `> 0` 且与主动扫描/定位激活对应（注：`product_id_hits` 为汇总计数，不单独标识具体请求进程） | 对比 V6 `product-id-procs=0` 验证回退归零 |
| **V2** | `locationd` 主动扫描与定位收敛 | 已授权客户端触发 `CLLocationManager.startUpdatingLocation()`，同步观察 `airportd` 与定位回调 | 不再 1–4 ms 报 `kCLErrorLocationUnknown`（`Code=0`）；`airportd` 出现 `[SCAN]` 主动扫描；成功返回有效定位回调（仅记录成功/耗时/精度量级） | 抓只读 `locationd`/`airportd` 日志排查剩余缺项 |
| **V3** | 系统应用端到端验证 | 打开 Maps.app、Weather.app 与系统设置自动时区 | 蓝点定位、当前位置天气与自动时区识别可用 | 按具体消费进程核查是否涉及其他权限/依赖 |
| **V4** | `Photos.app` HDR 零回归（红线） | 打开 `Photos.app` 浏览图库与大图，观察崩溃日志 | 无 `CAMetalLayerInvalid` 崩溃、无异常 XDR/HDR 触发 | 立即传 `product-id-procs=0` 隔离验证 |
| **V5** | 关联子系统与睡眠回归 | 复核 Apple Music/FairPlay、iMessage/APNS、AirPlay/AirDrop、Wi-Fi 控制中心响应及合盖休眠唤醒后重新定位 | 零死锁、零功能退化、唤醒后定位可恢复 | 必要时切回前版 OTA 备份 |
| **V6** | 禁用策略对照（首次上机定型**必选**） | 命令行传 `product-id-procs=0` 重启对照（含空格占 **`+19 B`**，追加到默认 914 B 命令行后为 **`933 B`**，因内核缓存而在**下次重启生效**，不影响 `vmm-hide`） | `product_id_hits` 保持 `0`（增量 `0`）、`locationd` 退回无 Wi-Fi 定位提供者状态、`FairPlayIOKit` 与 `Photos.app` 不受影响 | 移除 `product-id-procs=0` 并重启即恢复默认 `"locationd"`（若需同步回退 `vmm-hide`，须腾出命令行空间或重编内置 `PE_builtin_boot_args`） |

---

## 阶段 6：上游 `UniXNU-sheng` PR 提交清单（硬门禁，待用户当次确认）

按 [`docs/workflow.md`](../../workflow.md) 执行：

1. **提取干净上游分支**：从最新 `upstream/main` 创建独立 PR 工作树与分支（如 `feat/macos-locationd`），仅合入定位修复提交，剥离任何仅属本机 12 GiB 的配置。
2. **更新 `porting.toml` 并通过 `porting-record` 检查**：
   - 运行 `python3 UniXNU/scripts/porting-record.py check --device <PR工作树> --base upstream/main`；
   - 针对所有命中的区域（预计包含 `diagnostics`、`network`，以及可能因脚本通配符命中的 `gpu`/`input`——以检查脚本实际报告为准），在代码提交完成后**另起一条 `docs(porting): ...` 追加提交**，更新对应 `findings` 与 `[[area.evidence]]` 并填入代码提交的 40 位小写十六进制 SHA（严禁 `--amend`）；
   - 再次运行 `porting-record.py check` 确认退出码为 `0`。
3. **强制本地 CI 门禁与当前 WSL CI 覆盖边界补充**：
   - 执行统一门禁脚本：
     ```bash
     ./scripts/pr-ci-gate.sh UniXNU-sheng <PR工作树> --fetch
     ```
     必须看到退出码 `0` 与 `STATUS: PASS`（若 `ssh wsl` 不可达，立即停下来告知用户，严禁跳过门禁）。
   - **当前 WSL CI 覆盖边界（本任务保持根仓 `scripts/wsl-ci/*` 不动，避免影响主线远端 CI 服务）**：当前已入库的 `scripts/wsl-ci/ci_server.py` 中 `unixnu-sheng-host` 固定枚举 **17** 个板级测试脚本，包含 `check-vmm-hide-policy-host.py`，但**尚未纳入** `check-fairplay-identity-host.py` 与 `check-fairplay-diag-export-host.py`；且 `scripts/wsl-ci/wsl-ci.sh` 当前未同步 `UniXNU-sm8550-common`，远端 WSL 容器内既无该同级仓也无缓存固定 SoC 检出（生成 ADT 解析需二者之一提供精确固定 SoC 内容）。
   - **本地严格模式强制补跑（提 PR 前必跑并写入 PR 验证记录）**：除上述 `./scripts/pr-ci-gate.sh`（17 项 WSL `unixnu-sheng-host`）外，必须在集成工作区本地对 PR 工作树执行并全部通过：
     ```bash
     python3 <PR工作树>/scripts/check-fairplay-identity-host.py --require-adt
     python3 <PR工作树>/scripts/check-fairplay-diag-export-host.py
     python3 <PR工作树>/scripts/check-vmm-hide-policy-host.py --require-kernel-matcher
     ```
     （将两项 FairPlay 检查注册进 `scripts/wsl-ci/*` 及同步 `UniXNU-sm8550-common` 留作独立 CI 基础设施跟进项，不在本任务中改动共享远端 CI。）
4. **用户授权后推送与开 PR**：
   - 取得用户当次同意后执行 `git push -u origin <branch>` 与 `gh pr create`；
   - PR 说明严禁包含 AI 署名、私密信息或本地镜像名，并明确拆分记录：WSL `pr-ci-gate.sh`（17 项 `unixnu-sheng-host`）、本地严格模式主机验证（`check-fairplay-identity-host.py --require-adt`、`check-fairplay-diag-export-host.py`、`check-vmm-hide-policy-host.py --require-kernel-matcher`）、arm64e 内核头编译校验，以及硬件状态（未上机标 `Not run on hardware`）；
   - 开 PR 后立即运行 `gh pr checks` 复核远端 CI。
