# 踩坑记录 · 第一代 Metal 后端（AIR → Metal，`air_metal`）

> **来源**：`H:\xxnnuu\归档_metalapi\`（`README.md`、`文档/gpu-fix-plan.md` 第二十六～三十二章、`补丁/` 下 26 个脚本的头部说明、`ca-share/`、`payload/`、`日志/`）、`H:\xxnnuu\docs\metal-migration-plan.md`（实施记录逐节）、`H:\xxnnuu\docs\gles-baseline-2026-11-04\Metal-对照文档-缺口清单.md`、`归档_metalapi\文档\site\reference_metal.txt` 与 `reference_metal-measurements.txt`。
> **时间范围**：2026-11-05 18:06 ～ 11-06 12:30。**该路线已于 11-06 12:28 归档，主线全面回归 GLES。**
> **口径**：`reference_metal*.txt` 是 HakiOS 上游在 **POCO X5 Pro 5G / Adreno 642L** 上的记录，不是 LG G7（judyln，Adreno 630）的实测；引用处一律标"官方/上游"。凡原始资料没写的，本文标「（原记录未明确）」。

---

## 一、这条路线的一句话结论

**跑通了"接管"和"上屏"，没跑通"画对"。**

- **跑通了**：CA（CoreAnimation）从 GLES 切到自研 Metal 后端后 `redwood-gl: frame` 归零；Metal 的帧经零拷贝 scan 通路上屏（`fb_scanout: 300: ... nothing copied`、`300 frames handed over, 300 of them blitted`）；帧率从 0.4 fps 提到 9.5～10 fps（`c6cb54a2`，8.4 s 跑 80 帧）；整场 0 崩溃。出处：`README.md` §1/§2、`gpu-fix-plan.md` 32.1。
- **没跑通**：画面始终是「整屏四边形只剩半个三角形」——缩略图是一条从左上角到右下角的直线切开的半屏，census 稳定为 `1370250 / 2740500`（正好一半）、只有 2 个颜色值。归档时仍未解决。出处：`README.md` §3「未解决①」、`gpu-fix-plan.md` 30.3 / 31.4 / 32.4。
- **核心理由未达成**：转 Metal 的初衷是"让普通 Metal App 也用上 GPU"，归档时「Metal App 仍然无法用 GPU」。出处：`README.md` §3「未解决③」。

**复盘（不是原文结论，是从时间线归纳的）**：这条路线最贵的三处开销（每 draw 一次 `pipe->clear`、每 draw 一个 render pass、常量缓冲整块上传）**全都在资源/Framebuffer 生命周期这一层**，而最先被怀疑的三层（着色器 variant、供帧源、图像格式）先后被修好、修对后画面"依旧没有任何区别"——因为真正的凶手从 Metal 第一版起就在。这正是"按现象猜根因"最典型的失败模式。

---

## 二、时间线与每版实测

> 下表按**建版时间**排；「实测结果」是该版上机后（多数写在下一节的日志分析里）被记录的结果。
> 出处：11-05 各行见 `docs/metal-migration-plan.md` 各小节末尾的「产物」行（每节都写 `payload.bin = <sha>`）；11-06 各行见 `README.md` §2 与 `gpu-fix-plan.md` 第二十八～三十二章。

| 时间 | payload sha | 做了什么 | 实测结果 |
|---|---|---|---|
| 11-05 18:06 | — | 决定放弃 GLES 渲染路径，全面转 Metal（`docs/metal-migration-plan.md` 立档） | — |
| 11-05 18:21 | — | `metalscan`：Metal 侧开始接管 scan 表面（gpu-fix-plan 第十一章） | — |
| 11-05 18:47 | `2197cab2` | metal3 三步：`camtl=1` 让 CA 选 Metal、按 `getprogname()` 门控设备、注册移到 `waitUntilCompleted` 之后、drawable→scan blit | 待上机（ramdisk `6bd3bec6`） |
| 11-05 18–24 | `be297011` | metal1 / metal3 / safe 一批 | **画面仍由 GLES 渲染**，Metal 只是被"看见" |
| 11-05 18:56 | `007ace02` / `e3e5da58` | 安全复查：`metalscan=1` 默认关、失败让位 GLES、`inject.c` 恢复原版 | — |
| 11-05 19:00 | `007ace02` | **GLES 安全版（本次回归的基线）** | 进界面；帧间隔中位 **31.7 ms**（约 31 fps）；0 panic / 0 signal 11；`redwood-gl:` 283 行；`nothing copied` 3 次 |
| 11-05 19:05 | `6f7fac84` | `switch_render.py metal`：`camtl=1 metalscan=1 gl=1` | **未进界面**，backboardd 连续崩 **34 次**（缺 `copyFromTexture:...toTexture:`） |
| 11-05 19:2x | `d33f2b47` | 补 texture→texture blit（`patch_blit_tex2tex.py`） | 崩溃点前移到 `generateMipmapsForTexture:` |
| 11-05 19:42 | `4ecb5dcb` | 按 iOS 16.5 SDK 一次补齐剩余 15 个 blit 方法（`patch_blit_complete.py`） | **从未上机**（19:53 发现加载的是 19:28 的旧 payload） |
| 11-05 19:53 | `fe669054` | 14 个 `RedwoodMetal*` 类加 `forwardInvocation:` 兜底（Metal 二进制 232,112 B） | 真机**首次进系统**：0 panic / 0 signal 6 / 0 unrecognized selector / 0 `metal: unimplemented`；`redwood-gl: frame` 为 0；`metal scan: 300 frames handed over, 300 of them blitted`；`mi8gpu` 约 5000 次提交；但"很多色块" |
| 11-05 20:18 | `b2d5065a` | `dlopen` 前强制 `FD_MESA_DEBUG=sysmem` + 每 300 帧打印 scan 首/中/末行像素 | 色块仍在；拿到 sysmem 时序证据（`FD_MESA_DEBUG` 早于编译器库加载） |
| 11-05 20:47 | `678e7d9a` | `MTLLoadActionDontCare` 也清屏 + 限次打印 pass 的 load/store/format | **没有区别**（假设证伪）；但拿到：`metal scan: frame 1 pixels` 全 `00000000` |
| 11-05 21:05 | `c256c08e` | 供帧源从"最后 import 的 drawable"改成 colour 0 + scan 表面回读 | 源像素与回读**逐像素一致**；但源本身整帧单色（frame 1 全 `00000000`、frame 2 全 `ffffff00`、frame 3 全 `00000000`）；0 draw dropped / 0 pipeline refused；日志里另有 `Metal failed to load pipeline library: .../default.pipelinelib/pipelines.Adreno7c+Gen3(chip0x6030001,Redwood)` |
| 11-05 21:3x | `131affe9` | `patch_ca_variant.py`：QuartzCore 库加载探测、pipeline label/AIR 长度、draw 统计、整帧 census（**不改渲染**） | 未单列实测；这一版的目的就是"把『库不对』和『源真纯色』一次分开" |
| 11-05 21:54 | `61cfbf8e` | 从原始 IPSW 取回 CA 库；把官方 `hm_ca_load()` / `hm_bitcode_for()` 移植成 `rwm_*` 接进 `newRenderPipelineStateWithDescriptor:error:` | `CA variant: 451 labelled variants, 986 pipelines`、`commit 120: 2800 draws recorded, 0 dropped`，但 `frame 1 census 0/2806272 nonzero` |
| 11-05 22:12 | `9cbd4d6c` | `patch_frame_probe.py`：三候选自愈（colour 0 / drawable / colour 1） | frame 1–3 三候选全空（这是采样偏差，见 K-10） |
| 11-05 22:27 | `60c8ee5b` | `patch_scan_register.py`：`op=1` 只在建立时一次、每帧只 `op=2`、打印 `ok/REFUSED` | **23:04 上机：Metal 的帧第一次真正上屏**（`nothing copied`、`300/300 blitted`）；`frame 301 census 2,725,943/2,806,272` 非零但全是饱和原色 + 多个 alpha=0 |
| 11-05 23:04 | `c48a1e6e` | `patch_drawable_first.py`：供帧优先 drawable，colour 0/1 兜底 + 通道普查 | （23:17 日志）`alpha0 2806272/2806272`、`B0` 全、`2740500/2806272` 非零、2 distinct：`00ffff00` / `00000000`，97.7% 是同一个清屏色 |
| 11-05 23:17 | `aa4883ce` | `patch_clear_once.py`：一个 encoder == 一个 pass，`_clears` 复制后置 NO | 记录里只写了"能显示画面"，用作止血回退版（色块定量数据来自上一版日志） |
| 11-05 23:41 | `606eeef9` | 去掉 per-draw `flush+fence`、缓存 `metal_scan_enabled()`、census 只统计有效像素 | **未能成功显示画面**：backboardd 崩 20 次（18×signal 11、1×signal 6），`malloc: Incorrect checksum ... Corrupt value: 0x80000000ffffffff` |
| 11-06 00:00 | `0a97ea01` | `patch_air_deferred.py`：surface 销毁推迟到帧 fence 之后 | **0 崩溃**，`flushing` 从 2.04 s 降到 4 µs；但仍 0.5 fps |
| 11-06 08:00（日志） | （`0a97ea01`） | 只收日志 | 20 帧 / 40 s = **0.5 fps**；帧间隔是 **500 ms 的整数倍**；整场 GPU 只花 167 ms |
| 11-06 10:40 | `c57d583e` | `patch_batch_render.py`：surface 按 texture 常驻、draw 结尾不解绑 | 色块依旧、滑动桌面多次软重启、仍 1–2 s/帧（`replay` 2210.5 ms） |
| 11-06 11:15 | `2e9f6733` | `patch_prof_deep.py`：`rwa_render_draw` 切四段 + 24×48 字符缩略图 | `bind 273.1 ms` / total 275.0 ms，`draw 1.8 ms`，`fb new 1 same 8`；缩略图 = 半个三角形 |
| 11-06 11:26 | `009e0473` | `patch_prof_bind.py`：`bind` 再切七段 | `texF 176.1 + texV 95.8 = 271.9 ms`，其余五段每帧合计 < 1 ms |
| 11-06 11:38 | `c6cb54a2` | `patch_fix_constbuf.py`：`want` 钳到 `MIN2(left, 65536)` | **replay 275 → 70 ms；8.4 s 跑 80 帧 = 9.5 fps；0 崩溃**；`handoff 32 ms` 仍在 |
| 11-06 11:58 | `883e82c8` | `patch_cbextent.py`：`cb_extents()` 从 NIR 取真实读取窗口 + 顶点转储 + census 改每 40 帧 | **未上机验证**（归档时盘上就是这一版） |
| 11-06 12:28 | — | 停止 Metal 路线，回归 GLES（12:30 归档完成） | — |

**小注**：`gpu-fix-plan.md` 第三十二章标题写的是「2026-11-06 11:58」，同一章既记录 `c6cb54a2` 的实测、又给出 `883e82c8` 的改动；`README.md` §2 把 `c6cb54a2` 记在 11:38、`883e82c8` 记在 11:58。两处并存，未再核对。

---

## 三、速查表

| 编号 | 症状 | 根因 | 出处 |
|---|---|---|---|
| K-01 | 色块 + 1–2 s/帧，`replay` 秒级 | 每 draw `create_surface` + 结尾 `set_framebuffer_state({0})` → 每 draw 一个 render pass | README §3-①、gpu-fix-plan 28.3 |
| K-02 | `bind` 段占 97%（273/275 ms） | 常量缓冲 `size==0` 时退回"整块剩余字节"，每次绑定 memcpy MB 级 | README §3-②、gpu-fix-plan 31.2 |
| K-03 | 修完仍是 70 ms（期望 5–15 ms） | 上传速率硬上限 ~10 MB/s，只能继续减字节 | gpu-fix-plan 32.2 / 32.3 |
| K-04 | 1–2 s 才刷新一帧，2.04 s 全在 flush | `rwa_render_draw` 每个 draw 都 `flush + fence_finish(2s)` | gpu-fix-plan 26.1 / 26.2 |
| K-05 | 去掉等待后 backboardd 崩 20 次 | 同一函数里"每 draw 销毁 surface"依赖那个等待，两者必须一起改 | gpu-fix-plan 27.1 / 27.2 |
| K-06 | 满屏 RGB 三色块（从第一版起就有） | `recordDraw` 把 clear 抄给每个 draw，`rwa_render_draw` 每 draw 都清整帧 | gpu-fix-plan 25、README §3 |
| K-07 | 色块"贴图正常、形状不对"；`pipelines.<GPU名>` 打不开 | CA 的 uber shader 只有 specialized variant，插件必须按 pipeline label 选 | gpu-fix-plan 20 / 21 |
| K-08 | 官方文档说"16.5 缺 `default.metallib` 所以走不通" | 我们镜像里这个文件在（1,014,208 B / 141 函数），前提不成立 | 缺口清单 §三 |
| K-09 | 每帧从"空 texture"取画面写进 scan 面 | `gMetalFrameTexture` 记到的是 colour 1（辅助附件，`writeMask 0x0`） | gpu-fix-plan 19 |
| K-10 | 连续三轮"整帧全 0"结论 | 只采了冷启动前 3 帧；第 4 帧起 colour 0 整行有真实像素 | gpu-fix-plan 23.1、patch_scan_register.py |
| K-11 | 帧画对了但 `fb_scanout ... nothing copied` 0 次 | 每帧重复 `op=1`（会清 `gScanFresh`）与内核 swap 抢时机；返回值全被 `(void)` 丢弃 | gpu-fix-plan 23、patch_scan_register.py |
| K-12 | 帧注册了但 DPU 读到未完成画面 | 在 `-commit`（命令缓冲刚提交）就注册，绕过 completed-fence | metal-migration-plan 附录「一条必须吸收的要求」 |
| K-13 | 拆 GLES hook 后 CA 没切 Metal 时图层画不出来 | `camtl=1` 原本只跳过"把 Metal 设备移走"，`function_supported` 等 hook 是兜底 | metal-migration-plan「安全复查修正」 |
| K-14 | `unrecognized selector` → SIGABRT，崩 34 次 | `RedwoodMetalBlitEncoder` 只有 buffer 版，没有 texture→texture | metal-migration-plan「Metal 主路径首次真机」 |
| K-15 | 一次开机只解决一个 selector | CA 会在不探测能力的情况下直接发送 343 个私有 selector（其中 72 个本镜像会发） | metal-migration-plan「版本错配排查 + 转发兜底」 |
| K-16 | SpringBoard 的 MPS 断言、launchd 循环重启 | `IOAcceleratorES` 属性一写就全局可见，内核门控拦不住"读者" | 缺口清单 P0-4、gpu-fix-plan 第九章 |
| K-17 | 同上（第二次） | 内核只把 `metal` 当布尔，没有 `metal=1/2/3` 分级 | 缺口清单 P0-4 |
| K-18 | "上次无法正常开机"，其实新版本从未上机 | 盘上/加载的是旧 payload | metal-migration-plan「版本错配排查」 |
| K-19 | 分析里出现"根本没发生过的崩溃" | `klog.txt` 不截断 + 盘上堆积多个 `payload-*.bin` | clean_usb.py 头部说明 |
| K-20 | 两个假设被证伪 | ①`DontCare` 不清屏导致色块 ②`FD_MESA_DEBUG=sysmem` 有竞态 | gpu-fix-plan 18、metal-migration-plan「两份官方文档对照…（20:47）」 |
| K-21 | 帧率算下来 70 ms，但"手上一卡一卡" | `handoff 32 ms` 是 `metalscan` 调试开销（11 MB CPU 往返 read 14 / write 17 ms） | gpu-fix-plan 32.1 |
| K-22 | 帧间隔总是 500 ms 的整数倍 | 内核 `SWAP_GPU_MS = 500` 的阻塞被反复触发 | gpu-fix-plan 26.4 P1-6、28.2 |
| K-23 | 统计说"最后一个 draw 留下 2.3% 像素" | census 把行尾 27 个 padding 当像素：`(1152-1125)×2436 = 65772` | gpu-fix-plan 26.3、patch_userland_perf.py |
| K-24 | 探针报告"索引数据错 `0 48768 0 0 0 0`" | `__ix` 已含 `index_buffer_offset`，打印时又加 `index_start`（双重偏移） | gpu-fix-plan 31.4 |
| K-25 | `PROF v0` 打印为空 | `draw->vertex_streams[0].buffer` 是 NULL，要按 `vstate.stream_mask` 遍历 | gpu-fix-plan 32.4 |
| K-26 | **半个三角形**（未解） | 索引正常、无背面剔除、不是 stride 错 → 只剩"某个角是坏的"（NaN / w≤0 / 与另一角重合） | README §3「未解决①」、gpu-fix-plan 32.4 |
| K-27 | Metal App 仍无法用 GPU（转 Metal 的初衷） | 未定性；缺口清单里 fence/MSAA/heap/present 计数仍是空的 | README §3「未解决③」、缺口清单 §二 |
| K-28 | 缺口大、一次动太多 | blit/fence/resolve/门控/present 计数五件配套全缺，缺一件 CA 就退 | 缺口清单 §二 / §四 |
| K-29 | 二进制"编了但没生效"、脚本报 `$'\r'` | `mk-mesa.sh` 才做 `cp -r`；`wsl -lc "$VAR"` 被吞；`build_metal.sh` 是 CRLF | README §6 |

---

## 四、逐条

### K-01 每 draw 一个 render pass（色块 + 卡顿的一半）

- **症状**：整帧只剩清屏色 + 最后一个 draw 的形状；`replay` 秒级；帧间隔 500 ms 整数倍。
- **根因**：`rwa_render_draw` 每个 draw 开头 `pipe->create_surface(...)` 新建 surface、`set_framebuffer_state(&fb)`，结尾又 `set_framebuffer_state({0})` 解绑。Gallium 的 batch 以 framebuffer state 为键、`util_framebuffer_state_equal` **按指针**比较 surface → 每个 draw 都是"新 framebuffer"，freedreno 结束当前 batch、开新 pass；每个 pass 结束整屏 tile store（1125×2436×4 = 11 MB）；新 pass 的 load 不接上一 pass 的内容 → **除最后一个 draw 外全部丢弃**。
- **修法 / 结论**：`c57d583e`——surface 按 texture 常驻（`texture_render_surface()`，格式变了才重建）、draw 结尾不再解绑/销毁、设备级记录已绑定 fb 并由 `rwa_texture_destroy` 先摘绑定再销毁、删掉延迟销毁队列。原则：**一个 Metal pass = 一个 Gallium batch，commit 时只 flush 一次。**
- **出处**：`README.md` §3「已解决①」；`gpu-fix-plan.md` 28.3 / 28.4；`补丁/patch_batch_render.py` 头部；`docs/metal-migration-plan.md`「批次化：一帧一个 render pass」。
- **别再犯**：Gallium 里"每 draw 建 surface"不是省事，是每次都在重启 binning/GMEM pass。判断依据就看 `fb new` / `fb same` 计数（`2e9f6733` 上机是 `fb new 1 same 8`，说明批量化生效）。

### K-02 常量缓冲每次绑定整块上传（275 → 70 ms）

- **症状**：`bind` 段占 97%（`bind 273.1 ms` / total 275.0 ms）；且与渲染目标大小无关——128×64 的字形图集 draw 也要 `33.34 / 39.75 ms`；跨帧同一 draw 位置几乎同一个数（19.7 / 29.3 / 45.4 / 48.8 / 53.8 ms 几个离散值）。
- **根因**：`nir_air.h:118` 的 `air_resource.size` 注释写着"`air.buffer_size` when given, else 0"，而 CA 的 specialized variant 大多没有这个 metadata → `r->size == 0`；`bind_stage()` 的 `user_buffer` 分支 `want = r->size && r->size <= left ? r->size : left` 于是退回**整个 CA uniform buffer 的剩余字节（MB 级）**；`freedreno_state.c:111 upload_user_buffer()` 做 `u_upload_data(..., cb->buffer_size, ...)`，而 `fd_set_constant_buffer:145` **每次绑定都调用**它。
- **修法 / 结论**：`c6cb54a2` 把 `want` 钳到 `MIN2(left, 65536)`（`-set*Bytes:length:` 上限本来就是 4 KiB，更大的块必然来自对齐的 MTLBuffer、走另一条不 memcpy 的分支）。实测 **replay 275 → 70 ms，9.5 fps，0 崩溃**。
- **出处**：`README.md` §3「已解决②」；`gpu-fix-plan.md` 31.2 / 31.3 / 32.1；`补丁/patch_fix_constbuf.py` 头部。
- **别再犯**：`PROF cbuf` 的逐条读数就是铁证——`fixed_frag_lph_cph air_size 0 off 444 left 261700 want 65536` vs `fixed_vert_lph_spc air_size 64 want 64`：**同一份代码，有 metadata 的花 6–64 字节，没有的花 64 KiB，差三个数量级**。另外 `off 444 / 684` 都不是 64 的倍数，所以绕不过 `user_buffer` 分支。

### K-03 上传速率是硬上限 ~10 MB/s，只能减字节

- **症状**：钳到 64 KiB 后仍是 `cbuf 67.2 ms`，而目标是 5–15 ms。
- **根因**：成本严格等于字节数——两版一比就出来：`009e0473` 是 `601.1 ms / 6153 KB = 9.8 MB/s`，`c6cb54a2` 是 `67.2 ms / 704 KB = 10.5 MB/s`。所以"优化上传代码"没有意义，只有"少传字节"。
- **修法 / 结论**：`883e82c8` 的 `cb_extents()`：`air_to_nir.c:514` 把每个常量读降成 `nir_intrinsic_load_ubo(binding, offset)`，非数组下标访问时 `offset` 是常量；建 pipeline 时走一遍两个 stage，`extent[n]` 记该 stage 在 `[[buffer(n)]]` 里读到的最高字节，`0` = 该 stage 根本不读、`~0u` = offset 是算出来的（静态不可知，回退 64 KiB）。`bind_stage` 取值顺序变成 `air.buffer_size` → `cb_extents` → 64 KiB → 4 KiB。**这一版没有上机验证**，预期 5–15 ms。
- **出处**：`README.md` §3「已解决②」末段与 §2 最后一行；`gpu-fix-plan.md` 32.2 / 32.3；`补丁/patch_cbextent.py`。
- **别再犯**：一个"看起来是算法问题"的卡顿，实际是**内存带宽问题**——先把"每字节成本"量出来（ms/KB），再决定改哪。

### K-04 每个 draw 一次 `flush + fence_finish(2s)`（2.04 s / 94%）

- **症状**：1–2 s 才刷新一帧；跑的是 GPU 却几乎不占 GPU。
- **根因**：`mi8gpu: cost: 3712 submissions: 123809 us in the ring code, 2039445 us flushing 6373984 KB in 4298 calls` —— 命令编码只 0.12 s（6%），**cache flush 2.04 s / 6.37 GB / 4298 次 = 94%**。代码链：`RWA_FENCE_TIMEOUT_NS 2000000000ull`（`air_metal.c:67`，恰好 2 秒）→ `finish_or_say_why()`（`:3088`，`pipe->flush() + screen->fence_finish(2s)`）→ `rwa_render_draw()`（`:6974`）**每个 draw 调一次**；而 `-commit` 末尾本来就有一次帧级 `rwa_finish`（`:3941`）。CPU/GPU 被完全串行化。flush 次数 ≈ submission 数，平均每次 0.47 ms / 1.48 MB。
- **修法 / 结论**：`606eeef9`——去掉 `rwa_render_draw` 里的 `finish_or_say_why`，保留 compute dispatch 的等待（调用方可能立即读映射缓冲）和帧级 `rwa_finish`。实测 `64 submissions: 36343 us in the ring code, 4 us flushing 0 KB in 64 calls`。
- **出处**：`gpu-fix-plan.md` 26.1 / 26.2 / 26.5、27.1；`补丁/patch_air_perf.py`。
- **别再犯**：日志里没有 `the GPU did not finish ... within two seconds` —— **不是超时挂死**，是"每次都正常返回、但每次都走一遍完整提交—刷缓存—等 fence"。这类"正常但昂贵"的等待，只有靠累计计数器（`mi8gpu: cost`）才看得见。

### K-05 去掉 per-draw 等待必须同时改 surface 生命周期（use-after-free）

- **症状**：`606eeef9` 上机"未能成功显示画面"；`plugin image ... built 23:40:39` 出现 **20 次**（backboardd pid 12→40→63→67→…→118 连续重启），`signal 11` × 18、`signal 6` × 1，`service has crashed N times in a row` 最多 11 次。首次崩溃前：`malloc: Incorrect checksum for freed object 0x12b098e00: probably modified after being freed. Corrupt value: 0x80000000ffffffff`。
- **根因**：`rwa_render_draw` 结尾（`air_metal.c:7028-7046`）在**每次调用**做 `set_framebuffer_state({0})` + `pipe->surface_destroy()`。原来安全，是因为同一处的 `finish_or_say_why(..., "draw", ...)` 会 flush+fence 等 GPU 画完；K-04 把这个等待去掉后，GPU 命令还在流水线里 surface 已被释放，freedreno 的 batch 仍持有指向它的引用。`0x80000000ffffffff` 是 GPU 往已释放堆块写入的典型痕迹。
- **修法 / 结论**：`0a97ea01`（`patch_air_deferred.py`）——不恢复 per-draw 等待（那会把 2 s/帧带回来），而是加可增长的待销毁队列 `rwa_pending_surfaces[]` + `rwa_surface_defer()` / `rwa_surfaces_release()`，`rwa_render_draw` 改成 defer，`rwa_finish()` 先 flush + 等帧 fence、**再**统一销毁；错误路径（从未被 GPU 引用的 surface）保持即时销毁。Mesa 增量重编（`libredwoodair.dylib` sha `4707ab2b`，旧 `6ef944e5`）。实测 **0 崩溃**。
- **出处**：`gpu-fix-plan.md` 27.1–27.4；`补丁/patch_air_deferred.py`（docstring 写明"不与 perf 修复冲突"的取舍）。
- **别再犯**：**"去掉同步"和"提前释放"必须一起改**，只改前者必然崩。另外崩溃时的第一动作是止血回滚（当时回 `aa4883ce`，另存 `out/payload-stable-clearonce.bin`），不是继续找第二处。

### K-06 每个 draw 都在重复清屏 —— RGB 色块的真正根因（从第一版就在）

- **症状**：满屏 RGB 三色块，用户从第一次 Metal 开机起就一直说"色块"。通道普查（23:17 日志）：`frame 2 channels alpha0 2806272/2806272 alphaff 0 B0 2806272/2806272 Bff 0`、`frame 2 census 2740500/2806272 nonzero, 65772 differ, 2 distinct: 00ffff00（清屏色）和 00000000`、`src != dst`（排除自读自写）。97.7% 像素是同一个清屏色。
- **根因**：`recordDraw` 把 render pass 的 `_clears` 复制给**每一个** draw work（`redwoodmetal.m:6193`），`runDraw` 每次都把 `clear_color` 传给 Mesa（`:5550`），而 `rwa_render_draw`（`air_metal.c:6914-6933`）每次调用都先对整个 framebuffer `pipe->clear()` 再画一次 draw → 一个 pass 的 N 个 draw 互相清屏；不同 pass 的 clear 色不同，于是满屏 RGB 三色块。
- **修法 / 结论**：`aa4883ce`（`patch_clear_once.py`）——Metal 的 loadAction 属于 render pass 而非每个 draw，一个 encoder == 一个 pass：`recordDraw` 复制完 clear 状态后把 `_clears` / `_clearsDepth` / `_clearsStencil` 置 NO，后续 draw 走 Load；前 20 次清屏打印 `clear once: ...` 便于核对。
- **出处**：`gpu-fix-plan.md` 25；`补丁/patch_clear_once.py`。
- **别再犯**：**这个 bug 从 Metal 第一版就在**，所以 shader variant（K-07）、供帧源（K-09）、scan 注册（K-11）、零拷贝交接全部修对之后，用户看到的仍是同一片色块，每一轮都像"没有改善"。如果一开始就用"整帧像素直方图"（`distinct` 个数 + 每个值的占比）而不是"看图/看日志结论"，这个 bug 会在第一小时被抓到。

### K-07 CA specialized variant 缺口：我们编的是未特化的 uber shader

- **症状**：`CA variant` 相关日志缺失；`Metal failed to load pipeline library: Could not open pipeline cache file: .../QuartzCore.framework/default.pipelinelib/pipelines.Adreno7c+Gen3(chip0x6030001,Redwood)`；画面"很多色块、贴图正常"，且 0 draw dropped / 0 pipeline refused / 0 draw failed、40 条 vertex descriptor 诊断——**pipeline 真的建出来了、draw 真的提交了，所以问题在 shader 内容**。
- **根因**：官方 `reference/metal` 原文把现象钉死了：QuartzCore 的 uber shader 只以 specialized variant 存在于 `default.pipelinelib`，而"the plug-in picks the variant by the pipeline's label"；`HakiosMetalCA` 还要给设备"its own opening of QuartzCore's pipeline library and a `targetDeviceInfo`：**without them the pictures came out as grey shapes**"。我们的 `redwoodmetal.m` 直接从 `-[_MTLFunction bitcodeData]` 编未特化 uber shader → 每个 draw 输出一个常量色。11-01 快照缺 `HakiosMetalCA.m`、`tools/ca-metallib.py`、`hakios_metallib.c` 和 `inject.c` 的 `CONFIG_CA_METALLIB`，`ca_metallib=` 也没设。
- **修法 / 结论**：`61cfbf8e`——用 `tools/apfs/apfs.py cat` 从原始 iOS 16.5 `system.apfs` 导出 `QuartzCore.framework/default.metallib`（1,014,208 B / 141 函数 / thin `MTLB` / 含 6 个 `fixed_*` uber shader）、`default.pipelinelib/functions`（3.58 MB / **451 个单函数 MTLB variant**）、`pipelines.desc`（1,593,060 B）；按官方 `ca-metallib.py` 配方生成 `out/ca-share/QuartzCore-default.metallib`（866,877 B / 141 函数，4 个 uber shader 换成特化 variant，回读校验通过）；把 `hm_ca_load()` / `hm_bitcode_for()` 移植成 `rwm_*` 接进 `newRenderPipelineStateWithDescriptor:error:`，`functions` / `pipelines.desc` 也放进 ramdisk `/redwood/share/ca-share/`（优先它、回退系统分区）。**不需要**改 `ca_metallib=` / `inject.c` / cmdline（cmdline 因此保持 329 B，避开 332 B 上限）。实测 `CA variant: 451 labelled variants, 986 pipelines`、前 20 个 pipeline label 各不相同且函数随 label 变化、`commit 120: 2800 draws recorded, 0 dropped`。
- **出处**：`gpu-fix-plan.md` 20 / 21；`docs/metal-migration-plan.md`「官方文档坐实 shader variant 缺口」与「从原始 IPSW 取回 CA 库并完成 variant 修复」；`补丁/patch_ca_variant.py`、`patch_ca_variant_fix.py`；归档 `ca-share/`（`qc-functions` 3,584,636 B、`qc-pipelines.desc` 1,593,060 B、`qc-original.metallib` 1,014,208 B、`QuartzCore-default.metallib` 866,877 B）。
- **别再犯**：`default.pipelinelib` 里只有 `functions` + `pipelines.desc`、没有任何 `pipelines.<GPU名>` —— **不崩 ≠ 画面对**，QuartzCore 拿到带 NSError 的 nil 后继续（`cbnz` 而非 assert），所以这条警告一开始被当成"非致命"正确、但同时被当成"无罪"就错了。

### K-08 "16.5 缺 `default.metallib` 所以 CA 只能走 GLES" —— 在我们镜像上不成立

- **症状**：官方文档（step 6/7）的结论是：16.5 的 QuartzCore 缺 `default.metallib`，CA 的 Metal 渲染器停在 `metallib_url != nil` 断言，所以窗口服务器只能留在 OpenGL ES。
- **根因 / 结论**：这是**上游那台机器**的状态，不是我们的。我们镜像里有 `QuartzCore.framework/default.metallib` 1,014,208 B（在）、`default.pipelinelib/pipelines.desc` 1,593,060 B（内容里就写着 `default.metallib`）、`AppleMetalGLRenderer.bundle/default.metallib` 1,111,748 B（274 模块，正是文档点名的那个）、`Metal.framework/default.metallib` + MTLECBE + MTLMeshShaderEmulator 都在。**这条"死路"在本机不存在**，CA 的 Metal 合成器值得一试。附带收益：CA 的 Metal renderer 有全部 ~90 个合成 function（GLES renderer 只有一半）。
- **出处**：`docs/gles-baseline-2026-11-04/Metal-对照文档-缺口清单.md` §三；`docs/metal-migration-plan.md`「3. 验证 CA 的 Metal 合成器可用」；`ca-share/` 文件清单。
- **别再犯**：**别拿上游的"不可能"当自己的结论**——先在**自己 rootfs** 上把文件点一遍（`AppleMetalGLRenderer` 的 274 个模块没有 `fixed_*`，坐实它就是官方说的"不匹配的库"）。

### K-09 供帧源记到了辅助附件（`colour 1`，`writeMask 0x0`）

- **症状**：`metal scan: frame 1 pixels first/mid/last` 全 `00000000`；而面板上其实有画面。`render pass: colour 0 load 2 store 1 format 80 texture 1125x2436` / `colour 1 load 0 store 1 format 80 ...` / `blend: attachment 1 ... writeMask 0x0`。
- **根因**：`gMetalFrameTexture` 记的是"最后 import 的全尺寸 drawable"（在 `-newTextureWithDescriptor:iosurface:plane:` 里记），而 CoreAnimation 每个 pass 有 **colour 0 / colour 1 两个 1125×2436 附件**，`attachment 1` 常 `writeMask 0x0` → 记到的是辅助附件。站点 `reference/metal` 也写过 "a second, non-linear attachment is in the pass"。
- **修法 / 结论**：`c256c08e`——render pass 构造后把 colour attachment 0 明确设为供帧源（构造发生在纹理 import 之后），另加 scan 表面回读诊断。修完后**源像素与 scan 表面回读逐像素一致**（frame 1 全 `00000000`、frame 2 全 `ffffff00`、frame 3 全 `00000000`）：拷贝链路忠实，链路无罪，问题在"源本身就是单色"。
- **出处**：`gpu-fix-plan.md` 19；`补丁/patch_scan_source.py`。
- **别再犯**：诊断时**同时读源和目标**是这条路上最省时间的一个决定——"源=目标"和"源≠目标"是两条完全不同的排查线。

### K-10 只采冷启动前 3 帧 → 采样偏差，连续三轮打错靶

- **症状**：`frame 1 census 0/2806272 nonzero`，于是下了"整帧全 0 / GPU 没把结果画进 colour 0"的结论；据此改了三轮（K-09 改供帧源、K-07 改 shader、`patch_frame_probe` 再改候选）。
- **根因**：`frame 4: candidate pass colour 0 row0 1125/1125 nonzero, first 0500ffff 0e00ffff 0d00ffff` —— 只有开机最初 3 帧（CA 初始化期）是空的，第 4 帧起整行都有画面。**上一轮结论作废**。
- **修法 / 结论**：`60c8ee5b` 一节明确写"那是我们只采前 3 帧造成的采样偏差"；`patch_cbextent.py` 后来把 census 从每 300 帧改成每 40 帧（"上一版整场只有 frame 1 一条 census，稳态画面什么样完全不知道 —— 这个盲区本身就是问题"）。
- **出处**：`gpu-fix-plan.md` 23.1；`docs/metal-migration-plan.md`「重要纠正：GPU 一直画得对，是帧没送到面板」；`补丁/patch_scan_register.py`、`patch_cbextent.py`。
- **别再犯**：**冷启动前几帧不代表稳态**。统计口径要写清楚"第几帧 / 每几帧一次 / 采样多少点"，并且**先看稳态再看首帧**。

### K-11 每帧重复 `op=1` 注册 + 返回值全丢 → 内核从不走零拷贝

- **症状**：`fb_scanout: ... nothing copied` **0 次**，而 `fb_flip: flip 1/2/3` 有 3 次 → 内核 swap 里 `scan == NULL`，走 `drawLayer() → flipPresent()`，DPU 仍读旧 framebuffer。
- **根因**：①`metal_scan_call` 的返回值全被 `(void)` 丢掉，注册失败也看不见；②**每帧都重复 `op=1` 注册**，而 `op=1` 会替换 `gScan` 并清 `gScanFresh`，正好与内核 swap 检查抢时机。`MiniIOScan(op=1)`（`MiniIOMobileFramebuffer.cpp:428`）有四种拒绝理由：surface 几何不对、没有连续物理段、`scanOwner` 不同、surface 不是内核预留的 scan 片。
- **修法 / 结论**：`60c8ee5b`（`patch_scan_register.py`）——给每次 scan 调用打 `call op N surface M -> ok/REFUSED`；注册改为"建立时一次、每帧只 `op=2` 标记 fresh"，内核从未接受过时每帧重试。实测：`call op 0 -> ok (1125x2436)` / `op 3 -> ok (w 2)` / `op 1 surface 4,5 -> ok` / `op 2 surface 4/5 -> ok（每帧只标记 fresh）`、`fb_scanout: 300: the display reads the picture itself at 0xae478000, nothing copied`、`metal scan: 300 frames handed over, 300 of them blitted from a drawable`。**这是 Metal 的帧第一次真正上屏**；此前所有版本画面都走旧 framebuffer，所以连改 shader / variant / 供帧源用户都觉得"没有区别"。
- **出处**：`gpu-fix-plan.md` 23；`docs/metal-migration-plan.md`「重要纠正…」与「零拷贝通路打通」；`补丁/patch_scan_register.py`。
- **别再犯**：**接口返回值不许 `(void)` 丢掉**，尤其是有状态机语义的（`op=1` 会清 `fresh`）。这类"两个写者抢一个标志位"的问题，只有把每步结果打进日志才看得见。

### K-12 在 `-commit` 就注册 scan 表面 → 违反"GPU 写完才 flip"

- **症状**：花屏 / 面板闪；帧注册了但 DPU 可能读到未完成的画面。
- **根因**：`metalscan` 最初在 `- (void)commit`（命令缓冲刚提交）就调用 `scan_call(1)` 注册，绕过了内核 `MiniIOSurfaceBeginDisplay` 的 completed-fence 等待。官方 `porting/display` 原文：compositor 在 command buffer **被调度**时就提交 swap，而不是 GPU 完成时，所以 display driver 必须等到"GPU 写完了 swap 之前交给它的所有东西"才能翻转；否则"the pipes scan a surface the GPU is still writing and the panel flickers"。
- **修法 / 结论**：`camtl=1` 那版把 `metal_scan_register` 移到 `[self waitUntilCompleted]` 之后（并把 `waitUntilCompleted` 幂等化）。正确顺序：`drawable → 渲染 → commit → GPU completed fence → blit 进 scan 面 → op=1 注册 + op=2 标 fresh → fb_scanout / fb_split`。内核显示层一行都不用改。
- **出处**：`docs/metal-migration-plan.md` 附录「一条必须吸收的要求」与「实施记录：metal3」；`补丁/patch_metal3.py`。
- **别再犯**：这条是**官方文档写明的硬要求**，不是推测；先照做，别等花屏了再回来补。

### K-13 GLES 兜底不能拆

- **症状**：按"停用 GLES hook"的方向改 `inject.c` 后，如果 CA 实际没切到 Metal，图层就画不出来。
- **根因**：`camtl=1` 原本的语义只是"跳过把 Metal 设备从 window server 移走"这一条 hook；`function_supported` / `compile_shader` 那套 GLES hook 是**兜底**，不是"GLES 专用包袱"。
- **修法 / 结论**：`patch_metal3_safe.py` 把 `inject.c` **恢复原版**；`metalscan=1` 默认关（对标 UniXNU 的 `sheng-fb-gpu=1`），只有 `drawable → scan` 整帧拷贝成功才 `op=1/op=2`，失败只计数打印、显示权留给 GLES（对标 "A failed copy is reported as failed; the display driver then falls back to its own path"）。
- **出处**：`docs/metal-migration-plan.md`「安全复查修正（2026-11-05 18:56）」；`补丁/patch_metal3_safe.py`。
- **别再犯**：`switch_render.py` 三档（`metal` / `gles` / `nogles`）里，`nogles`（`gl=0`）**只用于确认 Metal 独立性**——它没有画面兜底，日常别用。

### K-14 blit encoder 缺 `texture→texture`：34 次 SIGABRT

- **症状**：`6f7fac84` 真机**未进界面**，backboardd 连续崩溃 **34 次**；`-[RedwoodMetalBlitEncoder copyFromTexture:...toTexture:...]: unrecognized selector` → `NSInvalidArgumentException` → signal 6。根因不是设备发现（Metal 插件、RedwoodGPU、FD630 编译器、进程门控全部正常）。
- **根因**：CA 的 Metal 合成器用 `copyFromTexture:...toTexture:` 复合图层，而我们的 encoder 只有 `copyFromTexture:...toBuffer:`；11-04 那次"blit 已补齐"只覆盖了 buffer 相关调用，**texture→texture 是真实缺口**。缺口清单里更早的读数就是 `grep -c Blit redwoodmetal.m` = **0**。
- **修法 / 结论**：`d33f2b47`（`patch_blit_tex2tex.py`）用已有的 `mesa.texture_read` / `texture_write`（与 `metal_scan_frame` 同源）做整块拷贝，不引入新 encoder、不动 shader。崩溃点随后前移到 `generateMipmapsForTexture:`。
- **出处**：`docs/metal-migration-plan.md`「Metal 主路径首次真机与 blit 缺口（19:2x）」；`docs/gles-baseline-2026-11-04/Metal-对照文档-缺口清单.md` P0-1；`补丁/patch_blit_tex2tex.py`。
- **别再犯**：**"某个子系统已补齐"要按方法清单核，不能按一次成功调用核**。`MTLBlitCommandEncoder.h` 的方法面是有限的，一次对着头文件补完，比"一次开机解决一个 selector"便宜得多。

### K-15 一次开机只解决一个 `unrecognized selector` → 一次补齐 + 转发兜底

- **症状**：19:0x 崩在 `copyFromTexture:...toTexture:`（34 次），19:28 补上后又崩在 `generateMipmapsForTexture:`（28 次）。
- **根因**：插件继承 Apple 私有 `_MTL*` 类，任何既不在我们实现、也不在那些类里的 selector 都会 `NSInvalidArgumentException` + SIGABRT 掉 backboardd。项目注释早就算过：Apple 私有类上有 **343 个**协议不列出的 selector，其中 **72 个**会被本镜像直接发送且**不经能力探测**。
- **修法 / 结论**：两步——①`4ecb5dcb`（`patch_blit_complete.py`）按 iOS 16.5 SDK 的 `MTLBlitCommandEncoder.h` 一次补齐剩余 15 个方法（数据搬运变体转发到已有拷贝，mipmap / fence / optimize / indirect 类按"共享内存、单 mip 层"语义做空实现，Metal 二进制 213,464 B）；②`fe669054`（`patch_metal_fallback.py`）给 14 个 `RedwoodMetal*` 类加 `methodSignatureForSelector:` / `forwardInvocation:`，未实现的 selector 打印一次名字并返回 nil/0，`respondsToSelector:` 不受影响（运行时仍走真实方法列表，能力探测保持原答案）。效果：**首次进系统，0 unrecognized selector / 0 `metal: unimplemented`**。
- **出处**：`docs/metal-migration-plan.md`「blit 调用面补齐（19:42)」「版本错配排查 + 转发兜底（19:53)」；`补丁/patch_blit_complete.py`、`patch_metal_fallback.py`。
- **别再犯**：兜底是**为了拿到完整清单**（"开机后按 `metal: unimplemented -[Class selector]` 清单一次补齐真实实现"），不是终态。别把 silent nil 留在成品里。

### K-16 Metal 设备属性一写就全局可见 → SpringBoard 的 MPS 断言循环

- **症状**：`metal_props on` → SpringBoard 的 MPS 拿到半成品设备 → 断言 → **launchd 循环重启**。
- **根因**：`com.redwood.metal.plist` 是 `RunAtLoad=true`，开机自动跑 `metal_props on`；而 `IOAcceleratorES` 的属性一旦设置就**在 registry 里全局可见**——内核侧门控只能拦"谁有权设置"，**拦不住"谁有权读取"**。官方文档把这条写成 "a half-made device does not degrade, it aborts"，我们正好撞上。另外 `supportsFeatureSet:` 当时是 0 处实现（官方文档在 "CoreImage's limits" 里点名要它）。
- **修法 / 结论**：`redwoodmetal.m` 在 `initWithAcceleratorPort:` 按 `getprogname()` 做用户态门控：只放 `backboardd` + Metal 测试工具（`metal_test` / `metal_drv_test` / `metal_props` / `metal_caps` / `metal_dev`），其它进程（尤其 SpringBoard 的 MPS）返回 nil，`metal_all=1` 全放行；保留 `metal_profile=1`（已知安全能力档，避开 MPS 断言）。
- **出处**：`docs/gles-baseline-2026-11-04/Metal-对照文档-缺口清单.md` P0-4；`gpu-fix-plan.md` 第九章（521 / 532 / 574 行）；`补丁/patch_metal3.py`。
- **别再犯**：**"半成品设备不能给系统进程看见"**——门控的第一只小白鼠绝不能是窗口服务器。

### K-17 内核把 `metal` 当布尔，没有分级

- **症状**：`metal_props on` 一开，**之后启动的所有进程**都拿到设备（而不是只有被允许的）。
- **根因**：内核只把 `metal` 当布尔（`MiniIOMobileFramebuffer.cpp:1489`、1600 附近），而官方文档 step 7 的要求是分级：`metal=1` 只给 metal_test、`metal=2` 除窗口服务器、`metal=3` 才给所有人。
- **修法 / 结论**：`patch_metalgate.py` 的分级门控（metal=1/2/3），cmdline 用 `metal=2 metal_clients=1`（metal_props 自己的门）+ `metal_profile=1`。另外我们的属性是运行时 `IOAcceleratorES::setProperties` 写进 registry 的，`metal_props off` 立刻对新进程生效、不用重启——这一点比官方"boot-arg 一次性开、要重启才能关"强。
- **出处**：`docs/gles-baseline-2026-11-04/Metal-对照文档-缺口清单.md` P0-4 / §三末段；`docs/metal-migration-plan.md`「1. 让 CA 真正选 Metal renderer」「第一版（metal1）现状」。
- **别再犯**：能力开关别做成全局布尔——**"谁能设置"和"谁能读到"是两个不同的门**。

### K-18 版本错配：以为上了机，其实加载的是旧 payload

- **症状**：用户报"上次无法正常开机"；19:42 补齐 blit 的 `4ecb5dcb` 其实**从未上机**，旧日志里的 `generateMipmapsForTexture:` 崩溃是上一轮已修的问题。
- **根因**：U 盘上同时存在多个 `payload-*.bin` / 旧 `klog.txt`，一次"改名 payload.bin"改错了对象。
- **修法 / 结论**：用**三处**交叉核对确认到底跑的是哪一版——① `klog.txt` 头（`ramdisk size 9a0000`）；② `plugin image built`（只有 18:54:48 / 19:28:07）；③ `stage.txt`（`payload size 0x1c1aa00` = 29,469,184 B）。后来每轮用 `patch_payload_ramdisk.py` 按固定顺序换 ramdisk（先滚 `payload-previous.bin`、写新文件、fsync、整份回读比对、在 `H:/xxnnuu/out` 留永久备份）。
- **出处**：`docs/metal-migration-plan.md`「版本错配排查 + 转发兜底（19:53）」；`补丁/patch_payload_ramdisk.py`、`switch_render.py`。
- **别再犯**：**"上机结果"必须能和某个 sha 对上**。日志里永远先找 `plugin built` 时间、`ramdisk size`、`payload size` 三样，再谈现象。

### K-19 `klog.txt` 不截断 + 盘上堆 payload：分析被污染

- **症状**：分析里出现"根本没发生过的崩溃"。
- **根因**：`klog.txt` 是**不截断**写的，旧启动的行会留在后面；每轮还在盘上多留一个 `payload-*.bin`，"很容易启动错的那个"——19:42 的版本就是这样没被测到。
- **修法 / 结论**：写盘后固定跑 `clean_usb.py`（默认 dry-run，`--apply` 才动）：把 `logs` 归档到 `H:/xxnnuu/logs/usb-<时间戳>/`、镜像归档到 `out/usb-archive/`（只有当盘上没有相同副本时），**验证归档成功后才删除**；FAT32 可移动盘没有回收站，归档就是唯一的 undo。保留清单：`payload.bin`、`payload-gles.bin`（已验证的 GLES 冷备）、`payload-previous.bin`（一代滚动）、`loader.efi` / `judyln-run.efi` / `judyln.tag` / 两个备用 loader / `README-启动盘说明.txt`。
- **出处**：`补丁/clean_usb.py` 头部说明；`docs/metal-migration-plan.md`「写盘后已按约定跑清理」多处。
- **别再犯**：**日志不截断 = 日志不可信**。每轮开始前先清盘，比事后解释"这条日志是哪一版的"便宜得多。

### K-20 两个被证伪的假设（省下两次改错方向）

- **症状 / 假设**：①"很多色块而贴图正常" → 猜 `render pass` 只实现 `MTLLoadActionClear`，`DontCare` 的 tiled pass 未绘制区域保留了 tile 旧内容；②"Metal 侧的 `libredwoodair.dylib` 是独立 Mesa 实例，`FD_MESA_DEBUG=sysmem` 可能因 dlopen 顺序没生效"。
- **结论**：①`678e7d9a`（DontCare 也清屏）**真机没有区别**——24 行 render pass 诊断显示主屏 pass 多为 `Load`/`Clear`，DontCare 只占少数，假设证伪；②归档日志行 1819 的 `FD_MESA_DEBUG=sysmem` 早于行 2201 的 Metal 编译器库加载（glenv 在 backboardd constructor 就 setenv），**竞态不成立**，`colordiag` 的强制 setenv 只是双保险，不必改 `inject.c` / cmdline。
- **修法 / 结论**：①保留"`DontCare` 清屏"这个正确性改动（DontCare *允许*任何初始值，清它是合法的；`Load` 保持语义），但**别指望它修颜色**；②sysmem 通过 `dlopen` 前强制设置即可，作为双保险。
- **出处**：`gpu-fix-plan.md` 18（`补丁/patch_render_pass.py`）；`docs/metal-migration-plan.md`「两份官方文档对照与 render pass 修复（20:47)」。
- **别再犯**：**证伪也要记下来并写清依据**——这一轮真正的产出不是修复，而是"拿到了决定性数据：源本身整帧单色"（见 K-09）。

### K-21 `handoff 32 ms` 是纯调试开销，不是渲染成本

- **症状**：帧时间 ≈102 ms（`replay 70 + handoff 32`；`README.md` §1 的说法是"已定位到最后 **102 ms** 的来源"），容易把 32 ms 当成渲染成本、继续去优化渲染。
- **根因**：`metal_scan_enabled()` 分支里每帧都 `[self waitUntilCompleted]` + `metal_scan_frame()`，后者把整屏 1125×2436（**11 MB**）`texture_read` 到 scratch 再 `texture_write` 到扫描面（`read 14 / write 17 ms`）；三个候选各读一行的探针也每帧都在跑。帧级样本：`frame 360 timing: replay 70.1 ms (prep 0.1, render_draw 70.0), gpu wait 0.6, handoff 31.6`。
- **修法 / 结论**：画面修好后 `metalscan=0` 可以直接拿回 32 ms（帧时间回落到 ~70 ms 量级）；**这条通路在归档时仍然是"CPU 整帧往返"**（P1-4 未修），正确的下一步是改成 GPU `resource_copy_region`，去掉 11 MB×2 的 CPU 流量。
- **出处**：`gpu-fix-plan.md` 32.1；26.4 的 P1-4 行；28.5 的 `metal scan: frame N timing: read X ms, write Y ms`。
- **别再犯**：**把"仪表开销"和"被测对象的开销"分开记**。每次加探针都要问一句"这个探针自己多贵"。

### K-22 帧间隔是 500 ms 的整数倍 = 内核 `SWAP_GPU_MS` 超时指纹

- **症状**：08:00 那版 20 帧 / 40 s = 0.5 fps，帧间隔 9.360 / 4.248 / 4.907 / 2.697 / 2.010 / 0.505 / 0.499 s，**几乎是 500 ms 的整数倍**。
- **根因**：不是 GPU（整场 40 s 只花 167 ms = 编码 66 + flush 101）、也不是 CPU 拷贝绝对量，而是"一帧被切成 N 个 render pass"的固定开销叠加内核侧 `SWAP_GPU_MS = 500` 的 `MiniIOSurfaceBeginDisplay` 阻塞（`MiniIOMobileFramebuffer.cpp:87, 2633`，最多再叠 500 ms/帧）。
- **修法 / 结论**：先修 K-01（每 draw 一个 pass），内核 500 ms 那一项**故意没动**——因为它需要重编内核并替换 payload 的 kernel 条目，而帧时间大概率已经回到几十毫秒。这条"知道但不动"的判断要写进记录（26.6 明说了"不是遗漏"）。
- **出处**：`gpu-fix-plan.md` 28.2 / 26.4（P1-6）/ 26.6。
- **别再犯**：**间隔量化为某个固定周期的整数倍，就是"某处在等超时"**——先找那个常量（这里是 500 ms），别去优化渲染。

### K-23 census 把行尾 padding 当像素 → 统计口径错，结论跟着错

- **症状**：`frame 2 census 2740500/2806272 nonzero, 65772 differ` 被解读成"最后一个 draw 留下 2.3% 像素"。
- **根因**：census 用 `total = (row/4)*height = 1152*2436`，而每行只有 **1125** 个有效像素 + **27** 个 padding `uint32`（scratch 复用后的残留）。`(1152-1125)×2436 = 65772`、`2,806,272 - 65,772 = 2,740,500` —— **两个数字都对得上**。也就是说：**所有有效像素 100% 是清屏色 `00ffff00`，一个 draw 的结果都没留下**，那 65,772 个"不同像素"全是行尾垃圾。这比原判断更严重，也更支持 K-06。
- **修法 / 结论**：census 改成只统计 `width*height` 个有效像素、按 padding 后的 stride 索引（`patch_userland_perf.py`）。
- **出处**：`gpu-fix-plan.md` 26.3；`补丁/patch_userland_perf.py` 头部。
- **别再犯**：**统计口径要先自证**（每行多少有效像素、stride 多少）——`differ` 正好等于 `27×height` 这种"太整齐"的数字，本身就是口径错的信号。

### K-24 `PROF geom` 探针双重偏移，把正常索引报成"索引错"

- **症状**：`PROF geom` 打出 `0 48768 0 0 0 0`，被当成"索引数据错"，据此判"问题在更上一层"。
- **根因**：探针自己的 bug——`__ix = rwa_buffer_map(...) + draw->index_buffer_offset` **已经包含了 offset**，打印时又加了 `index_start`，等于偏移两次，读到的是索引后面的顶点/half-float 数据。`index_range()` 从同一块内存算出的 `min 0 max 3` / `min 0 max 15` 才是真索引范围（四边形的 4 个顶点 / 16 个顶点）。
- **修法 / 结论**：去掉重复偏移、补打印 `index_buffer_offset`、加印顶点流 0 的前 8 个 float。修完后真索引是干净的 `0 1 2 2 3 0`（`off 432 min 0 max 3 bias 0 generated 0 streams 2 used 2`）。
- **出处**：`gpu-fix-plan.md` 31.4；`README.md` §6 最后一条；`补丁/patch_prof_bind.py`、`patch_cbextent.py`。
- **别再犯**：**探针自己也要有"已知答案"的对照**——`min 0 max 3` 和 `max 48768` 同时存在时，先怀疑探针。

### K-25 `draw->vertex_streams[0].buffer` 是 NULL，顶点转储要按 `stream_mask` 遍历

- **症状**：`PROF v0:` 打印为空，"四个角的数据没拿到"。
- **根因**：`draw->vertex_streams[0].buffer` 在该路径下为 NULL；真正被 fetch 的流是 `vstate.stream_mask` 里置位的那些，**索引不一定从 0 开始**。
- **修法 / 结论**：`883e82c8`（`patch_cbextent.py`）改成按 mask 遍历，分三类打印：`PROF elem N: buffer/off/fmt/attr`（`bind_vertex_elements_state` 实际收到的表）、`PROF strm K: off/stride/bytes/pervert`、`PROF v0..v3:`（每条流前 4 个顶点的全部浮点）。**这一版没上机**，所以四个角的数据归档时仍没拿到。
- **出处**：`gpu-fix-plan.md` 32.4；`README.md` §3「未解决①」最后一段；`补丁/patch_cbextent.py`。
- **别再犯**：Mesa 的 `draw` 结构里"第 0 条流"不一定存在——**按 mask / count 遍历，不要按 0 遍历**。

### K-26 半个三角形（归档时未解）

- **症状**：24×48 字符缩略图是**从左上角到右下角一条直线切开的半个屏**（左下填充）；census 稳定为 `1370250 / 2740500`（**正好一半**）、只有 2 个颜色值（`0000ffff` 背景 / `0000ff00` 画出来的东西）；第 3 帧干脆只有 1 个值。
- **已排除**：
  - **索引正常**：`0 1 2 2 3 0`、`min 0 max 3`、`bias 0`、`generated 0`、2 条顶点流（K-24 修正后）。
  - **背面剔除已排除**：`air_metal.c:6407` 建默认光栅化状态时就是 `PIPE_FACE_NONE`，不做背面剔除。
  - **不是 stride 错**：stride 错会是剪切/斜切（整行平移、行内填充数不随行号单调增），不会正好一半。
  - **不是性能修复的副产品**：`c6cb54a2` 那版缩略图与 `2e9f6733` 完全相同（31.4：「本版仍是完全相同的对角线半三角」），所以这是个独立故障。
- **唯一合理的解释**（归档时的假设，未验证）：消失那个三角形的三个顶点里**有一个是坏的**（NaN / w≤0 / 与另一角重合）→ 那个三角形退化成零面积。`883e82c8` 已经加了 `PROF elem` / `PROF strm` / `PROF v0..v3` 探针，但那一版**没有上机**，四个角的数据没拿到。
- **出处**：`README.md` §3「未解决①」；`gpu-fix-plan.md` 30.3 / 31.4 / 32.4（含判定表）。
- **别再犯**：下一轮先跑 `payload/883e82c8.bin` 拿四个角的浮点——**先证伪"某个角是坏的"再动手改几何**。若四个角都正常且互不相同，判定表指向 `draw_vbo` 的 `start / count / index_bias` 与 a6xx 的 `max_indices` 钳制。

### K-27 Metal App 仍然无法用 GPU（转 Metal 的初衷）

- **症状**：CA 自己已经走 Metal 了，但普通 Metal 程序仍然用不上 GPU。归档时这条被列为"未解决③"。
- **根因**：未定性。资料里能查到的相关缺口是：`MTLFence` / `MTLEvent` 是空壳（`updateFence:afterStages:` / `waitForFence:beforeStages:` 直接 `(void)` 返回，`redwoodmetal.m:4964-4970 / 5757`；`MTLEvent` 完全不存在，跨 command buffer 的同步靠"顺序提交"糊过去）、多采样 resolve 未实现（`supportsSampleCount` 只能回 NO；`redwoodmetal.m:2246-2250、4229`）、`newLibraryWithURL:` / `newLibraryWithData:` / `newDefaultLibrary` 0 处实现、heap 名存实亡、`supportsFeatureSet:` 缺失、内核没有 presented/dropped 计数。「（原记录未明确）」具体是哪个 App、哪条报错。（以上缺口与"Metal App 不能用 GPU"之间的因果**是本文的推断，原始记录没有下这个结论**。）
- **修法 / 结论**：未修；这也是路线归档的原因之一。
- **出处**：`README.md` §3「未解决③」；`docs/gles-baseline-2026-11-04/Metal-对照文档-缺口清单.md` §二（P0-2 / P0-3 / P0-5 / P1-6 / P1-7 / P1-8）。
- **别再犯**：**"窗口服务器能画"和"通用 Metal 可用"是两件事**。验收标准要分开写，否则会把"CA 跑通"误当成"路线达成"。

### K-28 缺口清单：五件配套缺一件，CA 就退

- **症状**：一开 Metal 就撞 `unrecognized selector` / 断言 / 画面不对。
- **根因 / 内容**（对照官方 `docs/metal-plan.md` + `docs/air.md`）：
  - **P0-1 Blit 命令编码器 0 处实现**（`grep -c Blit redwoodmetal.m` = 0）；CA 的上传/拷贝/清屏全走 blit，没有它 CA 即使初始化成功也画不出第一帧。
  - **P0-2 `MTLFence` / `MTLEvent` 是空壳**。
  - **P0-3 多采样 resolve 未实现**（`resolveTexture` 只记录不解析）。
  - **P0-4 没有分级门控**（见 K-16 / K-17）。
  - **P0-5 `supportsFeatureSet:` 缺失（0 处）**；其余 limits 都有（`dedicatedMemorySize` / `sharedMemorySize` / `isLowPower` / `isRemovable` / `isHeadless`）。
  - **P1-6 presented / dropped 帧计数没有**（内核只有 vsync 时间与计数，`MiniIOMobileFramebuffer.cpp:1249`）。
  - **P1-7 库对象不由我们实现**（见 K-07）。
  - **P1-8 heap 名存实亡**（`newHeapWithDescriptor:` 有方法没有分配器）。
- **修法 / 结论**：建议顺序是①门控先行（先只给 `metal_drv_test`）②补 blit 最小集（buffer↔buffer、buffer↔texture、fill）③补 presented/dropped 计数④fence/event 实体化（可先用单队列串行 + 计数器模拟接口语义）⑤以上齐了再给 backboardd 开门，失败就 `off` 回退。实际执行时顺序被打乱（先开门再看画面），吃了 K-14 / K-15 的亏。
- **出处**：`docs/gles-baseline-2026-11-04/Metal-对照文档-缺口清单.md` §二 / §四。
- **别再犯**：**先按官方 step 表把配套补齐，再开门**。"一次开机只前进一个 selector"的成本远高于"对着 SDK 头文件一次补完"。

### K-29 构建/回退环境的 5 个小坑（README §6 原样记录）

- **症状 / 根因 / 结论**：
  1. `wsl -lc "..."` 里 `$VAR` 会被 shell 吞掉 → **一律用字面路径**。
  2. `build_metal.sh` 是 CRLF，`bash /mnt/c/...` 会报 `$'\r'` → 用 `wsl -d Hackios -- bash -lc "..."` 内联。
  3. `mk-mesa.sh` 才做 `tools/mesa/air` → `mesa-25.0.7/src/compiler/air` 的 `cp -r`；直接 `ninja libredwoodair.dylib` 编的是**旧副本**，必须先跑 `mk-mesa.sh`（`AIR=1`）。
  4. `nir_intrinsic_instr` 在这棵树里**没有** `num_srcs`、**没有** `dest`，要写 `i->def.bit_size`，源直接 `i->src[0]` / `i->src[1]`。
  5. prof 计时块必须放在 `#include "air_metal.h"` **之后**，放前面会 implicit declaration 报一串错。
