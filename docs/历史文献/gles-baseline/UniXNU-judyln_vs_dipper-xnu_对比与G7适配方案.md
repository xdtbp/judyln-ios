# UniXNU-judyln 与 dipper-xnu 对比分析
## 兼 LG G7 ThinQ（judyln）适配路线

> 分析对象：`UniXNU-judyln-main.zip`、`dipper-xnu-main.zip`、`boot-judyln.img`
> 分析方式：源码/文档通读 + `boot-judyln.img` 逐层二进制解析（boot 头 → BootShim → FV → LZMA 内层 FV → FFS 驱动清单 → 尾部 FDT）
> 日期：2026-10-30

---

## 0. 一句话结论

**两个项目不在同一层。** `UniXNU-judyln` 是一套「新内核（Darwin 23 / XNU 10063）、无系统、只有平台骨架」的 **bring-up 工程**，它的 judyln 化目前只做到给 ADT 改了身份字符串；`dipper-xnu` 是一套「旧内核（XNU 8796）、8 万行板级补丁 + iOS 16.5 用户态、能进桌面」的 **整机可用性工程**。

对 LG G7 的正确打法是 **串联而非二选一**：

```
现有 boot-judyln.img（Renegade/edk2-sdm845 固件）
        ↓ 先接 UniXNU 平台阶段（改动小、失败安全、G7 有物理串口）
        ↓ 再接 dipper 的 xnuloader / payload / 用户态工具链
        ↓ 最后才谈 dipper 的 GPU / 触摸 / iOS 用户态移植
```

不要做的两件事：**不要把 dipper 的「改 GPT 建 darwin 分区」方案直接套到 G7**（A/B 布局 + 官方已关闭解锁 + fastboot 不可靠）；**不要把 `xnu-mi8.patch` 直接套到 judyln**（板级常量几乎全部不同）。

---

## 1. 三个输入文件的实测事实

### 1.1 `boot-judyln.img` 到底是什么

用 Android boot header v1 解析后逐层拆开，结论是**一份 Renegade 风格的 edk2-sdm845 judyln UEFI 固件**，不含任何 XNU 侧组件。

| 层 | 偏移 / 大小 | 内容 |
|---|---|---|
| Android boot header | `0x0`，page=2048，header v1 | magic `ANDROID!`，cmdline 为空，ramdisk_size=1（等于无 ramdisk） |
| gzip 流 | `0x800` 起，5,447,946 B | 解压后 6,291,456 B（`0x600000`） |
| ├ BootShim | 解压体内 `0x0 – 0x8000` | `ARMd` 魔数 @+56，标准 Renegade BootShim，**无 `XNUP` 魔数**（未打 dipper 的 payload 补丁） |
| └ 固件卷 FV | 解压体内 `0x8000` 起，`0x5F8000` | FV 头 `_FVH` @`0x8028`，文件系统 GUID `5473C07A-…` |
| 　└ FV 镜像文件 | 外层 FV 内 `0x11920` | GUID `9E21FD93-…`（FFSv3），section 为 GUID 定义压缩 → **LZMA**（GUID `EE4E5898-…`） |
| 尾部 FDT | gzip 流之后，721,936 B | `model = "Qualcomm Technologies, Inc. SDM845 V2.1 - LG Electronics, judyln_lao rev_1.0"`，`compatible = qcom,sdm845-mtp` |

内层 FV 解压后 27,405,512 B（26.1 MiB），含 **80 个 FFS 文件、72 个带 UI 名**。与适配直接相关的：

| 类别 | 存在的组件 |
|---|---|
| 存储 | `UFSDxe`、`DiskIoDxe`、`PartitionDxe`、`Fat`、`FvSimpleFileSystem` |
| USB | `UsbfnDwc3Dxe`（设备模式，fastboot 服务的基础）、`XhciDxe` + `XhciPciEmulation` + `UsbMassStorageDxe`（**主机模式，可读 U 盘**）、`UsbConfigDxe`/`UsbInitDxe`/`UsbMsdDxe` |
| 显示 | `SimpleFbDxe`、`GraphicsConsoleDxe`、`LogoDxe`（6.2 MB，内置开机 logo）、`ConSplitter`/`ConPlatform` |
| 输入 | `ButtonsDxe`（音量/电源键选菜单）、`UsbKbDxe`、`UsbMouseDxe` |
| 平台 | `sdm845Dxe`、`ChipInfo`、`ClockDxe`、`RpmhDxe`、`PmicDxe`、`SPMI`、`I2C`、`DALTLMM`、`HALIOMMU`、`KernelFdtDxe` |
| 应用 | `SimpleInitMain`（7.9 MB）、`LinuxSimpleMassStorage`（5.4 MB）、`Shell`、`UiApp`、`SetupBrowser` |
| **缺失** | 无 `XnupLoader`/`UniXNUDxe`/`DarwinBoot`/`LinuxLoader`，无独立 SD/MMC host DXE |

三点直接推论：

1. **它就是 UniXNU 文档里说的 Route A 固件提供者**，且已含 SimpleInit 全套 + USB gadget，功能上完全够用；缺的只是「谁来加载 XNU」。
2. **它不能临时 `fastboot boot` 出 XNU**：固件里没有任何 XNU 加载器，BootShim 也没打 `XNUP` 补丁，尾部 payload 无处可去。
3. `KernelFdtDxe` + 尾部 FDT 说明它走的是「固件自带/追加 DTB」路线，这正好可以和 UniXNU 的 ADT 生成器对接做对照验证。

### 1.2 从 FDT 读出的硬件基线（可核实部分）

