# GPU 驱动与画面渲染：诊断结论与已做改动

> 结论先行：**GPU 驱动本身是健康的**（Adreno 630 @ 710MHz、freedreno FD630 硬件渲染、0 errors）。  
> 画面卡顿(~7fps)的根因是 **CoreAnimation 走 OpenGL ES 渲染，且每帧有 26 个 IOSurface 无法零拷贝导入，  
> 被迫走 `glReadPixels`（GPU→CPU 回读）**——每帧约 286 MB 回读，这就是 56ms/帧的来源。



---

## 一、GPU 驱动的真实状态（据 klog.txt）

| 指标     | 实测值                                  | 结论              |
| ------ | ------------------------------------ | --------------- |
| GPU 时钟 | **710 MHz（DCVS 最高档 index 7）**        | 不是时钟问题          |
| 渲染器    | `FD630`（freedreno A630，硬件）           | 是硬件渲染，不是软渲染     |
| 提交     | CP 正常消费 ring，RBBM_STATUS 正常          | 0 errors        |
| 桌面渲染路径 | CA 的 OpenGL ES（`gpu=1`），**不是 Metal** | 见 metal-plan.md |
| 帧率     | ~7fps（135ms/帧）                       | 慢在合成，见下         |

`mi8gpu_gmuclk=1` 只是把 GMU 的 CX 时钟设到 200MHz（GMU 微控制器用），与 GPU 的 GX 渲染时钟（710MHz）无关。

## 二、画面卡顿的根因（已逐行定位）

帧耗时拆解（`redwood-gl: after 30 frames` 那行）：

- 135ms 总 / 帧 = 6.6ms 提交 + **56ms 等 GPU** + 14.8ms 建纹理 + 其余是 GL 调用。
- 关键：**"26 IOSurfaces had to be copied"**（30 个里只有 4 个零拷贝）。

代码链路（`userland/src/eagl.c`）：

1. `frame_end()` → `target_to_surface()`：对每个"非共享"表面调用 **`glReadPixels()`**（GPU→CPU 回读，全屏 1125×2436×4B ≈ 11MB）。
2. 26 个 × 11MB = **每帧约 286 MB 回读** = 那 56ms。

零拷贝判定 `surface_shared()`/`surface_mirrored()`（eagl.c:746/774）只接受：  
`BGRA + UNSIGNED_BYTE + plane 0 + 尺寸完全一致 + 非 alpha_first +（shared 还要非 invert）+ EGL 导入成功`。  
EGL 导入走 `gl_osmesa.c:redwood_gl_surface_texture()` → `glEGLImageTargetTexture2DOES` →  
Mesa `freedreno-darwin.patch` 的 `osmesa_surface_resource()`，注释明说"非单平面/非 32 位/非蓝优先/行不可寻址就拒绝"。

**结论：CA 用了多种格式/属性的表面，大多数不满足这条严格的白名单，于是回退到 glReadPixels。**  
这是整套 hackios（含参考 dipper）文档里写明的"桌面卡顿"（`dipper-xnu/docs/STATUS.md`），不是单个 bug。

## 三、参考项目核对结果

- `dipper-xnu-main`：`mi8_a630_hw_init.inc` 与我们**完全一致**（仅 CRLF 差异）；`mi8_adreno.c` 我们比它多 474 行诊断、少 15 行它独有的（属诊断文本，非功能）。
- `hackios-userland.patch` 的 `eagl.c` 改动：我们**已全部具备**（dmg/slot_us/drm_calls/glcopy 等都在）。
- `hackios-web` 文档（metal-plan.md）：明确"**丢帧不是 Metal 能解决的**，桌面由 CA 的 GL 渲染，速度取决于 submit+fence+present"；"`gpu=1` 挂死正在 bisect"。
- **我们没有落后于参考；参考同样有桌面卡顿。**

## 四、本次会话已做的改动（都已编译 + 打包进 U 盘）

1. **内核启动面包屑**（patch_boot_stages.py）：定位偶发早期挂死，loader 挂死时会打 `stage: N`。
2. **Metal Blit 编码器**（patch_blit.py）：补上 `RedwoodMetalBlitEncoder`（copy/fill/同步），`blitCommandEncoder` 不再返回 nil。
3. **表面拒绝原因诊断**（patch_refuse_log.py）：下次启动日志会打印 26 个表面到底因为"invert/alpha-first/非BGRA/非8位/plane/尺寸/导入失败/非目标"哪一个被拒。

产物（U 盘 `G:/payload.bin`）：

- kernel `f9683d309f6856c7`（stages）
- ramdisk `43679d3135e871bc`（blit + refuse-log，marker `origin+gate+blit+refuse-log`）
- payload `07485bbe03212dc9`，fsync + 回读一致

## 五、下一步（按优先级）

1. **先用现在的 payload 启动一次**：拿到 `surfaces not shared directly: ...` 那行，就知道 26 个表面卡在哪个原因。
2. 若挂在"导入失败(import failed)"→ 修 `osmesa_surface_resource` 的导入白名单/内核 surface→buffer 路径。
3. 若挂在"alpha-first / 非BGRA / invert"→ 放宽 `surface_shared/surface_mirrored` 的判断（这些其实可以用 glBlitFramebuffer 处理，无需回读）。
4. 若大部分是"非目标(not a target)"→ CA 没把表面当渲染目标，需查 `texImageIOSurface` 路径。
5. 偶发早期挂死：面包屑已就位，看 `stage: N`。
