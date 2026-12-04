# 决策留档：放弃 GLES 渲染路径，全面转向 Metal

日期：2026-11-05 18:06
提出：用户
状态：**已决定，待实施**
关联：`gpu-fix-plan.md`（日常实验记录）、`H:\xxnnuu`（工作目录）、U 盘 `G:`

---

## 一、决策

**放弃当前 GLES 渲染方案，改为由 Metal 承担 CA 的桌面渲染全链路。**

理由（用户提出）：GLES 是老技术，长期可维护性差；Metal 是 iOS 的原生图形 API，
且 Metal.framework 本来就随系统提供，不需要我们重新实现 API 层。

**不推倒的部分**（它们是中立的，与前端 API 无关）：

- `RedwoodGPU` —— 内核 GPU 驱动（GEM / IOVA / msm ring / fence）。GL 和 Metal 都提交到它
- `MiniIOMobileFramebuffer` —— `fb_scanout` / `fb_split` / `fb_flip` / DPU 双管道。只认表面物理地址
- `tools/mesa/air/` —— AIR → NIR → ir3 shader 前端（`libredwoodair.dylib`）
- `redwoodmetal.m`（269,830 B）—— Metal 设备对象、命令编码、提交，已越过参考文档 step 1-6

**要推倒的部分**（真正绑死 GLES 的）：

- `eagl.c`（`libredwood-gl.dylib`）—— EAGL/CA GL 桥接、Mesa GLES 命令流
- `inject.c` 里 `VT_EAGL_SERVER` / `VT_GLES_CONTEXT` / `function_supported` / `compile_shader` 那套 GLES 专用 hook
- `libOSMesa.8.dylib` 与其 GL 依赖（在桌面渲染路径里）
- cmdline 的 `gl=1 glblit=1 gpu_push_ms=250 glenv=...` 等 GLES 专用参数

---

## 二、现状链路（推倒前）

```
CA::WindowServer::EAGLServer / CA::OGL::GLESContext     ← inject.c 的 hook 围绕它写
  → libredwood-gl.dylib (eagl.c)
      · 每帧两次全屏 blit（texture→CA 表面、texture→scan 表面）
      · scan_surface[] / IOSurfaceCreate / scan_call(0,1,2,3) / 每帧注册与翻转   ★ 显示输出在这里
  → libOSMesa.8.dylib (Mesa freedreno GL, A630)
  → RedwoodGPU (内核)
  → scan 表面（1125×2436, stride 4608, 预留连续片）
  → fb_scanout → fb_split(SSPP0+SSPP1) → DPU → 面板
```

**关键事实**：`redwoodmetal.m` 与 `redwooddrawable.m` 里 **grep 不到任何**
`scan_call` / `MiniIOScan` / `IOSurfaceCreate`。也就是说 Metal 侧目前**没有供帧能力**。

Metal 侧已有的提交链（与 GLES 无关，可复用）：

```
redwoodmetal.m:1353  IOServiceGetMatchingService("RedwoodGPU")
redwoodmetal.m:5147  提交到内核单 msm ring
shader: libredwoodair.dylib (AIR → NIR → ir3)
```

---

## 三、目标链路（推倒后）

```
CA (Metal renderer)
  → Metal.framework（iOS 16.5 自带，无需实现）
  → /System/Library/Extensions/RedwoodMetal.bundle
      · redwoodmetal.m：设备/队列/编码器/管线/提交
      · libredwoodair.dylib：AIR → NIR → ir3
      · redwooddrawable.m：CAMetalLayer drawable → IOSurface   ★ 接入点
      · 【新增】scan 表面管理（从 eagl.c 搬迁）
  → RedwoodGPU（不变）
  → scan 表面（1125×2436 / stride 4608 / 连续片 / 双缓冲）
  → fb_scanout → fb_split → DPU → 面板（全部不变）
```

内核显示层一行都不用改。

---

## 四、推倒的实质工作量

不是"重写 Metal"（Metal 前端已有 269 KB），而是三件事：

### 1. 让 CA 真正选 Metal renderer

- Metal 设备发现链：`MTLRegisterDevices()` → `IOAcceleratorES` 的
  `MetalPluginName` / `MetalPluginClassName` → `/System/Library/Extensions/<name>.bundle`
- 两个属性由 `metal_props on` 设置（`com.redwood.metal.plist` 开机自动跑）
- **门控**：`metal=2`（内核分级）+ `metal_clients=1`（metal_props 自己的门）
- **难点**：属性一旦设置就全局可见，内核门控只能拦"设置者"、拦不住"读取者"。
  SpringBoard 的 MPS 曾因拿到半成品设备断言并循环重启。
  → 需要 `redwoodmetal.m` 按 client 进程名做用户态门控；`metal_profile=1` 是已知安全能力档
- `inject.c` 的 GLES hook 需要停用或按 renderer 条件化，否则会干扰 Metal 路径

### 2. 搬迁 scan 表面逻辑（约 90 行，核心工作）

从 `eagl.c` 1108-1198 行搬到 `redwooddrawable.m` 的 drawable 路径：

| 项 | 内容 |
|---|---|
| `scan_call(0)` | 问内核 scan 表面尺寸（1125×2436）与可用缓冲片数（op=3） |
| `IOSurfaceCreate` | 建 2 张表面，stride `(1125*4+255)&~255 = 4608`，BGRA，alloc 11,239,424 B |
| `scan_call(1)` | 每帧把画完的 drawable 注册给内核（flip） |
| `scan_call(2)` | 标记该表面 GPU 提交已交给内核（gScanFresh） |
| 双缓冲 | 两张轮换；内核 `gScanPiece[2]` 预留的 <4GB 连续片仍在，不必改 |
| 时机 | Metal 的 `-presentDrawable:` / command buffer 完成后注册 |