| 项 | 值 | 意义 |
|---|---|---|
| `/memory` | `0x0 + 0x80000000`（低 2 GiB）+ `0x1_00000000 + 0x1_80000000`（高 6 GiB） | **与 G7 实际 4/6 GiB 配置矛盾**，见 §6.3 风险 R1 |
| 触摸 | `synaptics_s3707@20` @ `i2c@a98000` | **与 polaris 的 S3330 同一条 SE14（0xA98000）、同一地址 0x20** |
| 显示 | `qcom,mdss_dsi_sw49410_dsc_1440_3120_cmd`（另有 sw49408/49409 变体） | 1440×3120、**DSC 压缩 + command mode** |
| Wi-Fi / BT | `qcom,icnss@18800000`、`qcom,btfmslim_slave/wcn3990` | 与 dipper 同为 WCN3990 |
| 存储 | `ufshc@1d84000` + `ufsphy_mem@1d87000`（`qcom,ufs-phy-qmp-v3`） | SDM845 标准 UFS 2.1 控制器 |
| GPU | SDM845 / Adreno 630（与 dipper 同代） | 可参考 dipper 的 A630 路线 |
| 其他 | `goodix,fingerprint`、`qcom,ipa_fws`、`venus`、`spss`/`turing`/`lpass`/`mss` | 基带/DSP/摄像头全在，但都属后期 |

---

## 2. 项目 A：UniXNU-judyln

### 2.1 功能定位

UniXNU 体系下的 **SDM845 设备移植仓**，从 `UniXNU-polaris`（小米 MIX 2S）派生而来。目标不是「能用的系统」，而是把移植从旧的 **ABL-shim 链**（Android boot.img + 自定义 shim 继承 ABL framebuffer/UFS + 伪造 iPhone X 身份 + 93 个 XNU-8796 补丁）迁移到 **UEFI → UniXNU 菜单 → DarwinBoot → 源码内核** 的新链上，并把里程碑定在「平台阶段」。

polaris 上的实测终点是刻意设计的边界：

```
Failed to mount root device @IOKitBSDInit.cpp:984
```

能跑到这句 panic 本身就是证明集：`bsd_init` 没有可用的 timer 中断和调度器就跑不到这里，所以真机上的 GIC / PPI-19 虚拟定时器路径是被「执行」证明的，不是被声称的。

### 2.2 主要结构

```
board.toml                 声明式板级描述（payload 大小、dram_size、kernel_args、ADT 工具、prelink 目标）
configs/polaris_defconfig  功能开关（DT platform expert / ArmCpu / Native PAN / source corecrypto / Native UFS / DT panic region）
drivers/ArmCpu             timer PPI 从 ADT 读取 + 心跳探针
drivers/DarwinBoot         上 bank 分配窗口（/chosen/darwinboot-memory-range）+ PackedRamdisk
drivers/ShengUfs           NativeUfs（只读 GPT/UFS 探测、RootLayout/RootWindowRead/SmmuTakeover）
scripts/                   ADT 生成（polaris/judyln）、ESP 组装、内核构建、CPU 前缀校验、entry-probe、FIPS 重封印
tests/                     ADT 二进制 ABI 测试、clang timer/window 测试
.github/workflows/         checks（host+EFI/QEMU）、kernel（macOS 源码内核）、esp-image、disasm（按需反汇编）
research/                  uefi-firmware-plan.md（Route A/B）、root-stage-plan.md（mockfs / 原生 UFS 两条路）
upstream.json              上游四仓提交锁定（UniXNU 37987aea / ArmCpu / DarwinBoot / mu_basecore）
```

### 2.3 技术栈

| 层 | 选型 |
|---|---|
| 内核 | XNU 10063（Darwin 23），BCM2837 4 KiB 页机器配置，源码 corecrypto/pthread，ARM DT platform expert |
| 构建 | UniXNU 构建驱动（Python `unixnu`）+ clang/lld；内核构建依赖 **macOS runner**；板级驱动用 Python 生成归档 |
| 固件侧 | EDK2 / Microsoft Mu_Basecore；UniXNU.efi（启动管理器）+ DarwinBoot.efi（iBoot 角色） |
| 板级数据 | 自研 **ADT**（Apple Device Tree）生成器，声明 GIC/时间基准/PSCI/内存窗/CPU 拓扑 |
| 验证 | QEMU virt + AAVMF（每个内核构建后跑 `check-platform-kernel.py`）+ 真机临时 `fastboot boot` |
| 证据纪律 | 三级分离：**device**（真机）/ **CI**（编译链接）/ **offline**（主机测试），文档里从不混用 |

### 2.4 已完成 / 未完成

| 已完成（有证据） | 未完成 |
|---|---|
| polaris 真机跑通全链到 root mount 边界（截图证据） | judyln 上**零真机验证** |
| 修掉两个 UniXNU 通用 bug（见 2.6） | 无 root（无存储驱动、无 ramdisk root） |
| ADT 生成 + ABI 测试 + CPU 前缀 fail-closed 校验 | 无用户态（prelink/Apple 身份是「未来决策」） |
| QEMU 十项 EFI 用例 + 内核 timer IRQ 前进检查 | 无触摸/显示/GPU 驱动 |
| 引导事件探针 + 屏幕 panic + FIPS 自动重封印 | 无 judyln UEFI 固件（Route B 的 `judylnPkg` 不存在） |

### 2.5 优点

1. **工程纪律是全行业少见的**：`check-cpu-prefix.py` 的 fail-closed（只允许一个 `cpus=`、禁 `cpumask`、要求 MPIDR 前缀连续）、「编译成功绝不表述为硬件执行」、「不改写他人证据」，这套规矩直接可以当验收标准用。
2. **内核路线干净**：Darwin 23 + 源码 corecrypto/pthread + DT platform expert，补丁量比 8796 时代低一个数量级，长期可维护性远好于 dipper。
3. **启动链不依赖 ABL**：UEFI 提供 GOP/UFS/按键，DarwinBoot 只负责「按 ABI 交接 + 校验」，职责切得干净。
4. **声明式板级描述 + 生成器**：`board.toml` + `make-*-adt.py` 让「换机型」变成改数据而不是改 C 代码。
5. **两个通用 bug 的修复对整个生态有外部性**：BCM2837 固定 panic-log 地址 `0x3c0fc000` 在 SDM845 上是 bus-error 死区（QEMU 宽容所以 CI 全绿、真机全死）；后处理改 `__text` 会让 FIPS POST 的 HMAC 失配。

