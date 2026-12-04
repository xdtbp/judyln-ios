# Metal 渲染路线归档（2026-11-05 18:06 → 2026-11-06 12:30）

> **归档原因**：2026-11-06 12:28，决定停止 Metal 路线，主线全面回归 GLES。
> 本目录保存 Metal 路线的全部源码、补丁、payload、文档与日志，保证随时可以原样恢复。
>
> **恢复 GLES 不需要本目录**——GLES 基线一直存在，见 §5。

---

## 1. 一句话总结

Metal 路线把 CA（CoreAnimation）从 GLES 切到了自制的 Metal 后端，**跑通了、画面出来了、帧率从 0.4 fps 提到 10 fps 并已定位到最后 102 ms 的来源**，
但**画面始终是「整屏四边形只剩半个三角形」**，该问题到最后归档仍未被解决。

---

## 2. 时间线与每一版的实测结果

| 时间 | 版本 sha | 做了什么 | 实测结果 |
|---|---|---|---|
| 11-05 18:06 | — | 决定放弃 GLES，全面转 Metal（详见 `文档/metal-migration-plan.md`） | — |
| 11-05 19:00 | `007ace02` | GLES 安全版（**当前回归的基线**） | 进界面，帧间隔中位 31.7 ms（约 31 fps），0 panic |
| 11-05 18–24 | `be297011` 等 | metal1/3/safe：CA 发现链、用户态门控、fence 后注册、drawable→scan blit | 画面仍由 GLES 渲染，Metal 只被"看见" |
| 11-05 深夜 | — | scan 注册修复（`op=1` 注册一次 + `op=2` 标 fresh） | 首次出现 `fb_scanout: 300 ... nothing copied`，帧真正上屏 |
| 11-06 早 | `0a97ea01` | 延迟销毁 surface（修 use-after-free） | **0 崩溃**，但仍 0.5 fps |
| 11-06 10:46 | `c57d583e` | batch 化：surface 按 texture 常驻，draw 结尾不再解绑 | 色块依旧，滑动桌面多次软重启 |
| 11-06 11:15 | `2e9f6733` | 纯仪表化：`rwa_render_draw` 切四段（surface/fb/bind/draw） | 定位到 `bind` 占 273/275 ms |
| 11-06 11:26 | `009e0473` | `bind` 再切七段（vp/state/shader/vbuf/texF/texV/clear） | `texF 176 + texV 96 = 271.9 ms`，其余五段合计 < 1 ms |
| 11-06 11:38 | `c6cb54a2` | **修复常量缓冲整块上传** | **275 ms → 70 ms，约 10 fps，0 崩溃** |
| 11-06 11:58 | `883e82c8` | `cb_extents()` 从 NIR 取真实读取窗口 + 顶点转储 | **未上机验证**（归档时盘上就是这个版本） |

---

## 3. 已解决 / 未解决

### 已解决，且有数据闭环

**① 每 draw 一个 render pass（色块 + 卡顿的一半原因）**
`rwa_render_draw` 每 draw `create_surface` + 结尾 `set_framebuffer_state({0})`。Gallium 的 batch 以 framebuffer state 为键、
`util_framebuffer_state_equal` **按指针**比较 surface → 每 draw 一个独立 render pass，整屏 11 MB tile store，
且下一 pass 的 load 不接上一 pass。修法：surface 按 texture 常驻、draw 结尾不解绑、销毁前先摘绑定（`c57d583e`）。

**② 常量缓冲每次绑定整块 memcpy（卡顿 97% 的原因）**
- `nir_air.h:118`：`air_resource.size` = `air.buffer_size when given, else 0`；CA 的 specialized variant 大多没有这个 metadata → `r->size == 0`。
- `bind_stage()` 的 `user_buffer` 分支 `want = r->size ? r->size : left`，size=0 时退回**整个 CA uniform buffer 的剩余字节（MB 级）**。
- `freedreno_state.c:111 upload_user_buffer()` 用 `u_upload_data(..., cb->buffer_size, ...)`，由 `fd_set_constant_buffer` **每次绑定都调用**。

