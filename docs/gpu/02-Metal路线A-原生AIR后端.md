# 路线 A：第一代 Metal（Mesa 原生 AIR→Metal 后端）

> 状态：**已归档**（2026-11-06 12:30）。最高实测 10 fps，画面「半个三角形」到最后未解。
> 源码位置：`gpu/metal-air/`

---

## 1. 链路

```
CoreAnimation（QuartzCore 里的 Metal 渲染器，靠 cmdline camtl=1 选中）
  │   录 draw / render pass，发 Metal API 调用 —— 本层一行没改，是 Apple 的
  ▼
Metal.framework（iOS 16.5 自带）                      API 层不用我们实现，只认设备对象
  ▼
RedwoodMetal.bundle  userland/redwoodmetal.m 8,233 行  _MTLDevice 子类：设备、队列、缓冲/纹理、
  │                                                    管线、编码器、-commit；把 draw 录下来
  ├─→ libredwoodair.dylib  mesa-air/（Mesa 的 air 后端）
  │     air_bitcode.c 421 行    读 .metallib 里的 LLVM bitstream
  │     air_module.c 1,950 行   bitcode 记录 → struct air_module
  │     air_to_nir.c 4,086 行   AIR 模块 → nir_shader
  │     air_metal.c 7,414 行    把 draw 回放成 Gallium draw（rwa_render_draw），
  │                             编译交给 ir3（就是 GLES 那条路在用的编译器）
  ▼
RedwoodGPU.cpp 1,453 行    内核 GPU 驱动：GEM / IOVA / msm ring / fence
  │                         请求号 0x40..0x4c + 0x7b..0x7f（0x7b = MiniIOScan）
  ▼
scan 表面 1125×2436 / stride 4608 / BGRA / 11,239,424 B
  │    -commit 后 waitUntilCompleted，再整屏 texture_read→texture_write 拷进 scan 表面
  │   metal_scan_call op=1 注册 / op=2 标 fresh（11-05 23:04 起这条路第一次真的上了屏）
  ▼
MiniIOMobileFramebuffer.cpp 3,412 行   fb_scanout（DPU 直读）→ fb_split（SSPP0+SSPP1，QSEED3 缩放）
  ▼
DPU → 1440×3120 面板
```

一句话总结这条链的形状：**Metal API 由系统提供，我们写的只有「一个假设备 + 一个把 AIR 变成 Adreno 代码的 Mesa 后端 + 一个搬运帧的人」。** 与 GLES 路线相比，中间少了一整层 Mesa GLES 命令流和每帧两次全屏 blit，多了一整套 `_MTLDevice` 语义要自己答。

出处：归档 `H:/xxnnuu/归档_metalapi/README.md` §4（目录说明）；`gpu-fix-plan.md` 第九章「追查『全链路还是 GLES』」的层归属表；源码文件头注释与行数列于 §3。

---

## 2. 为什么当初要转 Metal

**核心理由（决定性的那一条）：用 Metal 的 App 在这台机器上完全没有 GPU。**

GLES 路线只解决 CoreAnimation 的回退：CA 能用 EAGL 渲染器画出桌面，但任何直接调 Metal 的程序（Metal 版的测试工具、系统里用 Metal 的组件）拿不到设备。这是「能力缺口」，不是「性能偏好」，也是决策记录里唯一被标为「决定性」的收益。

其余理由：

- **原生 API、长期维护性**。GLES 是老旧技术栈；Metal.framework 本来就随 iOS 提供，我们不需要重新实现 API 层——要做的只是让 `MTLRegisterDevices()` 的发现链找到我们的插件（`IOAcceleratorES` 的 `MetalPluginName` / `MetalPluginClassName` → `/System/Library/Extensions/RedwoodMetal.bundle`）。
- **CA 的 Metal 合成器功能更全**：Metal renderer 有全部约 90 个合成 function，GLES renderer 只有一半。
- **少一层开销**：去掉 GLES 的两次全屏 blit 与 Mesa GL 命令流。
- 但决策记录同时写了诚实判断：当前瓶颈是每帧 1000+ GL calls / 226 draws，**换后端不会自动减少绘制量**，收益要上机实测、不预设。

**官方文档说「不可能」的那条路，在我们镜像上其实不存在。**

hakios 官方文档（`metal-plan`）的结论是：16.5 的 QuartzCore 缺 `default.metallib`，CA 的 Metal 渲染器会停在 `Assertion failed: (metallib_url != nil)`（`ogl-metal.mm`, line 3308），所以窗口服务器只能留在 OpenGL ES。我们的镜像不是这样：

| 文件 | 大小 | 结论 |
|---|---|---|
| `QuartzCore.framework/default.metallib` | 1,014,208 B | **在**（141 个函数） |
| `QuartzCore.framework/default.pipelinelib/pipelines.desc` | 1,593,060 B | 里面就写着 `default.metallib` |
| `default.pipelinelib/functions` | 3.58 MB | **451 个单函数 MTLB variant**（4 个 uber shader 的特化版） |
| `AppleMetalGLRenderer.bundle/default.metallib` | 1,111,748 B | 在（274 个模块，正是文档点名「不匹配」的那个库） |

所以这条「死路」在 LG G7 的镜像上判不了死刑，值得一试。

**后来的真机把这句「文件齐」修正了一半**：CA 确实进了 Metal（`redwood-gl:` 归零、300 帧 300 次 blit），但插件报
`Metal failed to load pipeline library: Could not open pipeline cache file .../default.pipelinelib/pipelines.Adreno7c+Gen3(...)`——镜像里没有 `pipelines.<GPU名>`，于是 uber shader 的 **specialized variant 得由插件自己按 pipeline 的 label 挑**。这道墙没有消失，只是挪到了上一层，并且是后来「灰块 / 常量色」的一半原因。

出处：`docs/metal-migration-plan.md` §一、§四、§附录；`docs/gpu/04-GLES与Metal差异对照.md` §3.1；缺口清单 §三；`gpu-fix-plan.md` 第十八、二十章。

---

## 3. 文件清单与职责

