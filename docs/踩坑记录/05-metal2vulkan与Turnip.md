# 踩坑记录 · metal2vulkan + Turnip（Metal over Vulkan）

> 来源：`H:\xxnnuu\docs\gpu-fix-plan.md` 第 90–140 章（原始实验记录，未改动）。本文按主题重排。
> 时间范围：2026-11-12 12:55 ～ 2026-11-13 21:35。
> 架构评估的旁证：`H:\xxnnuu\docs\m2v-turnip-plan.md`（2026-11-12，其中第五节第 1 条已在当天被实测推翻）。
> 凡原记录没写清的地方一律标注「（原记录未明确）」，不做补写。

## 一、速查表

| 编号 | 症状 | 根因 | 出处 |
|---|---|---|---|
| K-01 | 以为换 m2v 帧率就会上去 | 上游同机实测 m2v 与我们的 GLES 同量级（50–57 vs 48–54） | 第 90 章 |
| K-02 | 把风险预算押在 Turnip 上 | 真正未知在 CA 插件层（8,656 行私有 API 面） | 第 90 章 |
| K-03 | 想直接用 AdrenoTools 的 release 当 Turnip | 那是 Android ELF `.so`（KGSL/bionic），我们这里是 Mach-O + IOKit | 第 91 章 |
| K-04 | meson 报 `Could not get define 'ETIME'`；链接报 `unrecognised emulation mode: llvm` | `cross.ini` 里 SDK 路径错；直接调系统 clang 落到 GNU ld | 第 91、92、106 章 |
| K-05 | 克隆 metal2vulkan 极慢、cargo 403 | 整棵 1.8 GB；crates.io 直连不通 | 第 92 章 |
| K-06 | `cmp_apfs.py` 不报错却导出 0 个文件 | 镜像路径必须绝对，相对路径时 `apfs.py` 的 cwd 不对 | 第 106 章 |
| K-07 | GMEM 被写到 IOVA 0..1 MB | `GMEM_BASE` 返回 0；a630 是 6xx GEN1，必须 `0x100000` | 第 91 章 |
| K-08 | 照建议补 `VA_START/VA_SIZE` 后每次分配都失败 | VA 参数成功 = 走 `SET_IOVA`，而内核拒绝它 | 第 91 章 |
| K-09 | 以为 a630 的 UCHE GMEM 范围从没配过 | 早配好了：min=`0x100000`/max=`0x1fffff`，1 MiB | 第 125 章 |
| K-10 | 想顺手改掉 `RedwoodGPU` 类名 | 用户态按 `IOServiceMatching("RedwoodGPU")` 找服务，类名是 ABI | 第 91 章 |
| K-11 | `import of host pages … refused: Function not implemented`，三个用例同源 FAIL | 内核 selector 表里没有 `0x80`（userptr）→ ENOSYS | 第 98 章 |
| K-12 | userptr 想复杂了（以为要建页表设施） | `newBuffer()` 本就按 4 KB 逐页映射；`free()` 自动解线 | 第 98 章 |
| K-13 | 自有页用例 `27936 / 65536`，首尾像素对、中间散着错 | CPU 脏行还在 cache 里，GPU 经 SMMU 读内存看不到 | 第 99、100 章 |
| K-14 | 加了 `IOLog` 打点，日志里零命中 | `IOLog` 在这套内核上不落 klog | 第 99、136 章 |
| K-15 | 「仅 8 次成功导入」 | 那是 `said++ < 8` 的打印上限；真实是 420 条里 412 条失败 | 第 128 章 |
| K-16 | `IOMemoryDescriptor.cpp:4745 Assertion failed: _wireCount` panic | `prepare()` 失败后不能 `complete()` | 第 131 章 |
| K-17 | `cannot be wired (0x2)` 406/406 次 | 只读映射 + 没有 `UPL_COPYOUT_FROM` → `KERN_PROTECTION_FAILURE` | 第 132、134 章 |
| K-18 | 第一次提交就可能挂住 GPU | `cmdline` 没有 `gpu_recover=1` | 第 93 章 |
| K-19 | `/bin/vk_probe: No such file or directory`（文件明明在） | ramdisk 运行时挂在 `/redwood` | 第 94 章 |
| K-20 | 六个实例级入口全 NULL；SLPI 判「装不下」 | 探针违反 Vulkan 规范；可重定位固件按跨度判 | 第 95 章 |
| K-21 | `THE GPU ANSWERS` 之后就以为通了 | 建 device 只证明参数面，不证明 ring/fence/回写 | 第 96、97 章 |
| K-22 | 一个 `abort()` 毁掉整轮 12 个阶段 | 信号处理器救不了 `abort()` | 第 113 章 |
| K-23 | `rc.jobs` 写进镜像后一条命令都跑不起来 | Windows 文本模式写出 37 个 CR | 第 113 章 |
| K-24 | `Container(BadMagic)`；没有 MSL 编译器 | 公开入口只收 metallib 容器；裸 AIR 只有前端自家入口收 | 第 111、114 章 |
| K-25 | `metal_test` 假失败「Metal found no device」 | 自己先问了一次 `MTLCreateSystemDefaultDevice()`，device 列表被缓存成空 | 第 109 章 |
| K-26 | 手工调 `MTLAddDevice` 后下一次探测 abort | 它是往 device 数组 append，长度 >1 就 `MTLReportFailure` | 第 103 章 |
| K-27 | `HakiosMetalCA.m` 一编就缺 130 个符号 | `judyln_metal_*` 硬依赖，后端仓库 `darwin-redwood` 已 404 | 第 92 章 |
| K-28 | 插件 `init` 链不完整 | 漏了 `self = [super init]` | 第 102 章 |
| K-29 | `step 3 … MTLDevice NO, MTLDeviceSPI NO` | principal class 没声明协议；探针又把检查对象和严重性都判错 | 第 104 章 |
| K-30 | 日志里 `step 1 PASS b  bundle` | 源码里的 em dash / `·` 写进 klog 变乱码 | 第 104 章 |
| K-31 | bundle 里 `SIGSEGV`，同函数在 executable 里好的 | 当时判 TLS 未初始化；**后被证伪** | 第 105、106 章 |
| K-32 | `CRASH signal 11 at address 0x20`，pc 在 `libobjc` | 探针不懂 init 家族的所有权，多 release 一次 | 第 106 章 |
| K-33 | 崩溃时只有 `[killed by signal 11]`，地址一个字都没有 | 栈上崩溃 → 处理器在耗尽的栈上再崩 | 第 105、106 章 |
| K-34 | 想第一版就开 `metal=` | half-made device 会让每个问 Metal 的 daemon abort 并被 launchd 循环拉起 | 第 102 章 |
| K-35 | `metal=1` 下没有进程能设属性 | 闸门按进程名白名单放行 | 第 109 章 |
| K-36 | 直接上 `metal=3`，CA 仍走 GLES | 闸门管「谁能设」，不管「谁先看见」；没人早设就永远问不到 | 第 115 章 |
| K-37 | 窗口服务器拿到 device，然后被撤走 | `inject.c` 的保护 hook（历史原因是 `default.metallib` 被裁） | 第 117 章 |
| K-38 | CA 上线 54 秒后被自家看门狗杀掉 | 「16 秒零提交 = 冻屏」把「正在编译」误判了 | 第 119 章 |
| K-39 | 60 秒窗口仍然会误杀 | 画过之后静止也是零提交，计数器上不可区分 | 第 120 章 |
| K-40 | 撤属性后 `MetalPluginName absent, MetalPluginClassName set` | 只清了 Name 一个键 | 第 119 章 |
| K-41 | 每次启动都重新翻译一遍着色器（54 秒） | `mkdir(kCaches[i], 0700)`：目录归 backboardd（uid 0），SpringBoard（501）写不进 | 第 119、120 章 |
| K-42 | 状态栏红条 `rdar:45025538` + `main-screen-class = (none)` | 我们自己的 `fbscale=2`：750×1624 @2 不是任何一台真机 | 第 107、110 章 |
| K-43 | 状态行 `p0 D0`：没建过管线、没 draw 过 | clear/blit 都验过，着色器这条一次没验 | 第 110、111 章 |
| K-44 | 拿 GPU 提交计数判「有没有在画」；把 `whole 1` 当整屏脏区；把 10 fps 当上限 | 计数器读即清零；`whole` 打的是 `fPanelWhole`；99.9 ms 是 CA 的静止节拍 | 第 121、125 章 |
| K-45 | `TU_DEBUG=0x1` 以为 sysmem 又开了；GMEM 分层以为是收益；首帧当缓存指标 | `0x1` 是 `STARTUP`；分层无害无收益；首帧是 launchd→SpringBoard 的固定开销 | 第 126、127 章 |
| K-46 | 冻结探针一整场一次没打印 | 把微秒当纳秒：这台机器 1 tick = 1 µs | 第 135 章 |
| K-47 | `fb_filter=0` 以为能省 15.7 ms；NEON 化以为能 2–3 倍 | 成本在带宽（1.6 GB/s），且 `fb_flip=1` 已是 write-combine | 第 137、138、139 章 |
| K-48 | 零拷贝一直没生效 | 三连关：两个默认 0 的开关 → `scan` 赋值被 `fb_scan` 挡住 → 物理不连续 | 第 137、138、140 章 |
| K-49 | 闲置后屏幕冻结，一摸就继续 | 我们答应了「关屏」却什么都没关，system 与面板各说各话 | 第 133、136 章 |
| K-50 | 充电屏 `wfi` 空转；记事本写 BOM 就进不了充电；拔 U 盘卡死 | `wfi` 不派发 DXE 事件；BOM 让 `charge` 不可识别；一直持有 FAT 卷句柄 | 第 122、123、124 章 |

## 二、逐条

### K-01 换 metal2vulkan 不会立刻更快
- **症状**：立项动机里带着「换新渲染路径 → 帧率上去」的预期。
- **根因**（预期错，不是 bug）：上游在同一档 Adreno（642L）上的实测是 **hakios-metal（直发 PM4）滑动 100–104 fps / 设置页滚动 89–91**，**metal2vulkan + Turnip 只有 50–57 / 41**；而我们当时的 GLES 是 **48–54**。
- **修法 / 结论**：换 m2v 不会立刻更快，它和现有 GLES 同量级。价值在架构：CA 走 Metal、去掉 EAGL 与每帧两次全屏 blit、删掉 14.8 MB 的 `libOSMesa`、后续 Metal 特性有正规入口。要帧率翻倍得走 hakios-metal。
- **出处**：第 90 章（90.2）
- **别再犯**：把「性能」和「架构正确」分成两个立项；预期基线用上游同口径数字，不用「换了新东西」当理由。

### K-02 风险最大的一层是 CA 插件，不是 Turnip
- **症状**：风险预算押在 Turnip 上。
- **根因**：Turnip 只是「从 Mesa 源码编一个 dylib」，可独立验证；真正的未知是 CA 插件：官方 `HakiosMetalCA.m` **8,656 行** vs 我们的 `redwoodmetal.m` **8,233 行**，两者**共同注释标记 0 命中**，属「同设计不同源」，按移植做。
- **修法 / 结论**：结论原话是「风险最大的是这一层，不是 Turnip」。
- **出处**：第 90 章（90.3、90.5）
- **别再犯**：分层估风险按「能不能独立验证」排，不按行数或新旧排。

### K-03 AdrenoTools 的预编译 Turnip 完全不可用
- **症状**：想直接拿 `github.com/K11MCH1/AdrenoToolsDrivers/releases` 当驱动。
- **根因**：README 原文写着 "AdrenoTools drivers for **Android emulators** … Turnip drivers are **compiled from Mesa**"。它分发的是 Skyline / Strato / Winlator 用的 `.zip`/`adpkg`，里面是 **Android ELF `.so`**，由 Android 加载器在 app 进程里 `dlopen`，走 KGSL / Android libdrm；最新 release `v840` 甚至是 Qualcomm 闭源驱动（"extracted from Meta Ray-Ban Glasses"，"For a7xx"）。我们的用户态是 **XNU + Mach-O dylib + IOKit user client**，没有 `/dev/kgsl-3d0`、没有 bionic，ELF `.so` 既不能加载也不能调用。
- **修法 / 结论**：没有官方独立 Turnip 仓库；Turnip 是 `mesa3d/mesa` 的 `src/freedreno/vulkan`，社区仓库全是 Mesa 的构建/分支。必须从 Mesa 源码编，**而且必须与镜像里 GL 用的那棵同版本（25.0.7）**——两者共享 `ir3`/NIR，版本错开会在同一进程里出现两套编译器与两套 ABI。
- **出处**：第 91 章（91.1）
- **别再犯**：看到「预编译驱动」先问它链接的是哪个 libc、哪个内核 ABI。

### K-04 构建这条链的四个坑（路径 / shader 工具 / LLVM 版本 / 链接器）
- **症状**：
  1. meson 报一个跟路径毫无关系的错：`Could not get define 'ETIME'`；
  2. 缺 `glslangValidator`（Turnip 自己的 shader）与 `python3-mako`；
  3. 文档说需要 `llvm-as` **21**，本机只有 18；
  4. 链接报 `unrecognised emulation mode: llvm`；换 `xnu-clang` 又说命令不存在。
- **根因**：
  1. `cross.ini` 里 SDK 写的是 `/root/theos/...`，实际在 `/root/dipper-xnu/local/theos/...`——路径错时 meson 报的是完全不相干的错；
  2. 两个包没装（`apt-get install glslang-tools python3-mako` 即可）；
  3. Ubuntu 24.04 源里**没有 llvm-21**；实测 `llvm-as-20`（LLVM **20.1.2**）能汇编三个 AIR fixture（Metal 的 bitcode 是旧 LLVM 方言，向后兼容），**不必强求 21**；
  4. 直接调系统 clang 会落到 GNU ld；`xnu-clang` 这个包装器**不存在**（文档里那条命令是历史写法），等价命令是 `clang++ -target arm64-apple-ios16.0 -isysroot $SDK -O1 -fobjc-arc -fuse-ld=/usr/bin/ld64.lld-18 -Wl,-arch,arm64 -Wl,-platform_version,ios,16.0,16.5`，少了 `-platform_version` 时 `ld64.lld` 报 `must specify -platform_version`。
- **修法 / 结论**：修 `cross.ini` 路径；装两个包；用 LLVM 20；统一走 `clang++ … -fuse-ld=ld64.lld-18 -Wl,-platform_version,ios,16.0,16.5`。
- **出处**：第 91 章（91.3）、第 92 章（92.1）、第 106 章（106.5）
- **别再犯**：跨编报错与真实原因无关时，先怀疑 cross file 的路径，不要顺着报错改代码。

### K-05 metal2vulkan 必须 sparse checkout；crates.io 直连 403
- **症状**：拉 `steelbrain/metal2vulkan@624bab39` 卡死；`cargo build` 拉 crate 报 403。
- **根因**：整棵 **1.8 GB**；只取需要的 crate 也要 **6 分钟**，`ghproxy.net` 单流约 **10 KB/s**，直连 GitHub 不通；crates.io 直连 403。
- **修法 / 结论**：`git clone --filter=blob:none --sparse` + `git sparse-checkout set crates docs scripts`；cargo 换 `sparse+https://rsproxy.cn/index/`（写进 `~/.cargo/config.toml`）。Rust 是 **1.99.1**（rustup，USTC 镜像 `mirrors.ustc.edu.cn/rust-static`），满足 crate 的 `rust-version = "1.98"`。
- **出处**：第 92 章（92.1、92.2）
- **别再犯**：大仓库一律 `--filter=blob:none --sparse` 起步。
- **附注（原记录未统一）**：补丁数两份写法不一致——第 90 章写「32 个 patch」，第 92 章写实际打了 **31 个**（30 个运行时补丁 + 诊断补丁），`patch --batch --forward` 全过。本文按第 92 章的实测数引用。

### K-06 打包脚本的镜像路径必须绝对，否则静默产出空 ramdisk
- **症状**：`rebuild_ramdisk.py` / `cmp_apfs.py` 跑完不报错，却「导出 0 个文件」/ 打出一个**空的 ramdisk**。
- **根因**：传相对路径时 `apfs.py` 以 `ROOT=/root/dipper-xnu/work/hackios` 为 cwd 去开文件，`tree` 直接失败，而脚本不报错。这次是 `mkapfs` 因为 `out/...spool` 相对路径写不了才顺带暴露的。
- **修法 / 结论**：镜像路径一律绝对。
- **出处**：第 106 章（106.5「踩到的两个工具坑」第 1 条）
- **别再犯**：任何「静默成功」的打包脚本，都要有一条对输出大小/文件数的断言。