- **出处**：`README.md` §6「踩过的坑（避免重复）」；第 4 条另见 `gpu-fix-plan.md` 32.3。
- **别再犯**：增量编译"成功"不代表编到了你改的那个文件——**每次重编都要在 ninja 输出里看到 `Compiling ... air_metal.c.o` + `Linking ... libredwoodair.dylib`**（26.5 / 27.4 都是这么核的，库 sha 从 `fb122d8f` → `6ef944e5` → `4707ab2b`）。

---

## 五、已解决（有数据闭环）

| 项 | 关键数字 | 版本 |
|---|---|---|
| 每 draw 一个 render pass | `fb new 1 same 8`；surface 常驻后不再重建 | `c57d583e` |
| 常量缓冲整块上传 | `cbuf 601.1 ms / 6153 KB (9.8 MB/s)` → `67.2 ms / 704 KB (10.5 MB/s)`；replay **275 → 70 ms**；**9.5 fps**；0 崩溃 | `c6cb54a2` |
| per-draw `flush+fence` | `2,039,445 us / 4298 calls` → `4 us / 64 calls`；整场 GPU 0.12 s 编码 | `606eeef9` |
| 延迟销毁 use-after-free | backboardd 崩 20 次（18×sig11 / 1×sig6）→ **0 崩溃** | `0a97ea01` |
| 每个 draw 重复清屏 | 97.7% 像素 = 清屏色 → clear 每 pass 只做一次 | `aa4883ce` |
| CA specialized variant | 451 variants / 986 pipelines；`2800 draws recorded, 0 dropped` | `61cfbf8e` |
| 供帧源（colour 0） | 源与 scan 回读**逐像素一致** | `c256c08e` |
| scan 注册与零拷贝上屏 | `op 0/3/1/2 -> ok`；`nothing copied`；`300 frames handed over, 300 blitted` | `60c8ee5b` |
| blit / selector 面 | 34 次崩溃 → `copyFromTexture:toTexture:` → 一次补 15 个方法 → 转发兜底后**首次进系统**，0 unrecognized selector | `d33f2b47` → `4ecb5dcb` → `fe669054` |
| Metal 设备门控 | 按 `getprogname()` 只放 backboardd + 测试工具；`metal=1/2/3` 分级 | `patch_metalgate.py` / metal3 |
| 版本错配定位 | klog 头 + `plugin built` + `stage.txt` 三处交叉核对 | 19:53 那轮 |