| 文件 | 行数 | 职责 |
|---|---|---|
| `mesa-air/air_metal.c` | 7,414 行 / 361,005 B | `libredwoodair` 的驱动侧：把 `air_metal.h` 的契约实现成一个 Gallium 后端——`rwa_render_draw()` 回放 draw、`bind_stage()` 绑资源、`texture_render_surface()` 管 render surface、`rwa_finish()` 帧 fence。**全部性能与生命周期改动都在这里**，是主要改动文件 |
| `mesa-air/air_to_nir.c` | 4,086 行 | 一个 AIR 模块 → 一个 `nir_shader`；`:514` 把常量读降成 `nir_load_ubo(binding, offset)` |
| `mesa-air/air_intrinsics.c` | 1,954 行 | `air.*` 内建函数：语料里 125 个声明，归成约 50 个操作、四族；类型一律取自调用点自己的 LLVM 类型，不信任名字后缀 |
| `mesa-air/air_module.c` | 1,950 行 | bitcode 记录 → `struct air_module`（按 LLVM 4/5 起的记录布局，即 `metalfe-31001` 的产物） |
| `mesa-air/air_run.c` | 2,078 行 | 用 Metal shader 画一次并把像素读回来（M1 的另一半，也是 `libredwoodair` 的底子） |
| `mesa-air/air_bitcode.c` | 421 行 | LLVM bitstream 读取层 |
| `mesa-air/air_metallib.c` | 132 行 | MTLB 容器：头 + 带标签的函数表 + 每个函数一个 LLVM 模块 |
| `mesa-air/air_print.c` | 912 行 | `struct air_module` → LLVM 汇编，用途是检验读码器（`llvm-as` 必须接受） |
| `mesa-air/air_layout.c` | 164 行 | 从模块的 datalayout 字符串取尺寸/对齐（GEP 偏移靠它，读不是假设） |
| `mesa-air/air2nir.c` | 625 行 | 命令行前端：`air2nir FILE [FUNCTION]` / `--ll` / `--list` |
| `mesa-air/nir_air.h` | 388 行 | AIR→NIR 的中间结构；`:118` 的 `unsigned size; /* air.buffer_size when given, else 0 */` 是 §7 第二条的源头 |
| `mesa-air/air_metal.h` | 1,313 行 | Mesa 侧与 Metal 侧的**唯一契约**：只谈「AIR 进来、pipeline 出去」，不含 NIR / Gallium / ir3 |
| `mesa-air/meson.build` | 55 行 | 编进 `src/compiler/air`；注意注释写明目录由构建脚本 `cp -r` 过来（§9 的陷阱） |
| `userland/redwoodmetal.m` | 8,233 行 / 337,737 B | `_MTLDevice` 子类与整套 Metal 对象：设备发现、队列、命令缓冲/编码器、buffer/texture/pipeline、`-commit`；CA 的 variant 挑选（`rwm_ca_load()` :663 / `rwm_bitcode_for()` :765）；上屏（`metal_scan_call()` :140 / `metal_scan_register()`）；14 个类上的 `forwardInvocation:` 兜底 |
| `userland/redwooddrawable.m` | 637 行 | CA 的 IOSurface → 驱动 texture：`-newTextureWithDescriptor:iosurface:plane:`（QuartzCore 里 5 个调用点：`allocate_drawable_texture` + Metal 合成器的 4 处） |
| `userland/redwood_drawable.h` | 201 行 | 上述桥的接口，停在 `struct rwa_texture *`；texture 类本身仍在 `redwoodmetal.m` |
| `userland/inject.c` | 1,376 行 | 注入 backboardd：CA 渲染器选择（`camtl=1`）、GLES vtable hook 的条件化、HID 触摸输入 |
| `kernel/MiniIOMobileFramebuffer.cpp` | 3,412 行 | 显示 + 发现链：`MetalPluginName`/`MetalPluginClassName`（:3212）、`metal=N` 分级门控（:3305）、`MiniIOScan()`（:398，op 0/1/2/3）、`fb_scanout` / `fb_split` / DPU 双管 |
| `kernel/MiniIOSurface.cpp` | 2,062 行 | IOSurface 内核对象：surface 生命周期、连续片预留（`MiniIOSurfaceReserveContiguous`）、`scanoutPhysical()`、GPU 引用与延迟销毁 |
| `kernel/RedwoodGPU.cpp` | 1,453 行 | IOKit 用户客户端：`kRedwoodScan = 0x7b` 等请求号、GEM / IOVA / msm ring / fence；`:1435` 把 0x7b 交给 `MiniIOScan()` |
| `patches/` | 26 个脚本 | 23 个 `patch_*.py` 增量补丁（每个都带锚点断言，锚点各命中一次才写文件）+ `switch_render.py`（`metal`/`gles`/`nogles` 三档切 cmdline）+ `clean_usb.py` + `klog_display_diag.py` |

注 1：归档 README 把这一目录写成「26 个 `patch_*.py`」，盘上实际是 26 个 `.py`，其中 `patch_*.py` 23 个（已逐个核对）。
注 2：树里还有本表没列的 `mesa-patches/`（`air-frontend.patch` / `air-ir3.patch` / `air-metal.patch`，Mesa 25.0.7 的接入补丁）、`air_bitcode.h` / `air_module.h` / `air_private.h` 等头文件，以及 `air_metal_test.c`（325,555 B，QEMU 侧的设备行为测试）。

---

## 4. 已实现的能力（对照官方文档的 A/B/C 三块 + milestone 1–7）

官方把这条路拆成 A（着色器编译器）/ B（设备对象）/ C（内核侧）三块，再加 7 个里程碑步骤。