### K-07 `GMEM_BASE` 返回 0 是错的
- **症状**：Turnip 用 `gmem_base + gmem_offset` 算 tile 地址。
- **根因**：Linux `adreno_get_param()` 里 `if (family >= ADRENO_6XX_GEN3) *value = 0; else *value = 0x100000;`，而 **a630 是 6xx GEN1** → 必须 `0x100000`。返回 0 会把 GMEM 写到 IOVA 0..1 MB，而那段我们没有映射。
- **修法 / 结论**：`judyln_gpu_parameter()` 的 `0x06` 单独返回 `0x100000`。
- **出处**：第 91 章（91.2 表 #1）
- **别再犯**：从 Linux 抄参数表要连 family 分支一起抄。

### K-08 `VA_START/VA_SIZE` 不能补（与直觉相反）
- **症状**：第 90 章的建议是「加两行 `0x0e`/`0x0f`」。加上去反而是灾难。
- **根因**：`tu_knl_drm_msm.cc:1051`：`has_set_iova = !tu_drm_get_va_prop(...)`。**VA 参数成功 = 走用户态 IOVA = 调 `MSM_INFO_SET_IOVA`**；而我们的内核明确拒绝 `SET_IOVA`（`gGPUSaidSetIova`），失败返回 `VK_ERROR_OUT_OF_HOST_MEMORY`——**每一次分配都会失败**。VA 参数失败反而落到 `MSM_INFO_GET_IOVA`，正是我们已支持的那条路。
- **修法 / 结论**：**保持缺席**。值现成（`KEEP_VA_START 0x40000000` / `KEEP_VA_SIZE 0xb0000000`，`mi8_adreno.c:2718`）也不填。第 90 章那条建议由本条推翻。
- **出处**：第 91 章（91.2 表 #2）
- **别再犯**：判断一个参数该不该「补上」，要读消费它的那份上游源码，不要按参数名猜语义。

### K-09 「UCHE GMEM 范围从没配过」是误记
- **症状**：第 91 章记「GMEM 的 UCHE 范围从未配置」，于是 Turnip 一律 `TU_DEBUG=sysmem`，插件注释里也写着 a630 with no UCHE_GMEM_RANGE configuration。
- **根因**：误记。`judyln_a630_hw_init.inc:176-179` 早就写着（抄自 Linux `a6xx_gpu.c:1279/1281`，`a6xx.xml:1208/1209` 的 reg64 拆成两个 32 位字）：
  ```
  { 0x00e0bu, 0x00100000u, "REG_A6XX_UCHE_GMEM_RANGE_MIN_LO" },
  { 0x00e0cu, 0x00000000u, "REG_A6XX_UCHE_GMEM_RANGE_MIN_HI" },
  { 0x00e0du, 0x001fffffu, "REG_A6XX_UCHE_GMEM_RANGE_MAX_LO" },
  { 0x00e0eu, 0x00000000u, "REG_A6XX_UCHE_GMEM_RANGE_MAX_HI" },
  ```
  即 min=`0x100000`、max=`0x1fffff`，范围正好 **1 MiB**；与 `judyln_gpu_parameter()` 的 `case 0x02 GMEM_SIZE = 1 MiB`、`case 0x06 GMEM_BASE = 0x100000` 完全一致；Mesa 自带 reference logs 也是 `UCHE_GMEM_RANGE_MIN: 0x100000`。
- **修法 / 结论**：a630 的 GMEM 是 **1 MiB，不是之前记的 512 KB**；插件里那句注释是错的，已改正（只改注释和开关，不改默认行为）；「加两笔寄存器写」纯属多余，照旧笔记做只会写出重复值。
- **出处**：第 125 章（125.2(1)）
- **别再犯**：注释里写「没配」之前，先去寄存器表里找一遍；台账里留一行寄存器值比留一句判断值钱。

### K-10 `RedwoodGPU` 这个类名不能改
- **症状**：GPU 隔离重构时把 `RedwoodGPU.cpp` 改名成 `JudylnGPU.cpp`，顺手会把类名也改掉。
- **根因**：用户态（`tools/mesa/redwood-drm/redwood_drm.c`，以及已经烧进镜像的 `libOSMesa`/`libredwood-gl`）用 `IOServiceMatching("RedwoodGPU")` 找服务；IOKit 的匹配看的是**类名**，不是实例名。改类名必须同时重编 GL 两条库并重新烧 ramdisk——那是「重构顺手把显示搞挂」的典型做法。
- **修法 / 结论**：文件名、内部函数名、用户客户端类名全部改 judyln；**IOService 类名与日志标签（`mi8gpu:`）、sysctl（`kern.mi8_brightness`）作为 ABI 保留**，并在代码注释里写明原因。已核验：内核字符串里 `RedwoodGPU` **47 处**、`mi8_brightness` 仍在、`mi8gpu:` **301 处**。
- **出处**：第 91 章（91.4、91.5）
- **别再犯**：改名要画一张「谁按名字找谁」的表，ABI 名单独列出来冻结。

### K-11 内核缺 `0x80`（userptr）→ 三个 FAIL 同源
- **症状**：
  ```
  TU: error: import of host pages 0x1051cc000 (262144 bytes) refused: Function not implemented
  metal2vulkan: the driver refused an import: ERROR_INVALID_EXTERNAL_HANDLE
  m2v_test: … 0 of 65536 pixels … -- WRONG        （三个用例同一形态）
  ```
- **根因**：`Function not implemented` = **ENOSYS**，来自 `redwood-drm` 替身里的 `0x80`（userptr）调用；内核的 selector 表只有 `Damage / GPUWorked / Scan / Show / Surface`，**没有 0x80**。于是 `VK_EXT_external_memory_host` 不可用 → `newBufferWithBytesNoCopy:` 被拒 → 后面的 `RenderPass(NoTargets)` 只是下游症状（没有 backing，自然没有 attachment）。
- **修法 / 结论**：内核补 `0x80`（`kRedwoodUserMemory`，约 60 行）。
- **出处**：第 98 章（98.2、98.3）
- **别再犯**：ENOSYS 要和参数错误分开报，否则会被当成「驱动不支持」而不是「我们没实现」。

### K-12 userptr 的三个实现要点（别把它想复杂）
- **症状**：以为要给用户页新建页表设施。
- **根因 / 要点**（读代码后发现的现成条件）：
  1. **`newBuffer()` 本来就按 4 KB 逐页映射**（`getPhysicalSegment` + `redwood_gpu_map`），所以用户页**不连续也能用**，不需要新建设施；
  2. `IOReturn free()` 在 `IOMemoryDescriptor.cpp:2356` 有 `while (_wireCount) complete();`——释放描述符会自动解线，不会漏 wired page，**不要显式 complete**；
  3. **必须整页**：shim 注释就写着 "pages of this process (whole ones)"，非对齐直接 `kIOReturnBadArgument` 并打日志（不猜、不截断）；
  4. **必须在 `gGPULock` 之外 `prepare`**：那里可能触发缺页，不能持锁。
- **修法 / 结论**：`withAddressRange(address, size, kIODirectionInOut, fTask)` → 锁外 `prepare` → `newBuffer(memory, 0, size, flags, &handle)` → `b->memory = memory`。前 4 次成功会打 `RedwoodGPU: user memory 0x…, N bytes, is buffer M`。
- **出处**：第 98 章（98.3）
- **别再犯**：先读现有分配器能做什么，再决定要不要造新设施。

### K-13 程序自己的页被 CPU 缓存 → `27936 / 65536`
- **症状**：userptr 通了之后，`own pages … copied by the GPU: 27936 of 65536 pixels red -- WRONG`；**首像素、末像素都对，中间大面积错，且错的是散在中间**。
- **根因**：不是范围算错、不是行距错，是「一部分数据没到」。CPU 写完 256 KB 之后，那些写很可能还在这个处理器的 cache 里（脏行）；GPU 经 SMMU 读内存，**不看 CPU 的 cache**，读到的是内存里上一次的内容。只有一部分脏行恰好被写回过，于是出现「27936 个对、其余错、首尾恰好对」。IOSurface 那些用例不受影响，因为那是驱动自己分配、走 `kIODirectionInOut` DMA 一致路径的内存。
- **修法 / 结论**：`syncUserPages()` 逐 physical segment 调 `flush_dcache64(phys, (unsigned)length, TRUE)`（arm64：clean+invalidate 到 PoC；依据 `osfmk/arm64/caches_asm.s:424`，`phys=1` 时按物理地址操作）。挂在两处：`userMemory()` 成功后一次、**`submit()` 里逐个 BO 检查 `b->user`**（程序可能在两次提交之间又写了）。`gpu_buffer` 新增 `bool user;`，只在 `0x80` 路径置位，所以 GL/IOSurface 热路径一次 dcache 操作都不会多。结果：**27936 → 65536**。
- **执行侧凭据**：`tl: sync 16384 bytes` 出现 4 次（打点只打前 4 次），16 KB × 16 段 = 256 KB，正好对上 `64 pages`——`IOMemoryDescriptor` 的 physical segment 是 **16 KB 粒度**。
- **出处**：第 99 章（99.2、99.3）、第 100 章（100.2）
- **别再犯**：非一致 DMA 两个方向都要管；只在导入时 clean 一次不够，提交前还要按缓冲再 clean。

### K-14 `IOLog` 在这套内核上不落 klog
- **症状**：在 `JudylnGPU.cpp` 里加了一堆 `IOLog` 打点，日志里 `RedwoodGPU:` **零命中**。
- **根因**：`IOLog` 在这套内核上不落 klog（实测两版日志零命中）。
- **修法 / 结论**：改成 `redwood_tl()`（日志里满屏的 `tl:` 就是它），并加 `extern "C"` 声明。第 136 章又踩了一次：`registerNotificationPort` 的 `IOLog` 换成 `redwood_tl` 之后，才第一次看见端口什么时候被撤（`tl: pnotify 0 off` / `tl: pnotify 0 on`）。
- **出处**：第 99 章（99.3 第 1 条）、第 136 章（136.3）
- **别再犯**：新打点先用一次上机验证「它真的出现在日志里」，再往上加逻辑。

### K-15 「仅 8 次成功导入」是打印上限，不是成功次数
- **症状**：第 127 章据此判断 userptr 这条路只是偶尔被用到。
- **根因**：误读。那 8 行是内核 `said++ < 8` 的打印上限。真实情况是 **420 条 `tl: u` 里 412 条 `cannot be wired`**，涉及 **366 个不同地址**（不是重复导入），同时 m2v 侧有 **824 次** `no-copy buffer refused (HostMemory)`。
- **修法 / 结论**：日志里「前 N 次」的旁边必须打累计总数；分析器按总数判读，不按行数。
- **出处**：第 128 章（128.5）
- **别再犯**：任何限次打点，都要配一条累计计数行。

### K-16 `prepare()` 失败后不能 `complete()`（panic 4745）
- **症状**：`74f7584b` 第一次真正跑起来，**44 秒 panic**：
  ```
  panic(cpu 1 caller 0xfffffff007a73480): IOMemoryDescriptor.cpp:4745 Assertion failed: _wireCount
  ```
  且**没有一条** `tl: u ... cannot be wired`。这不是「导入没失败」，而是失败那次的日志根本没轮到打印：`gpu_wire=2` 的新代码是**先 `complete()`、后 `redwood_tl()`**，`complete()` 里就 panic 了。
- **根因**（四个事实拼起来）：
  1. `_wireCount` **只在成功时**才加一：`if (kIOReturnSuccess == error) { if (1 == ++_wireCount) … }`；
  2. `wireVirtual()` 失败时走 `abortExit`，把已建好的 UPL 逐个 `upl_abort` + `upl_deallocate`，`_memoryEntries` 长度清零；
  3. `complete()` 第一句就是 `assert(_wireCount)`（同文件 4745 行）；
  4. `free()` 是 `while (_wireCount) { complete(); }`——有东西才收，没东西就不收。
  所以 **`prepare()` 失败 = 描述符已经被它自己收拾干净了**（什么都没 wire，`_wireCount` 还是 0）；再 `complete()` 不是「补一次 unwire」，而是拿 0 去撞 `assert`。第 128 章 P4 那句注释「prepare() 可能已经 wire 了一部分，所以要 complete() 收掉」是**反的**，它假设的泄漏不存在，它自己制造了一次停机。
- **修法 / 结论**：删掉失败路径的两处 `complete()`（故障注入分支与末尾通用失败分支），只留 `release()`；日志顺序改成先 `redwood_tl` 再 `copyin`。`grep -c 'complete('` 现在只剩两处注释，代码里一次调用都没有。原本那份 `296b7dce` 一直是这么走的（成功 wire 的 buffer 释放时也不调 complete），从来没漏。
- **出处**：第 131 章（131.1–131.3）
- **别再犯**：清理函数不是「多调一次没关系」的幂等操作；要按上游的计数契约调用。

### K-17 `cannot be wired (0x2)`：方向错了，不是页的问题
- **症状**：`406 / 406` 条 `cannot be wired` 全带 `(0x2, gpu_wire=2)`；首条 `tl: u 0x109240000/196608 prepare failed (0x2, …)`。八次 `copyin` 预触，**零次**让第二次 `prepare()` 成功。
- **根因**：`0x2` = **KERN_PROTECTION_FAILURE**。真因在 `vm_map_create_upl()`（`osfmk/vm/vm_pageout.c`）：
  ```c
  if (!(caller_flags & UPL_COPYOUT_FROM) && !(entry->protection & VM_PROT_WRITE)) {
          return KERN_PROTECTION_FAILURE;
  }
  ```
  而 `wireVirtual()` **只对 `kIODirectionOut` 置 `UPL_COPYOUT_FROM`**。所以任何不是 `Out` 的 `prepare()` 都要求映射可写；CA/Turnip 包的那块内存常常是 `PROT_READ`（`newBufferWithBytesNoCopy:` 的 CA 自有内存、只读 IOSurface、只读文件映射都是）。
- **修法 / 结论**：**方向阶梯**（仍在 `gpu_wire=2` 里，cmdline 不变）：
  1. `withAddressRange(…, InOut)` + `prepare(InOut)`——可写内存，语义最诚实；
  2. 失败 → 换成 `Out` 描述符 + `prepare(Out)`——只读映射，`UPL_COPYOUT_FROM` 绕开保护检查；
  3. 仍失败 → `copyin` 逐页预触 → 换 `Out` 再试（本次实测命中率 0，留作兜底）。
  只读**可执行**映射也不会被搞坏：`vm_pageout.c` 对 `UPL_COPYOUT_FROM` + `VM_PROT_EXECUTE` + 非可写有专门分支，把数据拷进内核缓冲再造 UPL，既不会 un-sign，也不影响 wire。
  结果：`cannot be wired` **406 → 0**，`no-copy 回退` **812 → 0**。
- **出处**：第 132 章（132.5、132.6）、第 134 章（134.1）
- **别再犯**：wire 失败先看 direction 与 protection 的组合，再怀疑页驻留。

### K-18 「零提交探针」先于「真提交」
- **症状**：`m2v_test` 会真的提交命令（blit / clear / 100 次计时）；而在 UCHE 未验证、`tu_debug=sysmem` 也没验的情况下，**第一次提交就有把 GPU 挂住的风险**，而当时的 cmdline 没有 `gpu_recover=1`，挂住就是整机卡死。
- **修法 / 结论**：先做一件不会提交任何东西的事——`vk_probe`（66,304 B），四步全部只读：
  1. `dlopen("/redwood/lib/libvulkan_freedreno.dylib")`；
  2. 通过导出的 `vkGetInstanceProcAddr` 取入口（没有 Vulkan loader）；
  3. `vkCreateInstance` → `vkEnumeratePhysicalDevices` → 打印设备名/API 版本/队列族；
  4. `vkCreateDevice`（只建对象，不建命令缓冲、不分配内存）→ 立刻销毁。
  **没有 submit、没有 VkDeviceMemory、没有碰 GMEM**；失败只会得到一个 `VkResult`。
- **出处**：第 93 章（93.1）
- **别再犯**：把「能不能建对象」和「能不能提交」拆成两次上机。

