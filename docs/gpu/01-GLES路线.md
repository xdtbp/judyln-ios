# 路线 G：GLES（Mesa freedreno + EAGL 中间层）

> 状态：**当前默认、性能最优**（实测最好一档 59 fps，基线 31 fps）。2026-11-06 之后是主线。
> 源码位置：`gpu/gles/`（用户态与 Mesa 补丁）+ `kernel/files/`（内核侧）

---

## 1. 链路

```
CA::WindowServer::EAGLServer                        ← CoreAnimation 选的 GLES 渲染器
  → /lib/libredwood-gl.dylib                        eagl.c，4,866 行 / 193,757 B
      每帧两次全屏 blit；scan_surface / IOSurfaceCreate / scan_call(0..3) / 每帧翻转
  → /lib/libOSMesa.8.dylib                          Mesa 25.0.7 freedreno Gallium，约 14.8 MB
  → tools/mesa/redwood-drm/redwood_drm.c            libdrm 替身，253 行：drmIoctl → IOConnectCallStructMethod
  → RedwoodGPU（IOKit user client，1,295 行）        msm 请求：0x40..0x4c + 0x7b..0x7f
  → redwood_adreno.c → mi8_adreno.c                 a630 启动：GMU / SMMU / ring / microcode
  → scan surface（1125×2436，stride 4608）
  → fb_scanout → fb_split（SSPP0 + SSPP1）→ DPU → 面板（1440×3120）
```

（来源：`docs/历史文献/m2v-turnip-plan.md` §2「现在的链路（实测确认，不是推测）」）

## 2. 文件清单与职责

| 文件 | 位置 | 职责 |
|---|---|---|
| `eagl.c` | `gpu/gles/userland/eagl.c` | EAGL 实现：`frame_end()`、`target_to_surface()`、`surface_shared()`/`surface_mirrored()` 零拷贝判定、`flipScanout` 前的 `gScan` 填充 |
| `redwood_gl.h` | `gpu/gles/userland/` | 表面/接口声明 |
| `gl_osmesa.c` | `gpu/gles/userland/` | `redwood_gl_surface_texture()`：把 IOSurface 包成 EGLImage 再 `glEGLImageTargetTexture2DOES` |
| `eagl_slots.txt` | `gpu/gles/userland/` | 12 KB，EAGL 入口槽位记录（调试用） |
| `redwood_drm.c` | `gpu/gles/drm-shim/` | libdrm 替身：把 `drmIoctl` 翻成 `IOConnectCallStructMethod` |
| `freedreno-darwin.patch` | `gpu/gles/mesa-patches/` | Mesa 侧移植主补丁（含 `osmesa_surface_resource()`） |
| `ir3-*.patch` | `gpu/gles/mesa-patches/` | ir3 编译器的三处修正（`ir3-round-default` / `ir3-shift-split` / `ir3-ssbo-subdword`） |
| `osmesa-es-profile.patch` | `gpu/gles/mesa-patches/` | 让 OSMesa 报 ES profile |
| `freedreno-bgra-linear.patch` | `gpu/gles/mesa-patches/` | BGRA 附件强制 linear（GMEM 字节序） |

## 3. 性能的三个台阶（同一个渲染器，三个阶段）

| 阶段 | 帧率 | 差别在哪 | 出处 |
|---|---|---|---|
| 早期 | ~7 fps（135 ms/帧） | 30 个表面里 **26 个无法零拷贝**，走 `glReadPixels` 回读；每帧约 **286 MB** = 56 ms | `docs/历史文献/gles-baseline/GPU渲染-诊断结论.md` |
| 基线 `007ace02`（11-05 19:00） | 中位 31.7 ms ≈ **31 fps** | 进界面、`the server has an accelerated renderer`、`redwood-gl:` 283 行、0 panic | `docs/历史文献/metal-api-archive/README.md` §2 |
| v18 `a1ef6c9a` | **59 fps** | `fb_scanout=1 fb_split=1`：GPU 把帧放大到 1440×3120 的 `gScan`，DPU 双管各 720 零拷贝读它 | `gpu-fix-plan` 第一百三十七章 §137.6 |