| 文档要求 | 我们的状态 | 证据文件 |
|---|---|---|
| **A 着色器编译器**：AIR 位码 → NIR → ir3，`src/compiler/air`，入口 `air_to_nir()` | **已有且比文档新**。文档写作时缺的那批内建（`air.discard_fragment`、`air.pack`、`fast_acos`、mip 查询、sample position、simd 组）已在 `air_intrinsics.c` 里补齐；ir3 由 freedreno 原样编译 | `mesa-air/air_to_nir.c` 4,086 行、`air_intrinsics.c` 1,954 行、`air_bitcode.c` 421 行、`air_metallib.c` 132 行、`air_metal.c` 7,414 行 |
| **B 设备对象**：`_MTLDevice` 子类 + MTLDevice/MTLDeviceSPI，队列/缓冲/纹理/管线/编码器 | **已越过 step 1–6**。设备、GEM buffer、IOSurface 纹理、compute/render pipeline、command buffer + encoder、argument buffer、depth/stencil、sampler 都有 | `userland/redwoodmetal.m` 8,233 行、`redwooddrawable.m` 637 行、`redwood_drawable.h` 201 行 |
| **C 内核侧**：为 Metal 客户端提交工作、内存与 fence | **已接上**。复用 `RedwoodGPU` 用户客户端（MSM GEM / IOVA / submit），commit 后有真 GPU fence，`waitUntilCompleted` 是真等 | `kernel/RedwoodGPU.cpp` 1,453 行、`kernel/MiniIOSurface.cpp` 2,062 行、`kernel/MiniIOMobileFramebuffer.cpp` 3,412 行 |
| **step 1 设备存在** | ✅ `metal=N` 让 `IOAcceleratorES` 报出两个属性，bundle 被 `/System/Library/Extensions` 找到，`MTLCreateSystemDefaultDevice()` 返回我们的对象 | `MiniIOMobileFramebuffer.cpp:3212`、`:3305`；`redwoodmetal.m` 文件头（`MTLAddDevice` 只要四个方法） |
| **step 2 摸清 Metal 先问什么**（属性 / family / queue / buffer） | ✅ `-featureProfile`、`-maxBufferLength`、`-supportsVertexAmplificationCount:` 答上，其余由 `_MTLDevice` 自填（64 字段 limits 表 + 42 个 feature 查询） | `redwoodmetal.m` 文件头注释 |
| **step 3 GPU 内存上的 buffer / texture**（IOSurface-backed） | ✅ 内核 GEM 出的内存 + CA 的 IOSurface 直接当 texture | `redwooddrawable.m`、`redwood_drawable.h`、`MiniIOSurface.cpp` |
| **step 4 库 + compute pipeline** | ✅ `.metallib` 读得进、函数拿得到、compute pipeline 建得出来；后期连「按 label 挑 specialized variant」也自己做了 | `air_metallib.c`、`air_metal.c`、`redwoodmetal.m` 的 `rwm_ca_load()` / `rwm_bitcode_for()` |
| **step 5 队列 / 命令缓冲 / compute encoder / commit + fence** | ✅ commit 进内核单 msm ring，fence 真等 | `redwoodmetal.m`（`-commit`、`waitUntilCompleted`）、`RedwoodGPU.cpp` |
| **step 6 render pipeline + render command encoder** | ✅ **真机成立**：CA 切到 Metal（`redwood-gl:` 归零），`metal scan: 300 frames handed over, 300 of them blitted` | `redwoodmetal.m`、`air_metal.c` 的 `rwa_render_draw()` |
| **step 7 present：drawable 上屏且不丢帧** | ⚠️ **只达成一半**。上屏在 11-05 23:04 打通（`fb_scanout: 300: ... nothing copied`）；但 step 7 要的 presented / dropped 计数**始终没有**（见 §5 P1-6） | `redwoodmetal.m` 的 `metal_scan_register()`；`patch_scan_register.py` |

一句话读法：**A/B/C 三块都不缺，缺的是「最后一公里」的配套件**——分级门控、blit 语义、fence/event、present 计数。这四件里我们只补上了第一件和第二件的一半，路线就卡在画面上了。

出处：缺口清单 §一、§二、§五；`docs/metal-plan-site.txt` 的「The order」表（7 步定义）；`gpu-fix-plan.md` 第九、十三、十七章。

---

## 5. 缺的东西（P0/P1/P2）

排序照 `Metal-对照文档-缺口清单.md`。「会让什么挂掉」这一列是给没读过源码的人看的：不是「不规范」，而是**具体哪一步会崩或者画不出来**。

### P0 —— 挡「CoreAnimation 走 Metal」

| # | 缺口 | 文档要求 / 原记录 | 会让什么挂掉 | 归档时状态 |
|---|---|---|---|---|
| P0-1 | **Blit 命令编码器** | 缺口清单写作时 `grep -c Blit redwoodmetal.m` = 0；CA 的上传、拷贝、清屏全走 blit | **一帧都画不出来**。实测：`copyFromTexture:...toTexture:` 没实现 → `unrecognized selector` → `NSInvalidArgumentException` → SIGABRT → backboardd 连崩 34 次，进不了系统 | **已补，但是补丁式**：`patch_blit_tex2tex.py` 补 texture→texture，`patch_blit_complete.py` 一次补齐 iOS 16.5 `MTLBlitCommandEncoder.h` 剩余 15 个方法（mipmap / fence / optimize / indirect 按共享内存语义做空实现） |
| P0-2 | **MTLFence / MTLEvent 是空壳** | `updateFence:afterStages:` / `waitForFence:beforeStages:` 直接 `(void)` 返回，`MTLEvent` 完全不存在 | 跨 command buffer 谁先谁后**没人保证**。两个 pass 读写同一张表面时，可能读到画了一半的图，或读到上一帧；这类「偶尔花、偶尔不花」最难查 | **未实体化**，一直靠「顺序提交」糊过去。这是后来所有花屏/闪类怀疑的底板，但从未被单独证实为某次故障的原因 |
| P0-3 | **多采样 resolve 未实现** | 代码自己写明（`redwoodmetal.m` 原 2246-2250、4229 行）：`resolveTexture` 只记录不解析，所以 `supportsSampleCount` 只能回 NO | CA 一旦要 MSAA 就会退回；退回的那条路没人测过，等于把画面交给未验证分支 | **未做** |
| P0-4 | **没有分级门控** | 文档要求 `metal=1` 只给测试工具、`metal=2` 除窗口服务器、`metal=3` 给所有人；我们原先把 `metal` 当布尔 | **能进系统的机器被重启到进不去**。属性一写进 registry 就全局可见，内核门控只拦「谁有权设置」，拦不住「谁有权读取」。文档原话：a half-made device does not degrade, it aborts —— SpringBoard 的 MPS 拿到半成品设备 → 断言 → launchd 循环重启 | **已补**：内核 `patch_metalgate.py` 做 `metal=1/2/3` 分级（`:3305` 打 `is not on the list for metal=N: nothing set`），用户态在 `-initWithAcceleratorPort:` 里按 `getprogname()` 再放行一次 |
| P0-5 | **`supportsFeatureSet:` 缺失** | 文档在「CoreImage's limits」里点名要它；其余 limits 我们有（`dedicatedMemorySize` / `sharedMemorySize` / `isLowPower` / `isRemovable` / `isHeadless`） | 先问能力的客户端（CoreImage 一类）拿不到明确答案，只能走未实现路径拿 0/NO，于是它自己决定降级还是抛异常 | **未单独实现**：靠 14 个类的 `forwardInvocation:` 兜底返回 nil/0（即一律 NO）。官方实现的选择是「答 NO，让基类去读 Apple 的表」 |

