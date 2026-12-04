# 性能报告（2026-11-06，全部基于上机实测）

数据来源：`logs/usb-*/klog*.txt` 与 `tools/gpu_log.py` 对 `klog-full.txt` 的分析。
**口径**：`tl: s` 是 swap 交接，画面静止时稀疏；全程帧率中位会被 idle 拉到 ~10 fps。
看流畅度一律用**手势期帧率**与 `redwood-gl` 的 GL 内耗时。

## 一、帧率演进

| 版本 | 关键改动 | 手势期帧率 |
|---|---|---|
| 基线（GLES 007ace02） | CPU 缩放 24 ms | ~20 fps |
| `7ee11e6b` | fb_native 双管道 DPU 缩放 + 1:1 拷贝 | 32 fps |
| `3d582e6b` | + `fbscale=2`（750×1624，像素 −55%） | 34 fps |
| `19f65063` | + xpc_stub（消除每秒 3460 次 XPC 失败查找） | 45.7 / 51.4 / 47.9 fps |
| `9b9be78b` | + 扩展 stub（5 名）+ `sensors=2` | **48.2 / 51.7 / 54.4 fps** |

结论：真正带来跃升的是 **DPU 硬件缩放**（20→32）和 **消除主线程空转**（34→46+），
不是降像素数（fbscale 只带来 +2 fps）。官方 89→118 fps 的收益在本机未复现，
说明瓶颈不在像素填充。

## 二、各环节耗时（最新一版）

| 环节 | 数值 |
|---|---|
| `redwood-gl` 抽样帧间隔 p50 | 22.2 ms |
| GL 内耗时 p50 / p95 | 5.9 ms / 23.6 ms |
| 整屏 blit / CPU 1:1 拷贝 | ~5 ms（fb_native，750×1624×4 ≈ 4.9 MB） |
| SpringBoard 主线程整圈 p50 | 256 µs（stub 前是 265 µs，但唤醒间隔 288 µs → 33.3 ms） |
| CA commit 本身 p50 / p99 | 1 µs / 5.5 ms |
| 手势期最慢单帧 | 657 ms（场景切换窗口） |

## 三、启动

- `stage: 2..7` 序列完整；到 SpringBoard 约 31 s（日志时戳 08:00:16 launchd → 08:00:31 backboardd ready）。
- `sensors` 线程 `sleep(4)` 后发布 4 个 HID 服务；`4 of 4 services made`。
- 启动期 `CBU_ShouldWaitForALS` 有 1 次 5 s 超时，但 0.46 s 后 `ALS sync ready`，
  **不是启动瓶颈**（详见第七十五章）。
- 设备报告 `memory 1248 MB, page size 16384, 6 cpu`（cmdline `cpus=6`）。

## 四、资源

- 内核日志：固定头 256 KB + 环 1 MB；loader 每 2 s 增量追加到 `klog-full.txt`，不再截断。
- ramdisk 约 10 MB；payload 约 29.5 MB（kernel 15.2 MB + bootdisk 4 MB + ramdisk 10 MB）。
- cmdline 350 B / 上限 608 B。
- 日志洪泛：从每秒 ~3460 条 `failed lookup` 降到全程 258 条。

## 五、剩余瓶颈（按证据排序）

1. **场景切换 / 图层树重建**：`system gesture stealing the touches` →
   `Preferences foreground -> inactive` → WebKit 子进程批量创建，
   单次可造成 657 ms swap 空档。这是当前最大的突发卡顿源。
2. **GPU fence 等待**：官方 metal-measurements.md 记录 8–14 ms，原因未确立；
   本机 `tl: f fence ...` 探针已有数据，尚未做定量归因。
3. **IOSurface 格式回落**：`24 not BGRA / 4 import failed`，属"更好看/省电"，非救命。
4. **11 个未实现的 FB selector**：默认接受+清零，不崩但部分查询返回空。

## 六、已验证无效 / 已回退的优化（别重复踩）

- **GMEM 强切**（`BGRA→linear + FD_MESA_DEBUG=gmem`）：透明通道坏、帧率 32→16.5 fps，已回退。
- **`tu_debug=gmem` vs `sysmem`**：官方实测速率相同。
- **降分辨率**：本机收益仅 +2 fps，代价是画面变软。
- **ALS 注入消亮度 fade**：fade 是息屏动画，与 ALS 无关，假设已证伪。

## 七、下一步建议

1. 针对场景切换做逐事件耗时分解（全程日志已具备条件，不需再上机）。
2. 用 `tl: f` 与 `mi8gpu: cost` 定量拆 GPU fence 等待。
3. `fb_threads=6` 在 fb_native 路径下作用有限（CPU 只做 1:1 拷贝，缩放在 DPU），优先级低。
4. `ui_lite=1` / `wallpaper_freeze=1` 是官方 SpringBoard 注入，我们 `inject_sb.c` 未实现，
   需另写；官方实测 app close 40→58 fps、home button 50→92 fps，是**尚未兑现的杠杆**。