---

## 六、归档时仍未解决

1. **半个三角形**（最致命）。census 稳定 `1370250 / 2740500`、2 个颜色值；索引正常、无背面剔除、非 stride 错 → 只剩"某个角坏了"这一未验证假设（K-26）。
2. **`883e82c8` 从未上机**：`cb_extents()`（预期把 70 ms 再压到 5–15 ms）和四个角的顶点转储都没有实测数据。归档时 U 盘上就是这一版。
3. **`handoff 32 ms` 是调试开销**，画面修好后 `metalscan=0` 可拿回；但"整帧 11 MB CPU 往返"这条通路本身（P1-4）没改成 GPU 拷贝。
4. **Metal App 仍然无法用 GPU**（K-27，转 Metal 的初衷）。
5. `gpu-fix-plan.md` 26.4 里明确"未修"的其余几项：
   - **P1-5** 三候选启发式每 commit 3 次 `texture_read` + malloc/free，按"第 0 行非零最多"选源（`redwoodmetal.m:5083-5156`）——可能选错中间附件，保留供诊断。
   - **P1-6** 内核 `SWAP_GPU_MS = 500` 的 `MiniIOSurfaceBeginDisplay` 阻塞（`MiniIOMobileFramebuffer.cpp:87, 2633`）。
   - **P2-9** `rw_print` 每条 `fflush(stdout)`，串口抖动（`redwoodmetal.m:542`）。
   - **P2-10** commit 后 `_work` 不 `removeAllObjects`；`static scratch` 无锁（`redwoodmetal.m:5030, 5065`）——当前单 CB 路径无害。
