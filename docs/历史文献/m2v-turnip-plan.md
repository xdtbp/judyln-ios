# metal2vulkan + Turnip 架构评估（judyln / LG G7，Adreno 630）

> 日期：2026-11-12。评估时固件 `c6bb7079`；**当天已推进到 `adb24338`**（Turnip 编成并进镜像、
> 内核 GPU 重构完成、`GMEM_BASE` 修复）。本文第五节的第 1 条已被实测推翻，见该处更正。
> 本文只回答两件事：**现在是什么**、**换成 m2v+Turnip 要动哪几层**。所有结论都有本仓库或上游源码的行号依据。

---

## 一、结论摘要

1. **这不是从零造轮子**：上游（UniXNU / hakios-xnu-kernel）已经把这条链路跑通并给了实测帧率。
   我们缺的是**移植**，不是设计。
2. **可以留的比想象的多**：内核 GPU 启动、Ring/SMMU/GMEM、`RedwoodGPU` 的 msm 请求面、
   IOSurface↔buffer（0x7e）、整条显示链路（scan surface / fb_scanout / DPU / fbscale）**一行都不用改**。
3. **必须改的只有四处**：Vulkan 驱动（Turnip）、libdrm 替身（syncobj/userptr）、
   m2v 运行时（Rust 静态库 + Metal 前端）、CA 插件（换后端）。
4. **内核只差一个半接口**：`MSM_PARAM_VA_START/VA_SIZE`（两行，缺则 Turnip 直接起不来）、
   以及 userptr 请求（新 selector，给非 IOSurface 的主机指针用）。
5. **性能预期要说实话**：上游 m2v 在 Adreno 642L 上是 **50–57 fps**（滑动）/ 41（设置页滚动），
   同机 hakios-metal（直发 PM4）是 **100–104 / 89–91**；我们现在的 GLES 是 **48–54**。
   → **换 m2v 不会立刻变快**，它的价值是架构正确（CA 走 Metal、去掉 GLES 中间层与两次全屏 blit），
   以及为后续 Metal 特性/正确性开门。真正的性能路径是 hakios-metal 那一支。
6. **体积上反而更省**：GLES 路径的 `libOSMesa` 14.8 MB（未压缩）+ `libredwoodair` 9.3 MB
   在 m2v 下都不再需要，Turnip + m2v 大约 5–8 MB，净减。
7. **建议分四阶段**，每阶段都能单独上机、单独回退；**不要**一次性把 GLES 拆掉。

---

## 二、现在的链路（实测确认，不是推测）

```
CA::WindowServer::EAGLServer                      ← CoreAnimation 选的是 GLES renderer
  → /lib/libredwood-gl.dylib                      eagl.c，4,866 行，347,592 B
      每帧两次全屏 blit；scan_surface / IOSurfaceCreate / scan_call(0..3) / 每帧翻转
  → /lib/libOSMesa.8.dylib                        Mesa 25.0.7 freedreno Gallium，14,822,504 B
  → tools/mesa/redwood-drm/redwood_drm.c          libdrm 替身，253 行：drmIoctl → IOConnectCallStructMethod
  → RedwoodGPU（IOKit user client，1,453 行）      msm 请求：0x40..0x4c + 0x7b..0x7f
  → redwood_adreno.c → mi8_adreno.c               a630 启动：GMU / SMMU / ring / microcode
  → scan surface（1125×2436，stride 4608）
  → fb_scanout → fb_split（SSPP0+SSPP1）→ DPU → 面板
```

镜像里的旁证：

```
/lib/libOSMesa.8.dylib             ← GLES 实际后端（在）
/lib/libredwood-gl.dylib           ← EAGL 中间层（在）
/lib/libredwoodair.dylib           ← AIR 前端（在，但 GLES 路径不用）
/lib/libredwoodmetal.dylib.off     ← Metal 插件（**关闭**）
/lib/RedwoodMetal.bundle.off       ← 同上
```