### 2.6 缺点与潜在问题

| # | 问题 | 影响 | 建议 |
|---|---|---|---|
| A1 | **名不副实**：仓库叫 judyln，`board.toml` 的 `name/description/kit` 仍是 `polaris` / `Xiaomi Mi MIX 2S`，defconfig 叫 `polaris_defconfig` | 极易误用 polaris 常量；新人无法判断当前板级 | 见 §8 P0-1 |
| A2 | judyln 化只做了 `scripts/make-judyln-adt.py`：用 `importlib` 加载 polaris 脚本再 **monkey-patch 全局**（`_polaris.SILVER_HZ`、`_polaris.node`） | 脆弱、副作用式配置；改 polaris 会静默影响 judyln | 抽 `sdm845_common.py` + 每机型一份 data 文件 |
| A3 | 内存常量是硬编码推断（`DRAM_SIZE_4 = 0x7CC00000`，注释称 G710EM 4 GiB 止于 `0x1_80000000`） | 6 GiB 机型（G7+ / G710EAW 等）会算错窗口；与固件 DTB 的 8 GiB 描述冲突 | 改为从 UEFI `GetMemoryMap` 取，ADT 只做「下限/上限约束」 |
| A4 | **无串口**（沿用 polaris 的 `serial=0`），全部诊断靠屏幕像素/panic 屏 | 每次试错成本 = 一次真机重启；bisect 靠「8 秒后 PSCI 复位」这种笨办法 | judyln 有 UART，应第一时间接上（§6.4） |
| A5 | Route A 依赖第三方 edk2-msm 固件，Route B（`judylnPkg`）需数周 | 无法 `unixnu build firmware` 端到端 | 先用现有 `boot-judyln.img` 落地（§6） |
| A6 | 无 root 阶段 → `ShengUfs` 已有代码但未接 | 距离「有用」还差一整段 | 按 root-stage-plan 的 Option A（mockfs）先通管道 |

---

## 3. 项目 B：dipper-xnu

### 3.1 功能定位

面向 `dipper`（小米 8，SDM845）的 **「iOS 16.5 用户态 + XNU 内核」整机移植**，基于 HackiOS 派生。目标明确是可用性：SpringBoard 桌面、A630 GPU 渲染、触摸、亮度/锁屏、手电筒/振动/音量/电量、WCN3990 Wi-Fi + Safari。

### 3.2 主要结构

```
patches/
  hackios-kernel.patch   1,597 行  —— LinuxKPI「lx」层 + ath10k 接入 + xnuloader + xnu-build.sh
  hackios-userland.patch 2,060 行  —— 用户态适配
  xnu-mi8.patch         21,727 行  —— 831 KB，板级驱动主体（redwood_* + mi8_*）
  edk2-sdm845.patch        110 行  —— 设备 DSC/FDF + BootShim XNUP 补丁 + platform.sh 拼接
  simpleinit.patch / unixnu.patch   —— 小改
bootloader/uefi/XnuLoaderPkg/        XnuLoaderDxe（把 loader.efi 注册成 Boot####）+ uefi-compat（AsmMacroLib/FdtLib 转接头）
tools/                               prepare.py、prepare-ios.py、mk-ath10k.sh 驱动、build-userland.sh、
                                     pack-darwin.py、build-payload.py、build-loader-uefi.sh、check-sdk.py
system/userland{,-wifi}/             launchd job 与 Wi-Fi plist 模板
docs/                                BUILD / INPUTS / INSTALL / EXISTING_INSTALL / USERLAND / VALIDATION / STATUS / REPRODUCTION / GPU_LICENSE / LICENSE_REVIEW
LICENSES/ + license-inventory.json + source-manifest.json + SHA256SUMS + upstream.lock.json
```

`xnu-mi8.patch` 触及的关键文件（说明它的「驱动模型」）：

```
bsd/dev/mi8_fts.c          触摸（FocalTech）
bsd/dev/mi8_adreno.c       GPU + mi8_a630_hw_init.inc（从 Linux 7.2.10 搬来的 A630 初始化表，GPL-2.0）
bsd/dev/mi8_rproc.c        remoteproc（modem/WCN3990 上电）
bsd/dev/mi8_glink.c        GLINK 传输
bsd/dev/mi8_wlfw*.c        WLFW QMI 服务（固件下载）
bsd/dev/mi8_hostsvc*.c     host service
bsd/dev/redwood_*.c        HackiOS 的通用外设框架（input/ufs/net/adreno/cpufreq/haptic/torch/battery/buttons）
bsd/dev/redwood_lx.c       LinuxKPI（lx）内核层入口
iokit/Kernel/MiniIOMobileFramebuffer.cpp、MiniIOSurface.cpp、RedwoodGPU.cpp
osfmk/arm64/gic_v3_irq.c、osfmk/arm/io_map.c、osfmk/arm64/loader_return.c
```

### 3.3 技术栈

| 层 | 选型 |
|---|---|
| 内核 | XNU 8796.121.2（HackiOS 基线，`xnu-mi8.patch` 不能套原版 XNU） |
| 用户态 | iOS 16.5（20F66，iPhone10,3/10,6 身份），APFS 根卷 + 2 个 cryptex，装进独立 `darwin` 分区 |
| 图形 | 内核 Adreno + 用户态 **Mesa / freedreno**（`FD_MESA_DEBUG=sysmem`） |
| 无线 | **FreeBSD 15.1 LinuxKPI 移植进 XNU**（`wifi/lx`），直接把 Linux 7.0.14 的 ath10k 编进内核，QMI 换成自写 WLFW 桥 |
| 固件 | edk2-sdm845（Renegade）+ BootShim（打了 XNUP payload 补丁，落到 `0xF0000000`）+ XnuLoaderDxe |
| 载荷传输 | xnuloader 以 **USB fastboot 服务**运行：`fastboot oem ramdisk / stage flashboot.apfs / stage payload.bin / oem run` |
| 构建主机 | **Linux x86_64**（Ubuntu 26.04），Theos + iPhoneOS16.5 SDK |