### K-19 ramdisk 的两条纪律（路径 / 基准）
- **症状 A**：`/bin/vk_probe: No such file or directory`，`[exit status 127]`——而 `apfs.py stat` 显示它就在 `/bin/vk_probe`，`0755`、66,304 B，与编译产物 sha 一致。
- **根因 A**：ramdisk 在运行时挂载在 `/redwood`。三条证据拼起来才清楚：① `/bin/ps` **不在任何一个 ramdisk 里**（v7/v10/v11c 的 `/bin` 只有 14 个条目），但日志里 `/bin/ps -A` 正常输出 PID 表 → 运行时的 `/` 是 iOS 系统卷；② `/redwood/bin/hello_dyn` 能跑，而 `hello_dyn` 只存在于 ramdisk 的 `/bin/` 下（ramdisk 里根本没有 `/redwood` 目录）→ ramdisk 被挂到 `/redwood`。所以 rc.jobs 里写的 `/bin/vk_probe` 打在了 iOS 卷的 `/bin` 上。
- **修法 A**：rc.jobs 里的程序**一律写 `/redwood/bin/...`**（同一条 rc.jobs 里其它条目全是 `/redwood/bin/...`，只有新加的那行漏了前缀）。这是第八十四章那条教训的第二次踩：**注入库与 launchd job 看到的根不是同一个**。
- **症状 B**：`adb24338` / `155cc2bb` 两版把指南针**悄悄倒退了两个版本**——`rd-v7` 里的 `libredwood-compass.dylib` 是 `2b86e437`（69,696 B，第八十六章那版，用户反馈「没转」），而真正的成品是 `502b9667`（70,424 B，第九十章定案「稳定转」）。
- **根因 B**：换 GPU 时为了「只多一个 Turnip」挑了个干净基准，却忘了那个基准比线上落后。
- **修法 B**：改成以 `rd-v9b`（指南针最终版）为基准重打。规则固定下来：**任何一次「以某个旧 ramdisk 为基准」，必须先和当前线上 ramdisk 做 `cmp_apfs.py`，把差异逐条看过再决定**，不能只看「我要加的那个文件」。
- **出处**：第 94 章（94.2、94.4）
- **别再犯**：基准选择本身是一次发布决策。

### K-20 第 95 章的两条：实例级入口 / 可重定位固件
**(a) 六个 NULL 是探针违反规范**
- **症状**：`libvulkan_freedreno opened` 之后，`vkEnumeratePhysicalDevices` / `vkGetPhysicalDeviceProperties` 等 **6 个函数全 NULL**，探针判「驱动不导出」。
- **根因**：这些函数**都是实例级**命令。Vulkan 规范规定 `vkGetInstanceProcAddr(NULL, name)` 只需回答**全局**命令（`vkCreateInstance` / `vkEnumerateInstanceVersion` / 枚举层与扩展等），实例级命令必须带实例句柄查询。日志顺序也证明 Turnip 入口是好的：`vkCreateInstance` 与 `vkEnumerateInstanceVersion` 那两条「does not export」**没有出现**。
- **修法**：`sym_at(instance, name)`，创建实例之后再查；错误文案也改了（`asked without an instance`）。
- **别再犯**：`NULL` 句柄查询只对全局命令有意义。

**(b) 「`p_paddr` 必须落在 DT 区域内」这个判据本身是错的**
- **症状**：SLPI 固件段 `0x94a00000..0x95b80000` 不在 vendor DT 声明的 `0x97C00000` 区域内，差 `0x3200000`，据此判「装不下」，还列了三种解释（槽 A 旧 / XBL 已加载 / 别的 SoC 变体）。
- **根因**：`drivers/soc/qcom/mdt_loader.c` 里 `relocate` 由段 flags 的 `QCOM_MDT_RELOCATABLE`（`BIT(27)`）决定；可重定位就把每段**整体平移**到 `mem_phys`，唯一要满足的是**跨度 ≤ 区域大小**。三块镜像（adsp/modem/slpi）全部带 `BIT(27)`，SLPI 跨度 `0x1180000`（17.5 MB）< 20 MB ✓，`offset = p_paddr - mem_reloc` 正好落在区域内。
- **修法 / 结论**：`check_image()` 按 `BIT(27)` 分「可重定位 → 比跨度」与「不可重定位 → 比绝对地址」；结论行打印 `(relocatable: loaded at the region base)` 与 `the span fits` / `the span is TOO BIG`。
- **出处**：第 95 章（95.2、95.3、95.4）
- **别再犯**：这是本项目第二次「看起来有理、实则违反上游语义」的判断（第一次就是 K-08）。教训固定下来：**凡判定某段固件/参数「不合法」，先去读消费它的那份上游源码，不要按名字猜语义**。

### K-21 建出 device 不等于 ring 能跑
- **症状**：`vk_probe` 打印 `THE GPU ANSWERS` 之后容易以为「通了」。
- **根因**：device 能建起来只证明「参数面」对（含 `GMEM_BASE=0x100000`、`GET_IOVA` 路径、`0x0e`/`0x0f` 故意缺席），**没有证明 ring 能跑、fence 会到、显存能写回**。
- **修法 / 结论**：单独的 `vk_submit`（66,472 B），四步各考一件事：
  | 步骤 | 考的是什么 |
  |---|---|
  | `vkCreateImage` 64×64 RGBA8 + `vkAllocateMemory`(DEVICE_LOCAL) + bind | GEM 分配、`GET_IOVA`、GPU 地址空间 |
  | `vkCmdClearColorImage` 到 `(0.25, 0.5, 0.75, 1.0)` | 命令流、寄存器打包 |
  | `vkQueueSubmit` + `vkWaitForFences(3000 ms)` | `MSM_SUBMIT` + ring + `MSM_WAIT_FENCE` |
  | `vkCmdCopyImageToBuffer` + `vkMapMemory` + 逐像素比对 | `clientMemoryForType` / `IOConnectMapMemory64` 与回读 |
  期望像素 `40 80 bf ff`，**4096 像素一个不许差**。
  **三重护栏**（第一次真往 ring 里丢命令）：① `setenv("TU_DEBUG","sysmem",1)` 在 `dlopen` **之前**（内核还没配 UCHE 时走 sysmem 绕开 GMEM）；② 先 `sleep(20)` 再碰 ring（万一挂住，前面启动日志已经打完）；③ fence 只等 **3 秒**，超时打印 `the GPU did not finish the work in time` 就退出。
- **结果**：**225 个 PM4 字**进 ring、ring 写到 **54**、fence 2 完成、`0 of 4096 pixels differ`。
- **出处**：第 96 章（96.1、96.2）、第 97 章（97.1）
- **别再犯**：验收标准写「像素」，不要写「接口返回成功」。

### K-22 一个 `abort()` 会毁掉整轮：把阶段切给 shell
- **症状**：探针已有 12 个阶段、失败不提前退出，但仍然一次崩掉毁掉整轮——**信号处理器救不了 `abort()`**，而 Metal 的断言就是 `abort()`。这台机器每一次启动都要拆装 U 盘。
- **根因**：进程隔离粒度不对。
- **修法 / 结论**：把阶段切给 shell（`rc.jobs` 一条一条执行，本来就是不受崩溃影响的不同进程），**不要 `fork()`**（会在多线程的 Vulkan 运行时里撞上锁）。工具只多一个 `stage=` 参数：带 `stage=` 就跑那一段、按结果给退出码；不带就只跑安全区。判读从 `SUMMARY n passed` 改成每个 `[ ok ]` / `[FAIL]` 一行，崩溃只是少一行 `[ ok ]`、多一行 `CRASH signal N`。
- **顺带多答一个问题**：第一个 `stage=` 的进程启动时两个属性**已经在服务上**了（前一笔无参数运行设的），它第一次问 Metal 就发现插件——这正是应用、以及 `metal=3` 之后窗口服务器看到的情形。
- **出处**：第 112 章（112.1）、第 113 章（113.1）
- **别再犯**：探针的「原子单位」是进程，不是函数。

### K-23 用 Windows 文本模式写 `rc.jobs` → 37 个 CR
- **症状**：`rc.jobs` 改完写进 ramdisk，**一条命令都跑不起来**，日志上只显示「找不到命令」，很容易误判成 ramdisk 结构或权限问题。
- **根因**：用 Windows 上的 Python 文本模式写文件，每一行都变成 `\r\n`（**37 个 CR**）。shell 拿到的是 `/redwood/bin/metal_test\r`。
- **修法 / 结论**：检查办法（以后每次改 `rc.jobs` 都跑一遍）：
  ```bash
  python3 tools/apfs/apfs.py cat out/rd-XX.apfs /etc/rc.jobs > /tmp/rc.chk
  wc -c /tmp/rc.chk                 # 与源文件同字节
  grep -c $'\r' /tmp/rc.chk         # 必须是 0
  diff -q /tmp/rc.chk out/rc.jobs   # 必须 SAME
  ```
- **出处**：第 113 章（113.3）
- **别再犯**：跨系统改 shell 脚本一律用二进制方式写（第 126 章把这条推广到了所有脚本）。

### K-24 着色器这条路：没有 MSL 编译器，且裸 AIR 不是 metallib
- **症状 A**：想给探针写 MSL。**这台机器没有 Metal 着色语言编译器**，`newLibraryWithSource:` 走不通。
- **症状 B**：用 `newLibraryWithData:` 递前端自带的 AIR，报
  ```
  library: metallib: Compile(InvalidInput(InputError { kind: Container(BadMagic), at: Container { offset: 0 } }))
  ```
- **根因**：**这不是 AIR 坏了**，是把裸 bitcode 递给了只认容器的公开入口。m2v 自己的源码里写着：
  > Bare AIR bitcode (no metallib wrapper), **which Metal itself refuses**: for the bridge's own fixtures only.
  > —— `NativeBridgeMetalFrontend.mm`（`native_bridge_metal_library_with_air` 上方）
- **修法 / 结论**：拆成两个阶段——`stage=air` 走 `dlsym native_bridge_metal_library_with_air`（前端为自带夹具开的裸 AIR 入口，已确认导出），`stage=metallib` 扫系统目录用 `newLibraryWithFile:` 加载。前者回答「翻译层认不认我们的着色器」，后者回答「Apple 自己的容器能不能读」。实测后者：`/System/Library/VideoDecoders/AV1SW.metallib`（80644 bytes）→ **11 functions**，first `"BlitLumaKernel_Uint"`。
  夹具是 `obj/runtime_examples.air`（**7,536 B**，由 `fixtures/public/examples/runtime_examples.ll` 用 `llvm-as` 汇编，构建时作为 `NMB_FIXTURE_AIR` 编进库）；用 hex 数组嵌进工具（`tools/runtime_examples_air.h`，7.5 KB，不额外占 ramdisk）。air entry 给出 **5 个函数**：`scale_and_offset invert_texels colored_vertex colored_fragment sampled_fragment`。
- **结果**：`PIPELINE MADE`、`drawn pixel 0xff4080bf`、compute `0 of 64 words wrong`、m2v 计数 `p2 D1 C1`（第一次有管线、有 draw、有 dispatch）。
- **附**：若要自己造 metallib，格式是已知的：`crates/metal2vulkan-air/src/container/mtlb.rs`（`MTLB` 魔数、0x58 字节头、函数表 `OFFT`/`MDSZ`/`HASH` 标签、bitcode 段），`container/tests.rs` 里有完整写入器。
- **出处**：第 111 章（111.3）、第 112 章（112.3）、第 114 章（114.2、114.3）、第 115 章（115.1）
- **别再犯**：公开 API 和自家后门入口要分开验；不要把两者的失败合成一个结论。

### K-25 Metal 的 device 列表在一个进程里只建一次并缓存
- **症状**：`metal_test` 第一版在发布属性**之前**先打印了一次 `MTLCreateSystemDefaultDevice()`（想记录「现在还是 nil」），结果测试永远以 `Metal found no device` 假失败。
- **根因**：Metal 的 device 列表在一个进程里只建一次并缓存；**那一次问到空，这个进程后面再怎么问都是 nil**。真凶是自己那一句。
- **修法 / 结论**：那一步换成读注册表（`IORegistryEntryCreateCFProperties`），只看属性在不在，不做任何 Metal 调用。顺序变成「**先发布、后提问**」。
- **出处**：第 109 章（109.3）
- **别再犯**：任何「探测」都要确认它不会把空答案留在缓存里。

### K-26 `MTLAddDevice` 是往数组里 append
- **症状**：手工调 `MTLAddDevice` 注册 device，风险是 crash 或下一次探测 abort。
- **根因 / 要点**：
  1. slide 解析是地址算术：`&MTLCreateSystemDefaultDevice - 0x181a34b3c + 0x181a1875c`（这一版解析到 `0x1984a875c`，落在 `Metal.framework` 里）；
  2. `MTLAddDevice` 是往 Metal 的 device 数组里 **append**，数组长度大于 1 时下一次探测会 `abort`（`MTLReportFailure("more than one device")`）——这是官方注释里记录过的真实事故（`triangle_app`，10 月 22 日 05:50）；
  3. slide 算错时地址可能看起来合理却指向任意代码，直接调用等于随机跳转。
- **修法 / 结论**（两处防御性设计，旧工具没有）：**用 `dladdr` 校验 `MTLAddDevice` 的解析结果必须落在 `Metal.framework` 里**；探针**步骤 0 先查已有 device**（`MTLCreateSystemDefaultDevice()` 是否 nil），有就不再加。
- **结果**：`step 5 PASS`（四条断言全过）、`step 6 MTLCreateSystemDefaultDevice() = NativeBridgeMetalDevice`、`-name` = `Turnip Adreno (TM) 630`。
- **出处**：第 103 章（103.3）、第 107 章（107.1）
- **别再犯**：任何「往全局表里塞东西」的私有 SPI，先读它表满时的行为。

### K-27 130 个 `judyln_metal_*` 符号：抄代码最贵的地方
- **症状**：官方 `HakiosMetalCA.m`（8,656 行）看起来可以直接移植。
- **根因**：两层依赖：① 它对 `judyln_metal_*` 有 **130 个**不同符号的硬依赖（`judyln_metal_device`/`_texture`/`_cb_*`…），**整个文件没有任何 `#ifdef`**，`metal_m2v=1` 只是把 **device 对象**换成 m2v 的，其余对象（texture/buffer/encoder）仍走这套直接发 PM4 的后端；② 这套后端的仓库 `github.com/vcvkk/darwin-redwood` **已 404**，我们手上既没有头文件也没有静态库。直接编译必然在链接期缺 130 个符号。
- **三条路与结论**：A 找回后端（不可行）；B 写 130 个桩（m2v 路径下永不执行，但**结构布局没有权威来源**，若 CA 真走到某个桩，返回垃圾 → 黑屏）；**C 重写 m2v-only 插件**（只依赖 `native_bridge_metal_open`；`MTLAddDevice` 的四条断言要重新验证，但每一行都是我们能解释的）。选 C：「宁可写 2,000 行自己解释得清的代码，也不写 130 个我无法验证的桩」。
- **落地的惊喜**：第一百零一章的三个发现把工作量压到 **166 行**（`judyln_metal_ca.mm`）——m2v 前端本身就是完整 Metal 实现（动态建 `NativeBridgeMetalDevice : _MTLDevice`、`class_addProtocol(MTLDevice + MTLDeviceSPI)` 一次声明 337 个 SPI、`installAnswers` 动态装能力表，注释写着 "hakios: iOS 16.5, whose _MTLDevice is of another size"）；`NativeAdrenoMetalPlugin.mm`（512 行）就是干净插件，其余 400 行是 sheng/iPadOS27 特有、可整段删除；discovery 基础设施（`metal=N`、`metal_props.c`、`metal_plugin.plist`、系统卷 symlink）一行不用改。
- **出处**：第 92 章（92.3）、第 100 章（100.6）、第 101 章（101.1–101.3）、第 102 章（102.1/102.2）
- **别再犯**：「代码能拿到」和「代码背后的库能拿到」是两件事。

### K-28 插件漏了 `self = [super init]`
- **症状**：第一轮审查抓到我漏了这行。
- **根因**：`_MTLDevice` 的 `init` 是注册路径的一部分，不能省。
- **修法 / 结论**：`-initWithAcceleratorPort:` 第一件事 `self = [super init]`（与官方 `NativeAdrenoMetalPlugin` 对齐）。
- **出处**：第 102 章（102.1 第 1 条）
- **别再犯**：principal class 的 init 链不是样板代码。

### K-29 第 104 章的两个缺陷叠在一起
- **症状**：`step 3 -- _MTLDevice is here, subclass yes, MTLDevice NO, MTLDeviceSPI NO` → `FAIL step 3`，探针硬失败退出。
- **根因**：
  - **缺陷 A（插件）**：`RedwoodMetalDevice` 这个类**没有声明** `MTLDevice` / `MTLDeviceSPI` 协议。它只是 `: _MTLDevice`，conformance 只在前端返回的 `NativeBridgeMetalDevice` 上。之前我以为「断言读的是返回的对象，类不用管」——但如果 `MTLAddDevice`（或它之前某一步）真的检查 principal class，这里就会 abort。官方 `redwoodmetal.m` 的做法是**类本身也 `class_addProtocol`**（它的注释写着：在本文件里声明，因为 `MTLDeviceSPI` 是私有的、需要 337 个方法，写出来等于抄 337 个实现不了的签名）。
  - **缺陷 B（探针）**：`step 3` 把协议检查做成**硬失败**，而且检查的是 **class**。① `MTLAddDevice` 的注释说的是「交给它的**那个对象**」，真正该检查的是 `initWithAcceleratorPort:` 返回的 device；② 硬失败让探针**在到达 step 4 之前就退出**，把「插件到底能不能开 device」这个更要紧的问题挡住了。