**结论**：现在跑的是 GLES，Metal 路径是关掉的（`.off`）。之前那轮 Metal 之所以被归档，
是 `air_metal.c` 的每 draw flush 与 surface 生命周期问题（`docs/metal-migration-plan.md` 尾部），
不是"Metal 不可行"。

---

## 三、目标链路（上游已跑通的那一套）

```
CA（Metal renderer，metal=1）
  → Metal.framework（iOS 16.5 自带）
  → RedwoodMetal.bundle（METAL_PLUGIN=ca，HakiosMetalCA.m 8,656 行）
      · 自己包一层 _MTLDevice（协议运行时声明，只答 4 个必需方法）
      · native_bridge_metal_open() → AdrenoMetal 前端
      · CA 专属：pipeline library 自己开、targetDeviceInfo 桩、variant hook
  → AdrenoMetal frontend（MIT，NativeBridgeMetalFrontend.mm → frontend.o）
  → libadreno_metal_bridge.a（steelbrain/metal2vulkan，Rust，LGPL/GPL）
      · AIR(LLVM bitcode) → SPIR-V
  → libvulkan_freedreno.dylib（Turnip，Mesa 25.0.7）
      · vkGetInstanceProcAddr 直接导出（无需 Vulkan loader）
      · VK_EXT_external_memory_host：IOSurface 指针 → 0x7e → buffer
      · DRM syncobj 在进程内实现，底下是 MSM_WAIT_FENCE
  → redwood-drm（替身，需补 syncobj / userptr / submit_with_syncobjs）
  → RedwoodGPU（不变）
  → 显示链路（不变）
```

上游实测（Adreno 642L，官方 measurements 文档）：

| 路径 | 页面滑动 fps | 设置页滚动 fps |
|---|---|---|
| hakios-metal（直发 PM4） | **100–104** | **89–91** |
| metal2vulkan + Turnip | **50–57** | **41** |
| OpenGL ES | 未达 120（未给细分） | — |
| **我们现在的 GLES** | **48–54** | — |

m2v 的渲染方式：**每帧先渲到 GMEM 的 tiled image，再用 compute pass 合并回 IOSurface**；
`VK_NV_linear_color_attachment` 因第二个 attachment 不是 linear 而用不上。

---

## 四、逐层对照：留 / 改 / 加 / 删

### 4.1 内核（`bsd/dev` + `iokit/Kernel`）

| 组件 | 处置 | 依据 / 工作量 |
|---|---|---|
| GPU 上电与初始化（GMU、SMMU、ring、zap、microcode）`redwood_adreno.c` / `mi8_adreno.c` | **留** | m2v 与 GL 用的是同一条 ring、同一套地址空间 |
| `RedwoodGPU` 请求面 0x40–0x4c（GET/SET_PARAM、GEM_NEW/INFO/CPU_PREP/FINI、SUBMIT、WAIT_FENCE、MADVISE、SUBMITQUEUE_*、GEM_CLOSE） | **留** | Turnip 的 msm 后端用的正是这一套 |
| 提交返回 fence | **留** | `RedwoodGPU.cpp:1155` 已 `request->fence = redwood_gpu_submit(...)`；`fence_fd = -1`（1186）正好符合"没有真 fd"的 Darwin 模型 |
| `kRedwoodSurface 0x7e`（IOSurface → buffer） | **留，语义已对齐** | 上游 `hakios-drm` 把 surface ID 当 dma-buf fd 传给 `drmPrimeFDToHandle`，落在同一个 0x7e 上；连 `handle=0xffffffff = describe` 的约定都一致 |
| `MSM_PARAM_VA_START(0x0e)` / `VA_SIZE(0x0f)` | **改（硬阻塞，两行）** | `mi8_adreno.c:2866 mi8_gpu_parameter()` **没有这两个 case**；Turnip `tu_knl_drm_msm.cc:96-102` 拿不到就 init 失败。值现成：`KEEP_VA_START 0x40000000` / `KEEP_VA_SIZE 0xb0000000`（`mi8_adreno.c:2718-2719`）。注：另一条路径 `redwood_adreno.c:3392` 已经有，抄过去即可 |
| userptr（进程页 → GPU buffer） | **加** | 上游用 selector `0x7d`；我们的 `0x7d` 已被 `GPUWorked` 占用 → 新开 `0x80`。入参 `{address, size}`，出参 `{handle}`。实现要点：`IOMemoryDescriptor` 罩住调用者 task 的页 → wire → 进 SMMU → 提交时按物理地址刷 cache → 解 wire。参考上游 `hakios.drm.c` 的 `hakios_drm_user_memory` |
| 多队列 / 中断 | **暂不动** | 现在单 ring、5 次/ms 轮询 fence；Turnip 也只用一条队列，先跑通再说 |
| 显示（0x7b scan / 0x7c damage、fb_scanout、fb_split、DPU、fbscale） | **留** | 一行不改 |