**结论：GLES 的性能不取决于「Mesa 优化得好不好」，取决于**：

1. 表面能不能零拷贝导入（否则每帧几百 MB 回读）；
2. 谁来把 1125×2436 放大到 1440×3120（GPU 做 → 免费；CPU 做 → 15.7 ms/帧）；
3. 上屏能不能走 DPU 双管零拷贝（`fb_scanout` + `fb_split`）。

## 4. 零拷贝白名单（最严的一处）

`eagl.c:746 surface_shared()` / `eagl.c:774 surface_mirrored()` 只接受：

```
BGRA + UNSIGNED_BYTE + plane 0 + 尺寸完全一致 + 非 alpha_first
（shared 还要求：非 invert）
（最终还要 EGL 导入成功）
```

导入链：`gl_osmesa.c:redwood_gl_surface_texture()` → `glEGLImageTargetTexture2DOES` →
Mesa `freedreno-darwin.patch` 的 `osmesa_surface_resource()`。Mesa 侧注释明说「非单平面 / 非 32 位 / 非蓝优先 / 行不可寻址就拒绝」。

**踩坑**：CA 用了多种格式/属性的表面，大多数不满足这条白名单，于是回退 `glReadPixels`。这是整套 hackios（含参考 `dipper-xnu`）文档里写明的「桌面卡顿」，不是单个 bug。放宽白名单是三大优化方向里收益最高的一个。

> ⚠️ **一处重要的后续更正**：11-04 的诊断把「26/30 表面回读、每帧 286 MB、56 ms」当成卡顿主因。后来的实测推翻了它：
> `eagl.c` 的 `frame_end()` 原来**每张要拷回的图都 `glFlush()` 一次**，改成循环里只做 `glBlitFramebuffer`、出来后统一 flush 一次（语义不变）之后，CPU 拷贝实测只有 **11 µs** 量级。
> 也就是说：**回读的量确实大，但它不是那 56 ms 的来源**；那时的时间花在 N 次 flush 上。（第三十四章 §34.5、第三十六章 §36.1）
> 本条保留旧数字只为说明「当时的判断」，**不要照抄**。

## 5. 上屏的两个开关（必须一起开）

| 开关 | 默认 | 作用 |
|---|---|---|
| `fb_scanout=1` | 0 | 允许 `flipScanout(gScan)`：DPU 直接读 GPU 填好的表面，零拷贝 |
| `fb_split=1` | 0 | 允许拆双管：SSPP0/SSPP1 各 720 宽，step = `1125<<21 / 1440` |

两者都不开时走 `else` 分支「表面必须是 1440×3120」，CA 的 1125×2436 永远不满足 → 每帧 `copying it instead`。

失败模式是安全的：拿不到一整段连续物理地址时直接 `return false` 并打
`fb_scanout: not one contiguous run (…): copying it instead`，退回 CPU 合成，**不黑屏不花屏**。

## 6. 已知问题（换后端也不会消失的）

- **`fb_split` 左右错位 / 竖向重复**：EXP-0129 判定为内核双管道不同步 —— SSPP0 寄存器帧边界是双缓冲的，两条 CTL 无法同步。**跟渲染后端无关**，需要单独处理。（`gpu-fix-plan` §33.5）
- **整屏 blit 8,192 µs**：`waiting for the pictures` 是整屏拷贝，可按脏矩形收窄。
- **program 3 占绝对大头**：perf 统计 `programs 16`，`3:9067/40204`（draws / triangles）。

## 7. 构建

```
# WSL 里
cd $SRC && ./xnu-build.sh -j8 -k          # 内核
AIR=  bash tools/mk-mesa.sh               # Mesa 25.0.7 + freedreno-darwin.patch
xnu-clang ... -dynamiclib -o obj/libredwood-gl.dylib src/eagl.c
```

Mesa 补丁的处理有一个坑：`mk-mesa.sh` 才做 `tools/mesa/air` → `mesa-25.0.7/src/compiler/air` 的 `cp -r`，直接 `ninja` 编的是旧副本。详见 `docs/踩坑记录/01-工具链与构建.md` 与 `docs/历史文献/metal-api-archive/README.md` §6。