- **修法 / 结论**：
  ```objc
  + (void)load                                // 类随 bundle 到达时就声明
  {
      class_addProtocol(self, @protocol(MTLDevice));
      if (Protocol *spi = objc_getProtocol("MTLDeviceSPI")) class_addProtocol(self, spi);
  }
  ```
  `-initWithAcceleratorPort:` 里再来一次（幂等，`object_getClass(self)`）——`+load` 是 per-image 的，第二条加载路径不该依赖它跑过。探针侧：`step 3` 只保留 `isSubclassOfClass:_MTLDevice` 作硬条件、class 的协议检查降级为提示行；**新增 `step 4b`** 检查 device 对象的 `conformsToProtocol(MTLDevice)` 与 `(MTLDeviceSPI)`。
- **结果**：`step 3 PASS`（class 两个协议都 yes）、`step 4b PASS`。
- **出处**：第 104 章（104.1–104.3）
- **别再犯**：协议声明要确认「到底哪个对象被检查」，不能靠「反正前端声明过」。

### K-30 em dash 写进 klog 变乱码
- **症状**：日志里出现 `step 1 PASS b  bundle ...` 这类乱码。
- **根因**：源码里用了 em dash（`—`）和 `·`，写进 klog 后变成 `b `。
- **修法 / 结论**：两个文件都转成纯 ASCII（**0 个非 ASCII 字符**），日志从此可读、可 grep。
- **出处**：第 104 章（104.3 末）
- **别再犯**：探针与内核日志一律 ASCII。

### K-31 「bundle 里 TLS 没初始化」——一个被证伪的假设
- **症状**：`09501267` 上机 `step 4` 里 `SIGSEGV`：
  ```
  m2v_ca: step 4 -- IOAcceleratorES service 0x120f, opening the device
  judyln-metal: metal=0, opening the m2v device (cache /private/var/tmp/m2v)
  [killed by signal 11]
  ```
  进程只剩 launchd 的 `[killed by signal 11]`，**没有任何地址**。而同一次启动里 `m2v_test` 就在探针前面几行 PASS，它调的正是 `native_bridge_metal_open(TURNIP, CACHE, 0, missing)`。
- **当时的推断**：不是「这个函数坏了」，是「**在 bundle 里调它**坏了」。差别只有：代码位置（`MH_EXECUTE` vs `MH_BUNDLE`）、`registryID`、`TU_DEBUG`、autorelease pool、`missing` 回调。`registryID` 已排除（前端只把它存进 `gRegistryID`，由 `-registryID` 返回，不参与 open 的任何分支，第 4589 行）。最可疑的是 **TLS**：`libadreno_metal_bridge.a` 里有 `__thread_vars`（0x3a8 字节）、`__thread_data`（0x1d0）、`__thread_bss`（0x129），并绑定 `__tlv_bootstrap` / `__tlv_atexit`——`MH_EXECUTE` 的 TLS 由 dyld 在主 image 里分配，`MH_BUNDLE` 是另一条路径。
- **结论：证伪**。下一轮 `a9843c05` 打出 `judyln-metal: native_bridge_metal_open returned NativeBridgeMetalDevice`——整个 m2v 运行时（Rust `nmb_device_open`、`objc_allocateClassPair`、`installAnswers`、Turnip 的 `vkCreateInstance`）都在 `MH_BUNDLE` 里跑通了，**bundle 这条路没有 TLS 问题**。
- **出处**：第 105 章（105.2）、第 106 章（106.2）
- **别再犯**：把假设写成「如果 pc 落在 `__tlv_bootstrap` 那么…」这种**可判定**的形式，比写「最可疑是 TLS」值钱。

### K-32 真正的崩溃：探针多 release 了一次
- **症状**：device 开出来了，紧接着
  ```
  m2v_ca: CRASH signal 11 at address 0x20
  m2v_ca:   pc 0x1cf6dae98 (libobjc.A.dylib + 0x2e98)
  m2v_ca:   lr 0x100320b64 (m2v_ca_probe + 0x4b64)
  ```
- **根因**：`lr` 是**返回地址**。反汇编那一带是 `bl _objc_release`（`0x4b60`，`0x4b64` 是它后面的指令）——崩在 `objc_release(alloc 出来的那个对象)` 里面，`objc_release` 自己没 `bl` 出去，它在 `+0x2e98` 读 `[?, #0x20]`（`class_t` 的 `data()` 偏移）时撞上 `0x20`。
  **为什么那个对象已经不能碰**：把插件源码单独编成 `.o` 再反汇编，`-initWithAcceleratorPort:` 是 **init 家族**，按语言规则它 **consume** 掉 `+alloc` 给的那个 +1；我们的实现把 `self` 换成了前端返回的 device，所以 ARC 在尾声对 `self` 调一次 `objc_release`（成功路径和拒绝路径都调）——**这是对的**。真实 discovery 写的是 `[[cls alloc] initWithAcceleratorPort:port]`，它只持有返回值。
  而探针写成 `((id (*)(id, SEL, io_service_t))objc_msgSend)([cls alloc], sel_getUid("initWithAcceleratorPort:"), service)`：经过函数指针强转，ARC 看不到「这是 init 家族」，只当成一条普通消息（返回 +0），于是**为局部变量 retain 了一次、作用域结束再 release 一次**——插件已经 release 过 self，这是**第二次**。对象被释放两次，第二次在 `objc_release` 里踩到已回收的类指针。
- **修法 / 结论**：给函数指针类型加 `__attribute__((ns_consumed))`，ARC 就改成**调用前 retain 一次、调用后只释放自己那一份**。先在 scratch 文件里验证过语义（`tools/t_consume.mm`，两个函数只差这个属性）：无属性 → 消息后紧跟 `objc_release`；有属性 → 多一次 `objc_retain`，消息后没有 `objc_release`。改完重编，`step 4` 那段的汇编里消息之后不再紧跟 `objc_release`。
- **出处**：第 106 章（106.3、106.4）
- **别再犯**：`objc_msgSend` 强转等于把 ARC 的语义信息扔掉；用 `typedef` + `__attribute__((ns_consumed))` 把它补回来。

### K-33 `@autoreleasepool` 与「栈上崩溃」的崩溃处理器
- **症状 A**：`-initWithAcceleratorPort:` 里崩，而 `m2v_test` 里同样的调用好的。
- **根因 A**：`native_bridge_metal_open` 第一句就是 `gInFlight=[NSMutableSet set]`，一个 autoreleased 对象；而 `-initWithAcceleratorPort:` 是 `objc_msgSend` 从一个 C 调用者进来的，**自己没有 pool**。`m2v_test` 的调用就在 `@autoreleasepool` 里。这一条是真的漏了。
- **修法 A**：补 `@autoreleasepool`。（补对了，但**不是崩因**——补了之后仍然崩，崩点还从「open 里」挪到「open 之后」，见 K-32。）
- **症状 B**：`09501267` 那次只有 `[killed by signal 11]`，**地址一个字都没有**。
- **根因 B**：栈上崩溃 → 处理器在已耗尽的栈上再崩 → 内核按默认动作杀进程。
- **修法 B**：崩溃处理器改 **`SA_ONSTACK` + 独立 64 KB 栈**（`sigaltstack`）；处理器打印 `si_addr`、pc、lr，再沿 fp 链走 24 帧（带 `next <= fp` 的环保护），并用 `dladdr` 符号化成 `bundle + offset` / `lib.dylib + offset`。
- **出处**：第 105 章（105.3）、第 106 章（106.4）
- **别再犯**：信号处理器必须能在「栈已经没了」的情况下工作。

### K-34 第一版不能加 `metal=`
- **症状**：bundle 已经静默进镜像（`8a212677`），看起来下一步就该开 `metal=`。
- **根因**：`metal=N` 是「让系统真的切到 Metal 渲染」的开关，而官方反复实测 **half-made device 会让每个问 Metal 的 daemon abort 并被 launchd 循环重启**。第一版只把 bundle 放进去、**完全不激活**，系统照常 GLES，零风险。
- **附带确认**：`metal_props` 的行为完全符合设计——它检查的是 `metal_clients=`（**不是** `metal=`），没给就只打印不设置：`metal_clients= was not given at boot, so the device stays closed` + `MetalPluginName (none)`。
- **出处**：第 102 章（102.4）、第 103 章（103.1）
- **别再犯**：能「装进去不激活」的，就不要「装进去顺便打开」。

### K-35 闸门是按进程名放行的
- **症状**：写了探针，`metal=1` 下却没有任何进程能设属性。
- **根因**：设属性要过 `IOService::setProperties`，本内核唯一的通路是把 `metal=N` 写进 cmdline，且**谁可以设是按进程名放行的**：
  ```c
  static bool metal_allowed(const char * who)
  {
  	if (gAcceleratorMetalLevel >= 3) return true;
  	if (gAcceleratorMetalLevel == 0) return false;
  	if (strcmp(who, "backboardd") == 0 || strcmp(who, "SpringBoard") == 0 ||
  	    strcmp(who, "SpringBoardSettings") == 0)
  		return gAcceleratorMetalLevel >= 3;
  	if (gAcceleratorMetalLevel == 1)
  		return strcmp(who, "metal_props") == 0 || strcmp(who, "metal_test") == 0 ||
  		    strcmp(who, "metal_drv_test") == 0;
  	return true;                    /* level 2: everything else */
  }
  ```
- **修法 / 结论**：这一轮的工具必须叫 **`metal_test`**（名字在 level 1 的白名单上）；窗口服务器要到 `metal=3` 才放进——因为「没做完的 device 不是降级，是 abort」，一个 abort 的守护进程会被 launchd 反复拉起，那就是死循环。
- **出处**：第 109 章（109.1）
- **别再犯**：闸门按进程名设计时，工具名就是接口的一部分。

### K-36 「上 metal=3」单独做没有用
- **症状**：`metal=3` 之后 CA 仍然走 GLES：`redwood: metal: no device in this process; CoreAnimation keeps OpenGL ES by itself`。
- **根因**：闸门（`metal_allowed`）管的是「**谁可以设属性**」，不是「**谁可以看见**」。而没人早设，窗口服务器就永远问不到：这一轮 backboardd 在 `08:00:26` 问 Metal，而 `rc.jobs` 里的工具要到 `08:01:03` 才设属性。要让 CA 走 Metal，**唯一的时间点是服务注册时**，也就是内核里。
- **修法 / 结论**：
  ```c
  if (gAcceleratorTakesProperties && metal >= 3) {
  	accelerator->setProperty(kAcceleratorPluginNameKey, "RedwoodMetal");
  	accelerator->setProperty(kAcceleratorPluginClassNameKey, "RedwoodMetalDevice");
  	IOLog("IOAcceleratorES: metal=%u: … published here, before launchd and the window server …\n", metal);
  }
  ```
  仍然只在 `metal>=3` 做：属性在**服务**上，任何之后问 Metal 的进程都会读到，包括 backboardd；一个没做完的 device 不是降级，是 abort。
- **出处**：第 115 章（115.2、115.3）
- **别再犯**：把「权限闸门」和「可见性时序」当成两个问题分别验。

### K-37 窗口服务器拿到了 device，又被我们自己的 hook 撤走
- **症状**：`metal=3` 生效、桌面没崩、窗口服务器真的找到了驱动，但 GLES 出帧还有 **140 条**：
  ```
  08:00:26.592 backboardd judyln-metal: metal=3, cache /private/var/tmp/m2v, registryID 0x10000012b
  08:00:27.108 backboardd judyln-metal: turnip loaded, vkGetInstanceProcAddr at 0x10b108ce8
  08:00:27.250 backboardd judyln-metal: native_bridge_metal_open returned NativeBridgeMetalDevice
  08:00:27.25  redwood: metal: NativeBridgeMetalDevice taken out of the window server (1 in the list, 0 now);
               MTLCreateSystemDefaultDevice() = nil
  ```
- **根因**：`libredwood` 的 hook 把 Metal 的 device 表清空，于是 CA 的下一句 `MTLCreateSystemDefaultDevice()` 得到 nil，自己退回 OpenGL ES。`userland/src/inject.c` 的注释写了原因：
  > `assert(metallib_url != nil);` — ogl-metal.mm:3308 … **QuartzCore.framework/default.metallib is not in this image**（`ios165/select-system.py` drops every .metallib under the framework directories）。That is fourteen aborts in one boot with launchd restarting the server after each …
  所以当初是**故意**把 device 撤走的。同一段注释末尾留了开关：Boot-arg **`camtl=1` leaves the device where it is**。
- **修法 / 结论**：加上 `camtl=1`；而 `select-system.py` 的 `KEEP_METALLIB` **第一行就是** `System/Library/Frameworks/QuartzCore.framework/default.metallib`——文件当初被裁掉、后来又被明确加回保留名单了。**两件事都到位，只差 `camtl=1` 这一个 boot-arg 没加上**。另外把 `stage=metallib` 改成先查 QuartzCore 的 `default.metallib`（`stat` + `newLibraryWithFile:`），把「文件在不在、能不能加载」变成日志里一行。
- **结果**：`camtl=1` 之后 `taken out of the window server` 在整份日志里出现 **0 次**；CA 真的建了管线（47 条管线相关日志、26 条 `native-metal message`）。
- **出处**：第 117 章（117.1、117.2）、第 119 章（119.1）
- **别再犯**：历史补丁的注释里往往已经写好了开关名和解法，读注释比读代码快。

### K-38 看门狗把「正在编译」当成了「画面冻住」
- **症状**：CA 从 `08:00:27` 开始建 device，到 `~08:01:21` 被杀，**54 秒**；这 54 秒里 GPU 一次提交都没有：
  ```
  metal_watch: window 1..4 of 4: SpringBoard pid 7, 0 submission(s) in 4 s
  metal_watch: SpringBoard stayed at pid 7, but nothing reached the GPU in 16 s: the picture is frozen
  metal_watch: removed the two properties -> 0
  metal_watch: killing backboardd (pid 13) ... killing SpringBoard (pid 48)
  ```
- **根因**：我上一轮加的「16 秒零提交 = 冻屏」判据，把「**一个健康但还在编译着色器**」的窗口服务器判成了冻屏。这 54 秒它在 CPU 上翻译着色器，而这正是健康的样子。
- **修法 / 结论**：拆成早晚两段——`metal_watch early` 跑在 `rc.jobs` 最前，**只判 pid（12 秒），永远不读计数器**（它接 abort 循环，不可能把编译误判成冻屏）；`metal_watch`（全部）挪到 `rc.jobs` 最末，pid + 计数器，**60 秒窗口，且一旦出现一次提交立刻返回**。
- **出处**：第 119 章（119.2）
- **别再犯**：任何一个「X 秒没动静就干预」的判据，先问「正常的长耗时路径会不会也这样」。

### K-39 零 GPU 提交 ≠ 冻屏（连「画过之后静止」也是零提交）
- **症状**：60 秒窗口仍有漏洞：**一个已经画出过帧、随后桌面静止的窗口服务器，在任何 60 秒窗口里提交数同样是 0**。它和「冻屏」在计数器上完全一样，而区分它们需要看像素，而这条路径没有读像素的办法。
- **根因**：判据不可判定。这个漏洞的代价比它要防的事更大：误杀一次 = 这一版的 CA 结果全废 + 又要多一次上机；冻屏一次 = 一次重烧盘。
- **修法 / 结论**：默认改成**只观察、不干预**：
  | 情形 | 默认行为 |
  |---|---|
  | SpringBoard 缺失/pid 变化（abort 循环） | **撤属性 + 重启**（这条不会误判，保留） |
  | pid 稳定、缓存是空的、零提交 | 打印「这一版还在翻译每个管线」，**不动** |
  | pid 稳定、缓存是暖的、零提交 | 打印「要么冻屏、要么桌面静止，本程序分不出来」，**不动** |
  | pid 稳定、有提交 | 打印帧数曲线，**不动** |
  要判冻屏时加 boot-arg **`mwfreeze=1`**（`pack_payload.py --append`，只改 payload 头里的 cmdline，**不重打 ramdisk**），看门狗用 `sysctlbyname("kern.bootargs")` 读它。观察窗口从 60 秒拉到 2 分钟：**8 个窗口 × 15 秒**，每窗口打印 SpringBoard pid、该窗口的 submissions、缓存条目数；**一旦某窗口 submissions > 0 立刻打印 `work is reaching the GPU` 并返回**（这条曲线就是「CA 从拿到 device 到第一次提交到底花了多久」）。