### P1 —— 影响定位与正确性

| # | 缺口 | 文档要求 / 原记录 | 会让什么挂掉 | 归档时状态 |
|---|---|---|---|---|
| P1-6 | **presented / dropped 帧计数没有** | 内核只有 vsync 时间与计数（`MiniIOMobileFramebuffer.cpp:1249`），没有「这帧交出去了 / 被丢了」的账；文档说这是第一件要加的东西 | **故障无法归因**。帧没上屏时，分不清是「没交」「交了被内核拒」「交了但 DPU 读了旧帧」——11-05 22:27 那次就是靠翻 `nothing copied` 的有无才定位到交接层，纯属运气 | **仍未做**；用户态只有 `metal scan: 300 frames handed over, M of them blitted` 这类自报计数，不是内核的 present 账 |
| P1-7 | **库对象不由我们实现** | `newLibraryWithURL:` / `newLibraryWithData:` / `newDefaultLibrary` 都是 0 处，靠 Metal.framework 自己解析 `.metallib` | 读不了库时**错误不可解释**；更要紧的是挑不了 specialized variant —— 画面直接变成灰块/常量色（见 §7 与 §10） | **设备类仍未实现这三个入口**（原记录未明确后续是否补）；但 CA 这条路改成**插件自己读库**：`rwm_ca_load()` 读 QuartzCore 的 `functions` + `pipelines.desc`，`rwm_bitcode_for()` 按 pipeline label 换上正确 variant |
| P1-8 | **heap 名存实亡** | 有 `newHeapWithDescriptor:` 方法，但没有真正的 heap 分配器 | 用 heap 的客户端一律退化成 nil，它拿不到内存就只能不画 | **未做** |

### P2 —— AIR 前端边界（文档 §3.2 的「仍未实现」清单）

这一档**不挡整屏**，坏的是某个图层 / 某个滤镜 / 某个 App，所以排在最后。

| # | 缺口 | 会让什么挂掉 | 归档时状态 |
|---|---|---|---|
| P2-9 | 反三角 / 双曲：`fast_asin` / `fast_acos` / `fast_tan`、`sinh` / `cosh` / `tanh`、`sincos` | 用到这些函数的 shader 编不过或算错 → 该图层错 | 部分：`fast_acos` 已补，其余按语料复核未完成 |
| P2-10 | 整数族：`hadd` / `rhadd` / `mad_hi` / `mad_sat` / `any_msb` / `all_msb` | 同一 shader 里整数运算结果偏 → 索引/坐标错，画面局部错位 | 未完成 |
| P2-11 | `gamma_*`、`assert` | 颜色空间转换和调试断言缺失；前者颜色偏，后者该报错时不报 | 未完成 |
| P2-12 | `constexpr sampler` 的 64 位状态字未解码 | 只影响 AIR 内联采样器（`nir_air.h` 里就写着「The word's layout is not decoded yet」），不影响 Metal API 传来的 sampler 描述符 → 采样参数取默认值 | 未完成 |
| P2-13 | `f16` 返回路径：`air_run` 只有 32 位回读 | 半精度返回值的 shader 读回结果错（只影响 `air_run` 的验证路径，不影响 `libredwoodair` 主路径） | 未完成 |
| P2-14 | `air.visible`（135 个 CoreImage 缝合 kernel，全在 `portrait_filters.metallib`）没有入口点，需在管线期链接 | CoreImage 的滤镜跑不了 → 相机取景/滤镜类功能黑或纯色 | 未做 |

---

## 6. 性能账

| 时间 | 版本 sha | 做了什么 | 实测结果 |
|---|---|---|---|
| 11-05 18:06 | — | 决定放弃 GLES，全面转 Metal | — |
| 11-05 19:00 | `007ace02` | GLES 安全版（**当前回归的基线**） | 进界面，帧间隔中位 31.7 ms（约 31 fps），0 panic |
| 11-05 18–24 | `be297011` 等 | metal1/3/safe：CA 发现链、用户态门控、fence 后注册、drawable→scan blit | 画面仍由 GLES 渲染，Metal 只被"看见" |
| 11-05 深夜 | — | scan 注册修复（`op=1` 注册一次 + `op=2` 标 fresh） | 首次出现 `fb_scanout: 300 ... nothing copied`，帧真正上屏 |
| 11-06 早 | `0a97ea01` | 延迟销毁 surface（修 use-after-free） | **0 崩溃**，但仍 0.5 fps |
| 11-06 10:46 | `c57d583e` | batch 化：surface 按 texture 常驻，draw 结尾不再解绑 | 色块依旧，滑动桌面多次软重启 |
| 11-06 11:15 | `2e9f6733` | 纯仪表化：`rwa_render_draw` 切四段（surface/fb/bind/draw） | 定位到 `bind` 占 273/275 ms |
| 11-06 11:26 | `009e0473` | `bind` 再切七段（vp/state/shader/vbuf/texF/texV/clear） | `texF 176 + texV 96 = 271.9 ms`，其余五段合计 < 1 ms |
| 11-06 11:38 | `c6cb54a2` | **修复常量缓冲整块上传** | **275 ms → 70 ms，约 10 fps，0 崩溃** |
| 11-06 11:58 | `883e82c8` | `cb_extents()` 从 NIR 取真实读取窗口 + 顶点转储 | **未上机验证**（归档时盘上就是这个版本） |