**注意**：内核 `MiniIOSurfaceBeginDisplay()`（GPU fence 等待）是按 `surface->drawn` 工作的；
Metal 提交也要把 drawable 关联到该字段，否则 DPU 会读到未完成的画面。

### 3. 验证 CA 的 Metal 合成器可用

- `QuartzCore.framework/default.metallib` **1,014,208 B（在）**
  —— 参考文档说 16.5 缺这个文件所以 CA 只能走 GLES，**我们这台机器不成立**
- `AppleMetalGLRenderer.bundle/default.metallib` 1,111,748 B（274 模块）
- blit encoder 已于 11-04 补齐（`rootx/etc/metal_build = origin+gate+blit+...`）
- CA 的 Metal renderer 有全部 ~90 个合成 function（GLES renderer 只有一半）—— 这是切 Metal 的额外收益

---

## 五、分阶段实施

| 阶段 | 内容 | 验收 |
|---|---|---|
| **0** | `metal1` 上机（`be297011`） | 看 CA 到底选哪个 renderer、Metal 设备是否被发现、有没有崩 |
| **1** | 用户态门控 + 停用 GLES hook | Metal 设备可被测试工具使用，SpringBoard 不崩 |
| **2** | 搬迁 scan 表面到 Metal drawable | Metal 能供帧；`fb_scanout: ... nothing copied` 出现 |
| **3** | CA 切 Metal 全链路 | 桌面由 Metal 画出；`redwood-gl:` 消失 |
| **4** | 移除 GLES 组件 | ramdisk 里不再有 libOSMesa / libredwood-gl；cmdline 去掉 gl* 参数 |

每阶段 U 盘保留可启动回退副本；`payload-premetal.bin`（`503e4a10`）是当前安全基线。

---

## 六、风险

| 风险 | 说明 | 缓解 |
|---|---|---|
| SpringBoard MPS 断言循环 | 半成品 Metal 设备被系统进程拿到 | 用户态按进程名门控 + `metal_profile=1` |
| CA 的 metallib 编译失败 | AIR 前端对 16.5 的 274 模块覆盖不全 | 先用 `tools/air/corpus.py` 在本机 rootfs 跑数字 |
| scan 没人注册 | CA 切 Metal 但 eagl 不再运行 | 阶段 2 先做完再放开 Metal |
| 帧率不升反降 | 新路径未调优 | 保留 GLES 回退，逐阶段对比 `frame N:` 数据 |
| 花屏（4 份重复/左右错位） | 显示层问题，与前端 API 无关 | 显示层不变，原有诊断继续适用 |

**关于性能收益的诚实判断**：当前重负载 36-50ms 的瓶颈是每帧 1000+ GL calls / 226 draws（CA 合成的图层量）。
换 Metal 不会自动减少这个量，但去掉了 GLES 的两次全屏 blit 和 Mesa GL 命令流开销，
且 Metal renderer 的合成 function 更完整。**收益要上机实测，不预设。**

---

## 七、验收标准

1. `redwood-gl:` 日志不再出现（桌面不再经 eagl.c）
2. `fb_scanout: ... nothing copied` 持续（零拷贝保持）
3. 无 `signal 11` / MPS 断言 / backboardd 重启
4. 轻负载 ≤ 17ms，重负载优于当前 36-50ms
5. 花屏不因切换而加剧（左右错位问题独立跟踪）
6. ramdisk 与 cmdline 中不再有 GLES 组件

---

## 八、第一版（metal1）现状

`G:/payload.bin` = `be297011`，已启用：

- `lib/RedwoodMetal.bundle`（原 `.off`）、`lib/libredwoodmetal.dylib`（原 `.off`）
  —— 两者 sha 与 `userland/obj` 11-03 编译产物一致（`2023` 只是 APFS 保留时间戳）
- cmdline：`metal=2 metal_clients=1 ...`（329 B，删 `glcensus=1` 腾出 332 沙箱空间）
- 内核：`patch_metalgate.py` 的分级门控（metal=1/2/3）
- 保留 `metal_profile=1`

**这一版尚未改变画面渲染路径**（仍 GLES），其价值是回答"CA 是否切 Metal、设备是否被发现"。

回退：`G:/payload-premetal.bin`（`503e4a10`，Metal 未启用）改名 `payload.bin` 即可。


---

## 附录：官方 Metal 路径文档核对（2026-11-05 18:32）

### 已读（unixnu.com，4 篇）

| 文档 | 与本方案的关系 |
|---|---|
| `drivers/adreno-metal` | 设备通过 `MTLAddDevice` 发布；blit/swizzle/MSAA resolve/heap/function constants/队列优先级接口清单 —— 我们的 `redwoodmetal.m` 已覆盖，**无需重做 blit** |
| `porting/gpu` | 前端编译器链 AIR→SPIR-V→NIR→IR3；我们是 AIR→NIR→ir3（没有 metal2vulkan 那层 SPIR-V），**着色器编译器已够，无需重新 debug**；直接 scanout 失败回退 GPU copy |
| `porting/display` | 两根 VIG 管道读同一物理地址、右管道有自己的 source x —— 与 `fb_split` 一致；framebuffer 必须 8-bit BGRA；swap 期间保留源帧与 IOSurface 直到完成 |
| `drivers/gop-framebuffer` | 每个 swap 的目标在首次成功查询 GPU fence 时固定；**上一帧保持显示直到完成或取消** |

### 一条必须吸收的要求

`porting/display` 原文：

> The compositor submits a swap when its command buffer is scheduled, **not when the GPU finished it**, so the display driver flips only after the GPU wrote everything handed to it before the swap arrived ... Without that wait the pipes scan a surface the GPU is still writing and the panel flickers.

**当前 `metalscan` 实现不满足这一条**：它在 `- (void)commit`（命令缓冲刚提交）就调用 `scan_call(1)` 注册 scan 表面，绕过了内核 `MiniIOSurfaceBeginDisplay` 的 completed-fence 等待。这既可能与"突发花屏"有关，也是 Metal 路径必须先修的同步点。