- **结果**：这一版如果还按「零提交 = 冻屏」处理，就会在 `08:02` 把正在翻译的 CA 杀掉；它只报「缓存 19 → 20 条目，要么冻屏要么静止，分不出来」，**CA 因此活到了 3360 帧**。
- **出处**：第 120 章（120.1、120.2）、第 121 章（121.4）
- **别再犯**：宁可误撤（代价是一次启动的答案），不要误杀；但更好的做法是把判据降级成观察。

### K-40 撤属性要撤两个键
- **症状**：看门狗撤属性后，registry 读出来是 `MetalPluginName absent, MetalPluginClassName set`。
- **根因**：只把 Name 设成空串。这是个没人设计过的状态：metal 有类可实例化，却没有 bundle 可加载。
- **修法 / 结论**：两个键都清（`value->getLength() == 0` 走 `removeProperty(key)`，**不需要改内核**）。顺带解释了一处「discovery 找不到 device」：它发生在撤了一半属性、又刚杀掉两个进程之后，**下一个进程就开出了 device**，属瞬时，不是能力缺口。
- **出处**：第 119 章（119.2 第 2 条）
- **别再犯**：成对设置的属性要成对清除。

### K-41 着色器缓存一条都没写进去（`mkdir 0700`）
- **症状**：CA 首帧要 54 秒，而且**每次启动都付一遍**。日志里第 22 条消息：
  ```
  [metal2vulkan-degrade-shader-cache-entry-not-written] metal2vulkan: an entry of the shader cache
  directory /private/var/tmp/m2v was not written: the directory, a temporary file in it or the rename
  over the entry failed (cap 26843545600 bytes, an entry at most 268435456 bytes)
  ```
- **根因**：目录在、空间够、rename 却失败——因为**权限**。插件里那行是 `mkdir(kCaches[i], 0700);`——「第一个拿到 device 的进程是谁，这个目录就归谁」。第一个拿到的往往是 `backboardd`（uid **0**），于是 `/private/var/tmp/m2v` 是 root 的 0700；而真正需要写缓存的客户端是 **SpringBoard（uid 501）**。它写不进去 → 运行时打一行字、继续跑、**不带缓存** → 每一次启动、每一个管线都要从 AIR 重新翻译一遍。
- **修法 / 结论**：`mkdir(kCaches[i], 0777); chmod(kCaches[i], 0777);`（`chmod` 不是多余的：`/private/var` 跨启动存活，上一版留下的 0700 目录会让缓存永久失效）。
- **验证的坑（这条 bug 藏了这么久的原因）**：配套的 `stage=cache` 必须**先 `seteuid(501)` 再试**建文件 + rename + 删除（真实 uid 仍是 0，所以能切回来）。**用 root 测一个 0700 目录会通过**。而且 `rename` 是否允许取决于**目录**的权限、不是文件，所以只测「能不能 create」会放过一种坏目录——要按 m2v 的真实写法（临时文件 + rename 覆盖到条目上）测。
- **结果**：`stage=cache` → `/private/var/tmp/m2v:16/ok …`（**mode 0777、owner 0、16 个条目**，501 下 create 与 `rename over an entry` 都是 yes）；条目数 16 → 19 → 20 观察期还在涨；**1–200 帧 148.88 s → 82.40 s（−44.7%），前 200 帧少花 66 秒**。
- **出处**：第 119 章（119.3）、第 120 章（120.3）、第 121 章（121.5）、第 126 章（126.3）
- **别再犯**：权限 bug 要用「真实 uid」去测，否则永远复现不出来。

### K-42 状态栏红条 `rdar:45025538` 是我们自己的 `fbscale=2`
- **症状**：状态栏一条红色 `rdar:45025538`，同时 `mg_test: main-screen-class = (none)`、`PUIProgressWindow got screen class -1`。
- **根因**：**不是系统文案**。三条外部证据：dipa-studio/ios-sweet 的公开笔记（`red status bar "rdar:45025538" = UIKit "No status bar visual provider for screen"`，原因是屏幕尺寸不是任何一台真 iPhone）；misakaX 的 `DI_redbar_fix_34306.cowperation` 解开后只有一个 plist（`com.apple.iokit.IOMobileGraphicsFamily` → `canvas_width 828, canvas_height 1791`）；威锋那篇是改 `com.apple.UIKit.plist` 的一个 string。我们自己的日志：画布 **750 x 1624 @2 = 375 x 812 点**——375×812 这个点尺寸确实存在（iPhone X / XS / 11 Pro），但它是 @3x 的 **1125 x 2436**；**@2x 的 750 x 1624 不是任何一台真机**。而这个 750 x 1624 是我们自己设的：`kFBDefaultWidth 1125` / `kFBDefaultHeight 2436` / `kFBPointsWide 375` / `kFBPointsHigh 812` / `kFBDefaultScale 3`，`fbscale=2` 把这个 375×812 点按两个像素一点画（填充率砍到 2.25 分之一），并把 `/chosen:display-scale` 写成 2。
- **修法 / 结论**：去掉 `fbscale=2` → **1125 x 2436 @3 = iPhone X**，`main-screen-class` 从 `(none)` 变成 **`+15`**、`PUIProgressWindow` 从 `-1` 变成 **`15`**，红条消失。`fbscale` 是纯 boot-arg，**不需要重编内核、不需要重打 ramdisk**。
- **代价**：像素 1.22 M → 2.74 M（**2.25 倍**），手势期 **45.3 fps → 29.6 / 32.9 fps**，GL 内耗时 p50 **3.9 → 13.4 ms**（**3.4 倍**，超线性）。
- **后续（828×1792 也输）**：改用 iPhone XR 的 828 x 1792（414×896 @2）之后 `main-screen-class` **仍是 `(none)`**、`screen class` **仍是 `-1`**——说明 MobileGestalt 不是按尺寸查表，是**对着 loader 声明的产品**（iPhone X / 1125×2436 @3）去查的。三档帧率：750×1624@2 **45.3 fps**（红条）／828×1792@2 **36.7 / 42.7 / 38.4 fps**（红条）／1125×2436@3 **29.6 / 32.9 fps**（正常）。这台机器只有一个可用尺寸 **1125 x 2436 @3**，`fbscale` 不能用。
- **结论**：红条与帧率只能二选一，选前者；省回来的性能要从带宽拿。
- **出处**：第 107 章（107.3、107.4）、第 108 章（108.1、108.2）、第 110 章（110.4）
- **别再犯**：把「屏幕身份」当成需要真机型号匹配的约束，而不是一个可以随便调的分辨率。

### K-43 `p0 D0`：没有管线就不能上 `metal=3`
- **症状**：m2v 的状态行 `status c105/0 d105 p0 x6 R102 D0 F101 M2531 C0 B3`。
- **读法 / 根因**：`p0` = 0 个 pipeline，`D0` = 0 次 draw，`R102` = 102 个 render pass（**全是 clear**），`B3` = 3 次 blit。也就是说：设备的「提交 / 清屏 / 拷贝」都验过，「着色器 + 管线 + 真的画一个三角形」**一次都没验过**。窗口服务器一启动就要画东西，管线不通就是 abort 循环——所以在 `metal=3` 之前必须先把着色器这条路走通。
- **修法 / 结论**：给探针加管线 + 三角形阶段。判据与像素位置无关：顶点 (-1,-1) (3,-1) (-1,3) 盖满整张目标，三个颜色都是 (0.25, 0.5, 0.75, 1)，所以回读必须是 **`0xff4080bf`**（BGRA8 小端：B 0xbf, G 0x80, R 0x40, A 0xff）。管线编译了但没画 → 留下 clear 的黑（`0xff000000`）；画偏了 → 是中点也不是这个值；两种都会 FAIL。
- **结果**：`p2 D1 C1`——这台机器的 m2v **第一次有管线、第一次有 draw、第一次有 dispatch**。
- **出处**：第 110 章（110.6）、第 111 章（111.2、111.3）、第 115 章（115.1）
- **别再犯**：功能矩阵按「做了什么」（pipeline / draw / dispatch / blit / clear）列，不按「用例 PASS 了几个」列。

### K-44 三个被误读的指标
1. **GPU 提交计数（`0x7d`，`kRedwoodGPUWorked`）不能用来判「有没有在画」**。观测窗口 8 × 15 s 全部读到 `0 submission(s)`，而同一时段 `tl:` 显示帧在稳定地走（08:03 有 423 行、08:04 有 364 行）。原因是 `redwood_gpu_worked()` 的计数器被内核自己每 5 秒的那条报告读走并清零（`0x7d` 的契约就是「自上次问起」，**读即清零**）——**15 秒的窗口永远读不到**。以后不要再拿它判：`tl: v` 帧号才是。
2. **`tl: d 3355 partial 0 box 0,0,0,0 whole 1 since 0` 不是「整屏脏区」**。出自 `MiniIOMobileFramebuffer.cpp:2857`：`partial` 打的是 `fDamageUse`，`whole` 打的是 **`fPanelWhole`（这一帧只有一层 surface）**。所以 `whole 1` 是**单图层**。真正的信号是 `partial 0`：金属路径没有脏矩形，因为 `MiniIODamage()` 是 GLES 侧 `userland/src/eagl.c` 上报的，**Metal 侧没有对应的桥接**。
3. **静止时 10.0 fps 不是算力上限**。间隔中位 99.9 ms、p10–p90 只有 7.5 ms 的抖动 → 这是**节拍**（GLES 那条路径静止时同样是 99 ms 中位）。`kFBRefreshHz = 60`、`armVSync()` 的周期是 `NSEC_PER_SEC/60`，而 99.9 ms 来自 CA 自己的静止省电节拍。真正该看的是**每帧的合成成本 18.2 ms**：按 10 Hz 算占空比 18%，若提到 60 Hz 就是 18/16.7 > 1，顶不住。
- **出处**：第 121 章（121.3、121.4）、第 125 章（125.2(4)）
- **别再犯**：从一个日志字段推因果之前，先确认这个字段打的是你以为的那个变量。

### K-45 第 126 章的三个误读
1. **`TU: info: TU_DEBUG=0x1` 不是 sysmem 又开了**。查 `tu_util.h:39-53`：`TU_DEBUG_STARTUP = 1 << 0` → `0x1`（日志里这个）、`TU_DEBUG_SYSMEM = 1 << 4` → `0x10`（未置位）。sysmem 位没开，Turnip 确实在为附件自己选路。
2. **Turnip 全局 sysmem 并没有按住什么**。`camtl_gmem=1`（`unsetenv("TU_DEBUG")`）实验：18 个进程走 unset、0 个走默认；93 个 `[ ok ]`、0 个 `[FAIL]`、0 崩溃、0 断言、CA 命令缓冲 4217 条、GLES 出帧 0 条；每帧合成 `own` p50 **17.98 → 17.65 ms（−1.8%，噪声级）**、稳态间隔 99.86 → 99.84 ms、合成行数 2436 不变。结论：**无害无收益**——Turnip 的 `use_sysmem_rendering()` 对 CA 这套附件（有 backing 的 IOSurface / BGRA）本来也选 sysmem。已回退，回退后 sha 与 `296b7dce` **逐字节相同**；这条实验不必再试第二次。
3. **首帧时刻不是缓存指标**。实测两版 **40.91 / 43.80 s**（+7.1%）——那是 launchd → SpringBoard → CA 走到桌面的固定时间，`mach_absolute_time` 从开机算起，着色器缓存影响不了它。第 125 章写的「首帧 40.9 s 该明显变小」是错的。真正的证据：**1–200 帧 148.88 s（1.3 fps）→ 82.40 s（2.4 fps，−44.7%）**、200–600 帧 46.7 → 41.9 s、600–1200 帧 94.3 → 59.8 s（中间 60 s 停顿消失）、看门狗缓存条目 19→20 → **8 个窗口恒定 20**。第三次复测（4690 帧）坐实：首帧 44.4 s、1–200 帧 80.2 s。
- **出处**：第 126 章（126.1、126.2、126.3）、第 127 章（127.1）
- **别再犯**：缓存预热用「冷启动段耗时」证明，不要用「第一帧时刻」证明。

### K-46 冻结探针一次没打印：把微秒当成了纳秒
- **症状**：第 133 章加的冻结探针在一整场里**一次都没打印**，而那一场有 **10 段超过 4 秒的静默**（最长 43 s、22.3 s、16.3 s…），它本该在每段第 4 秒时都打一行。
- **根因**：探针自己的单位写错了。拿墙钟反推 `mach_absolute_time()`：
  ```
  附近墙钟 104.43 s   tl:a raw=104424075   raw/1e6=104.42 s
  ```
  **这台机器上 1 tick 就是 1 µs**（不是 Apple 常见的 24 MHz）。于是 `real - gFreezeLast > 2 * NSEC_PER_SEC` 实际是 **2000 秒**，`real - gLastStallWake > 100 * NSEC_PER_MSEC` 实际是 **100 秒**。P2 的「停摆唤醒限流」同理：真有 presenter 卡住时，唤醒要等一百秒才允许第二次。
- **修法 / 结论**：新增
  ```c
  static uint64_t nanosSince(uint64_t now, uint64_t then)
  {
          uint64_t ns = 0;
          absolutetime_to_nanoseconds(now - then, &ns);
          return ns;
  }
  ```
  本文件所有「多久以前」都走它，两处替换。`gap` 那一路（`absolutetime_to_nanoseconds` 之后比较）**一直是对的**，所以 `tl: idle 2015 ms` 这些数字从来没错过——错的只有「拿原始差值直接和 `NSEC_*` 比」的地方。
- **结果**：修好之后 `tl: frozen` 一次来了 **14 行**：`tl: frozen 4014 ms: handed 0 vsyncs and 0 frame infos since the last report, queue 0, vsync port GONE`。
- **出处**：第 135 章（135.1、135.2）、第 136 章（136.1）
- **别再犯**：时间常量不要和裸 tick 差值比；先量一次 tick 的物理单位。

### K-47 `fb_filter=0` 反而更慢；NEON 化被数据降级
- **症状**：想靠去掉逐像素双线性权重（`fb_filter=0`）把每帧 CPU 合成 15.7 ms 压下来；再想靠 NEON 化 `drawRows` 拿 2–3 倍。
- **实测**：`fb_filter=1`（前一场）`own` p50 **15,741 µs**，`fb_filter=0`（这一场）**16,578 µs**——去掉双线性权重**反而更慢**（噪声量级内的更慢）。所以 `own` 的成本不在权重计算，在内存带宽：**11 MB 读 + 14 MB 写在 15.7 ms 里 ≈ 1.6 GB/s**。
- **NEON 也被降级**：分配的选项是 `IOOptionBits options = kIODirectionInOut | kIOMemoryPhysicallyContiguous | (gFlip == 1 ? kIOMapWriteCombineCache : 0);`，我们跑的 `fb_flip=1` **已经是 write-combine（最好的一档）**。而代码里早有一行实测注释：面板内存「逐字写 1000 行 13 ms，memcpy 的宽写 4 ms」（EXP-0125）。**2436 行 × 4 ms/1000 ≈ 9.7 ms 就是写面板的理论下限**，再加读源与拼行 ≈ 15 ms——**这条路径已经到底了，向量化改不动它**。
- **顺带否决**：`fb_flip=2` 不是优化，它**不给** write-combine（只加 flush），别拿它提速。
- **结论**：唯一的出路是把这一趟整个删掉（零拷贝）。
- **出处**：第 137 章（137.3）、第 138 章（138.3）、第 139 章（139.2、139.3）
- **别再犯**：先证明瓶颈是算术还是带宽，再决定写不写 SIMD。

### K-48 零拷贝的三连关：开关 → `scan` 赋值 → 物理连续
**第一关（第 137 章）：以为是代码挡住，其实是两个默认 0 的开关**
- **根因**：`flipScanout()` 的尺寸条件，而 `fWidth/fHeight` **不是面板尺寸**：
  | 变量 | 值 | 来源 |
  |---|---|---|
  | `fPanelWidth/fPanelHeight` | **1440×3120** | `vinfo.v_width/v_height`（DPU 实际面板） |
  | `fWidth/fHeight` | **1125×2436** | `gFBWidth/gFBHeight` 或 `kFBPoints* × scale`（报给系统的帧缓冲） |
  ```c
  /* 拆管：要求表面 == fWidth × fHeight = 1125×2436  ← CA 今天给的正是这个 */
  if (gSplit && !fSplitOn && s->w == fWidth && s->h == fHeight) splitSetup(stride);
  /* 不拆管：要求表面 == fPanelWidth × fPanelHeight = 1440×3120 ← 没人给这个 */
  else if (s->w != fPanelWidth || s->h != fPanelHeight) return false;   /* "copying it instead" */
  ```
  **所以挡住零拷贝的不是代码，是 `fb_scanout` 和 `fb_split` 两个默认 0 的开关。** CA 的 1125×2436 表面恰好是 `splitSetup()` 一直在等的那种输入（`step = 1125<<21 / 1440`，两管各 563→720）；v18（`a1ef6c9a`）之所以 59 fps 就是这条。