### 3.4 启动流程（实测可用）

```
fastboot boot boot-dipper.img          # UEFI + BootShim（含 XNUP payload）
  → xnuloader（product=xnuloader，USB gadget 起 fastboot 服务）
  → fastboot oem ramdisk               # 进入 RAM 启动模式
  → fastboot stage flashboot.apfs      # 小启动卷
  → fastboot stage payload.bin         # XNUP 容器：kernel.macho + root.apfs + bootargs
  → fastboot oem run
  → XNU → 挂载 darwin 上的 APFS 根 → launchd → SpringBoard
```

### 3.5 优点

1. **真正端到端可用**：能进桌面、能上网、能触摸调亮度。这是 UniXNU 那条线目前完全没有的。
2. **工程化程度高**：上游提交锁定、逐文件 SHA256、`source-manifest.json`、`license-inventory.json`、许可逐文件审查（连 ath10k 每个文件的 SPDX 头都要验）。
3. **RAM 启动流程是极好的迭代机制**：`oem ramdisk / stage / run` 全程只写 RAM，`--seconds` 限时 60–1800 s，`loader_return_after` 到点自动回退，避免把设备留在半死状态。
4. **走 LinuxKPI 复用 Linux 驱动**：ath10k 这种「协议栈巨大、板级差异小」的驱动，直接复用比重写划算得多；44 MiB 连续内存那个 bug 的修法（modem 线程启动前预留）也说明这条路是可调的。
5. **文档是面向操作者的**：不是「作者的心路历程」，而是「先读自己的 GPT、再按变量模板执行、回读 SHA256 才算成功」。

### 3.6 缺点与潜在问题

| # | 问题 | 影响 | 建议 |
|---|---|---|---|
| B1 | **`xnu-mi8.patch` 21,727 行 / 831 KB，与 8796 死绑** | 无法 rebase 到新 XNU；每条上游修 bug 都是手工重打 | 按子系统拆补丁 + 标每 hunk 的板级依赖（§8 P1-3） |
| B2 | **许可纠缠**：A630 初始化表是 GPL-2.0，内核主体是 APSL，Mesa 是 MIT | 组合分发条件未解决（仓库自己承认 `GPU_LICENSE.md` 未闭环） | 公开发布前必须出结论；内部分发也建议隔离 |
| B3 | **身份/版本锁死**：iOS 16.5 + iPhone10,3/10,6 + trustcache/cryptex 偏移 | 升级无路；换机型要重算全部偏移 | 把身份与偏移收敛成一份机型配置 |
| B4 | **分区参数硬编码**：`loader.c` 的 `BLOCK_DARWIN_*`、`redwood_ufs.c` 的 `UFS_DARWIN_*`，公开版 GUID 全零占位 | 换布局必须人工核对 + 重编译内核与 loader；极易踩错 | 用 UniXNU 的 board.toml + 生成器思路（§8 P1-1） |
| B5 | **bootargs 上限 608 字节**（`build-payload.py` 里是硬检查） | 功能一多就挤爆；靠前缀拼接腾挪 | 改成结构化参数字典 + 序号化 key |
| B6 | **无模拟器回归**：每次验证都要真机 + 完整重启（GPU SMMU/基带退出恢复未解决） | 迭代周期以「重启」为单位 | 引入 QEMU/离线检查（UniXNU 的 A2 经验） |
| B7 | 完整 `xnu all` 目标仍失败（导出检查 + LLDB python 脚本） | 构建未完全收敛，全新环境未验证 | 先修 `all`，再谈「可复现」 |
| B8 | 首次安装（重新分区）未验证，只有「复用已有 darwin 分区」验证过 | 新用户第一条路就是最危险的那条 | 把「已有分区」设为唯一官方路径，直到首次安装有证据 |

---

## 4. 结构化对比

| 维度 | UniXNU-judyln | dipper-xnu |
|---|---|---|
| **目标** | 平台里程碑（内核跑到 root mount 边界） | 整机可用（SpringBoard + GPU + 触摸 + Wi-Fi） |
| **内核** | XNU 10063 / Darwin 23，源码 corecrypto+pthread，4 KiB 页 | XNU 8796.121.2 + HackiOS，无源码 corecrypto |
| **补丁量** | 上游 patch overlay + 3 个驱动 override（千行级） | 约 2.5 万行板级补丁（831 KB 单文件） |
| **构建主机** | 内核需 **macOS**；EFI/QEMU 在 Linux | 全流程 **Linux**（Theano/Theos + iOS SDK） |
| **固件** | 依赖 edk2-msm（Route A）/ 待做 `judylnPkg`（Route B） | edk2-sdm845 + 自研 XnuLoaderDxe + BootShim XNUP 补丁 |
| **加载器** | UniXNU.efi（菜单）+ DarwinBoot.efi（iBoot 角色，校验+交接） | xnuloader（USB fastboot 服务端）+ XnuLoaderDxe 注册 Boot#### |
| **载荷来源** | ESP 上的 `EFI/UniXNU/Payloads/*` | 主机 `fastboot stage` 推入 RAM |
| **根文件系统** | 无（设计如此） | darwin 分区上的 APFS + 2 cryptex |
| **用户态** | 无 | iOS 16.5 |
| **驱动模型** | Darwin 23 原生（IOKit + DT platform expert） | HackiOS 混合：原生 + **LinuxKPI(lx)** + Linux 移植表 |
| **GPU** | 无 | A630 + Mesa/freedreno（可用但卡顿/功耗高） |
| **存储** | NativeUfs 只读探测（未接 root） | redwood_ufs/ufshc 读写 darwin 分区 |
| **诊断通道** | 屏幕（panic 屏 + 事件探针），无串口 | 屏幕 + fastboot `getvar result` / `oem log` / `get_staged` |
| **验证方式** | QEMU 先跑 + 真机临时 boot，证据三级分离 | 真机为主，主机产物 SHA256 + 回读校验 |
| **分区风险** | 低（ESP 刷 userdata，不动 boot/modem/persist） | 高（改 GPT、重建 userdata、首次安装未验证） |
| **许可风险** | 低（BSD-2-Clause-Patent，无 Apple 二进制） | 中高（GPL 表进 APSL 内核 + Apple 二进制/身份） |
| **可维护性** | 高（声明式、少补丁、上游可跟） | 低（单文件巨补丁、上游单点、版本锁死） |
| **当前可用性** | 0（看不到画面之外的任何东西） | 中（能日用但不能当主力） |