6. **官方那四条硬要求的对应关系核过，但没做对照验证**（20:47 那轮）：8 位 BGRA 帧缓冲 / 默认 sysmem / 附件的格式·行填充·load-store 参与渲染模式选择 / 换帧前等 GPU 完成 —— 我们的对应物是 freedreno 的 `FD_MESA_DEBUG=sysmem`（无 `nocb`）、`waitUntilCompleted`（已做）、color attachment 日志证实为 format 80。"format 80 + sysmem"是否就是 CA tiled 附件的正确模式，原始记录没做对照（原记录未明确）。
7. **官方数字不能当我们的验收**：上游在 POCO X5 Pro 5G（Adreno 642L）上是 `swipes 100–104` / `scroll 89–91` / `home 92` / `frames over 16.7 ms 4%`，LG G7（Adreno 630）上这条路线最好只到 **9.5–10 fps**，两者不可比。

---

## 七、如果以后要捡回这条路线

### 7.1 先做的事（按顺序）

1. **上机验证最后一版**：把 `payload/883e82c8.bin`（30,702,080 B）写到 U 盘，看 `PROF elem` / `PROF strm` / `PROF v0..v3` —— 四个角里有没有一个 NaN 或与另一角重合。这是半个三角形唯一的未验证假设。
2. **判定**（判定表见 `gpu-fix-plan.md` 32.5）：
   - `PROF cbuf` 的 `ext` 是个小值、`want` 跟着变小 / `replay` 掉到 5–15 ms、`cbuf < 3 ms` → K-03 成立，然后关 `metalscan`，预计 60 fps 量级。
   - `ext 4294967295` → offset 是算出来的，维持 64 KiB，另找索引化 UBO 的界。
   - `PROF v1` 与 `v0` 或 `v2` 数值相同 → 顶点 fetch 落错位置，查 stride / 元素 offset。
   - `PROF v1` 有 NaN 或 w≤0 → 那个角被裁掉，查顶点着色器对 clip 空间的变换。
   - 四个角都正常且互不相同 → 几何无辜，转去查 `draw_vbo` 的 `start / count / index_bias` 与 a6xx 的 `max_indices` 钳制。