正确顺序应为：

```
CA -> CAMetalLayer.drawable -> Metal 渲染 -> command buffer commit
   -> GPU completed fence / completion handler
   -> drawable texture 经 blit encoder 写入 scan 表面
   -> MiniIOScan op=1 注册 + op=2 标记新鲜
   -> fb_scanout（DPU 直读）/ fb_split（QSEED3 缩放）-> 面板
```

内核显示层（`fb_scanout` / `fb_split` / `scaleSet`）一行都不用改。

### 站点可达性说明

`hackios-web.vercel.app/zh/guide`：WebFetch 多个路径、curl 直连与本地代理均失败（代理 502 / 连接 000），搜索引擎无索引。**本文件未引用该站任何未核实内容**；待网络恢复或用户提供正文后补看。

### 本次代码清理

见 `gpu-fix-plan.md` 第十二章：删除 `fb_single` 蓝屏分支与 v15–v20 诊断石山，109 份源码快照与 25 个一次性补丁归档；**QSEED3 缩放、零拷贝显示层、blit encoder、AIR 着色器编译器全部保留**。清理后内核 `59624b79`，payload `2f06eede`。


---

## 实施记录：metal3（2026-11-05 18:47）

三步一次做完，详见 `gpu-fix-plan.md` 第十三章。

| 步骤 | 状态 | 实现 |
|---|---|---|
| ① CA 选 Metal renderer | ✅ | `camtl=1`（项目现成开关，跳过"把 Metal 设备从 CA 移走"的 hook）；`inject.c` 在 `camtl=1` 时停装 EAGLServer / GLESContext vtable hook，只留显示节奏 4 个 |
| ① 用户态进程门控 | ✅ | `initWithAcceleratorPort:` 按 `getprogname()` 放行 backboardd + Metal 测试工具，`metal_all=1` 全放行 |
| ② 注册时机 | ✅ | `metal_scan_register` 移到 `[self waitUntilCompleted]` 之后；`waitUntilCompleted` 幂等化 |
| ③ drawable → scan blit | ✅ | 记录 CA 最后一个全尺寸 drawable texture；fence 后 `mesa.texture_read/write`（blit encoder 同源）拷进 scan 表面再注册 |

**保留不动**：blit encoder 本体、AIR→NIR→ir3 着色器编译器、RedwoodGPU、内核显示层
（`fb_scanout` / `fb_split` / QSEED3 缩放）。

**产物**：`G:/payload.bin` = `2197cab2`；ramdisk `6bd3bec6`（10,092,544 B）；
cmdline 328 B（`camtl=1 metal=2 metal_clients=1 metal_profile=1 ...`，删 `gpudbg=1`）；
内核沿用清理版 `59624b79`。回退：盘上 `payload-clean.bin`（`2f06eede`）。

**待上机验证的核心事实**：`redwood-gl:` 日志是否消失（CA 是否真的切 Metal）、
`metal scan: 300 frames handed over, M of them blitted` 里 M 是否接近 300、
画面是否出图。这三点决定下一步是修 `gMetalFrameTexture` 的记录点，还是修 CA 的
Metal 合成器本身。


---

## 安全复查修正（2026-11-05 18:56）

复查 metal3 后按 UniXNU `GpuScanoutClient.h` 的范式加了兜底，详见 `gpu-fix-plan.md` 第十四章。要点：

- **GPU hand-off 默认关闭**：新增 `metalscan=1`（对标 `sheng-fb-gpu=1`）。关闭时 Metal 侧不注册 scan 表面、不等 fence，`gScan` 完全由 eagl.c 的 GLES 路径供帧。
- **失败有 verdict 且回退**：`metal_scan_frame()` 返回成功/失败，只有整帧 `texture_read → texture_write` 成功才 `op=1/op=2`；失败只计数打印，显示权留给 GLES（对标 "A failed copy is reported as failed; the display driver then falls back to its own path"）。
- **GLES 兜底不能拆**：`inject.c` 恢复原版——`camtl=1` 原本只跳过"把 Metal 设备移走"，`function_supported` 等 hook 必须保留，否则 CA 没切 Metal 时图层画不出来。
- `-commit` 的同步 fence 只在 `metalscan=1` 时执行。

**交付**：`G:/payload.bin` = `007ace02`（默认，保证开机有画面）；实验版 `G:/payload-metal3.bin` = `e3e5da58`（`camtl=1 metalscan=1`）；回退 `payload-clean.bin` = `2f06eede`。

**迁移顺序据此调整**：先用默认版开机确认画面 → 切实验版验证 CA/Metal 供帧 → 实验版的 `M of them blitted` 与 `redwood-gl:` 日志决定下一步是修 drawable 记录点，还是补 CA 的 Metal 合成器。全程不再以"赌开机"的方式切换后端。


### 安全默认版真机验证（2026-11-05 19:00）

`G:/payload.bin` = `007ace02` 已真机确认**可以进入界面**：0 panic / 0 signal 11、
SpringBoard 126 条日志、零拷贝 scanout 持续（`nothing copied` 3 次心跳）、
双缓冲 2 buffer(s)、双管道 1 次接合 0 次拆装。日志里 `metal scan:` / `camtl=1`
均为 0，说明门控按设计关闭、GLES 兜底完整供帧——**这就是"至少开机显示画面"的达成状态**。

实验版 `payload-metal3.bin`（`e3e5da58`）仍未上机。切换方式：在 U 盘上把它改名为
`payload.bin`；若 Metal 供帧失败，日志会出现 `frames without a drawable; the GLES path keeps
the display` 并自动让位，理论上不会黑屏。判定 Metal 是否真正接管看两条：
`redwood-gl:` 是否消失、`metal scan: 300 frames handed over, M of them blitted` 里 M 是否接近 300。

