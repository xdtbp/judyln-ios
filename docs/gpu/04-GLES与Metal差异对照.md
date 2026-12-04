# GLES 与 Metal：两条（实为三条）图形栈的差异对照

> 这份文档回答一个问题：**同一台 LG G7（judyln / SDM845 / Adreno 630），为什么 GLES 能跑到 50–60 fps，换成 Metal 反而掉到 10 fps，而且两者的源码长得完全不一样。**
>
> 所有结论都来自本仓库里的原始实验记录，出处标在每一节末尾。凡是「推断」都写明了是推断。

---

## 0. 先分清：这个项目里出现过 **三条** 图形栈，不是两条

很多人把「GLES 还是 Metal」当成二选一，实际历史是三条，其中两条都叫 Metal：

| 代号 | 名字 | 链路 | 起止 | 结局 |
|---|---|---|---|---|
| **G** | GLES 主线 | CA → `libredwood-gl.dylib`(eagl) → `libOSMesa`(Mesa freedreno) → libdrm 替身 → 内核 | 一直存在，2026-11-06 后是默认 | **当前可用**，59 fps 档 |
| **A** | 第一代 Metal（Mesa 原生 AIR→Metal 后端） | CA → Metal.framework → `libredwoodmetal`(自写 MTLDevice) + `libredwoodair`(Mesa `air_metal`) → 内核 | 2026-11-05 18:06 → 11-06 12:30 | **归档**，最高 10 fps，画面「半个三角形」未解 |
| **B** | metal2vulkan（Metal→Vulkan→Turnip） | CA → CA 插件 → m2v 运行时(Rust) → Vulkan → Turnip → libdrm 替身 → 内核 | 2026-11-12 13:00 起 | 11-12 20:15 **CA 真的跑在 Metal 上**（3360 帧），但 10 fps 节拍、每帧 18.2 ms 合成 |

**「最新代码里用了 metalapi」指的是 B。** 它不是把 Metal 直接怼到 Adreno 上，而是让 Metal 命令走 Vulkan 再走 Turnip —— 这也解释了为什么 B 的源码里一个 `redwood_adreno` 寄存器都没碰。

出处：`docs/历史文献/metal-api-archive/README.md`（路线 A 归档说明）、`docs/历史文献/gpu-fix-plan.md` 第一百二十一、一百三十七章、`gpu/metal-m2v/src/judyln_metal_ca.mm` 文件头。

---

## 1. 三条栈的分层对照