**第二关（第 138 章）：开关开了仍然 0 条 scanout 日志——`flipScanout()` 从来没被调用过**
- **根因**：缺的是 `scan` 的赋值。`present()` 里 `if (layer == 0 && gScanOn)`——**只有 `fb_scan=1` 才进这个分支**；`gScan` 是「GPU 先把这一帧放大到 1440×3120」的那张表面（填它的是 `eagl.c`，CA 走 Metal 之后没人填，`gScanFresh` 永远假），而 `fb_scanout` **不参与这个判断** → `scan` 永远是 NULL，两个开关形同没开。
- **修法**：
  ```c
  if (layer == 0 && (gScanOn || gScanout != 0)) {
          …
          } else if (gScanout != 0 && only && !fFlipGivenUp && (单层铺满)) {
                  scan = s;        /* 帧本身，不是它的副本 */
          }
  }
  ```
  安全边界全在 `flipScanout()` 里：它依次检查 `fFlipOn`、`fFlipGivenUp`、尺寸（拆管要 1125×2436）、stride（≥ 1125×4 且 4 字节对齐）、以及 `scanoutPhysical()` 能否给出一整段连续物理地址。任何一条不满足就 `return false`，调用点退回 `drawLayer`（CPU 合成）+ 打一行原因。**最坏是「没提速」，不是黑屏或花屏。**

**第三关（第 140 章）：这次有答案了——物理不连续**
- **症状**：559 帧、`tl: e` **554 条**、`nothing copied` **0 条**，但 `flipScanout()` 被调用了并说了为什么拒绝：
  ```
  fb_scanout: not one contiguous run (physical gap after 16384 of 11225088 bytes
              (segment 2 at 0xb0d8c000, want 0xb2d74000)): copying it instead
  ```
  **表面的物理内存只在前 16 KB（4 页）连续，之后断掉。** 第 138 章那处 `scan = s` 是必要的，但还不够——DPU 只能拿一个地址 + stride 去读，**11 MB 必须是一整段**。

**第四关（第 140.1/140.2，已改未验）：机制本来就有，只是被 `fb_scan` 关着**
- **根因**：`MiniIOSurfaceReserveContiguous(bytes)`：趁系统还没碎（`start()` 期间）抢 2 段连续物理内存（`kIOMemoryPhysicallyContiguous`），算出 `gScanExpect`，之后**大小完全相等**的表面请求会直接领走它（`surfaceMemory()`：`gScanPieceArmed && bytes >= 10 MB && bytes == gScanExpect`）。两处调用都写着 `if (gSplit != 0 && gScanout != 0 && gScanOn != 0)`——**又是那个「为 GLES 的 gScan 表面准备的」条件**；而且 `start()` 那处**从来没调用过 `MiniIOSurfaceArmScanPiece()`**，即使预留了也不会被领走。
- **修法**：`start()` 改成 `gSplit && gScanout`（去掉 `gScanOn`）；预留尺寸 = `PAGE_SIZE + 0x20000 + ((fWidth*4+255)&~255)*fHeight`（1125×2436 → **11,360,256 B**）；**补上 `MiniIOSurfaceArmScanPiece()`**；预留后打一行、`surfaceMemory()` 大表面（≥8 MB）申请时打一行（`match` / `no match`）——尺寸不是精确相等时直接给出两个数字，不用再猜。`gScanExpect = PAGE_SIZE + round_page(need)`，而表面请求的是它自己的 `allocSize`，两者必须一模一样。
- **出处**：第 137 章（137.7、137.8）、第 138 章（138.1、138.2、138.6）、第 139 章（139.6）、第 140 章（140.1、140.2、140.5）
- **别再犯**：一个「没生效」的功能，按「开关 → 数据流赋值 → 硬件约束」三层逐个排除，不要跳层。

### K-49 屏幕冻结：我们答应了「关屏」，却什么都没关
- **症状**：用户报告**超过一定时间不触摸屏幕，屏幕就冻结，动画播到一半卡住，用手动一下就继续**。日志里：
  ```
  tl: frozen 4014 ms: handed 0 vsyncs and 0 frame infos since the last report, queue 0, vsync port GONE
  ```
  `vsync port GONE` + `handed 0`——**不是内核没叫它，是它根本没在听**（这个客户端把 vsync 通知端口撤了）。
- **根因**：`selector 12`（`kFBMethodRequestPowerChange`）三次调用把时序对上了：
  ```
  08:01:29  backboardd  selector 12  in [0x0]        ← 关屏
            （11.6 秒里一条 tl: v 都没有；tl: frozen 4025/6037/8037/10050，vsync port GONE）
  08:01:40  backboardd  [Display] Main will unblank   ← 它自己说的：刚才被 blank 了
  08:01:40  backboardd  selector 12  in [0x1]        ← 开屏，帧立刻回来
  ```
  backboardd 的闲置计时器到了、请求把显示关掉，而我们的旧代码 `return kIOReturnSuccess;`，**一行都没做**——没有停 DPU、没有动背光、没记状态。于是 system 以为显示已关（不再产生帧），面板实际亮着、停在最后一帧。真正让屏幕变黑的背光写入这个内核还没有（WLED，`redwood_pmic_init` 仍被禁用）。**这不是渲染问题，是电源状态说谎。**
- **修法 / 结论**：`fb_pwr=1`（默认）关屏请求返回 `kIOReturnUnsupported`——「我做不到」，系统就别当它关了；`fb_pwr=0` 旧的不做任何事的答应（复现老行为用）。每次状态变化打一行：`tl: pwr 0 (off): refused, there is no backlight to turn off` / `tl: pwr 1 (on)`。顺带把 `registerNotificationPort` 的 `IOLog` 换成 `redwood_tl`（以后会看到 `tl: pnotify 0 off` / `tl: pnotify 0 on`）。
- **结果**：`tl: frozen` **14 条 → 1 条**。
- **出处**：第 133 章（133.1、133.4）、第 136 章（136.1–136.3）、第 138 章（138.4）
- **别再犯**：凡「答应了一个我们做不到的请求」，系统会按答应的语义行动；要么做到，要么诚实地拒绝。

### K-50 U 盘引导链与充电模式的坑（122–124 章）
1. **`wfi` 空转会饿死 DXE 的定时通知，而高通充电驱动带看门狗**。第一版充电屏是 `for(;;){ 画一帧; 100 次 wfi; }`；`wfi` 只让 CPU 睡，**不派发任何 EFI 事件**，而 DXE 驱动的周期性工作（包括充电驱动喂自己的看门狗）是靠定时器事件的通知来跑的。同族平台的 `QcomChargerCfg.cfg` 版本记录里就有一行 "Adding parameter to support enabling watchdog when charging is enabled"，后面又是 "disabling watchdog as default"——机制存在、是否启用取决于配置。若它是开着的，而我们按在 `wfi` 里几十分钟不派发事件，充电可能在某个时刻被驱动自己关掉（症状正好是「插着充电器但电量不涨」）。改法：`CreateEvent(EVT_TIMER)` + `SetTimer(1 s)` + **`WaitForEvent`**（等待时把 TPL 降到 `TPL_APPLICATION` 并派发通知，CPU 仍然睡着）。**标注：这是一条假设，不是结论**（手机没电，没在真机上验证过）。
2. **记事本写 BOM 就进不了充电**：如果 `boot.mode` 被写成 BOM（`EF BB BF`），`charge` 就不再可识别，菜单退回 `ios`——在只想充电的时候那是最坏结果。所以用 `tools/set_boot_mode.py`（纯 ASCII + LF）。
3. **不自己碰 GPT**：槽位写在 GPT 分区条目的 Attributes 位（`PART_ATT_PRIORITY_VAL` / `ACTIVE` / `SUCCESSFUL` / `UNBOOTABLE`），而且 `SetActiveSlot` 还会调 `UfsGetSetBootLun()` 改 UFS 的 Boot LUN，**这两样写错任何一处就开不了机**。改成复用固件同源的 `SwitchSlotsApp.efi`（94,208 B，复制成 U 盘上的 `slotsw.efi`）。
4. **切槽后重启会又冒菜单**（U 盘插着时固件每次都启动 `judyln-run.efi`）→ 加 `passthrough` 模式，**只放行一次**（读到就立刻写回 `ios`），否则会把自己锁在外面；失败时写回 `ios` + 红屏 `SLOT SWITCH FAILED` + 错误码，不静默。
5. **`WriteModeFile` 用「先 Delete 再 CREATE」而不是直接覆盖**：`EFI_FILE_MODE_CREATE` 打开已存在文件**不截断**，而 `passthrough` 比 `ios` 长，覆盖会留下 `...ugh` 这样的尾巴。
6. **拔下 U 盘就卡死**：充电屏每 30 秒 `LogToUsb()` 往 U 盘追加一行，而它一直持有 `FindTagged()` 返回的 FAT 卷句柄；U 盘一拔，`SimpleFileSystem` 面对消失的设备做 I/O，循环就被挂住。修法：进充电屏前写最后一行日志，然后 **`Root->Close(Root)`**，此后循环完全不碰 U 盘（画面在帧缓冲里，节拍在 `WaitForEvent` 的定时器事件里）。
7. **第一次能编 UEFI 应用，三个坑**：`PACKAGES_PATH` 里混进 Windows 路径（WSL 继承 Git Bash 的 cwd）→ `build` 报 "One Path in PACKAGES_PATH doesn't exist"；**`-fno-stack-protector` 必须加**（Ubuntu 的 gcc 默认开 stack protector，EDK2 不提供 `__stack_chk_guard`，链接会因为 `Fill()` 里一个数组就失败）；**`memcpy`/`memset` 要自己给**（gcc 会为大块拷贝发出调用，而 UEFI 应用没有 libc），两个函数各两行转给 `CopyMem`/`SetMem`。
8. **顺带的事实两类**：① 快充**归固件不归 XNU**（`QcomChargerDxeLA` 持有 APSD / QC2.0/QC3.0 HVDCP / JEITA / FCC-ICL / 充电看门狗；`bsd/dev/redwood_battery.c` 开头自己写明 "Charger limits and JEITA protection therefore remain firmware-owned"，XNU 只读缓存）；② 那几次**根本没插充电器**——`USB input 0x04 (nothing)`、电量 22% → 15%、电流 -562 → -866 mA，所以 `-708 mA` 不是「充电失败」而是「没充电」。
- **出处**：第 122 章（122.2、122.4、122.5、122.6）、第 123 章（123.2）、第 124 章（124.2–124.5）
- **别再犯**：EFI 阶段的「空转」必须是 `WaitForEvent`，不是 `wfi`。

## 三、这条链路的层次图

```
CA（CoreAnimation / QuartzCore.framework，Metal renderer）
│  谁负责：Apple 自己的合成器，它只决定「用哪个 renderer」
│  踩过：红条 rdar:45025538 ← 屏不是任何一台真机（K-42）；selector 12 说「关屏」我们答应了却没做（K-49）；
│        它自己那条 assert(metallib_url != nil)（ogl-metal.mm:3308）是 default.metallib 被裁的后果（K-37）
│
├─ CA 插件  /redwood/lib/RedwoodMetal.bundle → judyln_metal_ca.mm（166 行）
│  │  principal class RedwoodMetalDevice : _MTLDevice，只做四件事：super init / access(turnip) /
│  │  setenv TU_DEBUG=sysmem / 挑可写 cache 目录 → native_bridge_metal_open
│  │  谁负责：我们（方案 C 重写，替代 8,233 行 redwoodmetal.m）
│  │  踩过：130 个 judyln_metal_* 符号 + 后端 404（K-27）；self=[super init] 漏（K-28）；
│  │        类没声明 MTLDevice/MTLDeviceSPI（K-29）；em dash 乱码（K-30）；
│  │        裸 AIR ≠ metallib（K-24）；cache 目录 0700（K-41）；三个诊断开关
│  │        NATIVE_METAL_WARNINGS / NMB_LOG_STDERR / SHENG_LOG_GPU（118 章）
│  │
├─ m2v 运行时  frontend.o（1,122,320 B）+ libadreno_metal_bridge.a（28,272,376 B）
│  │  Metal 前端（NativeBridgeMetalFrontend.mm，4,939 行）+ Rust 桥（169 个 nmb_* 符号）
│  │  谁负责：上游 AdrenoMetal@243d63c + steelbrain/metal2vulkan@624bab39，我们只打补丁/链接
│  │  踩过：sparse checkout 与镜像源（K-05）；llvm-as 版本（K-04）；裸 AIR 只有自家入口收（K-24）；
│  │        需要 VK_EXT_external_memory_host（K-11）；no-copy 回退 812 次；
│  │        shadowed-texture：1125×2436 BGRA8 / 4608 字节行 = 10.9 MB 纹素每次使用前拷进、每次写后拷回
│  │
├─ Vulkan（无 loader，直接 vkGetInstanceProcAddr）
│  │  踩过：实例级命令不能用 NULL 句柄查（K-20）
│  │
├─ Turnip  /redwood/lib/libvulkan_freedreno.dylib（Mesa 25.0.7，10,831,628 B，612 个目标 0 error）
│  │  谁负责：从 Mesa 源码编，必须与镜像 GL 同版本；只导出 vkGetInstanceProcAddr
│  │  踩过：GMEM_BASE=0（K-07）；VA_START/VA_SIZE 补了反而全失败（K-08）；
│  │        GMEM 1 MiB / UCHE 早配好（K-09）；TU_DEBUG=0x1 不是 sysmem（K-45）；
│  │        use_sysmem_rendering() 本来就按附件选路（K-45）
│  │
├─ libdrm 替身  tools/mesa/redwood-drm/redwood_drm.c（253 行）
│  │  drmIoctl 的低字节当 selector 发给 IOKit
│  │  踩过：syncobj 一堆 NONE() 桩（90 章评估、3 次 SYNCOBJ_WAIT 失败）；
│  │        userptr 0x80 要新开 selector（K-11）；host-page import 返回 EIO（126.5）
│  │
├─ 内核  iokit/Kernel/JudylnGPU.cpp（IOService 名仍是 RedwoodGPU）+ bsd/dev/judyln/judyln_gpu.c
│  │  msm 请求面 0x40–0x4c + 0x7b–0x7f，另加 0x80 userptr
│  │  谁负责：我们；IOService 类名、mi8gpu:、kern.mi8_brightness 是 ABI
│  │  踩过：0x80 缺 → ENOSYS（K-11）；prepare/complete 所有权 → panic（K-16）；
│  │        只读映射 0x2 + 方向阶梯（K-17）；0x7d 读即清零（K-44）
│  │
├─ redwood_adreno.c → a630（GMU / SMMU / ring / zap / microcode）
│  │  踩过：两个客户共用一个 ring 不互踩（97 章：GLES 提交 4352 次、我们的 Vulkan 是 submission 2）
│  │
└─ 显示链：1125×2436 surface → fb_scanout + fb_split（SSPP0+SSPP1）→ DPU → 面板 1440×3120
   谁负责：我们（这一层从 GLES 时代就在，m2v 一行不改）
   踩过：fbscale=2 换来红条（K-42）；gScan 表面由 eagl.c 填，CA 切 Metal 后没人填；
         splitSetup 等的是 1125×2436（K-48）；DPU 只能读一整段连续物理内存（K-48 第三关）；
         双管道 latch 同步（仍未解）；CPU 逐行双线性缩放占掉 60 fps 全部预算（K-47）
```

**一句话读法**：CA 到 GPU 每一层都各自踩过一次，**唯一没有踩坑的是「内核 GPU 启动 + 显示链路」这一层**——第 90 章的判断（「能留的比想象多，内核与显示链路一行不改」）在 90–140 章的实测里成立。真正被反复证伪的是**我们自己对日志字段和上游语义的解读**，不是代码。

## 四、性能账

### 4.1 预期基线（上游，同一台 Adreno 642L）
| 指标 | 值 | 出处 |
|---|---|---|
| hakios-metal（直发 PM4）滑动 fps | **100–104** | 第 90 章 |
| hakios-metal 设置页滚动 fps | **89–91** | 第 90 章 |
| metal2vulkan + Turnip 滑动 fps | **50–57** | 第 90 章 |
| metal2vulkan + Turnip 设置页滚动 fps | **41** | 第 90 章 |
| 我们的 GLES 滑动 fps | **48–54** | 第 90 章 |