详见 `gpu-fix-plan.md` 第 14.1 节（完整耗时账目与 perf2 的 program 分布）。


### 切换 Metal 主路径（2026-11-05 19:05）

用户确认切换 Metal，但要求 GLES 路线**保留、屏蔽、可回退**。已用
`H:/xxnnuu/tools/switch_render.py` 只改 cmdline 实现（kernel/ramdisk 不动），
GLES 代码完整留在 ramdisk 里。

- 当前 `G:/payload.bin` = `6f7fac84`：`camtl=1 metalscan=1 gl=1`（软屏蔽 GLES）
- 一键回退 `G:/payload-gles.bin` = `007ace02`（19:00 真机验证可进界面），改名 `payload.bin` 即可
- 三档开关：`metal` / `gles` / `nogles`（`gl=0` 硬屏蔽，仅用于确认 Metal 独立性）
- 运行时兜底保留：Metal 侧只有 drawable→scan 拷贝成功才注册，失败自动让位 GLES

详见 `gpu-fix-plan.md` 第 14.2 节。


### Metal 主路径首次真机与 blit 缺口（2026-11-05 19:2x）

`6f7fac84`（`camtl=1 metalscan=1 gl=1`）真机结果：**未进界面**，backboardd 连续崩溃 34 次。
根因不是设备发现（Metal 插件、RedwoodGPU、FD630 编译器、进程门控全部正常），而是
`RedwoodMetalBlitEncoder` 缺 `copyFromTexture:...toTexture:` —— CA 的 Metal 合成器用它
复合图层，`unrecognized selector` → `NSInvalidArgumentException` → SIGABRT。

这说明 11-04 "blit 已补齐"只覆盖了 buffer 相关调用，**texture→texture 是真实缺口**。
已用 `mesa.texture_read`/`texture_write` 补上（`patch_blit_tex2tex.py`），
新 payload `d33f2b47`（ramdisk `c533fa2a`），cmdline 不变，GLES 冷备仍在。

另有一条待观察：`[Metal] Metal failed to load pipeline library ...
pipelines.Adreno7c+Gen3(chip0x6030001,Redwood)` —— CA 按设备名找预编译 pipeline cache
未命中，可能是修完 blit 后的下一个卡点。

完整日志证据与判定见 `gpu-fix-plan.md` 第 14.3 节。


### blit 调用面补齐（2026-11-05 19:42）

第二次真机（`d33f2b47`）确认 `copyFromTexture:...toTexture:` 已修好、崩溃点前移到
`generateMipmapsForTexture:`。为停止"一次开机解决一个 selector"，按 iOS 16.5 SDK 的
`MTLBlitCommandEncoder.h` 一次补齐剩余 15 个方法：数据搬运变体转发到已有拷贝，
mipmap / fence / optimize / indirect 类按共享内存语义做空实现
（`patch_blit_complete.py`）。

新 payload `4ecb5dcb`（ramdisk `ce6e76ce`，Metal 二进制 213,464 B），cmdline 与内核不变，
GLES 冷备仍在。下一轮若仍卡，优先查 `default.pipelinelib/pipelines.<设备名>` 未命中那条。
完整证据见 `gpu-fix-plan.md` 第 14.4 节。


### 版本错配排查 + 转发兜底（2026-11-05 19:53）

用户反馈"上次无法正常开机"。核对 `klog.txt` 头（`ramdisk size 9a0000`）、
`plugin image built`（只有 18:54:48 / 19:28:07）与 `stage.txt`（`payload size
0x1c1aa00` = 29,469,184 B）三处，确认**那次开机加载的是 19:28 的旧 payload**，
19:42 补齐 blit 的 `4ecb5dcb` 从未上机。旧日志里的 `generateMipmapsForTexture:`
崩溃是上一轮已修的问题。

另按 `redwoodmetal.m` 的 `targetDeviceInfo` 注释排除了 pipeline cache 警告：
镜像里没有 `pipelines.<设备名>`，Metal 返回带 NSError 的 nil，QuartzCore 打日志后继续
（`cbnz` 而非 assert），CA 的 pipeline 仍走 `newRenderPipelineStateWithDescriptor:` + AIR。

为终止"一次开机只解决一个 selector"，给 14 个 `RedwoodMetal*` 类加了
`methodSignatureForSelector:` / `forwardInvocation:` 兜底（`patch_metal_fallback.py`）：
未实现的 selector 打印一次名字并返回 nil/0，不再 SIGABRT；
`respondsToSelector:` 不受影响。项目注释早已统计过根因——Apple 私有类上有 343 个
协议不列出的 selector，其中 72 个会被本镜像直接发送且不经能力探测。

新 payload `fe669054`（ramdisk `b7d847cd`，Metal 二进制 232,112 B），kernel/cmdline
未动；盘上另存 `payload-blitfull.bin`（`4ecb5dcb`）与 `payload-gles.bin`（`007ace02`）。
开机后按 `metal: unimplemented -[Class selector]` 清单一次补齐真实实现。

完整证据见 `gpu-fix-plan.md` 第十五章。


### Metal 首次进系统与色块排查（2026-11-05 20:18）

`fe669054`（转发兜底版）真机**首次进系统**：0 panic / 0 signal 6 / 0 unrecognized selector /
0 `metal: unimplemented`；`redwood-gl: frame` 为 0 说明 **CA 已切到 Metal**；
`metal scan: 300 frames handed over, 300 of them blitted` 说明 Metal 供帧全通；
`fb_scanout ... nothing copied` 说明内核零拷贝持续；`mi8gpu` 约 5000 次提交。
**显示链路本身没问题**，用户看到的"很多色块、贴图正常"出在渲染的像素内容。