### 三条结构性差异（比表格更重要）

1. **「谁拥有板级真相」**：UniXNU 把板级常量外化成 `board.toml` + ADT 生成器（数据即真相）；dipper 把它们埋进 C 宏和 patch（代码即真相）。前者换机型改数据，后者换机型改代码——这就是为什么 dipper 的 INSTALL.md 里有整整一节在讲「人工核对分区参数」。
2. **「补丁堆 vs 少补丁」**：UniXNU 相信「平台支持应该进上游，板级只留 override」；dipper 走的是「一次打通、先能跑」。短期 dipper 赢，长期 UniXNU 赢，而 judyln 正好是那个「必须长期」的机型（官方解锁已关闭、没有售后，只能靠自己维护）。
3. **「失败成本」**：UniXNU 每次失败 = 一次屏幕像素或 panic；dipper 每次失败 = 一次完整重启（GPU/基带状态不恢复）。前者迭代慢但安全，后者迭代快但脏。**judyln 有物理串口，正好能把这个短板补掉。**

---

## 5. 互相借鉴 / 整合的具体方向

### 5.1 UniXNU-judyln ← dipper-xnu（可直接拿）

| # | 借鉴项 | 具体做法 | 价值 |
|---|---|---|---|
| 1 | **xnuloader 的 fastboot 服务模式** | 把 `bootloader/uefi/XnuLoaderPkg` + `loader.efi` 移植进 judyln 固件；`oem ramdisk/stage/run` 协议照抄 | 让 UniXNU 在 G7 上「不写任何分区」反复试内核，比刷 ESP 安全一个数量级 |
| 2 | **BootShim XNUP 补丁** | `tools/BootShim/BootShim.S` 里那段「FD 之后若为 `XNUP` 就拷到 `PAYLOAD_BASE`」，`PAYLOAD_BASE=0xF0000000` | 单文件 boot.img 同时携带 UEFI+loader+内核，摆脱 ESP 依赖（G7 没有现成 ESP 分区） |
| 3 | **`build-payload.py` 的 fail-closed 打包法** | 输入必须存在且非空、APFS 校验 `NXSB`、launchd 路径权限检查、固件逐个 SHA256 回读、输出目录必须不存在、写 `manifest.json` | 给 `make-payload-esp.py` 加同类「拒绝生成半成品」的门禁 |
| 4 | **IPSW 提取 / APFS 打包 / 用户态构建三件套** | `prepare-ios.py`、`pack-darwin.py`、`build-userland.sh`（含 APFS 工具自举） | UniXNU 的 root-stage-plan Option B 直接需要，省一整轮摸索 |
| 5 | **MiniIOMobileFramebuffer / MiniIOSurface 的接口形态** | 8796 ABI 不同，但「framebuffer 服务如何对接 SpringBoard/BackBoard」的组织方式可参考 | judyln 的 SW49410 面板 bring-up 有现成模板 |
| 6 | **WCN3990 的 wlfw/glink/rproc 协议实现** | 同 SoC 同芯片，QMI 服务序列、firmware-5.bin 校验方式可直接对照 | UniXNU 将来做 Wi-Fi 不必从零读高通文档 |
| 7 | **许可清单方法论** | `license-inventory.json` + 逐文件 SPDX 检查（ath10k 那段 shell 就是范例） | UniXNU 一旦引入 Linux 移植代码，必须有同等纪律 |

### 5.2 dipper-xnu ← UniXNU-judyln（补短板）

| # | 借鉴项 | 具体做法 | 解决的问题 |
|---|---|---|---|
| 1 | **声明式板级描述 + 生成器** | 把 `loader.c` 的 `BLOCK_DARWIN_*` 和 `redwood_ufs.c` 的 `UFS_DARWIN_*` 收敛进一份 `board.toml`，生成 C 头 + 校验脚本 | B4（人工核对分区参数），也直接对上 STATUS.md 第 2 条「下一步」 |
| 2 | **fail-closed 检查器族** | `check-cpu-prefix.py`（cpus/cpumask/MPIDR 一致性）、`check-host.py`、`check-efi.py`、`check-platform-kernel.py` | 把「主机成功≠设备可启动」变成 CI 门禁，而不是文档里的一句提醒 |
| 3 | **证据三级分类** | device / CI / offline 分离，文档里每个结论标注证据等级 | 解决 STATUS 里「界面正常≠硬件验收」的表述混乱 |
| 4 | **QEMU 先行回归** | 至少把「内核能进 launchd 之前的所有阶段」放进 QEMU virt + AAVMF | B6（每次都要真机重启） |
| 5 | **FIPS 重封印教训** | 任何修改 `__text` 的后处理（探针、cave）之后必须重跑 integrity seal | 通用工程知识，8796 上同样成立 |
| 6 | **声明的内存窗口而非硬编码地址** | `darwinboot-memory-range` 那种「ADT 声明 + 运行时与真实 conventional memory 求交 + 失败不回退」的写法 | dipper 现在手写 `ufs_shared_pa=0x…`，一旦布局变化就是静默越界 |
| 7 | **文件头身份说明** | 每个 patch/脚本开头写清「基于哪个 commit、改了什么、为什么」 | 831 KB 巨补丁最缺的就是这个 |

