# 路线 B：metal2vulkan（Metal → Vulkan → Turnip）

> 状态：**最新，仍在推进**。2026-11-12 20:15 首次做到「CA 真的跑在 Metal 上」：3360 帧、2826 个 CA 命令缓冲、0 崩溃。
> 但稳态 **10 fps 节拍**、每帧合成 18.2 ms。这是「最新代码里用了 Metal API 但性能不好」所指的那条路线。
> 源码位置：`gpu/metal-m2v/`

---

## 1. 链路

```
CA::WindowServer::（选 Metal 渲染器）
  → RedwoodMetal.bundle / judyln_metal_ca.mm        309 行，只做"发现 shim"，什么都不实现
  → AdrenoMetal 前端（NativeBridgeMetalFrontend.mm） 4,939 行，动态造 _MTLDevice 子类
  → m2v 运行时（metal2vulkan，Rust）                libadreno_metal_bridge.a
  → Vulkan                                          Turnip，libvulkan_freedreno.dylib
  → libdrm 替身 + xf86drm-hakios.h                  drmIoctl → IOConnectCallStructMethod（syncobj / userptr）
  → RedwoodGPU（MSM ioctls）                        MSM_PARAM_VA_START/VA_SIZE、userptr
  → redwood_adreno.c                                同一份 a630 驱动
```

**关键点：这条路一个 Adreno 寄存器都没碰。** 它把 Metal 命令翻译成 Vulkan，交给一个已经成熟的 Vulkan 驱动。这正是它比路线 A 便宜的地方 —— CA 侧插件只有 309 行。

## 2. 为什么不用官方那份 `HakiosMetalCA.m`

`judyln_metal_ca.mm` 的文件头把原因写死了：

> 那个 8,656 行的文件硬依赖 130 个 `judyln_metal_*` 符号，来自一个直发 PM4 的后端，而那个后端的仓库（`vcvkk/darwin-redwood`）已经不在了，且没有任何 `#ifdef`，所以**它链接不了**。

所以路线 B 换成了「依赖 m2v 运行时」这个已经在本机验证过的选择（`m2v_test PASS`，第一百章）。

## 3. 文件清单与职责

| 文件 | 行数 | 职责 |
|---|---|---|
| `src/judyln_metal_ca.mm` | 309 | **CA 插件本体**：`-initWithAcceleratorPort:` 一个方法，把 m2v 设备交回去 |
| `src/judyln_metal.m` | 8,656 | vcvkk 那份直发 PM4 的插件（`HakiosMetalCA.m` 的等价物）。**B 不链接它**，但没有它就读不到 Metal 契约的实测清单（见 §5） |
| `src/m2v_test.m` | 249 | 五用例探针（blit / clear …），第一百章 `PASS` |
| `src/m2v_ca_probe.mm` | — | CA 侧协议探针 |
| `src/vk_probe.c` | 218 | 零提交探针：只问 Turnip「这颗 a630 你认不认」 |
| `src/vk_submit.c` | 444 | 提交探针（清屏 + 读回） |
| `src/Info.plist` | — | bundle 描述（`MetalPluginName` / `MetalPluginClassName` 的来源端） |
| `patches/turnip-darwin.patch`、`turnip-darwin-redwood.patch` | — | Turnip 的 darwin 移植与 redwood 适配 |
| `patches/xf86drm-hakios.h` | — | libdrm 替身的扩展头（syncobj / userptr） |
| `patches/mi8_adreno.c.orig` | 207,510 B | 内核 Adreno 驱动改动前的原始基线 |
| `patches/adrenometal-ios16.patch`、`metal2vulkan-hakios.patch`、`ios16-compat.h`、`mk-m2v.sh` | — | 第三方组件在 iOS 16.5 上的适配补丁与构建脚本 |
| `build/build-m2v.sh`、`cross-judyln.ini`、`Cargo.toml`、`Cargo.lock` | — | 交叉编译入口（`aarch64-apple-ios`） |
| `rc.jobs/rc.jobs.*` | — | 注入 job 描述的各版快照（`orig` → `v17`） |

## 4. 内核侧的两处修正（其中一条与直觉相反）