**怎么读这张表**：它讲的不是「Metal 慢」，而是「一个参数退化能把 3 ms 的活干成 273 ms」。从 `be297011` 到 `c6cb54a2` 帧率涨了 4 倍，硬件一行没换、shader 一行没改，改的只是「每次绑定到底 memcpy 多少字节」；而真正把帧率按在地上的 0.5 fps 阶段，**GPU 整场只花了 167 ms（编码 66 + flush 101）**——时间全在 CPU 的 `-commit` 循环里。

补充：payload 五个文件的 sha256 前缀是 `883e82c83cacd75a` / `c6cb54a225d21f1d` / `009e047312526efb` / `2e9f6733b63b8d05` / `c57d583e174b3237`，每个 30,702,080 B；`007ace02` 的 GLES 基线是 29,460,368 B。

出处：归档 `README.md` §2 与 §7（本表逐行照搬，未改数字）；`gpu-fix-plan.md` 第二十六、二十八、三十二章。

---

## 7. 三个有数据闭环的修复

三个都满足「有症状、点到根因、修完有实测数字」才算闭环；其余改动（render pass 的 load action、供帧源优先级、scan 注册时机等）都经历过「改完上机没区别」，不列在这里。

### ① 每 draw 一个 render pass（色块与卡顿的共同底层）

- **症状**：一帧里的 draw 一个都留不下，只剩最后一个的形状 + 清屏色；整帧 2,740,500 像素只有 **2 个不同值**（`0000ffff` / `0000ff00`），且正好 50/50。帧间隔几乎全是 **500 ms 的整数倍**（0.499 / 1.005 / 2.010 / 3.015 / 4.907 s），20 帧 / 40 秒 = **0.5 fps**。
- **根因**：`rwa_render_draw()` 每个 draw 开头 `pipe->create_surface(...)` 造**新指针**的 surface 再 `set_framebuffer_state()`，结尾又 `set_framebuffer_state(pipe, {0})` 解绑。Gallium 的 batch 以 framebuffer state 为键，而 `util_framebuffer_state_equal` 是**按指针**比较 surface 的 → 每 draw 一个独立 render pass；每个 pass 整屏 tile store 11 MB（1125×2436×4），且下一个 pass 的 load **不接**上一个 pass 的内容，于是除最后一个 draw 全部丢弃。
- **修法**（`c57d583e`，只改 `air_metal.c`）：一个 texture 一个常驻 render surface（`texture_render_surface()`，首次使用创建、随 texture 销毁）；draw 结尾不再解绑、不再销毁；设备级记录已绑定 fb，`rwa_texture_destroy()` 先摘绑定再销毁；删掉延迟销毁队列（不再需要）。原则一句话：**一个 Metal render pass = 一个 Gallium batch，commit 时只 flush 一次。**
- **实测**：色块没修好（每次都还是同一片），软重启也还在；但把 2,802.6 / 274.0 / 2,634.5 ms 的 `replay` 切开之后，拿到决定性事实——128 次提交只编码了 67 ms 命令、刷了 166 ms 缓存，`gpu wait` 只有 4–34 ms，**时间 100% 在 CPU 的 `-commit` 循环里**。同时「500 ms 超时」的猜测被这版数据推翻（帧时间是 275/381/979/2210/2634 ms，不是 500 的倍数）。没有这一步，下一刀无从下手。

### ② 常量缓冲整块上传：275 → 70 ms

- **症状**：`bind` 段占 273/275 ms（97%）；再切七段后 `texF 176.1 + texV 95.8 = 271.9 ms`，其余五段合计 < 1 ms。同一版里 128×64 的字形图集 draw 也一样贵（33.34 / 39.75 ms），**与像素量无关**。
- **根因**（三个环节串成一条）：
  1. `nir_air.h:118`：`unsigned size; /* air.buffer_size when given, else 0 */` —— CA 的 specialized variant 大多不带这个 metadata，于是 `r->size == 0`；
  2. `bind_stage()` 的 `user_buffer` 分支原先写 `want = r->size ? r->size : left`，size=0 时退回**整个 CA uniform buffer 的剩余字节（MB 级）**；
  3. `freedreno_state.c:111` 的 `upload_user_buffer()` 用 `u_upload_data(..., cb->buffer_size, ...)`，由 `fd_set_constant_buffer`（同文件 :145）**每次绑定都调用** → 每个 draw、每个 stage 都把整块 buffer memcpy 一遍。
- **修法**：`want` 钳到 `MIN2(left, 65536)`（`c6cb54a2`）。64 KiB 对 Metal 的常量块绰绰有余（`-set*Bytes:length:` 上限本来 4 KiB，更大的块必然来自对齐的 MTLBuffer，走另一条不 memcpy 的分支）；有 `air.buffer_size` 的 shader 行为一字不变。后续 `cb_extents()`（`883e82c8`）改为从 NIR 的 `load_ubo` 偏移算出每个 stage 真正读到的最高字节，取值顺序变成 `air.buffer_size` → `cb_extents` → 64 KiB（offset 是算出来的）→ 4 KiB（这个 stage 根本不读它）。
- **实测**：275 → 70 ms（约 ×4），帧 360→440 之间 8.4 秒 80 帧 = **9.5 fps**，0 崩溃。上传速率是硬上限约 10 MB/s：两版一比就现形——`009e0473` 601.1 ms / 6153 KB = 9.8 MB/s，`c6cb54a2` 67.2 ms / 704 KB = 10.5 MB/s。**成本严格等于字节数，所以这条路只能减字节，不能靠优化 memcpy 本身。**`cb_extents` 那版预期再降到 5–15 ms，未上机。

