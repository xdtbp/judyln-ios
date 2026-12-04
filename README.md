# judyln-xnu — 在 LG G7 上跑 XNU 内核与 iOS 16.5 用户空间

> **LG G7 ThinQ（代号 `judyln`，Qualcomm SDM845，4 GB RAM，1440×3120 LCD，Adreno 630）上的 XNU / iOS 16.5 移植工程：源码、构建链、实验记录与踩坑清单。**
>
> 内核基线 `xnu-8796.121.2`（iOS 16.5 / Darwin 22.5.0）。移植做法是**只替换板级与封闭驱动的替身**，不重写内核。
> 上一站是小米 8（`dipper`，同 SoC）的 `dipper-xnu`；本项目做的是板级移植 + 显示/GPU 这条路的重做。

---

## 这个仓库是什么

一份**能读、能复现、能避免重踩**的整理稿。它把散落在五处工作目录里的内容收敛成：

1. **源码** —— 内核覆盖层（XNU 的 `redwood` 驱动与平台代码）、UEFI loader、用户态注入库、板级移植工程、主机工具。
2. **图像驱动，三条路线并存且分开** —— 这是本仓库最想讲清的部分：GLES 主线、第一代原生 Metal、最新的 metal2vulkan。**三条都留着**，因为 GLES 至今是性能最优解，而 Metal 是架构正确性上的投资。见 [`docs/gpu/`](docs/gpu/README.md)。
3. **踩坑记录** —— 按主题重排的 **265 条**「症状 → 根因 → 修法 → 出处」，全部标注原始实验记录的章节号，可回溯。
4. **原始实验记录全文** —— `docs/历史文献/` 下未改动的原始文档（含 140 章的 `gpu-fix-plan.md`），供交叉验证。

**不含**：任何 Apple / Qualcomm 的专有二进制、固件、系统镜像、payload、dump；也不含完整 XNU 源码树。原因见 [`NOTICE.md`](NOTICE.md)。

---

## 当前状态

| 子系统 | 状态 | 说明 |
|---|---|---|
| 启动链 | ✅ 打通 | U 盘 → UEFI → loader → XNU → `launchd` → **SpringBoard 主屏幕** |
| 显示 | ✅ 可用 | 1440×3120 面板；750×1624 渲染 + DPU 硬件缩放；0 花屏 0 撕裂（11-07 基线） |
| GPU 硬件层 | ✅ 点火成功 | A630 + GMU 固件 + SMMU + ZAP 认证全过 |
| GPU 渲染（GLES） | ✅ 可用 | freedreno `FD630` 硬件渲染；**59 fps 档已验证**（`fb_scanout=1 fb_split=1`） |
| GPU 渲染（Metal） | ⚠️ 能跑但慢 | 路线 A 归档（10 fps）；路线 B CA 真的跑在 Metal 上（3360 帧、0 崩溃）但 10 fps 节拍 |
| 多核 SMP | ✅ 4 大核 | `hw.ncpu 4 / activecpu 4`，内核运行在 A75（MPIDR `0x400`） |
| 触摸 | ✅ 可用 | SW49410（SPI），多点上报已修；1322 样本 / 118 touching / 0 digitizer 报错 |
| 按键 / 电池 / 振动 / 手电筒 / 背光 | ✅ 可用 | PMI8998 系 |
| 自检 | ✅ | `43 checks, 1 failed`（假 FAIL 已消除）；`surf_test 80 checks, 0 failed` |
| WiFi / 蓝牙 / 音频 / 真相机 | ❌ 未接通 | 见 [`docs/06-组件状态.md`](docs/06-组件状态.md) |
| 传感器 | ⚠️ 软件层收工 | **硬件一颗都不在 AP 侧**，全在 SLPI，只能走 QMI SNS_CLIENT/SMGR |

> 状态会随固件变。表里的日期口径是 2026-11-07 基线（`abe9c4f5`）与后续记录。

---

## 图像驱动：先读这一份

**同一台机器上跑了三条图形栈，帧率差 6 倍，源码完全不同。**

| 代号 | 链路 | 现状 | 最好实测 |
|---|---|---|---|
| **G** | CA → `libredwood-gl`(eagl) → `libOSMesa`(Mesa freedreno) → libdrm 替身 → 内核 | **默认可用** | **59 fps**；基线 31 fps |
| **A** | CA → Metal.framework → `libredwoodmetal` + `libredwoodair`(Mesa `air_metal`) → 内核 | 已归档（11-06） | 10 fps，「半个三角形」未解 |
| **B** | CA → CA 插件 → metal2vulkan → Vulkan → Turnip → 内核 | 最新，推进中 | 3360 帧、0 崩溃，但 10 fps 节拍 |