| 项 | 结论 | 状态 |
|---|---|---|
| `GMEM_BASE` 返回 0 **是错的** | Linux `adreno_get_param()`：`if (family >= ADRENO_6XX_GEN3) *value = 0; else *value = 0x100000;`。a630 是 **6xx GEN1** → 必须 `0x100000`。Turnip 用 `gmem_base + gmem_offset` 算 tile 地址，返回 0 会把 GMEM 写到 IOVA 0..1 MB（我们没有映射那段）。修法：`judyln_gpu_parameter()` 的 `0x06` 单独返回 `0x100000` | ✅ 已修 |
| `MSM_PARAM_VA_START` / `VA_SIZE` **不能补** | `tu_knl_drm_msm.cc:1051`：`has_set_iova = !tu_drm_get_va_prop(...)`。**VA 参数成功 = 走用户态 IOVA = 调 `MSM_INFO_SET_IOVA`**，而内核明确拒绝 SET_IOVA（`gGPUSaidSetIova`）→ 每次分配都返回 `VK_ERROR_OUT_OF_HOST_MEMORY`。**VA 参数失败反而落到 `MSM_INFO_GET_IOVA`**，正是内核已支持的那条路 | ⛔ **保持缺席** |
| userptr 请求（新 selector） | 给非 IOSurface 的主机指针用 | ✅ 已补（第一百章起五用例 PASS） |

> ⚠️ 这条推翻了早期架构评估里「加两行 `VA_START/VA_SIZE`」的建议（`历史文献/m2v-turnip-plan.md` §1.4）。**以本表为准。**
> 这也解释了为什么「看起来缺一个参数」时不能直接补 —— 补上反而让每一次分配都失败。

**不需要动的**：内核 GPU 启动、Ring/SMMU/GMEM、`RedwoodGPU` 的 msm 请求面、IOSurface↔buffer（`0x7e`）、整条显示链路（scan surface / `fb_scanout` / DPU / `fbscale`）—— 一行都没改。

（`docs/历史文献/m2v-turnip-plan.md` §1.2）

## 5. Metal 契约的实测清单（花钱买来的）

这些写不进 Apple 文档、只能靠真机 abort 学会的东西，`judyln_metal.m` 的文件头逐条记着：

1. **设备类要直接继承 Apple 私有的 `_MTLDevice`。** `IOGPUMetalDevice` 不能用 —— 它的 init 用 `IOServiceOpen` type 1 打开 accelerator，而这个内核拒绝 type 1。
2. **`MTLAddDevice` 的契约是 4 个方法 + 1 个协议**：`-initWithAcceleratorPort:` 非 nil、`-featureProfile`（**0** 是唯一不会 abort 的值；2/3/10-12 在 Apple 的 `initLimits` 里直接挂）、`-maxBufferLength` 非零、`-supportsVertexAmplificationCount:`，以及**符合 `<MTLDeviceSPI>`**（私有，要 337 个方法，只能在运行时 `class_addProtocol` 声明）。
3. **两个 `conformsToProtocol:` 检查是 `assert` 不是「返回 nil」** —— 类不符合协议 → `abort()` → launchd 重启。实测 **100 秒 88 次崩溃**。
4. **Apple 的 ivar 从不按布局写死**，非要碰的那几个用 `class_getInstanceVariable` 按名字取。
5. **`-initWithDevice:descriptor:` / `-initWithDevice:pipelineStateDescriptor:` 断言 descriptor 非 nil**，早期版本传 nil 就被它杀掉。
6. **`-initWithQueue:retainedReferences:synchronousDebugMode:` 会等队列里 64 槽的信号量**，不做自带完成通知的驱动没人 signal → 第 65 个 command buffer **卡了四分钟**。B 的修法是完成时把槽还回去。

## 6. 性能账（这是重点）

`296b7dce` 那一场（第一百二十一章）：

| 量 | 值 |
|---|---|
| `com.apple.coreanimation.command-buffer` 条数 | **2826** |
| 内核帧号 | **1 → 3360** |
| `redwood-gl: frame` 条数 | **0**（GLES 一次都没出帧，整屏都是 Metal 画的） |
| 崩溃 / 断言 | **0** |
| 稳态帧间隔中位 | **99.9 ms**（p10 96.6 / p90 104.1）= **10.0 fps** |
| 每帧 CA 合成 | **18.2 ms**（整屏 2436 行） |
| 首帧时间 | 开机后 **40.9 s** |
| 首启着色器翻译 | **148.9 s** 只有 1.3 fps |

**10.0 fps 是节拍，不是算力极限。** CA 认为屏幕没变，把链路降到 10 Hz；按 10 Hz 算 18.2 ms 只占 18% 占空比。**真正该盯的是每帧 18.2 ms**：提到 60 Hz 就是 18/16.7 > 1，顶不住。

`61d05b45` / `6feca36e` 那一场的两笔大账（第一百三十七章）：

| 段 | p50 | 是什么 |
|---|---|---|
| `tl: f fence` | **50–68 ms** | 程序自己 `WAIT_FENCE` 等 GPU |
| `tl: e own` | **15.3–15.7 ms** | 本线程在 CPU 上把 1125×2436 放大到 1440×3120 |
| `tl: e wake` / `helpers_after` | 58 µs / 106 µs | 4 线程并行是有效的（`helpers_after` 只有 0.1 ms） |