3. **画面修好后才做**：`metalscan=0` 拿回 32 ms（K-21）；然后把整帧 CPU 拷贝改成 GPU `resource_copy_region`（P1-4）。
4. **再往后的账**：fence/event 实体化、MSAA resolve、`supportsFeatureSet:`、presented/dropped 计数、heap——才谈得上"Metal App 能用 GPU"（K-27 / K-28）。

### 7.2 恢复构建环境

| 项 | 值 |
|---|---|
| WSL 发行版 | `Hackios`（补丁脚本里的路径是 `\\wsl.localhost\Hackios\...`，README 里写 `wsl -d Hackios`） |
| 工程目录 | `/root/dipper-xnu/work/hackios` |
| Mesa AIR 源码落位 | `源码/mesa-air/` → `.../tools/mesa/air/` |
| 用户态源码落位 | `源码/userland/` → `.../userland/src/` |
| Mesa 构建 | `cd /root/dipper-xnu/work/hackios && AIR=1 bash tools/mk-mesa.sh`（**它才做 `cp -r` 到 `mesa-25.0.7/src/compiler/air`**） |
| 内核侧 | `59624b79`（清理版，全程未再改） |
| bootdisk | `fc33c380`（未改） |
| payload 大小 | 30,702,080 B（后期各版只换 ramdisk，ramdisk 11,325,440 B；日志里写作 `size ad0000`，原文就这样记的） |
| cmdline | 329 B / 328 B 两代，**上限 332 B**（用户态 `sysctl kern.bootargs` 的截断线，`switch_render.py` 里有断言） |
| 打包 | `mkapfs.py -z --plain fw -o /root/sda-boot/root-dbuf.apfs redwood=/root/sda-boot/rootx`，再用 `tools/patch_payload_ramdisk.py` 把 ramdisk 换进 payload |
| 编译用户态 | README §6 第 3 步写的是 `xnu-clang ... -dynamiclib -o obj/libredwoodmetal.dylib src/redwoodmetal.m src/redwooddrawable.m`（并指向 `gpu-fix-plan.md` 第三十二章的完整命令）。**但**：归档版 `gpu-fix-plan.md` 文本里只留下 `AIR=1 bash tools/mk-mesa.sh` 这一步，没有 `xnu-clang` 那条命令；而更晚整理的完整版 `H:\xxnnuu\docs\gpu-fix-plan.md`（12,753 行，含更新轮次）第 106 章记着「`xnu-clang` 这个包装器**不存在**（文档里那条命令是历史写法）」，等价命令是 `clang++ -target arm64-apple-ios16.0 -isysroot $SDK -O1 -fobjc-arc -fuse-ld=/usr/bin/ld64.lld-18 -Wl,-arch,arm64 -Wl,-platform_version,ios,16.0,16.5 -framework Foundation -framework IOKit -framework Metal -lobjc`，少了 `-platform_version` 时 ld64.lld 会报 `must specify -platform_version`。**捡回前先确认这条是否仍然成立。** |

