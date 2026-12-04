# tools/ 工具说明

本目录是 **Windows 侧主机工具**（Python 3，直接读写 `G:/` U 盘与 `H:/xxnnuu/out`）。
WSL 侧另有一套 `tools/`（`apfs.py` / `mkapfs.py` / `frames.py` 等），两者不要混用。

## 一、当前在用的工具（改动请维护这些）

| 工具 | 作用 |
|---|---|
| `pack_payload.py` | **唯一**的 XNUP payload 打包/修改器。支持 `--kernel/--ramdisk/--bootdisk/--append/--remove/--show/--apply`；默认预演，写盘前滚动 previous，写后 fsync + 回读 + 逐条目复验 |
| `rebuild_ramdisk.py` | **唯一**的 ramdisk 重建器（在 WSL 里跑）：导出基准镜像保留 mode/symlink → 按 `卷内路径=源文件` 替换 → `mkapfs.py` 重打 |
| `cmp_apfs.py` | 逐文件对比两个 APFS 镜像（共同文件差异 / 新增 / 丢失），每次重打 ramdisk 后必跑 |
| `clean_usb.py` | U 盘清理。默认预演，`--apply` 才归档并删除。写 U 盘后必须跑 |
| `gpu_log.py` | 从 `klog-full.txt` 抽 GPU/帧时序子集到 `logs/gpu-log-<时间戳>.txt`，并输出主线程 / 帧率 / 手势期 / 卡顿长尾报告 |
| `dt_parse.py` | 解析 `dtc -I dtb -O dts` 输出，生成 `docs/judyln-dt-compat.txt` |
| `klog_display_diag.py` | 显示链路诊断 |
| `archive_snapshots.py` | 快照归档 |

## 二、标准工作流

```
# 1. 改 ramdisk（在 WSL 里）
python3 /mnt/h/xxnnuu/tools/rebuild_ramdisk.py <基准.apfs> <导出目录> <新.apfs> \
    /路径/文件=源文件 ...
python3 /mnt/h/xxnnuu/tools/cmp_apfs.py <新.apfs> <基准.apfs>   # 必须验证只改了预期文件

# 2. 打包（Windows 侧，先预演再 apply）
python H:/xxnnuu/tools/pack_payload.py --ramdisk <新.apfs> --append "bootarg=1"
python H:/xxnnuu/tools/pack_payload.py --ramdisk <新.apfs> --append "bootarg=1" --apply

# 3. 清理 U 盘（项目约定：每次写入后必须跑）
python H:/xxnnuu/tools/clean_usb.py --apply

# 4. 上机后分析
python H:/xxnnuu/tools/gpu_log.py G:/klog-full.txt
```

## 三、已废弃 / 归档（保留在 `out/deprecated-tools/`）

`pack_fbscale.py`、`pack_xpcstub.py`、`pack_sensors.py` → 全部由 `pack_payload.py` 取代；
`add_xpcstub_to_ramdisk.py` → 由 `rebuild_ramdisk.py` 取代。
这四个在 2026-11-06 重构时归档移除，历史命令请以新工具为准。

## 四、历史一次性脚本（不要当日常工具用）

- `patch_*.py`（25 个）：Metal/GLES 实验期的一次性源码补丁，多数已应用或已回退。
  属于实验记录，仅供追溯；**重新应用前必须逐行读**。
- `pack_fbflip_only.py` / `pack_fbnative.py` / `pack_gmem.py` / `patch_payload_*.py`：
  旧版单用途打包器，已被 `pack_payload.py` 覆盖。
- `cmp_gles_ramdisk.py` / `cmp_two_ramdisks.py`：被 `cmp_apfs.py` 覆盖。
- `switch_render.py` / `switch_to_gles.py` / `clean_render_path.py`：
  渲染路径切换，现统一用 `pack_payload.py --append/--remove` 改 cmdline。

这些文件暂留原位以保持历史命令可追溯；在 `D:\zh\rexun` 新项目中会按类归入
`tools/archive/`。

## 五、约定

- **默认预演**：所有会写 U 盘的脚本，`--apply` 才真正写。
- **可回退**：写新 payload 前把旧的滚成 `payload-previous.bin`；
  每个新 payload 在 `H:/xxnnuu/out/payload-<sha8>.bin` 有同 sha 永久备份。
- **写后必验**：fsync + 回读 + 条目复验；清理后 8 个保留文件 sha 复验。
- **日志不截断覆盖写**：`klog.txt` 残留旧行会误判，分析前先确认边界；
  优先用全程的 `klog-full.txt`。