### 4.2 libdrm 替身（`tools/mesa/redwood-drm/redwood_drm.c`，253 行）

| 能力 | 现状 | 需要 |
|---|---|---|
| `drmOpenWithType` / `drmGetVersion` / `drmFreeVersion` / `drmGetCap` | 有 | 留（`drmGetVersion` 要谎报 `"msm"`，Turnip 用它判断 softpin） |
| `drmIoctl` / `drmCommandWrite` / `drmCommandWriteRead` | 有 | 留 |
| `redwood_drm_map` / `unmap`（`IOConnectMapMemory64`，handle 当内存类型） | 有 | 留，改名成上游那套 `*_map/unmap` 供 Turnip 调用 |
| `drmPrimeFDToHandle` | 有（当 surface ID 用） | 留 |
| `drmPrimeHandleToFD` | `NONE()` 桩 | **可以继续桩**（Wsi 关闭，没人跨进程等它） |
| `drmSyncobjCreate/Destroy/Reset/Wait/TimelineWait/TimelineSignal/Query/Transfer` | **全是 `NONE()` 桩**（第 241–252 行） | **必须实现**：进程内时间线（`reached` + 在途 fence 列表 + 条件变量），完成状态用 `MSM_WAIT_FENCE` 查。上游 `hakios.drm.c` 有完整实现，约 500–700 行 |
| `submit_with_syncobjs` | 无 | **必须加**：提交前等 IN syncobj（`WAIT_ALL\|WAIT_FOR_SUBMIT`，10 s）、剥离 syncobj 字段、提交后把内核 fence 挂到 OUT syncobj |
| `host_surfaces[1024]` 表 | 无 | **必须加**：`VK_EXT_external_memory_host` 把主机指针映射回 surface ID |
| `hakios_drm_user_memory` 等价物 | 无 | 等内核加完 0x80 后接上 |

### 4.3 用户态库

| 组件 | 处置 | 说明 |
|---|---|---|
| `libOSMesa.8.dylib`（14.8 MB） | **最终删（阶段 E）** | m2v 不需要 Gallium GL |
| `libredwood-gl.dylib`（eagl.c，4,866 行） | **最终删（阶段 E）** | 保留到 m2v 稳定为止，作为回退 |
| `libredwoodair.dylib`（9.3 MB，air2nir/air_metal） | **m2v 下不再需要**（但先别删） | m2v 的 AIR→SPIR-V 在 Rust 侧；`air` 只在旧 Metal 路径与离线工具里用 |
| **`libvulkan_freedreno.dylib`（Turnip）** | **新增** | Mesa **25.0.7**（`tools/mk-mesa.sh:47` 已经是这个版本，**同一棵树**）；`-Dvulkan-drivers=freedreno -Dfreedreno-kmds=msm`，无 GL/无 LLVM/无 WSI；install name `/redwood/lib/libvulkan_freedreno.dylib`；导出 `vkGetInstanceProcAddr` |
| `turnip-darwin.patch` | **移植** | 设备枚举改成 `drmOpenWithType("msm")`；`minImportedHostPointerAlignment=16384`；`msm_bo_map` 走替身；`tu_wsi_can_present_on_device` 返回 true |
| **m2v 运行时** | **新增** | `AdrenoMetal@243d63c` + `steelbrain/metal2vulkan@624bab3`；30 个上游 patch + `adrenometal-ios16.patch` + `metal2vulkan-hakios.patch`；产物 `frontend.o` + `libadreno_metal_bridge.a` |
| 构建工具链 | **新增依赖** | Rust 1.98 + `aarch64-apple-ios` target、`llvm-as-21`、clang、theos iPhoneOS16.5 SDK。**本机现状：无 cargo/rustc，llvm-as 是 18** |
| `redwoodmetal.m`（8,233 行，`.off`） | **替换** | 换成 `HakiosMetalCA.m`（8,656 行）。两者是**同设计不同源**（共同注释标记 0 命中），按"移植"做，不是打补丁 |
| `tools/metallib.py` / `default.metallib` variant 生成 | **留** | 之前已经把 CA 的 variant 问题解决过，这段经验直接复用 |
| CA 选 Metal（`metal=1` / `metal_m2v=1`） | **新增开关** | 现在 cmdline 是 `gl=1`；阶段 D 才切，且保留 `gl=1` 回退 |