### 5.3 应该共建的「SDM845 共享层」

三个 SDM845 移植仓（polaris / judyln / dipper）在重复描述同一批 SoC 常量：

- GICv3：`GICD 0x17A00000` / `GICR 0x17A60000`，stride `0x20000`，虚拟定时器 **PPI 19**
- 时间基准 **19.2 MHz**、PSCI SMC conduit
- CPU 拓扑：A55 `0x000–0x300` + A75 `0x400–0x700`，`reg = core << 8`
- UFS HC `0x1D84000` / PHY `0x1D87000`
- PMIC PMI8998、TLMM 三块 tile 偏移（NORTH +0x500000 / SOUTH +0x900000 / EAST +0x100000）

**建议**：抽一个 `sdm845-common`（TOML/YAML + Python 生成器 + 三方共用的校验器），三仓各自只写「差异项」（内存大小、面板、触摸 IC、分区布局、身份串）。这是本报告里投入产出比最高的一条。

---

## 6. judyln 适配方案（重点）

### 6.1 设备事实基线

| 项 | 事实 | 来源 |
|---|---|---|
| 代号 | `judyln`（LM-G710EM / EMW / AWM，含 G7+ ThinQ） | LineageOS wiki |
| SoC / GPU | SDM845 / Adreno 630 | 同上 |
| 内存 | **4 GiB 或 6 GiB**（按型号/地区不同） | LineageOS（4 GB）、romhaven（4/6 GB）、FDT（声称 8 GB，存疑） |
| 存储 | UFS 2.1 64/128 GB | 同上 |
| 屏幕 | 6.1" IPS LCD **1440×3120**，DSC + command mode（SW49408/49409/49410） | FDT 面板节点 |
| 触摸 | **Synaptics S3707 @ i2c 0xA98000（SE14）地址 0x20** | FDT |
| Wi-Fi/BT | WCN3990（`icnss` + `btfmslim_slave`） | FDT |
| 分区 | **A/B（seamless）**：`boot_a/b`、`dtbo_a/b`、`vbmeta_a/b`、`system_a/b` | LineageOS 安装指令、XDA |
| 解锁 | **官方通道已关闭**；社区方法：EDL 刷 LG V35 的 ABL → `fastboot oem unlock` → 还原 G7 ABL | postmarketOS wiki |
| fastboot | 原厂 ABL **不允许 flash/boot 内核**；部分机器 flash 也不可靠（社区记录） | postmarketOS wiki |
| 串口 | **USB-C SBU1/SBU2 = UART RX/TX**（需 usb-cereal 转接） | postmarketOS wiki |
| 已有固件 | `boot-judyln.img`：Renegade edk2-sdm845，含 SimpleInit 全套 + USB gadget，**无 XNU 组件** | 本文 §1.1 |

> 注意：**judyln 与 polaris/dipper 完全不同的三点是 A/B 分区、官方解锁关闭、有物理串口**。这三点决定了整个方案的安全模型。

### 6.2 兼容性矩阵

| 子系统 | judyln 实际 | UniXNU 现状 | dipper 现状 | 可复用度 |
|---|---|---|---|---|
| CPU/GIC/timer | SDM845 标准，PPI 19 | **已适配**（ADT 生成器已含 judyln 身份） | 已适配（8796 路径） | ★★★★☆ |
| 内存窗口 | 4/6 GiB 两档，上 bank 起点 `0x1_00000000` | 硬编码 4 GiB（`0x7CC00000`） | 手写 `ufs_shared_pa` | ★★☆☆☆ 需按机型取值 |
| 显示 GOP | 1440×3120，SimpleFbDxe 提供 | 无显示驱动（polaris 靠 DarwinBoot 交接 boot_args Video） | MiniIOMobileFramebuffer + DSI | ★★☆☆☆ |
| DSI 面板 | SW49410 DSC cmd mode | — | Mi8 面板（非 DSC） | ★☆☆☆☆ 需重写时序 |
| 触摸 | Synaptics S3707 @ SE14/0x20 | 无（旧链的 S3330 知识在 HISTORY.md 里） | FocalTech（**不可用**） | ★★★★☆（旧链 SE14 总线层）/ ★☆☆☆☆（dipper） |
| Wi-Fi | WCN3990 | 无 | wlfw/glink/rproc + ath10k | ★★★☆☆ 协议可参考，BDF 需本机提取 |
| GPU | A630 | 无 | A630 + Mesa/freedreno | ★★★☆☆ 许可与 OPP 表需重做 |
| 存储 | UFS 2.1，A/B GPT | NativeUfs 只读探测 | redwood_ufs 读写 | ★★★★☆ |
| 电源/电池 | PMI8998，3000 mAh | 无 | redwood_battery | ★★★☆☆ |
| 按键/手电/振动 | LG 专用 GPIO | ButtonsDxe（UEFI 层有） | redwood_buttons/torch/haptic | ★★☆☆☆ |
| 调试 | **物理 UART（SBU1/2）** | 无串口设计 | fastboot 日志通道 | ★★★★★（需新增） |

### 6.3 启动流程设计（三阶段，风险递增）