三个候选：① Metal 侧 `libredwoodair.dylib` 是独立 Mesa 实例，`FD_MESA_DEBUG=sysmem`
可能因 dlopen 顺序没生效（项目文档明确记录 GMEM+BGRA 会导致颜色错乱）；
② render pass 只实现 `MTLLoadActionClear`，Load/DontCare 未处理；
③ `MTLPixelFormatRG8Unorm(30)` 不在格式表，3 个 IOSurface 分配失败（次数少，非主因）。

本版 `b2d5065a` 做两件低风险事：`dlopen` 前强制 sysmem 并打印实际值；每 300 帧打印
scan 帧的首/中/末行像素 hex 用于区分"垃圾"与"格式错位"。内核与 blit/shader 未动。
完整证据与判定表见 `gpu-fix-plan.md` 第十七章。


### 两份官方文档对照与 render pass 修复（2026-11-05 20:47）

用户指定参考 `hackios-web.vercel.app/zh/docs/metal-plan` 与 `unixnu.com/zh/porting/gpu`。
代理端口 7897 打通后已抓取全文并存档（见 `gpu-fix-plan.md` 第十八章的表）。
要点：

- **本地 zip 的 Metal 差距清单已过期**：站点版 11-04 记录 CA 走 Metal 已实现、
  step 3–7 完成、滑动 100–104fps；`metal=1` 不再必然杀窗口服务器。我们目前的
  进度（CA 已切 Metal、300 帧全 blit、零拷贝）与站点同一路线。
- **sysmem 竞态不成立**：归档日志行 1819 `FD_MESA_DEBUG=sysmem` 早于行 2201
  Metal 编译器库加载（glenv 在 backboardd constructor 就 setenv）。colordiag 的
  强制 setenv 只是双保险，无需改 inject.c / cmdline。
- **pipeline cache 警告重新排队**：站点原文 "without [its own opening of QuartzCore's
  pipeline library and a targetDeviceInfo] the pictures came out as grey shapes"。
  我们 `default.pipelinelib` 里只有 `functions` + `pipelines.desc`，没有任何
  `pipelines.<GPU名>`；specialized variant 未被插件按 label 选择。不崩 ≠ 画面对。
- **unixnu 的硬要求**：8 位 BGRA 帧缓冲、`sheng-fb-bgra=1` 默认 sysmem、
  **附件的格式/行填充/load-store 参与渲染模式选择**、换帧前等 GPU 完成。
  我们对应的是 freedreno 的 `FD_MESA_DEBUG=sysmem`（无 `nocb`）、`waitUntilCompleted` 已做、
  color attachment 日志证实为 format 80。

本版 `678e7d9a`：按 unixnu 修 render pass —— `MTLLoadActionDontCare` 也清屏
（原来只有 `Clear` 清，tiled pass 未绘制区域保留 tile 旧内容 → 色块而贴图正常），
并限次打印每个 pass 的 load/store/format。blit、shader、内核、cmdline 未动。
完整证据链与判定表见 `gpu-fix-plan.md` 第十八章。


### 供帧源修复（2026-11-05 21:05）

`678e7d9a`（DontCare 清屏）真机**没有区别**。日志里的 24 行 render pass 诊断显示主屏
pass 多为 `Load`/`Clear`，DontCare 只占少数 → 该假设证伪。但拿到了决定性数据：
`metal scan: frame 1 pixels ... 全 00000000`，而采样读的是 `texture_read` 的源，
说明**每帧从空 texture 取画面、把全 0 写进 scan 表面再注册给内核**。

根因：`gMetalFrameTexture` 记的是"最后 import 的全尺寸 drawable"，而 CoreAnimation
每个 pass 有 **colour 0 / colour 1 两个 1125×2436 附件**（`attachment 1` 常
`writeMask 0x0`），站点 `reference/metal` 也写过 "a second, non-linear attachment
is in the pass"。所以记到的是辅助附件。

本版 `c256c08e`：render pass 构造后把 colour attachment 0 明确设为供帧源，
并加 scan 表面回读诊断（前 3 帧）。blit、shader、内核、cmdline 未动。
完整判定表见 `gpu-fix-plan.md` 第十九章。


### 官方文档坐实 shader variant 缺口（2026-11-05 21:34）

`c256c08e` 真机仍「渲染错误」。日志（437,547 B / 4,209 行，单次干净启动）给出：

- `source pass colour 0` 生效，**源像素与 scan 表面回读逐像素一致**
  （frame 1 全 `00000000`、frame 2 全 `ffffff00`、frame 3 全 `00000000`）——
  供帧源修复是对的，拷贝链路也是对的，但源本身就是整帧单色。
- 0 draw dropped / 0 pipeline refused / 0 draw failed，40 条 vertex descriptor 诊断
  说明 pipeline 真的建出来了、draw 真的提交了。问题在 shader 内容，不在链路。

站点 `reference/metal` 的原文把现象钉死了：

> "QuartzCore on this system has its uber shaders only as specialised variants inside
> `default.pipelinelib`, and no `default.metallib` at all."
> "The plug-in picks the variant by the pipeline's label."
> "HakiosMetalCA also gives the … device its own opening of QuartzCore's pipeline library
> and a `targetDeviceInfo`: **without them the pictures came out as grey shapes**."

日志里 `Metal failed to load pipeline library: Could not open pipeline cache file:
.../default.pipelinelib/pipelines.Adreno7c+Gen3(...)` 正是缺的那一半；
`targetDeviceInfo` 我们已有。本地 11-01 快照还缺 `HakiosMetalCA.m`、
`tools/ca-metallib.py`、`hakios_metallib.c`、`inject.c` 的 `CONFIG_CA_METALLIB`，
且 `ca_metallib=` 未设。