修复：`want` 钳到 `MIN2(left, 65536)`（`c6cb54a2`）。实测 275 → 70 ms。
**上传速率是硬上限约 10 MB/s**（9.8 与 10.5 MB/s 两版同速率，成本严格等于字节数），所以只能减字节，
于是有了 `cb_extents()`（`883e82c8`，未验证），预期再降到 5–15 ms。

**③ 延迟销毁导致的 use-after-free**
`perf26` 去掉 per-draw fence 后崩 20 次（`malloc: Incorrect checksum ... Corrupt value: 0x80000000ffffffff`），
因 `surface_destroy` 在 GPU 仍引用时释放。`patch_air_deferred.py` 延迟销毁后 0 崩溃。

### 未解决

**① 半个三角形（归档时仍存在）**
24×48 字符缩略图是**从左上角到右下角一条直线切开的半个屏**，census 稳定为 `1370250 / 2740500` 正好一半、只有 2 个颜色值。
排除过程：
- 索引正常：`0 1 2 2 3 0`、`min 0 max 3`、`bias 0`、`generated 0`、2 条顶点流。
- 背面剔除已排除：`air_metal.c:6407` 默认光栅化状态 `PIPE_FACE_NONE`。
- 不是 stride 错：stride 错会是剪切（整行平移、行内填充数不随行号单调增），不会正好一半。

**唯一合理的解释：消失那个三角形的三个顶点里有一个坏的（NaN / w≤0 / 与另一角重合）。**
`883e82c8` 已经加了 `PROF elem` / `PROF strm` / `PROF v0..v3` 探针（按 `vstate.stream_mask` 遍历，因为
`draw->vertex_streams[0].buffer` 是 NULL），但这一版**没有上机**，所以四个角的数据没有拿到。

**② `handoff 32 ms` 是纯调试开销**
`metalscan=1` 分支每帧 `[self waitUntilCompleted]` + 把整屏 11 MB `texture_read` 到 scratch 再 `texture_write`
到扫描面（read 14 / write 17 ms）。画面修好后 `metalscan=0` 可以直接拿回。

**③ Metal App 仍然无法用 GPU**（这是当初转 Metal 的核心理由，尚未达成）

---

## 4. 目录说明

```
归档_metalapi/
├── README.md                  ← 本文件
├── 源码/
│   ├── mesa-air/              Mesa AIR 后端全部源码（含 air_metal.c 616 KB 及各阶段 .before-* 备份）
│   │                          air_metal.c 是主要改动文件；.before-deferred / .before-perf / .before-prof 是回退点
│   ├── userland/              redwoodmetal.m（337 KB，最后修改 11-06 11:55）、redwooddrawable.m、
│   │                          redwood_drawable.h、inject.c（11-05 18:54 版）
│   └── kernel/                MiniIOMobileFramebuffer.cpp、MiniIOSurface.cpp、RedwoodGPU.cpp
├── 补丁/                       26 个脚本：patch_*.py（全部增量补丁，每个都带锚点断言）、
│                              switch_render.py（metal/gles/nogles 切 cmdline）、clean_usb.py、klog_display_diag.py
├── payload/                    5 个关键 payload（各 30,702,080 B）
│                              883e82c8（最终版，cb_extents，未验证）
│                              c6cb54a2（第一个跑出 10 fps 的版本）
│                              009e0473 / 2e9f6733（两级仪表化）
│                              c57d583e（batch 化）
├── 文档/
│   ├── gpu-fix-plan.md        187 KB / 33 章，Metal 路线全过程实验记录（**最重要的一份**）
│   ├── metal-migration-plan.md 41 KB，当初的迁移决策与缺口清单
│   ├── metal-plan-site.html    官方 metal-plan 文档存档
│   └── site/                   official_ca-metallib.py、official_HakiosMetalCA.m、official_inject.c 等官方参考
├── ca-share/                  13 MB：从 iOS 16.5 的 system.apfs 里取出的 QuartzCore 着色器产物
│                              qc-original.metallib（141 函数）、qc-functions（451 个 specialized variant）、
│                              qc-pipelines.desc、QuartzCore-default.metallib（按官方配方合成）
├── 日志/                       Metal 后期 5 次启动的 klog（含 PROF 探针输出，4.7 MB）
└── 二进制/lib/                 Metal 版的三个库本体（比源码更直接的回退材料）
                               libredwoodair.dylib 9a218c85 / libredwoodmetal.dylib 9e16daaf /
                               RedwoodMetal.bundle/RedwoodMetal b2e96bf0
```