### ③ 延迟销毁：修掉 use-after-free

- **症状**：去掉 per-draw 等待后，`flushing` 从 2.04 秒降到 **4 µs**（性能修复成功），但系统起不来：backboardd 连续崩溃 20 次（signal 11 ×18 / signal 6 ×1），首次崩溃前是 `malloc: Incorrect checksum for freed object ... Corrupt value: 0x80000000ffffffff`。
- **根因**：`rwa_render_draw()`（归档记录为 `air_metal.c:7028-7046`，现树该函数在 6,742 行）每次调用结尾做 `set_framebuffer_state({0})` + `surface_destroy()`。原来安全，是因为同一函数结尾的 `finish_or_say_why(..., "draw", ...)` 会 `flush + fence_finish`，GPU 已经画完才释放。把那个等待去掉之后，GPU 命令还在流水线里、CPU 已经把 surface 释放，freedreno 的 batch 仍持有指向它的引用 → 释放后写入 → 堆损坏。**「去掉 per-draw 等待」和「每 draw 销毁 surface」必须一起改，只改前者必然崩。**
- **修法**（`patch_air_deferred.py`，只改 `air_metal.c`，`0a97ea01`）：不恢复 per-draw 等待，而是把 surface 生命周期延到帧末——可增长的 `rwa_pending_surfaces[]` + `rwa_surface_defer()` / `rwa_surfaces_release()`；`rwa_finish()` 先 `finish_or_say_why(device, false, "work", ...)`（flush + 帧 fence 完成），**再**统一销毁；创建 surface 失败的即时销毁保持不变（那些 surface 从未被 GPU 引用）。
- **实测**：0 panic / 0 signal 11 / 0 signal 6 / 0 `Incorrect checksum`；`mi8gpu: cost: 64 submissions: 36343 us in the ring code, 4 us flushing 0 KB in 64 calls` —— µs 级 flush 保住了。帧率仍是 0.5 fps，但那已经是下一层（①）的问题，不是这次修复的失败。

出处：`gpu-fix-plan.md` 第二十六、二十八、二十九、三十一、三十二章与第二十七章；源码注释 `air_metal.c` 的 `bind_stage()` 分支（现树 3,830–3,870 行，其中记录了两版实测速率）与 `texture_render_surface()` 的头部注释。

---

## 8. 归档时仍未解决

### 8.1 半个三角形（**至今未解，唯一未验证的假设还挂在探针里**）

画面是「一个全屏四边形只画出了两个三角形中的一个」：24×48 字符缩略图里，边界是一条**从左上角到右下角的直线**，census 稳定为 `1370250 / 2740500` —— 正好一半，只有 2 个颜色值（`0000ffff` 背景 / `0000ff00` 画出来的东西）。

排除过程（每一步都留下了读数）：

| 假设 | 怎么排掉的 | 读数 |
|---|---|---|
| 索引数据错（quad 变成退化三角形） | `PROF geom` 打出索引序列 | `6 indices of 2 bytes: 0 1 2 2 3 0 \| off 432 min 0 max 3 bias 0 generated 0 streams 2 used 2` —— 干净的四边形，没有 base_vertex，不是生成顶点 |
| 背面剔除把一半剔掉 | 查默认光栅化状态 | `cull_face = PIPE_FACE_NONE`（`air_metal.c` 建默认光栅化状态处；归档记录为 `:6407`，现树因后续插桩移到 6,552 行），不做背面剔除 |
| stride 错位（行跨度算错） | 看形状 | stride 错会是**剪切**：整行整行平移、行内填充数不随行号单调增长；而实测是一条精确的对角线，且正好一半，不是剪切 |
| tile 残留（`MTLLoadActionDontCare` 没清屏，未绘制区域保留上一个 pass 的 tile 内容） | 改成 DontCare 也清屏后上机 | **没有区别**；日志里主屏 pass 多为 `Load` / `Clear`，DontCare 只占少数 → 该假设证伪 |
| 清屏覆盖（每 draw 都清） | 已单独修过（`aa4883ce` 的 clear-once） | 清屏不再是主因，色块依然是「半个三角形」 |

**唯一合理的解释**：消失那个三角形的三个顶点里，有一个是坏的（NaN / w≤0 / 与另一个角重合），那个三角形退化成零面积，另一个仍然完好。`883e82c8` 已经加了 `PROF elem` / `PROF strm` / `PROF v0..v3` 探针（按 `vstate.stream_mask` 遍历，因为 `draw->vertex_streams[0].buffer` 是 NULL），**但这一版没有上机**，所以四个角的数据从来没拿到。判定表已经写好：`v1` 与 `v0` 或 `v2` 数值相同 → 顶点 fetch 落错位置；`v1` 有 NaN 或 w≤0 → 那个角被裁；四个角都正常且互不相同 → 转查 `draw_vbo` 的 `start / count / index_bias` 与 a6xx 的 `max_indices` 钳制。

### 8.2 `handoff 32 ms` 是纯调试开销

`metalscan=1` 分支每帧 `[self waitUntilCompleted]` + 把整屏 11 MB `texture_read` 到 scratch 再 `texture_write` 到扫描面（read 14 / write 17 ms），另外三个候选各读一行的探针也每帧都在跑。画面修好后 `metalscan=0` 可以直接拿回这 32 ms。归档时它仍在，因为它同时是排障的眼睛。

### 8.3 Metal App 仍然无法用 GPU

这是当初转 Metal 的**核心理由**（§2），到归档也没有达成：跑通的是 CA 的合成器，不是一个通用 Metal 程序的执行环境。官方文档对「什么没被证明」的表述仍然适用——只有系统自己的 window server 走通，通用 Metal 程序和游戏不算。

### 8.4 还有一条没验证的「预期」