**官方 11-04 源码本轮已全部取回**（`curl --ssl-no-revoke` 走 GitHub API 可通，
主仓库 `oosexgang/hakios-xnu-kernel`），存档 `H:/xxnnuu/docs/site/official_*`：
`ca-metallib.py`、`merge_metallib.py`、`HakiosMetalCA.m`（408 KB）、
`hakios_metallib.c`、`inject.c`、`metal-run.sh`。官方实现确认：
`functions` 里是 4 个 uber shader 的 451 个 specialized variant，
`HakiosMetalCA.m` 的 `hm_bitcode_for()` 在建 pipeline 时按 label 换上正确 variant，
`inject.c` 的 `watch_metallib_lookups()` 用 `ca_metallib=` 顶上缺失的库。
我们的 `redwoodmetal.m` 完全没有这套，所以画面是未特化 uber shader 的常量输出。
完整移植清单与唯一外部依赖（更高版本 CA 的 `default.metallib`）见
`gpu-fix-plan.md` 20.8。


### 从原始 IPSW 取回 CA 库并完成 variant 修复（2026-11-05 21:54）

用户提供 `H:/Hackios/起步文件`：原始 iOS 16.5 IPSW 与
`ios165-artifacts/system.apfs`（2.49 GB）+ 清单。**20.8 担心的外部 CA 库不需要了**：
用 `tools/apfs/apfs.py cat` 从镜像里导出——

- `QuartzCore.framework/default.metallib`：1,014,208 B、141 个函数（blurs/clears/paths/copies
  + 6 个 `fixed_*` uber shader），thin `MTLB`；
- `default.pipelinelib/functions`：3.58 MB、**451 个单函数 MTLB variant**
  （与官方 docstring 完全一致）；`pipelines.desc` 1.59 MB；
- `AppleMetalGLRenderer.bundle/default.metallib`：274 函数、无 `fixed_*` —— 坐实它就是
  那个「不匹配的库」。

按官方 `ca-metallib.py` 配方（thin 库直接当 air64 slice）生成
`out/ca-share/QuartzCore-default.metallib`（866,877 B / 141 函数，4 个 uber shader
换成特化 variant，回读校验通过）。

**真正修复**是 `patch_ca_variant_fix.py`：把官方 `hm_ca_load()` / `hm_bitcode_for()`
移植成 `rwm_*` 并接进 `newRenderPipelineStateWithDescriptor:error:`，建 pipeline 时按
label 选 specialized variant，不再编未特化 uber shader。`functions`/`pipelines.desc`
也放进 ramdisk `/redwood/share/ca-share/` 作保障，路径优先它、回退系统分区。
**不需要** `ca_metallib=`、`inject.c` 或 cmdline 改动（CA 本来就能找到库），
因此 cmdline 保持 329 B，避开 332 B 上限。

编译 0 error（233,624 B）；payload.bin = **`61cfbf8e`**（30,702,080 B，只换 ramdisk
`0839786c` 11,325,440 B）；滚动上一版 `131affe9`；GLES 冷备 `007ace02` 未动；
写盘后已按约定跑清理。完整证据链、产物表与上机判定表见 `gpu-fix-plan.md` 第二十一章。


### 真机结论：shader 修好了，画面问题不在 shader（2026-11-05 22:12）

`61cfbf8e` 上机后用户「问题依旧」。日志（733,129 B / 6,615 行，归档
`logs/usb-20261105-221223/`）先排除版本错配：`stage.txt payload size 0x1d47a00`、
`ramdisk size ad0000`、插件 `built 21:53:06` 三项全对，单次干净启动、0 崩溃。

**variant 这一半完全成功**：`CA variant: 451 labelled variants, 986 pipelines`、
几十条 `the variant com.apple.coreanimation.frag/vert....`、前 20 个 pipeline label
各不相同且函数随 label 变化（证实 CA 用的是那 141 函数的完整库）、
`commit 120: 2800 draws recorded, 0 dropped`、0 draw failed / 0 refused pipeline。
第二十一章 21.5 判定表第 1 行**证伪**：shader 不再是瓶颈。

**但整帧仍是空的**：`frame 1 census 0/2806272 nonzero, 0 differ, 1 distinct`、
16 点 spread 全 0、scan 表面回读与源一致 → 拷贝链路忠实，是源这块内存本身空。
第十九章（改供帧源到 colour 0）与第二十章（grey shapes / variant）两条假设至此都排除。

本版 `9cbd4d6c`（`patch_frame_probe.py`）：不再猜第三块 texture，改为三候选自愈——
render pass colour 0 / 最后 import 的 IOSurface drawable / colour 1，每帧各读一行统计
非零像素，自动选最多的作为供帧源；三块全空则打印
`ALL 3 candidates are empty -- the GPU result is not in any of these IOSurface-backed textures`，
把结论直接指向 GMEM/tiled 未 store 或站点说的「compute pass 合并回 IOSurface」缺失。
渲染行为未改，variant 与全部诊断保留。编译 0 error（233,704 B），
payload.bin = `9cbd4d6c`（只换 ramdisk `3897eeb4`），滚动上一版 `61cfbf8e`，
清理已跑。完整证据链与判定表见 `gpu-fix-plan.md` 第二十二章。


### 重要纠正：GPU 一直画得对，是帧没送到面板（2026-11-05 22:27）

`9cbd4d6c` 上机用户仍「问题依旧」。日志（441,995 B / 4,176 行，归档
`logs/usb-20261105-222739/`）给出上一节结论的**反证**：

```
frame 1..3: ALL 2 candidates are empty / census 0/2806272 nonzero
frame 4:    candidate pass colour 0 row0 1125/1125 nonzero,
            first 0500ffff 0e00ffff 0d00ffff
```

`0500ffff` 是真实 BGRA 像素。只有开机最初 3 帧（CA 初始化期）是空的，第 4 帧起
colour 0 整行都有画面。**上一节与第十九/二十二章「整帧全 0 / GPU 没把结果画进
colour 0」的判断作废** —— 那是我们只采前 3 帧造成的采样偏差。GPU 渲染、
variant 选择、供帧源（colour 0）全都是对的，连改三轮 shader / 供帧源都打错了靶。