总计约 178 MB / 146 个文件。

---

## 5. 如何恢复 GLES（这才是当前主线）

**GLES 基线 = `007ace026f0f2969`**，硬盘上有两份相同的备份：

| 路径 | 说明 |
|---|---|
| `H:/xxnnuu/out/payload-safe.bin` | 29,460,368 B，sha `007ace026f0f2969` |
| `H:/xxnnuu/out/payload-before-metal-190533.bin` | 29,469,184 B，sha 同上（byte-identical 前缀） |

**这一版是 11-05 19:00 真机验证过的**：进界面、`the server has an accelerated renderer`、`redwood-gl:` 283 行（GLES 供帧）、
0 panic / 0 signal 11、`nothing copied` 3 次（零拷贝 scanout 正常）、双缓冲生效、帧间隔中位 31.7 ms。

写入 U 盘只需两步（`G:/payload.bin` ← 复制这个文件），`payload-gles.bin` 在盘上也可以直接改名。

`D:/zh/xun`（用户提供）是 **11-04 的项目快照**，内容是 UEFI 启动层源码 + 文档，**不含渲染用户态源码**。
其中 `docs/GPU渲染-诊断结论.md` 记录了 GLES 时代的性能根因，是回归后继续优化的靶点：

> 每帧 26/30 个 IOSurface 无法零拷贝导入，被迫走 `glReadPixels`（GPU→CPU 回读），
> 每帧约 286 MB 回读 = 56 ms/帧。零拷贝白名单过严（`eagl.c:746/774` 的 `surface_shared()`/`surface_mirrored()`）。

---

## 6. 如果以后要捡回 Metal

按顺序做：

1. **上机验证最后一版**：把 `payload/883e82c8.bin` 写到 U 盘，看 `PROF elem` / `PROF strm` / `PROF v0..v3`，
   四个角里有没有一个 NaN 或与另一角重合 —— 这是半个三角形唯一的未验证假设。
2. **恢复构建环境**：`源码/mesa-air/` → WSL 的 `/root/dipper-xnu/work/hackios/tools/mesa/air/`；
   `源码/userland/` → `.../userland/src/`。
   **注意**：`mk-mesa.sh` 才做 `tools/mesa/air` → `mesa-25.0.7/src/compiler/air` 的 `cp -r`，
   直接 `ninja libredwoodair.dylib` 编的是旧副本，必须先跑 `mk-mesa.sh`（`AIR=1`）。
3. **重编**：`cd /root/dipper-xnu/work/hackios && AIR=1 bash tools/mk-mesa.sh`
   然后 `xnu-clang ... -dynamiclib -o obj/libredwoodmetal.dylib src/redwoodmetal.m src/redwooddrawable.m`（见 `文档/gpu-fix-plan.md` 第三十二章的完整命令）。
4. **打包**：`mkapfs.py -z --plain fw -o /root/sda-boot/root-dbuf.apfs redwood=/root/sda-boot/rootx`，
   再用 `tools/patch_payload_ramdisk.py` 把 ramdisk 换进 payload。

**踩过的坑（避免重复）**
- `wsl -lc "..."` 里 `$VAR` 会被 shell 吞掉，一律用字面路径。
- `build_metal.sh` 是 CRLF，`bash /mnt/c/...` 会 `$'\r'` 报错；用 `wsl -d Hackios -- bash -lc "..."` 内联。
- `nir_intrinsic_instr` 在这棵树里**没有** `num_srcs`、**没有** `dest`，要写 `i->def.bit_size`，源直接 `i->src[0]/i->src[1]`。
- prof 计时块必须放在 `#include "air_metal.h"` **之后**，放前面会 implicit declaration 报一串错。
- `PROF geom` 的 `__ix` 已含 `index_buffer_offset`，别再叠加 `index_start`（第三十一章因此误判过一次）。

---

## 7. 归档校验

payload 五个文件的 sha256 前缀（与 `文档/gpu-fix-plan.md` 中的记录一致）：

```
883e82c83cacd75a   c6cb54a225d21f1d   009e047312526efb
2e9f6733b63b8d05   c57d583e174b3237
```