产物 sha256 前缀（`README.md` §7，与 `gpu-fix-plan.md` 的记录一致）：

```
883e82c83cacd75a   c6cb54a225d21f1d   009e047312526efb
2e9f6733b63b8d05   c57d583e174b3237
```

三个库本体（比源码更直接的回退材料，`二进制/lib/`）：`libredwoodair.dylib` 9a218c85 / `libredwoodmetal.dylib` 9e16daaf / `RedwoodMetal.bundle/RedwoodMetal` b2e96bf0。

**GLES 基线 = `007ace026f0f2969`**，两份相同备份：`H:/xxnnuu/out/payload-safe.bin`（29,460,368 B）、`H:/xxnnuu/out/payload-before-metal-190533.bin`（29,469,184 B，byte-identical 前缀）。恢复到 GLES **不需要**这个归档目录。切换用 `switch_render.py show|metal|gles|nogles`（只改 cmdline，GLES 代码始终留在 ramdisk 里）。

### 7.3 这套车间的既有约定（别推翻）

- 每轮：改源码 → `mk-mesa.sh` 增量重编（看 ninja 有 `air_metal.c.o` + 重链）→ 打包 ramdisk → `patch_payload_ramdisk.py` 滚 `payload-previous.bin` + fsync + 回读 → 写盘 → `clean_usb.py --apply` → 开一次干净启动 → 只分析这一次的 klog。
- 日志先核三样：`plugin built` 时间 / `ramdisk size` / `stage.txt` 的 `payload size`。
- 一次只改一类东西（要么仪表，要么行为），否则无法归因。这条被违反过一次：`606eeef9` 一轮改了三处（去 per-draw 等待 + 缓存 boot-arg + census 口径），崩了以后不能立刻排除"是那两处小的引起的"。反过来，26.6 明确写「clear-once（P0-2）尚未拿到真机日志，两个色块修复叠在一起会无法归因」，所以故意没把 P0-3 塞进同一轮。

### 7.4 已知坑清单

见本文 §四 K-01 ～ K-29。要特别提醒的三条：

1. **别再从"着色器 / 图像格式"入手**——这两个方向已经各打偏一次（K-07 修好了但画面没变、K-20 证伪）。
2. **先看稳态图**（census 用 `distinct` + 各值占比 + 缩略图），别只看前几帧（K-10 / K-23）。
3. **接口返回值不许 `(void)` 丢掉**，仪表不许比被测对象还贵（K-11 / K-21）。