**要点（详细论证见 [`docs/gpu/04-GLES与Metal差异对照.md`](docs/gpu/04-GLES与Metal差异对照.md)）**：

- **Metal 慢的主因不是 Metal。** GLES 前端 `eagl.c` 会把帧放大进一张 1440×3120 的扫描表面，让 DPU 零拷贝上屏；Metal 路线上没人做这一步，于是每帧退回 CPU 放大 = **15.7 ms**，而 60 fps 的全部预算只有 **16.6 ms**。
- **挡住零拷贝的不是代码，是两个默认 0 的开关**：`fb_scanout=1` / `fb_split=1`。
- **两条路可以共存**，靠 cmdline 一个 token 切换 —— 这是整套设计最好的地方，整理时特意保留。
- **`fb_split` 的左右错位不是渲染后端的问题**，那是内核双管道不同步，换 API 不会消失。

---

## 目录

```
docs/                          文档（先读 docs/README.md）
  gpu/                         图像驱动：三条路线 + 差异对照 + 性能账 + 错误诊断
  踩坑记录/                     按主题重排的踩坑清单（含速查表）
  历史文献/                     原始实验记录全文，未改动
kernel/                        XNU 覆盖层：redwood 驱动与平台代码（apply.sh + redwood.patch + files/）
gpu/
  gles/                        eagl.c、gl_osmesa.c、libdrm 替身、Mesa 补丁（freedreno / ir3 / osmesa）
  metal-air/                   路线 A：air_metal 全套 + redwoodmetal.m + Metal 版内核文件 + 26 个 patch 脚本
  metal-m2v/                   路线 B：CA 插件、m2v 探针、Turnip 补丁、构建脚本
port-judyln/                   LG G7 板级移植工程：init.c、UFS、触摸、设备树、EDK2 DXE 驱动、UART
loader/                        UEFI loader（XNUP 容器 + DTB + 监督内核）
userland/                      用户态：注入库（inject*）、测试、ramdisk 构建、job 描述
tools/                         主机侧 Python/Shell 工具（打包、写盘、日志、探针）
scripts/                       构建入口；scripts/history/ 是开发期一次性脚本（285 个）
config/                        代码风格配置
```

每个目录的取舍与来源见 [`MAPPING.md`](MAPPING.md)。

---

## 启动链

```
U 盘 (FAT32)
 ├ judyln-run.efi     机身固件 AutoDumpDxe 在 ReadyToBoot 时自动 LoadImage（免刷机通道）
 │   └ 读 payload.bin → 复制到 0xF0000000 → StartImage loader.efi
 ├ loader.efi         freestanding UEFI 程序：XNUP 容器解析 + 造 DTB + 监督内核
 └ payload.bin        XNUP 容器（magic 0x50554E58）：kernel / bootdisk / ramdisk / cmdline
      ↓
  XNU 内核
    ├ md0 = bootdisk.apfs   （/sbin/launchd = 自制 stage0）
    ├ md1 = ramdisk root.apfs（/sbin/init + LaunchDaemons + /fw 固件）→ 挂 /redwood
    └ 内核无 UFS 驱动：读 system_a 由 loader 在 core0 用 UEFI BlockIo 代读
      ↓
  init → 挂 UFS system_a 上的 system.apfs → switch_root → 真 launchd → SpringBoard
```

**两个必须知道的架构约束：**

1. **`bootcpu` 是硬约束。** 内核没有 UFS 驱动，所有根卷读取由 loader 在 **core0** 代读；内核若跑在 core0 会导致读请求无人服务 → `EIO`。实测工作配置是 `bootcpu=4`（A75，MPIDR `0x400`），把 core0 留给 loader。
2. **用户态来自 `dipper` 的制品。** `/sbin/launchd` 是 stage0，真 launchd 名为 `launchd.ios`；`init.c` 因此跳过 `mount_cryptex`，并在 `flash_root_mode` 下 exec `launchd.ios`。

---

## 构建（概要）

构建在 **WSL/Linux**（clang / lld-link / Theos SDK / Mesa 交叉工具链），打包与写盘在 **Windows 侧 Python**。两边不要混。

```sh
# 内核：把覆盖层盖到 Apple 的 xnu-8796.121.2 上
kernel/apply.sh                 # tag + 应用 redwood.patch + 拷 files/
./xnu-build.sh -j8 -k           # -k 是必需的，见下
```