```
阶段 0  前置条件（不写设备）
  ├ 确认 unlock 状态：fastboot getvar unlocked / fastboot oem device-info
  ├ EDL 备份：abl_a, abl_b, laf_a, laf_b, frp, devinfo, modemst1/2, xbl_a/b, boot_a/b
  └ 记录 GPT（sgdisk --print）与 DDR 实际容量（从 fastboot getvar / Android /proc/meminfo）

阶段 1  UEFI 存活验证（只写 boot_a，Android 保留在 slot b）
  boot_a ← boot-judyln.img
  验收：GOP 出画面（1440×3120）、音量键可操作菜单、SimpleInit 能列 UFS 分区
  回滚：fastboot --set-active=b

阶段 2  XNU 平台阶段（目标：屏幕上出现 Failed to mount root device）
  路径 2A（推荐）：U 盘 ESP
      USB-C 优盘 FAT32 → EFI/BOOT/BOOTAA64.EFI = UniXNU.efi
                        EFI/UniXNU/Payloads/{DarwinBoot.efi, kernel.macho, kernel.macho.adt}
                        EFI/UniXNU/unixnu.toml
      固件已含 XhciDxe + UsbMassStorageDxe + Fat → 零分区写入
  路径 2B：把 xnuloader 打进 FV（dipper 方案）
      BootShim 打 XNUP 补丁 + XnuLoaderPkg + loader.efi → fastboot stage payload
  验收：panic 停在 root mount（即平台阶段通过）

阶段 3  有用性（按依赖顺序，每步单独验收）
  3a UART 串口 console（把 XNU 的 serial 真正接上）
  3b 线性 framebuffer console（先不碰 DSI，用 UEFI 交接的 Video）
  3c 触摸（S3707 只读 PDT 探测 → F01/F12 → 单指 HID）
  3d 存储根（NativeUfs + mockfs ramdisk → 再谈 APFS）
  3e prelink / Apple 身份决策（这一步才需要 dipper 的用户态经验）
```

**为什么阶段 2A 优先**：`boot-judyln.img` 里已经有 `XhciDxe` + `XhciPciEmulation` + `UsbMassStorageDxe` + `Fat` + `FvSimpleFileSystem`，USB 主机模式读 U 盘是现成的；这样 ESP 不需要 GPT 改动，也不需要往 UFS 写任何东西。SD 卡暂不作为 ESP——FV 清单里没有独立 SD/MMC host DXE（`sdhci` 字符串归属不明，需实测）。

### 6.4 硬件与 bootloader 约束（这是最容易被低估的部分）

| # | 约束 | 为什么关键 | 对策 |
|---|---|---|---|
| C1 | **不能假定 `fastboot boot` 可用** | polaris 的整个安全模型是「临时 boot，不写分区」；judyln 原厂 ABL 连 flash 都限制，部分机器 flash 也不可靠 | 改用「写 boot_a + slot b 保 Android」作为回滚；EDL 作为最终兜底 |
| C2 | **A/B 分区** | `boot` 不叫 `boot`，叫 `boot_a/b`；写错 slot 会同时失去 Android 与实验系统 | 固定「UEFI 在 a，Android 在 b」，任何时候 `--set-active=b` 可回安卓 |
| C3 | **官方解锁关闭** | 解锁需要 EDL 换 V35 ABL，操作本身有变砖窗口 | 阶段 0 的备份必须先做；确认 `prog_ufs_firehose_Sdm845_lge.elf` 可用 |
| C4 | **内存容量不确定** | 4 GiB 机型上 bank 止于 `0x1_80000000`，6 GiB 机型可到 `0x2_00000000`；用错会直接踩到保留区 | 从 UEFI `GetMemoryMap` 实测，ADT 只给保守窗口（≤ `0x7CC00000`） |
| C5 | **固件 DTB 声称 8 GiB** | 与设备实际不符，说明该 DTB 来自 LG 源码默认而非本机 dump | **不要相信 DTB 的 `/memory`**，一切以 UEFI 内存图为准 |
| C6 | **DSC 面板** | 1440×3120 + DSC 压缩 + command mode：时序、带宽、slice 高度都比 Mi8 的 video mode 复杂 | 阶段 2/3b 只用 UEFI 线性 framebuffer；DSI 驱动留到 3c 之后单独做 |
| C7 | **无 SD host DXE** | 想用 microSD 当 ESP 会失败 | 用 USB-OTG 优盘；SD 留作 XNU 侧根盘（需自写 SDHC 驱动） |
| C8 | **UFS LUN/GPT 与 dipper 不同** | dipper 的「21 号 userdata 在末尾、24 GiB darwin」完全不适用 | 若最终需要 darwin 分区，必须按本机 GPT 重新规划（优先复用不用的 `_b` 分区而非切 userdata） |
| C9 | **LG 的 laf/devinfo/frp 参与恢复** | 误改会导致连下载模式都进不去 | 列入「永不触碰」清单，与 modem/persist 同级 |

### 6.5 风险表

| ID | 风险 | 概率 | 影响 | 缓解 |
|---|---|---|---|---|
| R1 | 内存窗口按 4 GiB 写死，6 GiB 机型踩保留区 | 中 | 高（随机 panic/数据损坏） | 实测内存图 + 保守上限 |
| R2 | 触摸总线复用 polaris 结论但 PDT/帧格式不同 | 高 | 中（触摸不通，但不影响启动） | 分阶段：只读 PDT → 单指 → 多指，每步 fail-closed |
| R3 | LG 固件 GOP 的 stride/像素序与 XNU console 期望不符 | 中 | 中（花屏/黑屏） | DarwinBoot 已有 boot_args Video 校验，先打印 base/size/stride 对照 |
| R4 | 写 boot_a 后无法回滚（slot b 的 Android 也被破坏） | 低 | **极高** | 阶段 0 备份 boot_b + EDL 演练通过后才动 boot_a |
| R5 | 把 dipper 的 darwin 分区方案照搬 → GPT 损坏 | 中 | 极高 | 明令禁止；先走阶段 2A（零写入） |
| R6 | 许可问题在 G7 上重演（GPL 表 + APSL） | 中 | 中（无法公开发布） | 只做 internal bring-up；发布前出许可结论 |

---

## 7. 对比结论（选型建议）

