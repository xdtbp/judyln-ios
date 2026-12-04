# Debug 流程与验证机制

## 一、三条日志通道（别混用）

| 文件 | 由谁写 | 语义 |
|---|---|---|
| `G:/loader-log.txt` | loader（`log_to_disk`） | loader 自己看到的事；停在 `[dump: before-jump]` **是正常现象** |
| `G:/klog.txt` | loader（`log_staged_to_disk`） | **日志环快照**：256 KB 固定头 + 1 MB 环，全量覆盖写。长跑必丢中间 |
| `G:/klog-full.txt` | loader（`full_append_from_live`） | **全程不截断**：自上次 dump 起的新增字节增量追加，启动时清空一次 |
| UFS `logdump` 分区 | `flush_log()` | Windows 读不到 |

分析一律优先用 `klog-full.txt`。用 `klog.txt` 前必须先确认启动边界（时间戳倒退点）。

## 二、标准排查顺序

1. U 盘在不在？`ls G:/`；`payload.bin` / `loader.efi` / `judyln.tag` 三者缺一不可。
2. 有 `loader-log.txt` 吗？没有 → loader 没跑（换回 `out/loader-76800-*.efi`）。
3. 有 `core ... has arrived` 吗？没有 → 内核核没启动，与内核驱动无关。
4. 有 `klog-full.txt` 吗？有 → 看末尾；`tl: a` 时间戳应单调递增。
5. 开不了机时先看 `stage: N` 序列（比 printf 更早），不要先猜驱动。
6. **读时钟不归本驱动管的硬件可能挂 NoC → 看门狗复位**；这类探针必须做成
   boot-arg 开关、默认不开。

## 三、一键分析

```
python H:/xxnnuu/tools/gpu_log.py G:/klog-full.txt
```
产出 `logs/gpu-log-<时间戳>.txt`（GPU/帧时序子集）并打印：
SpringBoard 主线程三段耗时、帧间隔分布、`redwood-gl` 抽样、手势期分段帧率、卡顿长尾。

改筛选条件：编辑 `gpu_log.py` 的 `PREFIXES` 后重跑即可，不需要重新上机。

## 四、判据清单（每条对应一个待解问题）

| 关键字 | 判据 |
|---|---|
| `GL_RENDERER` / `FD630` | GPU 是否硬件渲染。**不要**用 `adreno: THE GPU IS NOT STARTED` 判断 |
| `xpc_stub: N of N names held` | stub 是否占住服务名 |
| `Last log repeated N times` | 洪泛是否回来（正常应 < 20） |
| `redwood: sensors: 4 of 4 services made` | ALS/传感器服务是否被事件服务器收下 |
| `still waiting for a main screen digitizer` / `no touch screen service` | 触摸回归，必须为 0 |
| `=== 43 checks, N failed ===` | 用户态自检；目前 2 项 FAIL 中 1 项已修（EEXIST 假失败） |
| `fb_split: seam:` | 双管道接缝，应 < 1 源像素 |
| `tl: i` / `tl: s` / `tl: a` / `tl: v` / `tl: g` | 触摸 / swap 交接 / 主线程 / 呈现 / 窗口服务器帧 |
| `mi8gpu: cost` | GPU 总耗时；与墙钟对比可判断瓶颈在 GPU 还是驱动结构 |
| `sending exception N (0x.. 0x..)` | `exception_log_max_pid=200` 打开的崩溃地址（第 2 个 code） |

## 五、写盘与验证机制（强制）

- **默认预演**：`pack_payload.py` / `clean_usb.py` / `rename_to_judyln.py` 不加 `--apply` 不写盘。
- **原子写**：临时文件 → fsync → 回读 → `os.replace`。
- **可回退**：写新 payload 前滚动 `payload-previous.bin`；每个新 payload 在
  `out/payload-<sha8>.bin` 有同 sha 备份。
- **ramdisk 改动必验**：`rebuild_ramdisk.py` 后跑 `cmp_apfs.py`，确认
  「共同文件内容零差异，只多/改预期文件，0 丢失」。
- **写 U 盘后必跑** `clean_usb.py --apply`（项目约定，日志不截断覆盖写会残留旧行）。
- **清理后 8 个保留文件 sha 复验**。

## 六、启动失败的历史教训（不要重复）

1. 连续失败循环本身会持续损坏设备 —— 发现「连基线都失败」立即停软件排查，先彻底断电恢复。
2. 排查「改了啥」必须**同时看 loader 和内核**。
3. loader 观测代码不能在内核 arrived/start.s 阶段读 `.bss` 里未初始化的 live 结构。
4. `redwood_input_init()` 链上的 init 只能 `kernel_thread_start()` 后返回，
   不许 IOSleep / 发 SPMI / 读显示器外设。
5. 内核 printf 没有 `%f`；要小数自己定点格式化。
6. 心跳：触摸按住时 500 Hz，任何「每 N 次打一行」都会刷屏（现为前 5 次 + 每 2000 次）。

## 七、验证脚本清单

| 脚本 | 验证什么 |
|---|---|
| `gpu_log.py` | 帧率、卡顿、主线程 |
| `cmp_apfs.py` | ramdisk 内容一致性 |
| `pack_payload.py --show` | payload 条目与 cmdline |
| `clean_usb.py`（预演） | U 盘待清理项 |
| `rename_to_judyln.py --stage 1`（dry-run） | 命名规范影响面 |
| `surf_test` / `svc_test`（设备内自检） | 80 checks / 0 failed、服务 0 failed |
| `camera_test` / `torch_test`（设备内） | 相机分级、手电筒三段通路 |