| 层 | **G（GLES）** | **A（Metal 原生）** | **B（m2v）** |
|---|---|---|---|
| 系统侧发起者 | `backboardd` 里的 CA，选 EAGL 渲染器 | 同左，但 CA 选 Metal 渲染器 | 同左 |
| 图形 API | OpenGL ES 2.0/3.0（EAGL） | Metal | Metal |
| 用户态「前端」 | `eagl.c`（4,866 行 / 193,757 B）→ 编成 `libredwood-gl.dylib` | `redwoodmetal.m`（8,233 行 / 337,737 B）→ `libredwoodmetal.dylib`；CA 侧另有 8,656 行的 `judyln_metal.m` | `judyln_metal_ca.mm`（309 行，只做发现 shim）+ AdrenoMetal 前端（4,939 行）+ m2v 运行时 |
| 编译器 / 着色器来源 | GLSL → NIR → ir3（Mesa freedreno） | **AIR 位码** → NIR → Metal（Mesa `air_metal.c`，7,414 行） | **AIR 位码** → SPIR-V → Turnip → ir3 |
| 驱动内核态 | Mesa Gallium `freedreno`（`libOSMesa.8.dylib`，约 14.8 MB） | Mesa 的 `air` 后端（`libredwoodair.dylib`，9.3 MB） | Turnip（`libvulkan_freedreno.dylib`）+ `libadreno_metal_bridge.a` |
| libdrm 替代 | `redwood_drm.c`（253 行）：`drmIoctl` → `IOConnectCallStructMethod` | 同一份 | 同一份 + `xf86drm-hakios.h` 扩展（syncobj / userptr） |
| 内核 IOKit 用户客户端 | `RedwoodGPU.cpp`（1,295 行）：msm 请求 0x40..0x4c + 0x7b..0x7f | `RedwoodGPU.cpp`（Metal 版 1,453 行） | 同 Metal 版（多 userptr、`GMEM_BASE=0x100000`；`VA_START/VA_SIZE` **故意保持缺席**） |
| 内核显示驱动 | `MiniIOMobileFramebuffer.cpp`（1,648 行 / 63,268 B） | **Metal 版 3,412 行 / 138,539 B**（多出 IOAcceleratorES 发布与 Metal 发现链） | 同 Metal 版 |
| 内核 GPU 硬件层 | `redwood_adreno.c`（4,133 行） | 同一份 | 同一份（加了 GPU 隔离与 GMEM 修复） |
| 上屏路径 | `eagl.c` 填 1440×3120 的 scan 表面 → `fb_scanout` + `fb_split` → DPU 双管 → 面板 | Metal 版 `MiniIOMobileFramebuffer` 的 scan 注册（`op=1` 注册 / `op=2` 标 fresh）→ 同一套 DPU | 同 Metal 版 |
| 门控开关 | cmdline `gl=1` | boot-arg `metal=N` + `metal_props on/off` + cmdline `camtl=1` | boot-arg `metal=N`（`metal=3` 才给窗口服务器）+ `camtl=1` |
| 库体积（ramdisk） | `libOSMesa` 14.8 MB + `libredwood-gl` | `libredwoodair` 9.3 MB + `libredwoodmetal` 0.23 MB | Turnip + m2v ≈ 5–8 MB（比 G 净减） |

出处：`docs/gpu/01-GLES路线.md`、`02-Metal路线A-原生AIR后端.md`、`03-Metal路线B-metal2vulkan.md`；各文件行数可由仓库直接核对。

---

## 2. 最关键的差异：**谁负责把帧塞进面板那条 1440×3120 的扫描表面**

这一条几乎单独决定了帧率，而它跟 API 无关，跟**前端有没有实现 `gScan` 填充**有关。

面板是 **1440×3120**，iOS 报给系统的逻辑表面是 **1125×2436**。中间有一个 1.28× 的缩放。

```
G：CA 出 1125×2436 → eagl.c 里把这一帧放大画进一张 1440×3120 的 gScan 表面（GPU 做）
   → present() 发现 gScanFresh
   → flipScanout(gScan)  →  DPU 直接读这张表面，双管各 720 宽，零拷贝（日志 `nothing copied`）
   → 59 fps

B：CA 出 1125×2436 → m2v 只产 1125×2436，没人填 gScan
   → gScanFresh 永远假；flipScanout 的 arm 条件（表面宽 == 1440）不满足
   → 一路退回 CPU 合成：每帧在 CPU 上 1.28× 放大 2436 行
   → tl: e own p50 15.7 ms（224 M 像素/秒，读 11 MB + 写 14 MB ≈ 1.6 GB/s）
   → 60 fps 的预算是 16.6 ms，光这一项就吃光
```

**所以 B 的 10 fps 里，有相当一部分不是「Metal 慢」，而是「Metal 这条路缺了 GLES 前端里那段放大+交接」**。原始记录把这条写成：

> 第一三七章那 15.7 ms，本质是**这条链断了以后回到的旧路径**，不是新成本。

（`docs/历史文献/gpu-fix-plan.md` 第一百三十七章 §137.6，这是作者对前文的自我更正。）

补充一句容易被忽略的事实：**挡住零拷贝的不是代码，是两个默认 0 的开关** `fb_scanout=1` / `fb_split=1`。CA 给的 1125×2436 恰好是 `splitSetup()` 一直等的那种输入（step = `1125<<21 / 1440`，两管各 563→720）。失败模式也是安全的：拿不到一整段连续物理地址时 `flipScanout` 直接 `return false` 并打 `not one contiguous run (…): copying it instead`，退回 CPU 合成 —— **不黑屏、不花屏，只是不提速**。（第一百三十七章 §137.7）