`own` = 2436 行 × 1440 px / 15.7 ms ≈ **224 M 像素/秒**，折合读 11 MB + 写 14 MB ≈ **1.6 GB/s**。
**而 60 fps 的全部预算是 16.6 ms —— 光这一项 CPU 放大就吃光了整个预算。**

### 为什么这 15.7 ms 是「本不该有」的

因为 GLES 时代有人把它做掉了：`eagl.c` 把帧放大进 1440×3120 的 `gScan` 表面，`flipScanout` 零拷贝交给 DPU，59 fps。
CA 切到 Metal 后 **m2v 产出的是 1125×2436**，`gScanFresh` 永远假，`flipScanout` 的 arm 条件（表面宽 == 1440）不满足 → 一路退回 CPU 合成。

**所以 B 的性能头号目标不是「优化 CPU 合成 3 倍」，而是「把 1440 表面的填充接回来」。**

优先级（第一百三十七章 §137.6 给的两条路）：

| 路 | 做法 | 风险 | 收益 |
|---|---|---|---|
| ① | 让 Metal 出图就落到 1440×3120 的 surface（逻辑尺寸仍 1125/2436，靠 `fbwidth/fbheight` 与物理尺寸分开） | 低（不碰 DPU 几何） | `own` → **0**，回到 59 fps 档 |
| ② | 让 DPU 自己放大：双管各读 562 宽、QSEED3 到 720（**从未试过**） | 中 | 同上，但省掉 GPU 放大那一趟 |

### 另外两笔可修的账

- **每帧整屏 damage**：`tl: d 3355 partial 0 box 0,0,0,0 whole 1` —— CA 认为整屏都变了。`kRedwoodDamage` 这条上报路径若能把真正的脏矩形报上去，每帧成本显著下降。
- **259 次 `no-copy buffer refused: Unsupported { feature: HostMemory … }`**（全部来自 backboardd，集中在 CA 启动期），每次 = CA 回退拷贝。要让 Turnip 对 m2v 报 `VK_EXT_external_memory_host`（内核侧 `kRedwoodUserMemory` 已有）。

## 7. 体积账

| 组件 | 大小 |
|---|---|
| GLES 的 `libOSMesa` | 14.8 MB（未压缩） |
| GLES 的 `libredwoodair`（路线 A 的产物） | 9.3 MB |
| Turnip + m2v | 约 **5–8 MB** |

**净减。** 也就是说走 B 反而能让 ramdisk 更小。（`m2v-turnip-plan.md` §1.6）

## 8. 分阶段落地（每阶段可单独上机、单独回退）

| 阶段 | 目标 | 状态 |
|---|---|---|
| A | 证明「内核 + Turnip」能跑（不动渲染路径） | ✅ 第一百零二～一百章 |
| B | 补 DRM 替身（fence / syncobj / userptr） | ✅ |
| C | m2v 运行时 | ✅ 第一百章五用例 PASS |
| D | CA 换插件（真正「看到系统」） | ✅ 第一百二十一章 3360 帧 |
| E | 定默认 + 瘦身（只在 D 稳定且 fps 可接受后） | ⬜ 未做 |

## 9. 依赖的第三方组件（**不在本仓库**）

| 组件 | 许可证 | 说明 |
|---|---|---|
| `metal2vulkan`（m2v 运行时） | 双许可 GPL-3.0 / LGPL-3.0 | Rust 静态库，提供 Metal→Vulkan 翻译 |
| `AdrenoMetal`（Metal 前端） | MIT（Copyright (c) 2026 NativeMetal contributors） | `NativeBridgeMetalFrontend.mm` 等，动态造 `_MTLDevice` |
| Turnip（Mesa） | MIT | Vulkan 驱动 |

仓库只保留**本项目的移植改动**（补丁 + 前端 + 探针），不 vendoring 上游。取用方式见 `NOTICE.md`。

## 10. 待确认

- 阶段 E（定默认）没做，所以**现在默认仍是 GLES**。
- `judyln_metal.m` 与 `judyln_metal_ca.mm` 是两条不同来源的 CA 插件，本仓库两者都保留：前者是直发 PM4 后端的接口层（B 不链接），后者是 B 实际在用的 309 行 shim。**不要把两者搞混。**
- 内核侧的 B 改动（GPU 隔离重构、GMEM、userptr）不在 `kernel/` 里 —— `kernel/` 是 11-06 快照。见 `MAPPING.md`。