| 你的目标 | 选哪条 | 理由 |
|---|---|---|
| **今天就想在 G7 上看到 XNU 的画面** | UniXNU 阶段 2A（U 盘 ESP + 现有固件） | 改动最小、零分区写入、失败只损失一次重启；panic 屏能直接看到结果 |
| **想复现「iOS 桌面」这种可用性** | dipper 路线（但工作量 = 移植一个新机型） | 需要重写触摸（S3707）、面板（SW49410 DSC）、分区（A/B）、身份；不是「改几个常量」 |
| **想长期维护 G7** | UniXNU 路线 | 少补丁、声明式、上游可跟；G7 官方解锁已关闭，只能靠自己 |
| **想少走弯路** | 两者串联 | 用 UniXNU 的内核与纪律做底座，用 dipper 的工具链与用户态经验做上层 |

**一句话**：`dipper-xnu` 证明了「SDM845 + iOS 用户态」这件事**在工程上成立**；`UniXNU-judyln` 提供了**唯一一条能长期维护的实现路径**；而 `judyln` 因为**有物理串口 + A/B 双槽 + 现成 Renegade 固件**，其实是这三个 SDM845 目标里**最适合做长期平台**的一个——前提是别在第一周就把 GPT 改坏。

---

## 8. 可执行改进清单

### P0（不做就会踩坑）

1. **UniXNU-judyln 正名**
   - `board.toml`：`name="judyln"`、`description="LG G7 ThinQ"`、`kit="judyln"`；`[payload].volume="JUDYLNESP"`
   - 新增 `configs/judyln_defconfig`（从 `polaris_defconfig` 派生，保留 `CONFIG_XNU_DT_PANIC_REGION=y` 与 `CONFIG_XNU_NATIVE_UFS=y`）
   - `[payload.adt].tool` 指向 `scripts/make-judyln-adt.py`
   - `[port].stage` 明确写 `platform`，`hardware_tested=false`
2. **内存容量实测**：加 `scripts/check-dram.py`，从 `fastboot getvar`/UEFI 内存图/`/proc/meminfo` 三处交叉确认，输出 `dram_size` 建议值；`board.toml` 拒绝「无来源的常量」。
3. **EDL 恢复演练**：在动 boot_a 之前，用 `prog_ufs_firehose_Sdm845_lge.elf` 完整读一遍 `abl_a/abl_b/boot_a/boot_b/laf_a/laf_b/devinfo/frp`，SHA256 存档；演练一次「读 → 写回 → 校验」。
4. **划定「永不触碰」分区**：`xbl`、`abl`、`laf`、`devinfo`、`frp`、`modem`、`modemst1/2`、`fsg`、`persist`、`keystore`。

### P1（决定能不能持续迭代）

1. **dipper：板级配置外置**。新增 `board.toml` + `tools/gen-board-config.py`，从配置生成 `BLOCK_DARWIN_FIRST/LAST/TYPE/UNIQ`、`UFS_DARWIN_FIRST/BLOCKS` 的头文件；删掉 `INSTALL.md` 第 5 节的「人工核对清单」，换成「跑生成器 + 跑校验器」。
2. **dipper：引入离线门禁**。移植 `check-cpu-prefix.py`、`check-host.py`，加一个 QEMU 冒烟目标；CI 至少覆盖「内核能进 launchd 之前」。
3. **dipper：拆 `xnu-mi8.patch`**。按 `gpu/touch/wifi/storage/peripheral/loader` 拆成 6 个补丁，每个 hunk 标注板级依赖（哪一行是 Mi8 专属、哪一行是可复用接口），为未来 rebase 到 Darwin 23 留路。
4. **共建 `sdm845-common`**：GIC/timer/CPU 拓扑/UFS/PMIC/TLMM 常量 + 校验器，三仓共用（见 §5.3）。
5. **judyln：把 polaris 旧链的 SE14 知识正式迁移**。`docs/HISTORY.md` 里那套「GPIO33/34 bit-bang、GPIO99 reset、SE14 GCC 时钟偏移 `0x18734`/`0x1800c`/`0x18010`/`0x18738`、RCG CMD」对 S3707 几乎全适用，写成 `research/judyln-touch-plan.md`，按 0084–0086 的分阶段纪律推进。
6. **judyln：UART 先行**。买一根 USB-C SBU 串口线，把 `SerialDxe` + XNU `serial=` 打通；这一条会让后面所有调试成本下降一个量级。

### P2（提升上限）

1. UniXNU：抽 `judylnPkg`（Mu-Silicium 形态），让 `unixnu build firmware` 端到端可用，去掉对 edk2-msm 的外部依赖。
2. UniXNU：root 阶段按 `research/root-stage-plan.md` 的 Option A（mockfs ramdisk）先通管道，再谈 APFS。
3. dipper：把身份/偏移（iPhone10,x、iOS 16.5、trustcache、cryptex 偏移）收敛成一份机型配置文件，为「换机型」留接口。
4. 任何公开发布前：出 GPU 许可结论（GPL-2.0 表 + APSL 内核的组合分发条件）。

---

## 附录 A：`boot-judyln.img` 关键校验值

```
sha256  cc96b89521c7838146a2f66894d37915b3da269d6fb6f75c9610e24b155812e6
size    6,174,720 B
header  ANDROID! v1, page_size=2048, kernel=6,169,882 B, ramdisk=1 B(无效), cmdline 空
FV      _FVH @0x8028, 长度 0x5F8000, FS GUID 5473C07A-3DCB-4DCA-BD6F-1E9689E7349A
内层 FV 26.1 MiB（LZMA），FFS 80 个 / 有名 72 个
FDT     721,936 B, model = "... judyln_lao rev_1.0", compatible = qcom,sdm845-mtp
```

## 附录 B：证据等级说明（沿用 UniXNU 的分级）

- **device**：真机观察（截图/串口日志/用户确认）
- **CI**：编译链接通过，**不代表可启动**
- **offline**：主机测试/静态解析
- 本报告中：`boot-judyln.img` 的逐层解析属 **offline**；两个仓库的「已完成」结论沿用其原文标注的 device 证据；judyln 相关的所有适配结论均为 **待验证的推断**，未经真机。