`883e82c8` 的 `cb_extents()`（把常量上传从 64 KiB 降到真实窗口，预期 5–15 ms）与顶点探针在同一个 payload 里，一起没上机。所以「10 fps 是不是这条路的极限」这个问题**归档时还答不了**：已知 70 ms 里还有 67.2 ms 的 `cbuf`，按 10 MB/s 的硬上限推算应该能再掉一个数量级。

---

## 9. 如果以后要捡回这条路线

按顺序做，前两步是纯验证，不动代码：

1. **上机验证最后一版**。把 `payload/883e82c8.bin` 写到 U 盘，看日志里的 `PROF elem` / `PROF strm` / `PROF v0..v3`：四个角里有没有一个 NaN、或与另一个角重合。**这是半个三角形唯一的未验证假设**，也是整条路线复工成本最低的一刀。
2. **同时看 `PROF stage: cbuf` 与 `replay`**：若 `replay` 掉到 5–15 ms、`cbuf` < 3 ms，说明 `cb_extents` 成立，性能天花板比归档时的 10 fps 高得多；若 `ext 4294967295`（offset 是算出来的），`want` 会退回 64 KiB，那就只是没崩、没变快。
3. **恢复构建环境**（两个目录，别搞混）：
   ```
   gpu/metal-air/mesa-air/   → WSL /root/dipper-xnu/work/hackios/tools/mesa/air/
   gpu/metal-air/userland/   → 同一棵树的 userland/src/
   ```
4. **重编 Mesa 侧**：`cd /root/dipper-xnu/work/hackios && AIR=1 bash tools/mk-mesa.sh`。
5. **重编用户态**：`xnu-clang ... -dynamiclib -o obj/libredwoodmetal.dylib src/redwoodmetal.m src/redwooddrawable.m`（完整命令见 `gpu-fix-plan.md` 第三十二章）。
6. **打包**：`mkapfs.py -z --plain fw -o /root/sda-boot/root-dbuf.apfs redwood=/root/sda-boot/rootx`，再用 `tools/patch_payload_ramdisk.py` 把 ramdisk 换进 payload。

**恢复构建环境的注意事项**

- **`cp -r` 陷阱（最容易白干一天）**：只有 `mk-mesa.sh` 才做 `tools/mesa/air` → `mesa-25.0.7/src/compiler/air` 的 `cp -r`。改完 `mesa-air/*.c` 直接 `ninja libredwoodair.dylib`，编的是 `mesa-25.0.7` 里那份**旧副本**，产物 sha 不变、日志里也看不出问题。必须先跑 `AIR=1 bash tools/mk-mesa.sh`，并且用 ninja 的输出确认真的重编了 `air_metal.c.o` 并重链了 `libredwoodair.dylib`（记录里每次修复都核对了这条）。
- **补丁要用归档里那一套锚点脚本**：`patches/patch_*.py` 是增量补丁，每个都带锚点断言，七个锚点各命中一次才写文件。锚点不命中 = 你对着的是别的版本，**不要手工改过去**，先核对源码版本。
- **回 GLES 不需要这个目录**：GLES 基线一直在，`007ace02`（29,460,368 B）是 11-05 19:00 真机验证过的版本，改名成 `payload.bin` 即可；ramdisk 里本来就有 `libredwoodmetal.dylib` 与 `RedwoodMetal.bundle`，回 GLES 是**改一个 cmdline token**（`switch_render.py` 的 `metal` / `gles` / `nogles` 三档），不是删组件。
- **编译前置**：用户态要用 `xnu-clang`，先 `source $SRC/xnu-env.sh`，并确认 `$THEOS` 指向 `/root/dipper-xnu/local/theos`（不是 `$HOME/theos`），否则报 `CoreFoundation/CoreFoundation.h file not found`。见 `docs/踩坑记录/01-工具链与构建.md` 的 K-02 / K-03。
- **回退材料有两套**：源码级（本目录，含 `air_metal.c` 各阶段 `.before-deferred` / `.before-perf` / `.before-prof` 备份）+ 二进制级（`二进制/lib/` 里三个库本体：`libredwoodair.dylib 9a218c85` / `libredwoodmetal.dylib 9e16daaf` / `RedwoodMetal b2e96bf0`）。真要复现某一版行为，先试二进制那一套，比重编快得多。

出处：归档 `README.md` §5、§6；`gpu-fix-plan.md` 第三十二章 32.5 判定表；`tools/mk-mesa.sh` 的 `cp -r` 行为在 `mesa-air/meson.build` 头注释里也写了一遍。

---

## 10. 踩坑速查（这条路线专属）