**三个已知的构建陷阱**（详见 [`docs/踩坑记录/01-工具链与构建.md`](docs/踩坑记录/01-工具链与构建.md)）：

- **`-k` 是必需的。** 构建末尾的 `check_all_exports` 报错（217 条 `exported name not in import list`）是树上既有问题，内核在那之前就链接好了。**看文件时间，不看 make 的退出码。**
- **仓库路径不能含空格**（XNU 的 Makefile 撑不住）。
- **`export.sh` 从整棵树重新生成补丁，不是只导出你的改动。** 树落后于分支时会静默回滚别人的工作。

完整步骤见 [`docs/03-构建环境与工具链.md`](docs/03-构建环境与工具链.md)，打包写盘见 [`docs/04-固件打包与写盘.md`](docs/04-固件打包与写盘.md)。

---

## 踩坑记录

八份，按层切开，每份开头都有速查表（症状 → 根因 → 出处）：

| 文档 | 覆盖 |
|---|---|
| [01-工具链与构建](docs/踩坑记录/01-工具链与构建.md) | WSL / Theos / Mesa / make / 两份同名文件 |
| [02-内核与启动](docs/踩坑记录/02-内核与启动.md) | 启动失败二分、SPMI 时机、stage 面包屑、什么时候该停止软件排查 |
| [03-显示与GPU-GLES](docs/踩坑记录/03-显示与GPU-GLES.md) | 零拷贝白名单、回读代价、DPU 缩放、fbscale、GMEM |
| [04-Metal原生后端](docs/踩坑记录/04-Metal原生后端.md) | render pass、常量缓冲、use-after-free、Metal 契约断言 |
| [05-metal2vulkan与Turnip](docs/踩坑记录/05-metal2vulkan与Turnip.md) | GMEM_BASE、VA 参数为什么不能补、userptr、看门狗误杀 |
| [06-用户态注入与SpringBoard](docs/踩坑记录/06-用户态注入与SpringBoard.md) | 注入链、XPC stub、被裁掉的 daemon、桥通了但不生效 |
| [07-固件打包与写盘](docs/踩坑记录/07-固件打包与写盘.md) | XNUP 容器、原子写、回读校验、klog 覆盖写陷阱 |
| [08-设备硬件与安全边界](docs/踩坑记录/08-设备硬件与安全边界.md) | 硬件访问红灯区、SLPI/ADSP、传感器不在 AP 侧 |

**最值钱的一条元规则**（出自第五十九章）：**「连历史确定能启动的基线也启动不了」时，立即停止软件排查** —— 彻底断电 → 换 U 盘 → 用最早基线验证。连续失败循环本身会持续损坏设备。

---

## 免责声明

本项目是**个人研究记录**，记录「在非 Apple 硬件上运行 XNU 内核与 iOS 用户空间」的技术探索过程。

- 本仓库**不包含**任何 Apple 或 Qualcomm 的专有二进制、固件、系统镜像或商业组件；
- 也**不包含**完整 XNU 源码树（那部分依 Apple Public Source License 发布，请从 Apple 官方获取）。`kernel/files/` + `kernel/redwood.patch` 是本项目对 XNU 的**改动**，按 APSL 2.0 作为衍生作品发布；
- 使用时需要**自行准备**遵守当地法律的设备、固件与系统镜像；
- 仅供**学习与研究**，作者不对任何使用后果负责，也不提供任何担保。

**硬件操作有真实风险**：连续失败的启动循环会损坏设备。动手前请读完 [`docs/踩坑记录/08-设备硬件与安全边界.md`](docs/踩坑记录/08-设备硬件与安全边界.md) 的「红灯区」一节。

如果你所在地区法律不允许此类研究，请不要使用本仓库内容。

---

## 许可

- **本项目原创**的脚本、文档、驱动适配代码：**MIT**，见 [`LICENSE`](LICENSE)。
- `kernel/` 是 XNU 的衍生作品：**APSL 2.0**。
- 涉及的第三方组件（XNU、Mesa / freedreno / Turnip、metal2vulkan、AdrenoMetal、EDK2、Theos）遵循各自许可证。逐项说明见 [`NOTICE.md`](NOTICE.md)。

## 致谢

建立在 `dipper-xnu`（小米 8，同 SoC 的上一站）、UniXNU / hakios 系列工程与上游开源社区（Mesa、Turnip、metal2vulkan、AdrenoMetal、EDK2、Theos）之上。这份整理稿的价值属于那些实验记录，不属于整理本身。