---

## 3. 逐项差异

### 3.1 着色器从哪来 —— 这是三条栈最本质的分歧

| | 输入格式 | 中间表示 | 最终 |
|---|---|---|---|
| G | GLSL（CA 自己编好的 program，`glShaderSource` 那条路） | NIR | ir3 机器码（freedreno 编） |
| A | **AIR 位码**（Apple 的 Metal 中间格式） | NIR | 由 `air_metal.c` 翻译成 Metal 对象，再交给 Metal.framework |
| B | **AIR 位码** | SPIR-V | Turnip → ir3 |

路线 A 的赌注是「把 AIR 翻译成 Metal，让 Metal.framework 去驱动我们不完整的设备对象」；路线 B 的赌注是「把 AIR 翻译成 SPIR-V，交给一个已经成熟的 Vulkan 驱动」。**A 需要在 Mesa 里长出一个 Metal 后端（`air_metal.c` 7,414 行），B 只需要一个前端 shim（309 行）+ 第三方 m2v 运行时。**

代价也在这里：B 的**首启要付一次全量着色器翻译**。实测首帧前 **148.9 s 只有 1.3 fps**，之后才升到 8.5 → 10.0 fps；缓存落到 `/private/var/tmp/m2v` 后下一趟才不用再付。（第一百二十一章 §121.3）

### 3.2 同步与 fence

- **G**：`eagl.c` 的 `frame_end()` → `target_to_surface()`，靠「顺序提交 + 每帧翻转」。没有显式的 GPU fence 对象。代价：不能并行的表面只能 `glReadPixels` 回读。
- **A**：`MTLFence` / `MTLEvent` **是空壳** —— `updateFence:afterStages:` / `waitForFence:beforeStages:` 直接 `(void)` 返回，`MTLEvent` 完全不存在，跨 command buffer 的同步靠「顺序提交」糊过去。（`docs/历史文献/gles-baseline/Metal-对照文档-缺口清单.md` P0-2）
- **B**：走 Vulkan 的 fence / syncobj，经 libdrm 替身下发；`tl: f fence` p50 **50–68 ms** 是程序自己在 `WAIT_FENCE` 等 GPU。**这一条是 B 目前最大的单笔开销**（第一百三十七章 §137.1）。

**结论**：GLES 的同步最笨但最可靠；A 的同步是假的；B 的同步是真的，但代价是每帧 50–68 ms 的等待 —— 这也是 B 目前最该动的地方。

### 3.3 Surface / IOSurface 与零拷贝

三条栈最终都落到同一个内核对象：`kRedwoodSurface 0x7e`（IOSurface ↔ MSM buffer）。

差异在**谁被允许零拷贝**：

- **G** 的判定在 `eagl.c:746 surface_shared()` / `eagl.c:774 surface_mirrored()`，白名单极严：`BGRA + UNSIGNED_BYTE + plane 0 + 尺寸完全一致 + 非 alpha_first`（shared 还要求非 invert），再过 `gl_osmesa.c:redwood_gl_surface_texture()` → `glEGLImageTargetTexture2DOES` → Mesa `freedreno-darwin.patch` 的 `osmesa_surface_resource()`。**30 个表面里有 26 个被拒**（实测日志 `%u in place, %u copied`）。
  > ⚠️ **后续更正**：11-04 的诊断原本把这批回读算成「每帧 286 MB = 56 ms」，但后来实测发现真正的成本是**每张图各一次 `glFlush()`**；改成每帧统一 flush 一次（语义不变）后，CPU 拷贝实测只有 **11 µs** 量级。旧数字只是当时的判断，别照抄。（第三十四章 §34.5、第三十六章 §36.1）
- **A**：`MiniIOSurface.cpp` 2,062 行（GLES 版 60,895 B → Metal 版 70,162 B），surface 生命周期 + 延迟销毁。踩过的坑：`surface_destroy` 在 GPU 仍引用时释放 → `malloc: Incorrect checksum`，靠延迟销毁修掉。
- **B**：`no-copy buffer refused: Unsupported { feature: HostMemory … }` **259 次**（全部来自 backboardd，集中在 CA 启动期）。每次都等于 CA 回退到拷贝。要让 Turnip 对 m2v 报 `VK_EXT_external_memory_host`（内核侧 `kRedwoodUserMemory` 已有）。（第一百二十一章 §121.3）