### 4.4 完全不受影响

触摸、背光/WLED、传感器、指南针、音频、WiFi/蓝牙、xpc_stub、loader 全程日志、
`fbscale=2`、`fb_native`、cmdline 其余部分、payload 打包链。

---

## 五、五个硬缺口（按"会不会直接卡死"排序）

1. ~~**`MSM_PARAM_VA_START/VA_SIZE` 缺失**~~ —— **2026-11-12 复核推翻**：`tu_knl_drm_msm.cc:1051` 是
   `has_set_iova = !tu_drm_get_va_prop(...)`。**补上这两个参数反而会让 Turnip 走 `MSM_INFO_SET_IOVA`**，
   而我们的内核明确拒绝 SET_IOVA（失败即 `VK_ERROR_OUT_OF_HOST_MEMORY`），每次分配都会失败。
   正确做法是**让它们继续缺席**，Turnip 会落到 `MSM_INFO_GET_IOVA`（我们已支持）。
2. **syncobj 全是桩** —— Turnip 的 fence/semaphore 全建在它上面，桩返回 ENOSYS 会让每个
   提交都报错。纯用户态，照上游实现即可。
3. **userptr 没有** —— IOSurface 那条路（0x7e）已经够画窗口，但 `newBufferWithBytesNoCopy`
   之类会给普通主机指针；没有 userptr 就得回退成拷贝，正确性可以、性能会掉。内核新 selector。
4. **m2v 工具链** —— Rust + LLVM 21 都不在机器上；两个 repo 要按 pin 拉取并打 32 个 patch。
   这是**一次性成本**，但不装就完全没有 m2v。
5. **CA 插件换代** —— 8,656 行、与我们的 8,233 行不同源。风险不在"能不能编"，而在
   CA 的私有 selector 面（`_MTLDevice` 的 36 个 ivar、337 个 SPI 方法）在 iOS 16.5 上
   是否逐条对得上。上游是在同版本 SDK 上做的，预期可行，但要按阶段 D 单独验。

---

## 六、体积与预算

| 项 | 现镜像（未压缩） | m2v 后 |
|---|---|---|
| `libOSMesa.8.dylib` | 14.8 MB | 删 |
| `libredwood-gl.dylib` | 0.35 MB | 删（阶段 E） |
| `libredwoodair.dylib` | 9.3 MB | 删（阶段 E，m2v 不用） |
| `libvulkan_freedreno.dylib` | — | **新增，约 3–5 MB（构建后实测）** |
| `libadreno_metal_bridge.a` + `frontend.o` | — | **新增，约 2–4 MB（构建后实测）** |
| `RedwoodMetal.bundle` | 0.23 MB（`.off`） | 增长到约 0.4 MB |
| **净变化** | | **约 −15 MB**（压缩后也是净减） |

loader 上限 64 MB、现 payload 29.5 MB —— 空间不是问题，反而是腾出空间。