| 症状 | 根因 | 出处 |
|---|---|---|
| `metal_props on` 之后系统反复软重启，`SpringBoard` 的 MPS 断言，launchd 刷 `service has crashed N times in a row` | 属性写进 registry 后**全局可见**，内核门控只拦「设置者」不拦「读取者」；半成品设备不会降级，它直接 abort | 缺口清单 P0-4；`gpu-fix-plan.md` 第九章 |
| 进不了系统，backboardd 连崩 34 次，最后一条是 `unrecognized selector` → `NSInvalidArgumentException` → SIGABRT | CA 的 Metal 合成器要调 `copyFromTexture:...toTexture:`，插件没实现。私有类上协议不列出的 selector 有 343 个，其中 72 个会被本镜像直接发送且不经能力探测 | `metal-migration-plan.md` 「Metal 主路径首次真机与 blit 缺口」；`patch_blit_tex2tex.py`、`patch_metal_fallback.py` |
| 每修一个 selector 就崩一次，一次开机只前进一个方法 | 同上：逐个试错。止法是一次补齐整张头文件 + 给 14 个 `RedwoodMetal*` 类加 `methodSignatureForSelector:` / `forwardInvocation:` 兜底（未实现的打一行名字、返回 nil/0，不再 SIGABRT） | `patch_blit_complete.py`（一次补 15 个方法）、`patch_metal_fallback.py` |
| 照官方文档认定「16.5 缺 `default.metallib`，CA 只能留 GLES」 | 那是**他们的镜像**；我们这台 `QuartzCore.framework/default.metallib` 1,014,208 B 在，`AppleMetalGLRenderer.bundle/default.metallib` 1,111,748 B 也在。结论不能跨镜像搬 | 缺口清单 §三；`metal-plan-site.txt`「What UniXNU's AdrenoMetal showed」 |
| 画面是灰块 / 整屏常量色 | CA 的 uber shader 只有 specialized variant（`default.pipelinelib/functions` 里 451 个），不按 pipeline label 挑就是未特化 uber shader 的常量输出 | 官方 `reference/metal`：「The plug-in picks the variant by the pipeline's label」；`patch_ca_variant_fix.py`（`rwm_bitcode_for()`） |
| `Metal failed to load pipeline library: Could not open pipeline cache file .../pipelines.Adreno7c+Gen3(...)`，但进程没崩 | 镜像里没有 `pipelines.<设备名>`，Metal 返回带 NSError 的 nil，QuartzCore 打一行日志后继续（`cbnz` 而非 assert）。**不崩 ≠ 画面对** | `metal-migration-plan.md` 19:53 节；`redwoodmetal.m` 的 `targetDeviceInfo` 注释 |
| 整帧只有 2 个色值、且正好 50/50，只剩最后一个 draw 的形状 | 每 draw 一个 render pass：surface 指针每次新建 + 结尾 `set_framebuffer_state({0})` 解绑，Gallium batch 以 framebuffer state（按指针比较）为键 | §7 ①；`gpu-fix-plan.md` 第二十八章 |
| 一个 `bind` 段吃掉 273/275 ms，跨帧还是同几个离散值（19.7 / 29.3 / 45.4 / 48.8 / 53.8 ms） | `r->size == 0`（CA 的 specialized variant 没带 `air.buffer_size`）→ 退回整块 remaining bytes；`fd_set_constant_buffer` 每次绑定都 `u_upload_data` memcpy 一遍 | `nir_air.h:118`；`gpu-fix-plan.md` 第三十一章；§7 ② |
| `malloc: Incorrect checksum for freed object ... Corrupt value 0x80000000ffffffff`，signal 11 连崩 18 次 | 去掉 per-draw flush+fence 之后仍每 draw `surface_destroy`，GPU 还在写这块内存。**两个改动必须一起做** | `gpu-fix-plan.md` 第二十七章；`patch_air_deferred.py` |
| 日志说 `300 frames handed over, 300 of them blitted`，但用户看不到新画面 | `metal_scan_call` 的返回值被 `(void)` 丢掉，且**每帧重复 `op=1` 注册**——`op=1` 会替换 `gScan` 并清 `gScanFresh`，正好和内核 swap 检查抢时机 | `metal-migration-plan.md` 22:27 节；`patch_scan_register.py` |
| `call op 0 -> REFUSED`，scan 表面建不出来 | `MiniIOScan()` 一进门就判 `gScanOn`（tunable `fb_scan`）与 `gDamageLock`，为 0 直接 `return 1`；`op=1` 还要求 4 字节元素 / 单平面 / 尺寸等于面板 / 能给出连续物理片 / 同一个 task | `MiniIOMobileFramebuffer.cpp:398-471` |
| 只采开机前 3 帧，于是得出「GPU 没把结果画进 colour 0」，连改三轮 shader 全打空 | 开机最初 3 帧是 CA 初始化期，本来就全 0；第 4 帧起 colour 0 整行都有真实像素（`0500ffff` 这种）。采样窗口本身就是 bug | `metal-migration-plan.md` 22:27 节（自我更正）；census 从此改成每 40 帧一次 |
| `PROF geom` 印出 `0 48768 0 0 0 0`，据此判定「索引数据错」 | 探针自己的 bug：`__ix` 已含 `index_buffer_offset`，打印时又加了一次 `index_start`，等于偏移两次，读到的是索引后面的 half-float | `gpu-fix-plan.md` 第三十一章 31.4 |
| `PROF v0:` 一行空白，以为顶点探针坏了 | 被 fetch 的流是 `vstate.stream_mask` 里置位的那些，`draw->vertex_streams[0].buffer` 是 NULL，索引不一定从 0 开始 | `gpu-fix-plan.md` 第三十二章 32.4 |
| 编译期连报错 / 构建期白干 | 四条一起记：① prof 计时块必须放在 `#include "air_metal.h"` **之后**，放前面报一串 implicit declaration；② 这棵树的 `nir_intrinsic_instr` **没有** `num_srcs`、**没有** `dest`，要写 `i->def.bit_size`，源直接 `i->src[0]/i->src[1]`；③ `build_metal.sh` 是 CRLF，`bash /mnt/c/...` 会 `$'\r'` 报错，改用 `wsl -d Hackios -- bash -lc "..."` 内联；④ `wsl -lc "..."` 里 `$VAR` 会被 shell 吞掉，一律写字面路径 | 归档 `README.md` §6；`gpu-fix-plan.md` 32.3 |

**另外两条不成表但同样贵**：

- **改了 `tools/mesa/air/*.c` 而 `ninja` 产物不变**：`cp -r` 只在 `mk-mesa.sh` 里做，直接 ninja 编的是 `mesa-25.0.7/src/compiler/air` 的旧副本。见 §9。
- **cmdline 装不下**：沙箱上限 332 B。metal1 那次靠删 `glcensus=1` 从 316 B 腾到 329 B；后来加 `camtl=1 metalscan=1` 又要在同一条线上取舍，`ca_metallib=` 这类长参数因此被刻意避开（改成插件自己找库）。

---

**资料与出处**：本文所有 sha、行数、毫秒数出自归档 `H:/xxnnuu/归档_metalapi/`（`README.md`、`文档/gpu-fix-plan.md`、`文档/metal-migration-plan.md`、`文档/site/reference_metal*.txt`）与 `H:/xxnnuu/docs/gles-baseline-2026-11-04/Metal-对照文档-缺口清单.md`；源码行号按 `gpu/metal-air/` 现树核对过，与归档时记录不一致的（`air_metal.c:6407` / `:7028-7046`）已同时给出两个位置。原记录未写清的地方标「（原记录未明确）」。
