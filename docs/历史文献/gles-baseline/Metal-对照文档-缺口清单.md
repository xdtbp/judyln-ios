# Metal 两份参考文档 × 我们的实现：缺口清单

对照对象：
- `docs/metal-plan.md`（Metal on the Adreno: the plan, and where it stands）
- `docs/air.md`（AIR → NIR: a Metal shader frontend for Mesa，本地 4,990 行，与站点同源）

我们的树：WSL `Hackios` 的 `/root/dipper-xnu/work/hackios`，iOS 16.5 rootfs 在 `/root/hackios/ios165/rootfs`。

---

## 一、文档的三大部分，我们的状态

| 文档部分 | 文档要求 | 我们的状态 | 证据 |
|---|---|---|---|
| A 着色器编译器 | AIR 位码 → NIR → ir3，`src/compiler/air`，`air_to_nir()` | **已有且比文档新**：`tools/mesa/air/` 全套（air_bitcode.c / air_module.c / air_to_nir.c / air_metal.c / air_metallib.c），补丁 `air.patch`、`air-frontend.patch`、`air-ir3.patch`、`ir3-round-default.patch` 都在 | `tools/mesa/air/*`、`tools/mesa/*.patch` |
| B 设备对象 | `_MTLDevice` 子类 + MTLDevice/MTLDeviceSPI + 队列/缓冲/纹理/管线/编码器 | **已越过文档第 1–6 步**：设备、GEM buffer、IOSurface 纹理、compute/render pipeline、command buffer+encoder、argument buffer、depth/stencil、sampler 都有 | `userland/src/redwoodmetal.m` 269,830 B；`redwooddrawable.m` 637 行 |
| C 内核侧 | 给 Metal 客户端提交工作、内存与 fence | **已接上**：复用 `RedwoodGPU` 用户客户端（MSM GEM/IOVA/submit），commit 后有真 GPU fence，`waitUntilCompleted` 真等 | redwoodmetal.m:3858/4039/4136；`kRedwoodSurface 0x7e` |

文档里程碑（step 1–7）：**1–6 我们已实现；7（present/丢帧）实质缺**。

---

## 二、真正缺的（按是否挡路排序）

### P0 挡「CoreAnimation 走 Metal」

1. **Blit 命令编码器：0 处实现。**
   `grep -c Blit redwoodmetal.m` = 0。CA 的 Metal 合成器上传/拷贝纹理、清屏、缓冲拷贝全走 blit。没有它，CA 即使初始化成功也画不出第一帧。

2. **MTLFence / MTLEvent 是空壳。**
   `updateFence:afterStages:` / `waitForFence:beforeStages:` 直接 `(void)` 返回（redwoodmetal.m:4964-4970、5757），`MTLEvent` 完全不存在。跨 command buffer 的同步目前靠"顺序提交"糊过去。

3. **多采样 resolve 未实现。**
   代码自己写明（redwoodmetal.m:2246-2250、4229）：render pass 的 `resolveTexture` 只记录、不解析，所以 `supportsSampleCount` 只能回 NO。CA 一旦要 MSAA 就退回。

4. **没有分级门控（文档 step 7 的原话）。**
   文档：`metal=1` 只给 metal_test，`metal=2` 除窗口服务器，`metal=3` 才给所有人。
   我们：内核只把 `metal` 当布尔（MiniIOMobileFramebuffer.cpp:1489、1600 附近），`metal_props on` 一开，**之后启动的所有进程都拿到设备**。
   后果已经在真机应验：SpringBoard 的 MPS 拿到半成品设备 → 断言 → launchd 循环重启。文档把这条写成"a half-made device does not degrade, it aborts"，我们正好撞上。

5. **`supportsFeatureSet:` 缺失（0 处）。**
   文档在 "CoreImage's limits" 里点名要它。其余 limits 我们都有：`dedicatedMemorySize` / `sharedMemorySize` / `isLowPower` / `isRemovable` / `isHeadless`。

### P1 影响定位与正确性

6. **presented / dropped 帧计数没有。**
   内核只有 vsync 时间与计数（MiniIOMobileFramebuffer.cpp:1249），没有"这一帧交出去了/被丢了"的账。文档 "Frame skips" 一节明确说这是第一件要加的东西——我们现在排查"60 秒后停帧"正好缺这只表。