---

## 七、分阶段落地（每阶段可单独上机/回退）

### 阶段 A：证明"内核 + Turnip"能跑（不动渲染路径）
1. **不要**加 `0x0e/0x0f`（见第五节第 1 条）；改为修 `GMEM_BASE` 为 `0x100000`（a630 是 6xx GEN1）。
2. `turnip-darwin.patch` 移植到 25.0.7，`mk-turnip.sh` 出 `libvulkan_freedreno.dylib`。
3. 一个最小 vk 程序：建 device → 建 256×256 image → clear → 读回 → 用 0x7f `show` 打到屏幕。
4. **验收**：`vkCreateDevice` 成功、`vkQueueSubmit` 有 fence、读回像素正确。
   **回退**：只加了两行内核，参数不被 GL 使用，可直接保留。

### 阶段 B：补 DRM 替身（fence / syncobj / userptr）
1. syncobj 时间线 + `submit_with_syncobjs` + `host_surfaces`。
2. 内核加 `0x80` userptr（先只支持页对齐、整页）。
3. `m2v_test.m` / `vk_test` 离屏跑通：渲染一帧到 IOSurface 并读回。
4. **验收**：连续 1,000 次提交 0 超时、0 崩溃；`tu_debug=perf` 无异常。

### 阶段 C：m2v 运行时
1. 装 Rust 1.98 + iOS target + `llvm-as-21`。
2. 拉 `AdrenoMetal@243d63c`、`metal2vulkan@624bab3`，打补丁，出 `frontend.o` + bridge。
3. `native_bridge_metal_open()` 能返回 device；`m2v_test` 画三角形。
4. **验收**：一帧三角形像素正确、`-commit` 不超时。

### 阶段 D：CA 换插件（真正"看到系统"）
1. `HakiosMetalCA.m` 移植进 `RedwoodMetal.bundle`，`metal=1 metal_m2v=1`。
2. `default.metallib` 用 `tools/metallib.py` 生成并按 `ca_metallib=` 传入。
3. **验收**：桌面/滑动/设置页能画对；`tools/frames.py` 量手势期 fps；对比 GLES 基线 **48–54**。
4. **回退**：cmdline 去掉 `metal=1` 即回 GLES（库都还在）。

### 阶段 E：定默认 + 瘦身（只在 D 稳定且 fps 可接受后）
1. 删 `libOSMesa` / `libredwood-gl` / `libredwoodair` + 对应 plist。
2. 默认 `metal=1`，GLES 仅留源码不进制。
3. **验收**：两轮上机 0 崩溃；fps ≥ 基线 −5%。

---

## 八、诚实的取舍

- **想要帧率翻倍，应该走 hakios-metal（直发 PM4）**，不是 m2v。m2v 的实测只有 50–57，
  和我们现在 GLES 的 48–54 基本同量级。
- **想要架构正确/可持续，m2v 是对的**：CA 用 Metal 渲染器、去掉 EAGL 中间层与每帧两次全屏 blit、
  去掉 14.8 MB 的 OSMesa、后续 Metal 特性（compute、argument buffer、indirect）有正规入口。
- **风险最大的一步不是 Turnip，是 CA 插件**：8,656 行私有 API 面。所以阶段 A/B/C 都可以
  在不动系统画面的前提下完成，把不确定性关在离屏测试里。
- 若阶段 D 画不对但 A–C 都通过，可以只保留 Turnip（给别的 Vulkan 应用用），CA 继续 GLES —— 
  这条退路是存在的，因为两条链路共用同一个 `RedwoodGPU`。

---

## 九、立即要做的三件事

1. `mi8_adreno.c` 补 `MSM_PARAM_VA_START/VA_SIZE`（两行，零风险）。
2. 用现有 Mesa 25.0.7 树打 `turnip-darwin.patch`，先只求**编出 `.dylib`**（不接 CA）。
3. 写一个 200 行的 `vk_turnip_test`：device + clear + readback，验证阶段 A。