### 3.4 门控开关 —— 两边的心智模型完全不同

| | 开着 Metal 的办法 | 关掉的办法 | 粒度 |
|---|---|---|---|
| G | cmdline `gl=1` | 把 `gl` 去掉 | 全系统 |
| A | boot-arg `metal=N`；`metal_props on` 写进 registry | `metal_props off` | A 早期**只有布尔**：一开，之后启动的**所有进程**都拿到设备 |
| B | boot-arg `metal=N`，`metal=3` 才给窗口服务器；`camtl=1` 打开 CA 插件 | 改 cmdline 重打 payload | `metal=1` 只给 `metal_test`，`metal=2` 除窗口服务器，`metal=3` 给所有人 |

**这里踩过一个很贵的坑**：A 没有分级门控，结果 SpringBoard 的 MPS 拿到半成品设备 → 断言 → launchd 循环重启。官方文档的原话是「a half-made device does not degrade, it aborts」。（`Metal-对照文档-缺口清单.md` P0-4）

**另一个反直觉的事实**：GLES 版的 ramdisk 里**本来就有** `libredwoodmetal.dylib` 与 `RedwoodMetal.bundle`，靠 cmdline `camtl=1` 决定它们是否介入。所以「回 GLES」并不是把 Metal 组件删掉，而是**改一个 token**。（第三十三章 §33.3）

### 3.5 崩溃与失败模式

| | 典型失败 | 后果 |
|---|---|---|
| G | 表面被拒 → `glReadPixels` 回读 | 慢，但正确 |
| A | 设备对象不完整 → 客户端 `abort()` | 该进程被 launchd 反复重启（实测 SpringBoard 88 次/100 s 级） |
| B | 着色器缓存目录不可写 / 看门狗误判「零提交=冻屏」 | 看门狗会把**正在翻译着色器**的 CA 杀掉 → 现已改成默认只观察（第一百一十九、一百二十一、一百二十二章） |

### 3.6 哪些文件是「同一份」，哪些是「两份」

这在整理源码时最容易搞错。**GLES 与 Metal 共用绝大多数内核代码，只有显示/GPU 那几个文件分叉**：

| 文件 | 状态 |
|---|---|
| `redwood_adreno.c` | **唯一一份**，三条栈共用（4,133 行） |
| `MiniIOMobileFramebuffer.cpp` | **两份**：GLES 版 1,648 行 / Metal 版 3,412 行 |
| `MiniIOSurface.cpp` | **两份**：60,895 B / 70,162 B |
| `RedwoodGPU.cpp` | **两份**：1,295 行 / 1,453 行 |
| `eagl.c` / `redwoodmetal.m` | 各走各路，互不相干 |
| `redwood_drm.c`（libdrm 替身） | **唯一一份**，A/B 共用，B 另加 `xf86drm-hakios.h` |
| `inject.c`（SpringBoard 注入） | 唯一一份（Metal 时代的旧版留作 `gpu/metal-air/userland/inject.c`） |

在本仓库里的位置：

```
kernel/files/            ← GLES 主线那一份（默认）
gpu/metal-air/kernel/    ← Metal（A）版那三个文件
gpu/metal-m2v/           ← Metal（B）只在前端，内核侧沿用 metal-air 版 + 后续改动
```

---

## 4. 性能账：三条栈各自的瓶颈