7. **库对象不由我们实现。**
   设备类里 `newLibraryWithURL:` / `newLibraryWithData:` / `newDefaultLibrary` 都是 0 处；目前靠 Metal.framework 自己解析 `.metallib`。文档的做法是插件自己读（`hakios_metallib.c` + 越界测试）。**待真机确认**：CA 走 `newLibraryWithFile:` 时会不会落到未实现路径。

8. **heap 对象名存实亡。**
   `newHeapWithDescriptor:` 有方法，但没有真正的 heap 分配器；Metal 客户端用 heap 就退化成 nil。

### P2 AIR 前端边界（文档 §3.2 的"仍未实现"清单）

我们的 `air_intrinsics.c`（1,954 行）已经补上了文档写作时缺的 `air.discard_fragment`、`air.pack`、`fast_acos`、mip 查询、sample position、simd 组等。仍需按语料复核的是：

- 反三角/双曲：`fast_asin/acos/tan`、`sinh/cosh/tanh`、`sincos`
- 整数族：`hadd/rhadd/mad_hi/mad_sat/any_msb/all_msb`
- `gamma_*`、`assert`
- `constexpr sampler` 的 64 位状态字仍未解码（只影响 AIR 内联采样器，不影响 Metal API 传来的 sampler 描述符）
- `f16` 返回路径：`air_run` 只有 32 位回读
- `air.visible`（135 个 CoreImage 缝合 kernel，全在 `portrait_filters.metallib`）没有入口点，需在管线期链接

---

## 三、文档说"不可能"，我们其实有 —— 这条决定路线

文档 step 6/7 的结论是：**16.5 的 QuartzCore 缺 `default.metallib`，CA 的 Metal 渲染器停在 `metallib_url != nil` 断言，所以窗口服务器只能留在 OpenGL ES。**

我们的镜像不是这样：

| 文件 | 大小 | 结论 |
|---|---|---|
| `QuartzCore.framework/default.metallib` | 1,014,208 B | **在** |
| `QuartzCore.framework/default.pipelinelib/pipelines.desc` | 1,593,060 B | 里面就写着 `default.metallib` |
| `AppleMetalGLRenderer.bundle/default.metallib` | 1,111,748 B | 在（274 个模块，文档点名的那个） |
| `Metal.framework/default.metallib` + MTLECBE + MTLMeshShaderEmulator | — | 都在 |

也就是说：**文档那条"死路"在我们这台机器上不存在**，CA 的 Metal 合成器值得一试——前提是先把上面 P0 的 blit / fence / resolve 补齐，并且能分级开门，别再让 SpringBoard 当第一只小白鼠。

另外一点我们比文档强：文档用 boot-arg 一次性开，我们要重启才能关；我们的属性是运行时 `IOAcceleratorES::setProperties` 写进 registry 的，`metal_props off` 立刻对新进程生效，不用重启。

---

## 四、建议顺序

1. **门控先行**：`metal_props` 加进程名单（等价 `HakiosMetal.clients`），窗口服务器默认不给；先只给 `metal_drv_test`，再逐个放。
2. **补 blit encoder**（最小集：buffer↔buffer、buffer↔texture 拷贝、fill）——CA 上 Metal 的硬前置。
3. **补 presented/dropped 计数**（内核 swap 路径 + `glframes=1` 同一行输出）——先把"60 秒停帧"归因，再谈优化。
4. **fence/event 实体化**（可以先用单队列串行 + 计数器模拟，接口语义先对）。
5. 以上齐了再 `metal_props on` 给 backboardd，观察 CA 是否走 Metal；失败就 `off` 回退，不影响 GL 路径。
6. AIR 侧用 `tools/air/corpus.py report` 在**我们自己的 rootfs** 上跑一遍，拿到我们二进制的 456 模块数字（文档的 321/54 是上游的数字，不能当我们的验收）。

---

## 五、一句话结论

文档的 A、B、C 三块我们都不缺，**缺的是"最后一公里"的四件配套**：分级门控、blit、fence/event、present 计数。
而文档认为走不通的那条路（CA 用 Metal 合成），在我们镜像里**文件是齐的**，值得在补齐上面四件之后认真试一次。
