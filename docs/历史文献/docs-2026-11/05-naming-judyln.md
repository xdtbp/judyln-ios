# 命名规范化：dipper / redwood → judyln

> 状态：**方案与工具已就绪，未在可启动源码树上执行全局替换**。
> 原因见下「为什么不能一键替换」。`D:\zh\rexun\v1.0` 保留改名前的完整初始版本。

## 一、现状与目标

本项目是 **LG G7 ThinQ（codename `judyln`，SDM845）** 的 iOS/XNU 移植，
但源码沿用了上游 HakiOS 的两套命名：

| 名称 | 来源 | 含义 |
|---|---|---|
| `dipper` | 小米 8 的 codename | 上游最初的 SDM845 参考机，本项目目录名 `dipper-xnu`、部分驱动注释 |
| `redwood` | POCO X5 Pro 5G 的 codename | 上游 HakiOS 的主力机（SM7325），本项目的**设备命名空间**：挂载点、sysctl、Mach 服务、驱动前缀 |

目标：统一为 `judyln`，避免「这台机器到底是谁」的误判，同时不制造引用失效。

## 二、影响面（2026-11-06 实测）

| 目录 | 含 dipper/redwood 的文件 | 命中次数 |
|---|---|---|
| `xnu/files`（内核） | 57 | 1,584 |
| `userland/src` | 68 | 6,699 |
| `tools`（WSL 侧） | 65 | 392 |
| `xnuloader` | 4 | 17 |
| `docs` | 2 | 25 |
| **合计** | **196** | **8,717** |

另有 20+ 个 `redwoodmetal.m.before-*` 历史备份文件（纯冗余，应归档）。

## 三、为什么不能一键替换

下列是 **ABI / 跨进程契约**，改一处必须四处同步，且必须重新构建 + 上机验证：

| 类别 | 例子 | 联动方 |
|---|---|---|
| 挂载路径 | `/redwood/bin`、`/redwood/lib`、`/redwood/LaunchDaemons`、`/redwood/share/ca-share` | `init.c`、`build.sh` 装配、所有 plist 的 ProgramArguments、`library insertion` 字符串、ramdisk 目录树 |
| sysctl | `kern.redwood_switch_root`、`kern.mi8_brightness` | 内核定义 + 用户态 `sysctlbyname` 调用 |
| Mach 服务 / job label | `com.redwood.xpcstub`、`com.redwood.wifi`、`com.redwood.varstore`、`com.redwood.demo` | plist 文件名、plist 内 Label、launchd、调用方 |
| 设备节点 | `/dev/redwood-torch`、`/dev/redwood-camera` | 内核 `bsd/dev` + 用户态测试程序 + plist |
| C ABI 常量/宏 | `REDWOOD_TOUCH_DOWN`、`REDWOOD_AUDIO_*`、`REDWOOD_CAMERA_*`、`REDWOOD_SOC_BASE`、`redwood_spmi_maps()` 等数十个 | 内核头文件 `bsd/sys/redwood_*.h` + 所有引用它的 `.c` + 用户态同名头 |
| 库与 bundle | `libredwood.dylib`、`libredwood-gl.dylib`、`RedwoodAudio.driver`、`RedwoodMetal.bundle` | `build.sh`、`mk_rd.sh`、注入清单、ramdisk、dyld 缓存引用 |
| 函数名 / 类名 | `redwood_gl_surface_texture()`、`RedwoodTriangle` 等 | 定义 + 所有调用 + dlsym 字符串 |
| 构建路径 | `/root/dipper-xnu/work/hackios` | 所有脚本的绝对路径、WSL 发行版配置、文档 |

**风险**：任何一处漏改不会在编译期全部暴露——很多是运行时字符串（plist、sysctl、
dlsym、路径），表现为「能编译、开不了机」或「触摸/渲染静默失效」。
本项目已有一次「改了内核导致链接布局变化 → 启动失败」的教训（第五十七章）。

## 四、分阶段方案

| 阶段 | 范围 | 风险 | 验证 |
|---|---|---|---|
| **0（已做）** | 影响面统计、映射表、重命名脚本（默认 dry-run） | 无 | 静态 |
| **1（安全，可在新项目执行）** | 文档、注释、工具脚本里的**描述性文字**；`dipper-xnu` 目录名 → `judyln-xnu`；归档 `*.before-*` 冗余文件 | 低 | 全文检索无残留 |
| **2（需联动）** | 文件名 `redwood_*.c/.h/.m` → `judyln_*`，同步改 `#include`、Makefile/`conf/files`、`build.sh` | 中 | 完整内核 + 用户态构建 |
| **3（需联动 + 上机）** | 挂载路径、sysctl、Mach 服务、设备节点、dylib 名 | **高** | 构建 + 重打 ramdisk + 上机逐项验证（触摸/渲染/亮度/XPC stub） |
| **4（ABI 常量）** | `REDWOOD_*` → `JUDDYLN_*`（注意：目标拼写为 `JUDYLN_*`） | 中 | 内核 + 用户态联编，逐个符号核对 |

阶段 2–4 必须在**独立副本**里做，保留可启动的 `v1.0` 基线；每阶段一个可回退的提交点。

## 五、映射表（节选，完整表由脚本生成）

| 旧 | 新 | 类别 |
|---|---|---|
| `dipper` / `Dipper` | `judyln` / `Judyln` | 描述性 |
| `dipper-xnu` | `judyln-xnu` | 路径 |
| `redwood` / `Redwood` / `REDWOOD` | `judyln` / `Judyln` / `JUDYLN` | 全类 |
| `/redwood/` | `/judyln/` | 挂载路径（阶段 3） |
| `kern.redwood_` | `kern.judyln_` | sysctl（阶段 3） |
| `com.redwood.` | `com.judyln.` | Mach 服务（阶段 3） |
| `/dev/redwood-` | `/dev/judyln-` | 设备节点（阶段 3） |
| `libredwood` | `libjudyln` | 动态库（阶段 3） |
| `redwood_` (文件/符号前缀) | `judyln_` | 阶段 2/4 |
| `mi8gpu` / `mi8rp` / `mi8_` | `judyln_gpu` 等 | 同属小米 8 遗留，另案处理 |

**例外（禁止替换）**：
- 第三方代码（`xnu-deps/` 里的 Mesa/LLVM、官方 `docs/site/official_*` 存档）
- 上游仓库 URL、`hakios-` 项目名、许可证与法律文件
- 历史实验记录 `gpu-fix-plan.md` 里的旧称（保留原始语境，避免篡改证据）
- IPSW / Apple 自身路径与符号

## 六、工具

`tools/rename_to_judyln.py`：默认 `--dry-run`，按阶段与类别过滤，
输出将要改动的文件/行清单并生成 `docs/naming-judyln-report.md`；
`--apply --stage N` 才写文件，且只对指定阶段生效。
执行前必须先有完整备份（`D:\zh\rexun\v1.0`）。