| | 实测帧率 | 单帧成本 | 瓶颈 | 出处 |
|---|---|---|---|---|
| **G**（早期，11-04） | ~7 fps | 135 ms | 26/30 表面无法零拷贝 → 每帧 286 MB `glReadPixels` 回读 = 56 ms | `GPU渲染-诊断结论.md` |
| **G**（基线 `007ace02`，11-05 19:00） | 中位 31.7 ms ≈ **31 fps** | 6.6 ms 提交 + 56 ms 等 GPU… | 同上的回读 | `归档 README` §2 |
| **G**（v18 `a1ef6c9a`，双管零拷贝） | **59 fps** | — | `fb_scanout=1 fb_split=1` 生效时 | 第一百三十七章 §137.6 |
| **A**（最终 `883e82c8`） | **10 fps** | 70 ms（constbuf 修好前 275 ms） | 常量缓冲整块上传（97%）→ 修好后转攻「半个三角形」 | `归档 README` §3 |
| **B**（`296b7dce`，CA 上 Metal） | 稳态 **10.0 fps**，帧间隔中位 99.9 ms | 合成 18.2 ms + fence 50–68 ms | `fence` 等待 + 整屏 damage + 15.7 ms CPU 放大 | 第一百二十一、一百三十七章 |

**怎么读这张表**：

1. G 的 7 → 31 → 59 fps 是**同一个渲染器**三个阶段，差别全在「表面能不能零拷贝」与「谁来做放大」。
2. A 的 275 → 70 ms 说明**「Metal 慢」很多时候不是 Metal 的错**，是一个 `want = r->size ? r->size : left` 的退化把 MB 级缓冲整块 memcpy 了。
3. B 的 10 fps 里，**帧间隔 99.9 ms（p10–p90 只抖 7.5 ms）是「节拍」不是「算力极限」** —— CA 认为屏幕没变，把显示链路降到 10 Hz。真正该看的是**每帧合成成本 18.2 ms**：按 10 Hz 只占 18% 占空比，若提到 60 Hz 就是 18/16.7 > 1，顶不住。（第一百二十一章 §121.3）

---

## 5. 「为什么 Metal 反而慢」——五条可操作的原因

按可修复性排序，全部有实测支撑：

1. **没人填那张 1440×3120 的 scan 表面**（§2）。GLES 前端的 `gScan` 填充 + `flipScanout` 在 Metal 路线上没有对应实现，于是每帧回退到 CPU 1.28× 放大 = 15.7 ms。
   → 修法：让 Metal 出图直接落到 1440×3120 的 surface（逻辑尺寸仍 1125/2436）。**这是收益最大、风险最低的一刀。**
2. **每帧等 GPU 50–68 ms**（§3.2）。B 用的是真 fence，但等待时间没人管。
   → 修法：先量清这 50–68 ms 是几个 pass 累出来的。
3. **每帧都是整屏 damage**。`tl: d … whole 1` —— CA 认为整屏都变了，于是每帧全屏合成。
   → 修法：把真正的脏矩形经由 `kRedwoodDamage` 上报。
4. **每个 draw 一个 render pass**（A 时代的教训，B 时代同样适用）。Gallium 的 batch 以 framebuffer state 为键、`util_framebuffer_state_equal` **按指针**比较 surface，于是每 draw 一个独立 pass，整屏 11 MB tile store，且下一 pass 的 load 不接上一 pass。
   → 修法：surface 按 texture 常驻、draw 结尾不解绑、销毁前先摘绑定。
5. **常量缓冲整块上传**（A 时代）。`air_resource.size` 在 CA 的 specialized variant 里大多是 0，`bind_stage()` 退回**整个 uniform buffer 的剩余字节（MB 级）**，而 `upload_user_buffer()` 每次绑定都调。
   → 修法：`want` 钳到 `MIN2(left, 65536)`；更进一步从 NIR 取真实读取窗口。实测 275 → 70 ms。

出处：`docs/历史文献/metal-api-archive/README.md` §3、`docs/历史文献/gpu-fix-plan.md` 第一百二十一、一百三十七章。

---

## 6. 切换与回退（命令级）

### 6.1 回 GLES（从任一 Metal 版）

最小改动是 **cmdline**：

```
去掉  camtl=1  metalscan=1
保留  gl=1
```

完整做法（有可靠备份时）：把 U 盘 `payload.bin` 换回 `007ace026f0f2969`（29,460,368 B）即可 ——
这是**真机验证过的 GLES 基线**，进界面、`the server has an accelerated renderer`、`redwood-gl:` 283 行供帧、0 panic、帧间隔中位 31.7 ms。