真正的问题在显示交接：本次 `fb_scanout: ... nothing copied` **0 次**
（21:04 版有 1 次），而 `fb_flip: flip 1/2/3` 有 3 次 → 内核 swap 里
`scan == NULL`，走的是 `drawLayer() → flipPresent()`，DPU 仍读旧 framebuffer。
链路本身通（`0x7b` → `RedwoodGPU.cpp:1436` → `MiniIOScan`），但用户态把
`metal_scan_call` 的返回值全用 `(void)` 丢了，且**每帧都重复 `op=1` 注册** ——
`op=1` 会替换 `gScan` 并清 `gScanFresh`，正好与内核 swap 检查抢时机。

本版 `60c8ee5b`（`patch_scan_register.py`）：给每次 scan 调用打
`call op N surface M -> ok/REFUSED`，注册改为「建立时一次、每帧只 `op=2` 标记 fresh」，
内核从未接受过时每帧重试。渲染行为未改，variant/候选自愈/诊断全保留。
编译 0 error（233,784 B），payload.bin = `60c8ee5b`（只换 ramdisk `b265f0b3`），
滚动上一版 `9cbd4d6c`，清理已跑。四条判定见 `gpu-fix-plan.md` 23.6。


### 零拷贝通路打通，剩下的是「显示哪张图」（2026-11-05 23:04）

`60c8ee5b` 上机后用户仍「问题依旧」，但日志（611,723 B / 5,537 行，
归档 `logs/usb-20261105-230434/`）证明**这一版修好了显示交接**：

```
call op 0 -> ok (1125x2436) / op 3 -> ok (w 2) / op 1 surface 4,5 -> ok
call op 2 surface 4/5 -> ok（每帧只标记 fresh）
fb_scanout: 300: the display reads the picture itself at 0xae478000, nothing copied
metal scan: 300 frames handed over, 300 of them blitted from a drawable
```

这是 Metal 的帧**第一次真正上屏**。此前所有版本画面都走旧 framebuffer，
所以连改 shader / variant / 供帧源用户都觉得「没有区别」。

帧上屏后 `frame 301 census` 有 2,725,943/2,806,272 非零像素和真实渐变值，
但大面积是 `0000ff00` / `00ffff00` / `ffffff00` 这类饱和原色、很多 alpha=0
—— 正是用户一直说的色块。frame 302 更关键：`last imported drawable`
（`000909ff` 深蓝）与 `pass colour 0`（`ffe1e100` 黄）是**两张不同的画面**，
而自愈逻辑打平时总选第一个（colour 0）。第十九章把源从 drawable 改成 colour 0
的依据只是开机前 3 帧空 —— 第二十三章已证明那依据不成立。

本版 `c48a1e6e`（`patch_drawable_first.py`）：供帧优先级改回 drawable，
colour 0/1 留作兜底；加通道普查（alpha0/alphaff/B0/Bff）与 src/dst 指针诊断，
用来区分「选错源」与「swizzle / tiled→linear 合并缺失」。渲染与交接路径未改。
编译 0 error（233,784 B），payload.bin = `c48a1e6e`（只换 ramdisk `3b58c34e`），
滚动上一版 `60c8ee5b`，清理已跑。四条判定见 `gpu-fix-plan.md` 24.6。


### 找到 RGB 色块真正根因：每个 draw 都在重复清屏（2026-11-05 23:17）

`c48a1e6e` 上机用户「问题依旧，色块确实是 RGB 三色居多」。通道普查（518,528 B /
4,797 行，归档 `logs/usb-20261105-231713/`）给出决定性数据：

```
frame 2 channels alpha0 2806272/2806272  alphaff 0
                 B0     2806272/2806272  Bff     0
frame 2 census 2740500/2806272 nonzero, 65772 differ,
               2 distinct: 00ffff00 (清屏色) 和 00000000
src != dst（排除自读自写）
```

97.7% 像素是同一个清屏色，只有最后一个 draw 的 2.3% 留下来。
根因在代码：`recordDraw` 把 render pass 的 `_clears` 复制给**每一个 draw work**
（`redwoodmetal.m:6193`），`runDraw` 每次都把 `clear_color` 传给 Mesa
（`:5550`），而 `rwa_render_draw`（`air_metal.c:6914-6933`）每次调用都先对整个
framebuffer `pipe->clear()` 再画一次 draw —— 一个 pass 的 N 个 draw 互相清屏。
不同 pass 的 clear 色不同，于是满屏 RGB 三色块。

**这个 bug 从 Metal 第一版就在**，所以 shader variant、供帧源、scan 注册、
零拷贝交接全都修对之后，用户看到的仍是同一片色块，每一轮都像「没有改善」。

本版 `aa4883ce`（`patch_clear_once.py`）：Metal 的 loadAction 属于 render pass
而非每个 draw，一个 encoder == 一个 pass —— 在 `recordDraw` 复制完 clear 状态后
把 `_clears` / `_clearsDepth` / `_clearsStencil` 置 NO，后续 draw 走 Load；
前 20 次清屏打印 `clear once: ...` 便于核对。其余全部保留。
编译 0 error（233,912 B），payload.bin = `aa4883ce`（只换 ramdisk `f10470e5`），
滚动上一版 `c48a1e6e`，清理已跑。判定表见 `gpu-fix-plan.md` 25.5。


### 全链路彻查与性能修复（2026-11-05 23:41）

用户要求停止逐点试错，并补充「画面极卡、1–2 秒才刷新一帧」。
本轮做了三层源码独立审查 + 全部归档日志量化，找到卡顿的硬证据：

```
mi8gpu: cost: 3712 submissions: 123809 us in the ring code,
                                2039445 us flushing 6373984 KB in 4298 calls
```