### 4.2 Vulkan / m2v 自身
| 指标 | 值 | 出处 |
|---|---|---|
| Turnip 驱动自报 Vulkan 版本 | **1.4.305**；device API **1.3.305**，`type 1`（INTEGRATED_GPU） | 第 96 章 |
| 队列族 | **1 个**，1 queue，`flags 0x7`（GRAPHICS\|COMPUTE\|TRANSFER） | 第 96 章 |
| `vk_submit` image 内存 | **20,480 B**，type bits `0x3`，选了 type 0 of 2 | 第 97 章 |
| `vk_submit` 提交 | **225 words**，ring 写到 **54**，fence 2 完成，0 of 4096 像素不同 | 第 97 章 |
| `m2v_test` device 创建 | **191.8 ms** / **189.8 ms** | 第 98、100 章 |
| blit fill 1 M words | **172.31 / 171.68 / 171.86 ms**（三次上机） | 第 98、100、103 章 |
| render-pass clear 1080×2400 | **7.25 / 7.36 / 7.22 ms**（2,592,000 像素全对） | 第 98、100、103 章 |
| 100 次全屏 clear（提交 + 等待） | **6.083 ms 平均 / 4.474 最好** → **5.929 / 4.520** → **5.996 / 4.657** | 第 98、100、103 章 |
| 提交次数（m2v_test 一场） | **141 次**，0 SIGSEGV；GLES 显示链同时在跑 | 第 98 章 |
| 同 ring 共存 | GLES 提交计数涨到 **4352**，我们的 Vulkan 是 **submission 2**，互不踩 | 第 97 章 |
| 同 ring 密集 fence | `tl: f fence 4477`；fence 到 **3584** 之后继续工作 | 第 100 章 |
| 管线 / draw / dispatch（第一次） | `p2 D1 C1`；三角形像素 **0xff4080bf**；compute **0 of 64 words wrong**（2…65） | 第 115 章 |
| 系统 metallib | AV1SW.metallib **80644 bytes → 11 functions** | 第 115 章 |
| QuartzCore `default.metallib` | **1,014,208 B、141 个函数**，**12 of 12** 按名字取出 | 第 119 章 |

### 4.3 CA 在 Metal 上（`296b7dce` 基线，3360 帧 / 8 分 38 秒）
| 指标 | 值 | 出处 |
|---|---|---|
| `com.apple.coreanimation.command-buffer` | **2826** 条 | 第 121 章 |
| 内核帧号 | **1 → 3360** | 第 121 章 |
| `redwood-gl: frame` | **0** 条（整屏都是 Metal 画的） | 第 121 章 |
| 崩溃信号 / 断言 | **0** | 第 121 章 |
| 第 1 帧时刻 | 开机后 **40.9 s**（那时是开机画面） | 第 121 章 |
| 1–200 帧 | **148.9 s → 1.3 fps** | 第 121 章 |
| 200–600 / 600–1200 帧 | 46.7 s（8.5）／94.3 s（6.4，中间约 60 s 只出 1 帧） | 第 121 章 |
| 1200–2000 / 2000–2800 / 2800–3360 帧 | 79.5 s／80.3 s／55.9 s，均 **10.0 fps** | 第 121 章 |
| 稳态帧间隔 | 中位 **99.9 ms**（p10 96.6 / p90 104.1，抖动 7.5 ms） | 第 121 章 |
| 每帧合成成本 | **18.2 ms**（按 10 Hz 占空比 18%；60 Hz 则 18/16.7>1） | 第 121 章 |
| no-copy 回退 | **259 次**（全来自 backboardd，集中 08:01/08:03） | 第 121 章 |
| 整屏 damage | `tl: d 3355 partial 0 box 0,0,0,0 whole 1 since 0`（`whole`=单图层，非脏区） | 第 121 章 |

### 4.4 三次基线复测（可复现性）
| 指标 | 第 1 次 `296b7dce` | 第 2 次 `c91a1abd` | 第 3 次 `296b7dce` | 出处 |
|---|---|---|---|---|
| 帧数 | 3360 | 4226 | **4690** | 第 127 章 |
| 首帧时刻 | 40.9 s | 43.8 s | **44.4 s** | 第 127 章 |
| 1–200 帧时长 | 148.9 s | 82.4 s | **80.2 s** | 第 127 章 |
| 合成 own p50 | 17.98 ms | 17.65 ms | **17.65 ms** | 第 127 章 |
| 稳态帧间隔 p50 | 99.86 ms | 99.84 ms | **100.32 ms** | 第 127 章 |
| 看门狗缓存条目 | 19 → 20 | 恒定 20 | **恒定 20** | 第 127 章 |
| 崩溃 / 断言 / GLES 出帧 | 0 / 0 / 0 | 0 / 0 / 0 | **0 / 0 / 0** | 第 127 章 |
| `shader-cache` 写入失败 | 2（message 22/50） | — | **2** | 第 127 章 |
| no-copy 回退 | 518 | 406 | **824** | 第 127 章 |
| `SYNCOBJ_WAIT` | — | — | **2** | 第 127 章 |

### 4.5 手势期（交互）帧率：这才是真指标
| 配置 | 画布 / 点尺寸 | 手势期 fps | GL 内耗时 p50 | 出处 |
|---|---|---|---|---|
| `cbeecb79`（`fbscale=2`） | 750×1624 / 375×812 @2 | **45.3**（214 swap / 5 s） | 3.9 ms | 第 108 章 |
| `4c1d1090`（iPhone XR 尺寸） | 828×1792 / 414×896 @2 | **36.7 / 42.7 / 38.4** | 8.9 ms | 第 110 章 |
| `1e8a6f15`（无 fbscale） | 1125×2436 / 375×812 @3 | **29.6 / 32.9** | 13.4 ms | 第 108 章 |
| `193f1885`（稳定组合） | 1125×2436 @3 | **24.1 / 26.4 / 27.3** | 13.4 ms | 第 111 章 |
| `b8b7d70a`（管线验证版） | 1125×2436 @3 | **24.0 / 28.9 / 32.8** | — | 第 115 章 |
| `296b7dce`（第三次复测，9 段手势 / 186 触摸） | 1125×2436 @3 | **4.4–7.6（多数 5.7）**，间隔约 175 ms，最大 752 ms | — | 第 127 章 |
| `6feca36e`（21 段手势） | 同上 | **5.5–7.3** | — | 第 132 章 |

> 静止 10 fps 与手势 5.7 fps 不是矛盾：前者是 CA 的静止省电节拍，后者是「每帧 86 ms 在等 GPU」。`>2x 中位的卡顿` 从前两次的 20 次涨到 **269 次**（第 127 章）。

### 4.6 每帧的时间去哪了（第 137 章的账）
| 段 | 数值 | 是什么 | 出处 |
|---|---|---|---|
| `tl: f fence` p50 | **50–68 ms**（基线 50,252 µs／`6feca36e` 50,981 µs） | 程序自己 `WAIT_FENCE` 等 GPU | 第 132、137 章 |
| `tl: e own` p50 | **15.3–15.7 ms**（15,741 µs） | 把表面缩放拷进面板帧缓冲（CPU 逐行双线性） | 第 137 章 |
| `tl: e wake` | **58 µs** | 唤醒 3 个 helper 线程 | 第 137 章 |
| `tl: e helpers_after` | **106 µs**（p50 0.15 ms） | 等另外 3 个 helper 收尾（4 线程均匀、并行有效） | 第 137 章 |
| `tl: v ready→done` p50 | **17–18 ms**（17.93 ms） | 帧生命周期几乎全是 CPU 缩放 | 第 128、137 章 |
| 出帧间隔中位 | **59–100 ms** | 上面两段 + 排队/节拍 | 第 137 章 |
| 缩放吞吐 | **224 M 像素/秒**；2436 行 × 1440 像素在 15.7 ms 内 | 读 11 MB + 写 14 MB ≈ **1.6 GB/s** | 第 137 章 |
| 写面板理论下限 | **9.7 ms**（2436 行 × 4 ms/1000；EXP-0125：逐字写 1000 行 13 ms、memcpy 宽写 4 ms） | `fb_flip=1` 已是 write-combine | 第 139 章 |
| 60 fps 预算 | **16.6 ms** —— 光 CPU 放大就吃掉全部 | 结构上不可能稳定 60 fps | 第 137、139 章 |

### 4.7 冻结 / 停顿的量化
| 指标 | 值 | 出处 |
|---|---|---|
| 51.7 s 静默里 SpringBoard runloop 圈数 | **1697 圈**，间隔 **33.32 ms = 30.0 Hz**，每圈 `commit` 仅 **12 µs** | 第 133 章 |
| 同期 backboardd 命令缓冲 | **0 条** | 第 133 章 |
| 基线静止空档的 runloop 频率 | **3.5–11 Hz**（圈间隔 90–290 ms） | 第 133 章 |
| 冻结时的 `tl: frozen` | `handed 0 vsyncs`、`vsync port GONE` | 第 136 章 |
| `fb_pwr=1` 前后 | `tl: frozen` **14 → 1** | 第 138 章 |
| 60 s 级全局停顿（三次） | 5 / 9 / 7 次 >5 s，最长 **60.0 s** | 第 128 章 |
| 第三次复测停顿 | 7 次 >5 s（帧 2 后 42.7 s；帧 4240 后 26.8 s；帧 4365 后 13.7 s；帧 4 后 11.9 s；帧 4500 后 11.3 s；帧 4432 后 7.5 s；帧 4648 后 5.8 s） | 第 127 章 |
| 主线程 runloop（整圈 / 唤醒→commit / commit 本身） | p50 269 / 260 / 3 µs；p90 6669 / 5253 / 800；**p99 272773 / 272046 / 4274**；max 1083543 / 1083535 / 25344 | 第 127 章 |
| presenter GPU 等待 | **9 µs 均值 / 162 µs 最大 / 0 帧超 16.7 ms**（cap 500 ms） | 第 132 章 |

### 4.8 改善 / 回退的关键节点
| 动作 | 效果 | 出处 |
|---|---|---|
| `0x80` userptr 补上 | buffer/texture 从「拒」变「成」；两个 IOSurface 用例 0 → 65536/65536 | 第 99 章 |
| `flush_dcache64` 缓存清理 | 自有页 **27936 → 65536**，`m2v_test: PASS` | 第 100 章 |
| `mkdir 0700 → 0777` + `chmod` | 1–200 帧 **148.88 → 82.40 s（−44.7%）**；缓存条目恒定 20 | 第 126 章 |
| 方向阶梯（InOut → Out） | `cannot be wired` **406 → 0**；`no-copy 回退` **812 → 0** | 第 134 章 |
| 方向阶梯之后的帧率 | 出帧间隔中位 **100.0 → 59.3 ms**；首次出现 **148 个 20 ms 以下**的帧 | 第 134 章 |
| 干净的一场（无进程重启） | `own` **15.31 ms（−13%）**；401–601 帧中位 **19.2 ms（52% <20 ms）**；602–801 帧 **16.6 ms（93% <20 ms）= 连续 60 fps** | 第 135 章 |
| 去掉 `fbscale=2` | 45.3 → 29.6/32.9 fps（红条消失的代价） | 第 108 章 |
| `fb_filter=0` | 15,741 → **16,578 µs（更慢）**，已否决 | 第 138、139 章 |
| Turnip 全局 GMEM 分层 | 17.98 → 17.65 ms（−1.8%，噪声）→ 已回退 | 第 126 章 |
| `fb_threads=4` + `fb_bind=0` | `own` 17.65 → 17.37 ms（−1.6%，噪声），不构成结论 | 第 132 章 |

### 4.9 零拷贝 / 回读的字节账
| 项 | 值 | 出处 |
|---|---|---|
| CA 表面（拆管输入） | **1125×2436**，stride 4608（1125×4=4500 → 4608 对齐） | 第 137 章 |
| 面板 | **1440×3120**；DPU 单管缩放 828→1440 = **1.739x**（低于已验证的 1.92x） | 第 108 章 |
| 表面总字节 | **11,225,088 B**；`fb_scanout` 只能拿到前 **16,384 B（4 页）**连续 | 第 140 章 |
| 预留的连续段长度 | `PAGE_SIZE + 0x20000 + ((1125*4+255)&~255)*2436` = **11,360,256 B** | 第 140 章 |
| shadowed texture | 1125×2436 BGRA8 / 4608 字节行 = **10.9 MB** 每帧拷进 + 拷回 | 第 132 章 |
| `m2v_test` 回读规模 | 1,048,576 words；1080×2400 = 2,592,000 像素；64 pages = 262,144 B = 256 KB | 第 98、100 章 |
| 每帧合成搬运 | 读 **11 MB** + 写 **14 MB**，在 15.7 ms 内 ≈ **1.6 GB/s** | 第 137 章 |
| `tl: e` 行数 / 帧数（零拷贝失败的两场） | **858 / 859**（第 138 章）、**554 / 559**（第 140 章） | 第 138、140 章 |

### 4.10 镜像体量
| 项 | 值 | 出处 |
|---|---|---|
| `libvulkan_freedreno.dylib`（strip 后） | **10,831,628 B**，sha256 `a001c0a0…` | 第 91 章 |
| `frontend.o` | **1,122,320 B**，sha256 前缀 `4290b66633b96d16` | 第 92 章 |
| `libadreno_metal_bridge.a` | **28,272,376 B**（去调试后），`15816c041ab69528` | 第 92 章 |
| `m2v_test` | **21,457,048 B** → `llvm-strip -x` 后 **18,460,812 B** | 第 92、97 章 |
| `vk_probe` | 66,304 B → 66,336 B | 第 93、95 章 |
| `m2v_ca_probe` | 68,552 → 68,888 → 85,960 B | 第 103、106 章 |
| `RedwoodMetal`（bundle 二进制） | 21,494,216 → 21,494,752 → 21,539,568 → 21,539,616 → 21,539,672 B | 第 102、104、118、119、125 章 |
| `metal_test` | 70,224 → 87,656 → 88,704 → 107,752 → 108,280 → 126,120 → 126,704 B | 第 109–120 章 |
| `metal_watch` | 67,272 → 67,664 → 68,040 B | 第 116、118、120 章 |
| ramdisk 峰值 | **31,375,360 B**；payload **50,790,080 B**（`PAYLOAD_MAX_SIZE = 0x04000000` = 64 MB） | 第 125、139 章 |
| 进镜像后 payload | 39.2 MB（**41,152,960 B**），仍在 64 MB 内 | 第 97 章 |

## 五、被证伪的假设