> 注意：本节给出的 sha 来自归档记录。归档目录本身不在 GitHub 仓库内（含 190 MB 二进制），见 `NOTICE.md`。

### 6.2 开 GLES 的零拷贝（v18 形态，59 fps 档）

纯 cmdline，不重编内核：

```
fb_scanout=1  fb_split=1
```

判读顺序：

1. `grep 'fb_scanout: .*nothing copied'` —— 出现即零拷贝成立，`tl: e own` 整段消失，帧率应到 50–60 fps。
2. 出现 `not one contiguous run` —— 表面不是连续物理内存，需先解决分配。
3. 画面左右错位/条纹 → 双管 latch 问题，`fb_split=0` 退回。

（第一百三十七章 §137.7–137.8）

### 6.3 开 Metal

- 路线 A：boot-arg `metal=N` + `metal_props on`，或 `gpu/metal-air/patches/switch_render.py` 切 cmdline。
- 路线 B：boot-arg `metal=N`（`metal=3` 给窗口服务器）+ `camtl=1`。

### 6.4 不要做的事

- **不要把 `metal_props` 一开就丢给 SpringBoard**。A 时代这么干过，半成品设备 → 断言 → launchd 循环重启。
- **不要指望换渲染后端能修好 `fb_split` 的左右错位**。那是内核双管道不同步（EXP-0129：SSPP0 寄存器帧边界双缓冲，两条 CTL 无法同步），跟 API 无关。（第三十三章 §33.5）
- **不要用「提交计数」判断有没有在画**。`redwood_gpu_worked()` 的计数器被内核每 5 秒的报告读走并清零，15 秒的观察窗口永远读到 0。**看 `tl: v` 的帧号。**（第一百二十一章 §121.4）

---

## 7. 选型建议（给后来者）

| 你的目标 | 选哪条 | 理由 |
|---|---|---|
| 要一个能跑、能看、能继续做别的功能的系统 | **G** | 唯一把「填 1440 表面 + 零拷贝上屏」这条路走通的 |
| 要研究 Metal 语义 / 给 Metal App 开门 | **B** | 用上了成熟的 Turnip，前端只有 309 行；A 需要自己养一个 Metal 后端 |
| 要最快帧率 | **G + `fb_scanout=1 fb_split=1`** | 59 fps 档已验证；Metal 路线目前最高 10 fps 节拍 |
| 要在 Mesa 里做 AIR→Metal 编译器研究 | **A** | `air_to_nir.c` 4,086 行 + `air_metal.c` 7,414 行是完整实现，可单独作为编译器项目看 |

一句话：**GLES 现在是性能最优解，Metal 是架构正确性上的投资**。两者在 ramdisk 里可以共存，靠 cmdline 一个 token 切换 —— 这是这套设计最好的地方，整理时务必保留。

---

## 8. 待确认 / 本仓库没有的东西

- 帧率数字来自不同固件、不同 cmdline、不同测量口径（有的按 `tl:` 时间戳算，有的按帧间隔中位）。**不要跨版本直接比。** 每一处都标了出处章节。
- 路线 A 的「半个三角形」到最后**未解**，唯一未验证的假设是「消失那个三角形的三个顶点里有一个坏的（NaN / w≤0 / 与另一角重合）」。探针已加进去（`PROF elem` / `PROF strm` / `PROF v0..v3`），那一版**没上机**。
- 路线 B 的内核侧改动（GPU 隔离重构、`GMEM_BASE=0x100000`、userptr）**不在本仓库的 `kernel/` 里** —— `kernel/` 是 11-06 的快照。B 的内核改动只以 `gpu/metal-m2v/` 下的补丁与原始备份形式存在。
- 归档目录 `H:\xxnnuu\归档_metalapi\`（190 MB，含 payload 与二进制库）与 `D:\zh\rexun\out\`（472 MB）、`firmware/`（352 MB）都**没有**进仓库，原因见 `NOTICE.md`。