GPU 命令编码只 0.12 s，**cache flush 占 2.04 s / 94%**。根因是
`air_metal.c:6974` 的 `rwa_render_draw` 对**每个 draw** 调用
`finish_or_say_why()`（`pipe->flush` + `fence_finish(2s)`）；而 `-commit` 末尾
本来就有一次帧级 `rwa_finish` 屏障。CPU/GPU 被完全串行化。

另外修正上一章的统计误读：`65772 = (1152-1125)×2436` 正是行尾 padding，
即**有效像素 100% 是清屏色、draw 结果一个都没留下**，census 口径已修。

本版 `606eeef9` 一次性改动三处：`air_metal.c` 去掉 per-draw 的 flush+fence
（保留 compute dispatch 与帧级 `rwa_finish`）；缓存 `metal_scan_enabled()`；
census 只统计有效像素。Mesa 库由 `AIR=1 mk-mesa.sh` 增量重编
（ninja 确认重编 `air_metal.c.o` 并重链 `libredwoodair.dylib`，sha `6ef944e5`），
已装入 ramdisk；用户态 233,960 B / 0 error。内核、cmdline、GLES 库未动。

完整问题清单（10 项，含未修的 framebuffer 状态缓存与内核 500 ms 等待）、
为什么这轮不动它们、产物与判定表见 `gpu-fix-plan.md` 第二十六章。


### 性能修复的 use-after-free 与正确修法（2026-11-06 00:00）

`606eeef9` 上机「未能成功显示画面」。日志（1,324,188 B / 11,218 行，归档
`logs/usb-20261105-235554/`）显示：**性能修复本身成功**
（`36343 us ring code, 4 us flushing 0 KB in 64 calls`，从 2.04 秒降到 4 µs），
但 backboardd 连续崩溃重启 20 次（signal 11×18 / signal 6×1），
首次崩溃前是 `malloc: Incorrect checksum for freed object ... Corrupt value:
0x80000000ffffffff` —— GPU 往已释放内存写。

根因：`rwa_render_draw` 每次调用结尾都 `surface_destroy`，原来安全是因为同一处
的 `finish_or_say_why("draw")` 会 flush+fence 等 GPU 画完；去掉这个等待后，
GPU 命令还在流水线、surface 已被释放。两者必须一起改。

**立即止血**：U 盘恢复到 `aa4883ce`（能显示画面），并另存
`out/payload-stable-clearonce.bin`。

**正确修法** `0a97ea01`（`patch_air_deferred.py`，只改 `air_metal.c`）：不恢复
per-draw 等待，而是把 surface 销毁推迟到 `rwa_finish()` 的帧 fence 之后
（可增长待销毁队列 + `rwa_surface_defer` / `rwa_surfaces_release`）。一帧 N 个
draw 只 `draw_vbo`，commit 末一次 flush + fence，GPU 完成后统一销毁 ——
保住 4 µs 级 flush，又不释放后写入。Mesa 增量重编（sha `4707ab2b`），
`payload-previous.bin` 保持 `aa4883ce` 可随时回退。完整证据链与判定表见
`gpu-fix-plan.md` 第二十七章。

本版 `131affe9`（`patch_ca_variant.py`，**不改渲染行为**）：加 QuartzCore 库加载探测、
前 20 个 pipeline 的 label/函数名/AIR 长度、draw 统计钩子、整帧像素普查与 16 点分布，
把「库不对」和「源真纯色」一次分开。完整证据链与下一轮判定表见
`gpu-fix-plan.md` 第二十章。

## 批次化：一帧一个 render pass（`c57d583e`，2026-11-06 10:40）

08:00 那份日志（`0a97ea01`）把「慢」量出来了：20 帧 / 40 秒 = 0.5 fps，而整场
GPU 只花了 167 ms（`66470 us ring code` + `100694 us flushing`）；帧间隔是
500 ms 的整数倍（0.499 / 1.005 / 2.010 / 3.015 / 4.907），是超时被反复触发的指纹。
GPU 侧占 0.4%，所以问题不在 GPU 也不在拷贝量，而在「一帧被切成 N 个 render pass」。

根因是 `rwa_render_draw` 的两行：每个 draw 都 `create_surface` 一个新 surface，
结尾又 `set_framebuffer_state({0})` 解绑。Gallium 的 batch 以 framebuffer state 为键、
surface 按指针比较，所以每个 draw 都是新 pass：整屏 11 MB tile store 来一遍，
而下一个 pass 的 load 不接上一 pass 的内容 —— 除最后一个 draw 外全部丢弃。这就是
「色块遍布」：只剩最后一个 draw 的形状 + 清屏色（日志里整帧 2,740,500 像素只有
2 个值 `0000ffff` / `0000ff00`，正好 50/50）。

改动（只在 `air_metal.c`）：surface 按 texture 常驻（`texture_render_surface`）、
draw 结尾不再解绑/销毁、设备级记录已绑定 fb 并由 `rwa_texture_destroy` 先摘绑定再销毁、
删掉延迟销毁队列（不再需要）。原则：**一个 Metal pass = 一个 Gallium batch，
commit 时只 flush 一次。**

同时在 `redwoodmetal.m` 加分段计时，把一帧拆成 replay / gpu wait / handoff，
handoff 里再拆 read / write，前 24 帧 + 每 40 帧打印。下一份日志能直接指认剩余秒数。

产物：ramdisk `86a8e481`（11,325,440 B）；payload.bin = **`c57d583e`**（30,702,080 B，
只换 ramdisk；kernel/bootdisk/cmdline 未动，fsync + 回读校验通过）；上一版 `0a97ea01`
滚到 `payload-previous.bin`；GLES 冷备 `007ace02` 未动；写盘后已按约定清理
（日志归档 `logs/usb-20261106-104010/`）。判定表见 `gpu-fix-plan.md` 28.6。
