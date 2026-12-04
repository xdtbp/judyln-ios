# GPU / 图像驱动：索引

> 这个目录是**整个仓库最该先读的部分**。同一台机器上跑了三条图形栈，源码不同、性能差 6 倍、现场开关不同。
> 如果只读一份，读 [`04-GLES与Metal差异对照.md`](04-GLES与Metal差异对照.md)。

---

## 怎么读

| 你想知道 | 读这个 |
|---|---|
| GLES 和 Metal 到底差在哪、为什么 Metal 更慢 | [`04-GLES与Metal差异对照.md`](04-GLES与Metal差异对照.md) |
| GLES 这条路怎么工作、怎么开零拷贝 | [`01-GLES路线.md`](01-GLES路线.md) |
| 第一代 Metal（Mesa 里长 AIR→Metal 后端）做了什么、为什么归档 | [`02-Metal路线A-原生AIR后端.md`](02-Metal路线A-原生AIR后端.md) |
| 最新那条 Metal（Metal→Vulkan→Turnip）怎么跑起来、卡在哪 | [`03-Metal路线B-metal2vulkan.md`](03-Metal路线B-metal2vulkan.md) |
| 所有实测帧率/耗时数字，带出处 | [`05-性能数据与瓶颈账.md`](05-性能数据与瓶颈账.md) |
| 花屏 / 左右错位 / 缺块 / IOVA fault / 半个三角形 | [`06-渲染错误诊断.md`](06-渲染错误诊断.md) |

## 三条栈一句话

| 代号 | 链路 | 现状 | 最好实测 |
|---|---|---|---|
| **G** | CA → `libredwood-gl`(eagl) → `libOSMesa`(Mesa freedreno) → libdrm 替身 → 内核 | **默认可用** | **59 fps**（`fb_scanout=1 fb_split=1`）；基线 31 fps |
| **A** | CA → Metal.framework → `libredwoodmetal` + `libredwoodair` → 内核 | 已归档（11-06） | 10 fps，画面「半个三角形」未解 |
| **B** | CA → CA 插件 → m2v → Vulkan → Turnip → 内核 | 最新，仍在推进 | 3360 帧、0 崩溃，但 10 fps 节拍 |

## 源码在仓库哪里

```
kernel/files/                     GLES 主线的内核覆盖层（含 redwood_adreno.c / RedwoodGPU.cpp /
                                  MiniIOMobileFramebuffer.cpp / MiniIOSurface.cpp）
gpu/gles/                         eagl.c、gl_osmesa.c、libdrm 替身、Mesa 补丁（freedreno / ir3 / osmesa）
gpu/metal-air/                    air_metal.c 全套、redwoodmetal.m、Metal 版三个内核文件、26 个 patch 脚本
gpu/metal-m2v/                    最新那条：CA 插件、m2v 探针、Turnip 补丁、构建脚本
docs/历史文献/                     原始实验记录（gpu-fix-plan.md 140 章等），未改动
docs/踩坑记录/                     按主题重排的踩坑清单
```

## 两个必须先知道的硬约束

1. **`kernel/` 是 11-06 的快照。** 路线 B 的内核改动（GPU 隔离重构、`MSM_PARAM_VA_START/VA_SIZE`、userptr、GMEM）**不在这里**，只以 `gpu/metal-m2v/patches/` 下的补丁与 `mi8_adreno.c.orig` 基线形式存在。见 `MAPPING.md`。
2. **`fb_split` 的左右错位不是渲染后端的问题。** 那是内核双管道不同步（SSPP0 寄存器帧边界双缓冲，两条 CTL 无法同步），换 GLES/Metal 都不会消失。