| # | 当时怎么想 | 为什么错 | 怎么证伪 | 出处 |
|---|---|---|---|---|
| P-01 | 「加两行 `MSM_PARAM_VA_START/VA_SIZE`」是阶段 A 的零风险起步（`m2v-turnip-plan.md` 第五节第 1 条、第 90 章 90.3） | `has_set_iova = !tu_drm_get_va_prop(...)`：VA 参数**成功**才走 `SET_IOVA`，而内核拒绝它 → 每次分配都 `VK_ERROR_OUT_OF_HOST_MEMORY` | 读 `tu_knl_drm_msm.cc:1051`；实测 device 建起来了（`THE GPU ANSWERS`），证明缺席是对的 | 第 91 章 |
| P-02 | 「`p_paddr` 必须绝对落在 DT 区域内」否则固件装不下 | 带 `QCOM_MDT_RELOCATABLE`（`BIT(27)`）的镜像会整体平移到 `mem_phys`，只需跨度 ≤ 区域大小 | 读 `mdt_loader.c`；SLPI 跨度 `0x1180000`（17.5 MB）< 20 MB；日志 `the span fits` | 第 95 章 |
| P-03 | `vk_probe` 报 6 个入口 NULL = Turnip 不导出 | 探针用 `NULL` 句柄查**实例级**命令，违反规范 | `vkCreateInstance` / `vkEnumerateInstanceVersion` 那两条没报错 → 入口是好的；改成先建实例再查即全通 | 第 95 章 |
| P-04 | a630 的 GMEM 是 512 KB，且 UCHE 范围从没配过 | 寄存器表里 min=`0x100000`/max=`0x1fffff`（1 MiB），`GMEM_SIZE` 也返回 1 MiB | 读 `judyln_a630_hw_init.inc:176-179` + Mesa reference logs | 第 125 章 |
| P-05 | `sysmem` 是「UCHE 没配」逼出来的 | 是第六十七章：BGRA 帧缓冲走 GMEM(tiled) 字节序错乱（`99460357` 上机失败：alpha 坏、16.5 fps、GL 内 31.4 ms） | 回查第六十五/六十七章的实测；`glenv=FD_MESA_DEBUG=sysmem` 是那一轮的决定 | 第 125 章 |
| P-06 | 官方 CA 插件「改个名」就能用（第 90 章的移植判断） | 130 个 `judyln_metal_*` 硬依赖 + 后端仓库 404 + 全文件无 `#ifdef` | 尝试链接必然缺 130 个符号；改走方案 C，实际只写 166 行 | 第 92、101、102 章 |
| P-07 | bundle 里 `SIGSEGV` 是 TLS 未初始化（`__tlv_bootstrap`） | m2v 运行时在 `MH_BUNDLE` 里跑通了整条 `native_bridge_metal_open` | `judyln-metal: native_bridge_metal_open returned NativeBridgeMetalDevice` | 第 105 → 106 章 |
| P-08 | 那次 `SIGSEGV` 是插件的问题 | 是探针不懂 init 家族的所有权，多 release 了一次 | 反汇编 `objc_release` + `__attribute__((ns_consumed))` 后修复，一次全过 | 第 106 章 |
| P-09 | 「我们已经说了下一步跑 `metal_drv_test --bundle`」 | 那个二进制从来不在镜像里（`build.sh` 会 `cp`，但 ramdisk 是手工重建的，没走那次 `cp`） | 目录清单里没有它；这一轮不是插件失败，是**验证工具缺席** | 第 102 → 103 章 |
| P-10 | `metal_test` 报「Metal found no device」是 discovery 断了 | 是探针自己先问了一次 `MTLCreateSystemDefaultDevice()`，把空答案缓存进进程 | 把那一句换成读注册表后一次通过 | 第 109 章 |
| P-11 | 红条 `rdar:45025538` 是系统文案 / 状态栏问题 | 是 UIKit 的兜底条：屏幕尺寸不是任何一台真机。而那个尺寸是我们自己的 `fbscale=2` 造出来的 | 去掉 `fbscale=2` → `screen class` 从 `-1` 变 `15`，红条消失 | 第 107、108 章 |
| P-12 | 换成 iPhone XR 的 828×1792（真机尺寸）MG 就会认 | `main-screen-class` 不是按尺寸查表，是对着 **loader 声明的产品**（iPhone X / 1125×2436 @3）查的 | 828×1792 仍然是 `(none)` / `-1` | 第 108 → 110 章 |
| P-13 | 「上 `metal=3` 就能让 CA 走 Metal」 | 闸门管「谁能设属性」，不管「谁先看见」；backboardd 比 `rc.jobs` 早 37 秒问 Metal | 唯一有效时间点是**服务注册时**（内核里） | 第 115 章 |
| P-14 | 「16 秒零提交 = 冻屏」 | 一个健康但还在翻译着色器的窗口服务器正好是这样（54 秒） | 看门狗把正在编译的 CA 杀了，整次上机的目的被扔掉 | 第 118 → 119 章 |
| P-15 | 「60 秒零提交 = 冻屏」 | 画过之后静止的桌面在任何 60 秒窗口里也是零提交，计数器上不可区分 | 改成只观察 + `mwfreeze=1` 显式选择；CA 因此活到 3360 帧 | 第 120、121 章 |
| P-16 | `prepare()` 失败后要 `complete()` 收掉「可能已 wire 的一部分」 | `_wireCount` 只在成功时才加一，失败路径 `abortExit` 已把 UPL 清空 → `complete()` 的 `assert(_wireCount)` 直接 panic | `IOMemoryDescriptor.cpp:4745 Assertion failed: _wireCount`，44 秒停机 | 第 128/129 → 131 章 |
| P-17 | `copyin` 逐页预触能让 `prepare()` 成功（「页没驻留」） | 真因是**方向/保护**：只读映射 + 无 `UPL_COPYOUT_FROM` → `KERN_PROTECTION_FAILURE` | 8 次预触零成功；换成 `Out` 描述符后 406 → 0 | 第 128/130 → 132、134 章 |
| P-18 | `no-copy buffer refused` 是「Turnip 没有 `VK_EXT_external_memory_host`」 | Turnip **有** host-page import 路径并真的尝试了，是我们的 `redwood_drm.c` 替身返回 EIO；m2v 侧那 406 次是运行时检查「扩展未启用」后先拒绝 | `TU: error: import of host pages … refused: Input/output error` ×8 | 第 125 → 126 章 |
| P-19 | 「Turnip 全局 `sysmem` 按住了一些本该走 GMEM 的附件，去掉能提速」 | CA 那套有 backing 的 IOSurface/BGRA 本来就会被 `use_sysmem_rendering()` 选成 sysmem | `camtl_gmem=1` 实测 `own` 17.98 → 17.65 ms（−1.8%，噪声），无断言无花屏，已回退 | 第 125 → 126 章 |
| P-20 | `TU: info: TU_DEBUG=0x1` 说明 sysmem 又开了 | `0x1` 是 `TU_DEBUG_STARTUP`（`1<<0`），`SYSMEM` 是 `1<<4 = 0x10`，未置位 | 读 `tu_util.h:39-53` | 第 126 章 |
| P-21 | 首帧 40.9 s 会随着色器缓存预热明显变小 | 那是 launchd → SpringBoard → CA 走到桌面的固定开销（实测 40.91 / 43.80 / 44.4 s，甚至更慢） | 三次复测；真正的证据是 1–200 帧 148.9 → 82.4 → 80.2 s | 第 125 → 126、127 章 |
| P-22 | 「frame info 通知覆盖率 <12.8%，因为 CA 没建立通道」 | 通道建立了（CA 明确要 `Presentation_time`，mask `0x1`）；那个百分比是拿 `sent` 除 **ticks**（60 Hz）算的，不是除**帧** | 600-tick 汇总：`28200 ticks, 1755 sent`，帧号 1→1760 → **每帧一条，一条不多一条不少** | 第 127 → 132 章 |
| P-23 | 「瓶颈在提交端 / 主线程等待」（不指向 GPU） | 主线程确实在等，**等的是 GPU**：`tl: f fence` 每帧 86 ms，占活跃时间 69% | P1 实测 presenter GPU wait 只有 9 µs；`fence` 才是大头 | 第 127 → 132 章 |
| P-24 | 「GPU 提交计数可以用来判有没有在画」 | `0x7d` 读即清零，被内核每 5 秒的报告读走，15 秒窗口永远读到 0 | 8 个 15 秒窗口全 0，同期 `tl: v` 帧在稳定地走 | 第 121 章 |
| P-25 | `tl: d … whole 1` = 每帧整屏 damage | `whole` 打的是 `fPanelWhole`（这一帧只有一层 surface）；`partial` 才是 `fDamageUse` | 读 `MiniIOMobileFramebuffer.cpp:2857` | 第 125 章 |
| P-26 | 静止 10.0 fps 是算力上限 | 是 CA 的静止省电节拍（GLES 路径静止时同样 99 ms 中位）；60 Hz 预算 16.6 ms 才是硬约束 | 间隔 p10–p90 只有 7.5 ms 抖动；`armVSync()` 周期是 `NSEC_PER_SEC/60` | 第 121、125 章 |
| P-27 | 「`fb_filter=0` 能省掉 15.7 ms 里的一大块」 | 成本在内存带宽（1.6 GB/s），不在权重算术 | A/B 两场：15,741 µs（filter=1）vs **16,578 µs（filter=0，更慢）** | 第 137 → 138、139 章 |
| P-28 | 「NEON 化 `drawRows` 能拿 2–3 倍」 | `fb_flip=1` 已是 write-combine，写面板 9.7 ms 是理论下限，加读源 ≈ 15 ms 已到底 | EXP-0125 的实测量级 + 分配选项代码 | 第 139 章 |
| P-29 | 「挡住零拷贝的是代码条件」 | 是 `fb_scanout` / `fb_split` 两个默认 0 的开关（v18 `a1ef6c9a` 是 59 fps） | 尺寸条件的两个分支一读就明白 | 第 137 章 |
| P-30 | 「开关打开就能零拷贝」 | 还差一行 `scan` 的赋值——`if (layer == 0 && gScanOn)` 只有 `fb_scan=1` 才进，`fb_scanout` 不参与判断 | 859 帧、`tl: e` 858 条、`nothing copied` 0 条 | 第 137 → 138 章 |
| P-31 | 「`scan = s` 之后零拷贝就成了」 | 还差**物理连续**：表面只在前 16 KB 连续，DPU 要一整段 11 MB | `fb_scanout: not one contiguous run (physical gap after 16384 of 11225088 bytes …)` | 第 138 → 140 章 |
| P-32 | 「v18 那版有偶发左右错位花屏」 | 那句话本来就标着「待用户确认」，用户确认没看到过 | 目标从「解决花屏」回到「恢复 v18」 | 第 137.6/137.7 章 |
| P-33 | 「零拷贝只能靠 DPU 单管道 1440」 | 单管道 1440 确实失败（LM0 mixer 只有 720 → SSPOR0 underflow，每帧全量 `scaleSet` 卡 20 ms），但**拆管 1125×2436** 是另一条、且是 v18 已验证的路 | 两条路径分开评估 | 第 137.2 章 |
| P-34 | 「冻结是渲染问题」 | 是电源状态说谎：我们答应了「关屏」却什么都没关 | `selector 12` 时序 + `vsync port GONE` + `fb_pwr=1` 后 14 → 1 | 第 133 → 136 章 |
| P-35 | 「`wfi` 空转是省电的最佳写法」 | `wfi` 不派发 EFI 事件，会饿死 DXE 定时通知（高通充电驱动带看门狗） | 同族 `QcomChargerCfg.cfg` 版本记录（仍属假设，未上机验证） | 第 123 章 |
| P-36 | 「那几版日志里的 `-708 mA` 是充电失败」 | 那几次**根本没插充电器**（`USB input 0x04 (nothing)`、22% → 15%） | 回读日志字段定义 | 第 122.6 章 |
| P-37 | 「`VkResultCode(-13)` 是回归 / device lost」 | 恒等于命令缓冲数（2826/2826、4217/4217、4669/4690），每帧一条，非致命，两版都有 | 两版对比 + 画面照常出帧 | 第 126、127 章 |
| P-38 | 「数十秒停顿是 GMEM 实验/某个版本引入的」 | 三版都有、**位置会移动**、与 payload 版本无关 | 5 / 9 / 7 次 >5 s，位置随机；手势期 5.7 fps 的段里没有 >5 s 停顿 | 第 126、127 章 |
| P-39 | 「11 个未实现的 selector 是 100 ms 提交节拍的首要原因」 | frame info 通道其实早就建立，只是通知几乎没发出去 | `frame info: keys 0x1 asked for`；靶子从「补协议」收窄成「让已有通知按帧发出」 | 第 127 章 |
| P-40 | 「`tl: sub` 三段计时已经在跑」 | 它每 600 次提交才说一次，而那一场只有 **559 次提交** | 改成每 100 次（559 帧 → 5 行） | 第 140.3 章 |

## 六、仍然未解决 / 待办

按原记录最后一次上机（第 140 章，`007ce7f7` / kernel `10cbd479`）时的状态整理，**都还没上机验证**：

1. **零拷贝的最后一关：物理不连续**（第 140 章）。已加「`start()` 预留 2 段连续内存 + 补 `MiniIOSurfaceArmScanPiece()`」，待验证三种结局：
   - `nothing copied` 出现、`tl: e` 归零 → 零拷贝成立，`own` 15.7 ms 消失；
   - `the kept run is for M (no match)` 且 N≠M → 按两个数字改预留公式（一行）；
   - `reserved … 0 piece(s) kept` → `start()` 时已经没有 11 MB 连续可抢，要提前到更早的 rank，或改成两段各半（每管一段）。
2. **双管道 latch 不同步**（137/139 章）。v18 的遗留问题，「若 P0 成立后仍出现撕裂/错位」才处理，属结构性。
3. **m2v 的 `shadowed-texture`**（159 条，第 139 章 P2）：每次使用 10.9 MB 拷进/拷回，最多 ~14 ms GPU；要用户态 + 内核 import 联动。
4. **`no-copy buffer refused (HostMemory)`**：要 `VK_EXT_external_memory_host` **且**内核侧 import 真正实现。第 126.5 章把定性更正为「扩展未启用 + 内核侧 import 未实现」，不是「驱动没有这个能力」。仍要改内核 ioctl，工作量大、优先级不变。
5. **`submit()` 的三段计时**（第 139 章 P1）：`in submit` / `the display hold` / `cleaning the program's pages` 各占多少，还没读到数字。第 139.4 章还留了一个可疑点：P4 把导入修好之后，走进 `syncUserPages()` 的缓冲**反而变多了**。
6. **Metal 侧脏矩形桥接**：`partial 0` —— `MiniIODamage()` 只在 `eagl.c`（GLES 前端）里上报，Metal 侧没有对应桥接；Metal 的 `presentDrawable` 本身不带脏区。属独立的一条大改。
7. **`IOSurfaceSharedEventAddEventListener` 未实现**（`e00002c7`，第 110.3 章）。这次没让 Siri orb 的预热失败，但 CA 真画时绕不过去。
8. **两个非致命能力缺口**：`supportsConditionalLoadStore`、`supportsComputeCompressedTextureWrite`（`no device answer`，第 100.4 章）——不影响已测五类命令，优先级低于 CA 插件。
9. **6 个私有答案给不出**（第 119.4 章）：`gpuCoreCount`、`maxVertexAmplificationCount`、`maxComputeThreadgroupMemory`、`isLargeMRTSupported`、`supportsComputeCompressedTextureWrite`、`supportsConditionalLoadStore`（只有 Apple GPU 才有；都是调参用，不是硬要求）。
10. **`DRM_IOCTL_SYNCOBJ_WAIT failed … (VK_ERROR_UNKNOWN)`**（3 次，`tu_knl_drm.cc:270`；第 119.4 章）：不是每帧，`metal_test` 的 `waitUntilCompleted` 全过，暂不追。
11. **`VkResultCode(-13)` 每帧一条**（第 126.4/126.8 章）：要查 m2v 的命令缓冲完成路径，确认它是否会让 CA 静默降级。
12. **数十秒级全局停顿**（第 128.8/126.8 章）：三版都有、位置会移动，倾向「某个 60 s 周期的守护进程/电源事件，而非 GPU」；要一个「停顿前后打印内核负载/电源事件/主要守护进程状态」的轻量探针。
13. **每帧 50–68 ms 的 `fence` 到底是几个 pass**（第 137.3 章 C 项 / 139 章 P1）：要每帧提交计数（原文称 P6）。第 136.4 章已指出：「58 ms 是某些帧的内容成本或者排队」，是下一个要量的东西。
14. **「用久了变慢」/长寿命状态退化**（第 134.4 章）：同一份二进制，`backboardd` 换一个新进程（pid 13 → 82）就从 100 ms 变成 57.9 ms 稳态。「3 倍帧率 = 新进程」意味着有东西在进程里累积，**下一步要量这个状态是什么**。
15. **`tl: frozen` 的正式判读**（第 135.5/136.6 章）：`handed N vsyncs` 每 2 秒约 120 → 客户端一直被叫醒，缺的是它自己那一帧；`N` 接近 0 或 `vsync port GONE` → 通知断了。冻结根因（答应关屏）已修，但「不该答应」之后的真正关屏要等 WLED 背光接上（`docs/display-native-plan.md`）。
16. **两条固定的缓存写失败**（message 22 / 50，第 121.5/127.1 章）：绝大多数条目写进去了（16 → 19 → 20），个别仍失败。
17. **m2v 前端里 sheng/iPadOS27 特有的约 400 行**（EDR patch、`sheng-diag`/`sheng-fb-bgra`/`sheng-swaptest`、prime shaders、cacheexport、GpuScanout）：judyln 全用不到，可整段删除，但还没删。
18. **用户态源码改名**（`eagl.c` / `redwoodmetal.m` / drm 替身）：一旦改名就要重编 `libredwood-gl`/`libredwoodmetal` 并重烧 ramdisk，等于同时改「当前正在画屏的东西」；渲染路径已切到 Metal，但这一步仍是挂起项（第 91.7、102.6 章）。
19. **离线预热缓存**（第 120.4 章）：m2v 树里有 `priming_cache_ios.cpp` / `quartzcore_cache_ios.cpp` / `priming_cache_loader.cpp`，但它们是**离线 QEMU 测试装置**（要求 `getpid()==1`、挂 `OfflineTurnipCompiler/libOfflinePrimingCacheControl.dylib`、还要 `compiler-worker` 可执行文件），这台机器上都没有；要做得先把那个离线编译器带进镜像。
20. **明确的「不再排期」清单**（第 126.8 章）：Turnip 全局 GMEM 分层（无害无收益，已回退）、gallium 全局 GMEM（第六十七章已否）、no-copy（要内核 import）、UCHE 补寄存器（早配好）、`fbscale`（会回到红条）、`fb_filter=0`（实测更慢）、NEON 化 `drawRows`（已到带宽下限）。
21. **长线**（第 125.7 章）：音频 / SLPI PAS 12、双 DPU 管道同步。
22. **仅属假设、未验证的一条**（第 123.2/124.8 章）：`wfi` 不派发 DXE 事件会饿死充电看门狗。已改成 `WaitForEvent`，但充电屏那 1710 s 里电量有没有涨，日志里没有电量数据；要真正确认 QC，仍需一次 `boot.mode=ios` + 插着 QC 充电器的开机，看 `USB input` 的 bit `0x10` 与 `current` 的正负。
