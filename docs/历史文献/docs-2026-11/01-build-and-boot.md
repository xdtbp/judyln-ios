# 构建、启动与回退

## 启动链

```
UEFI (judyln-run.efi) → loader.efi → 读 U 盘 payload.bin (XNUP)
  → kernel / bootdisk / ramdisk / cmdline
  → XNU stage:2..7 → launchd → backboardd → SpringBoard
```

U 盘四件必需：`payload.bin`、`loader.efi`、`judyln-run.efi`、**`judyln.tag`**
（缺 tag 时 UEFI 的 AutoDumpDxe 直接跳过 U 盘）。

## 版本与 sha（当前可启动组合）

| 文件 | sha8 | 大小 |
|---|---|---|
| `payload.bin` | `44b0c28c` | 29,524,336 B | **已上机验证**（12:47，88.5 s，0 SIGSEGV；指南针链路全通、daemon 定案） |
| `payload-previous.bin` | `f506c052` | 29,524,336 B | 12:37 已上机（55 s，sensors 恢复 4 of 4），可回退 |
| `loader.efi` | `da412bb1` | 78,336 B | 未动 |
| kernel 条目 | `ce63a03e` | 15,216,520 B | **未动**（0x51 上限 `0xffff`；`XNULIVE! 0xa95208`） |
| bootdisk | `fc33c380` | 4,194,304 B | 未变 |
| cmdline | `0511ab60` | 351 B | 未变（含 `torch=3 sensors=2 sensors_dbg=1`） |
| ramdisk | `1a29f763` | 10,113,024 B | 由 `857a1948` 重建：换 `libredwood.dylib 31a8db95` + `libredwood-compass.dylib 2b86e437` |

**注入配置**：`/etc/inject.conf` 的
`/redwood/lib/libredwood-compass.dylib Compass` 一行保留（只注入 Compass 进程）。
**音频**：`/hal/RedwoodAudio.driver` symlink 目标已修为 `/redwood/lib/RedwoodAudio.driver`。

再往前：`0bb9d52a`、`c00ca64d`（闪光灯已修）、`9962c035`、
`abe9c4f5`（10:05，297 s 五项全过）都是已上机验证的版本。

历史可回退基线：`loader 5478a1c7`（插桩前，76,800 B）、
`payload 7ee11e6b`（32 fps 稳定版）、`payload 3d582e6b`（fbscale=2）。

## 构建

见根目录 `BUILD.md` 与 `scripts/build.sh`。要点：
- 内核：`cd $SRC && ./xnu-build.sh`；`check_all_exports` 报错是既有不一致。
- 用户态：先 `source $SRC/xnu-env.sh`。
- ramdisk：用 `tools/rebuild_ramdisk.py` + `tools/cmp_apfs.py` 验证后再打包。
- loader：`cd $SRC/xnuloader && ./build.sh`（clang + lld-link，产物大小可复现）。

## 写盘铁律

1. 所有写盘脚本**默认预演**，`--apply` 才写。
2. 写新 payload 前把旧的滚成 `payload-previous.bin`。
3. 临时文件 → fsync → 回读 → 原子替换 → 逐条目复验。
4. 新 payload 在 `out/payload-<sha8>.bin` 留同 sha 备份。
5. **写完必跑** `clean_usb.py --apply`：归档日志、删除过期固件、8 个保留文件 sha 复验。
6. 过期 payload 必须在硬盘有同 sha 备份才删（FAT32 无回收站）。

原因：`klog.txt` 不截断覆盖写，残留旧行会让下次分析误判；
过期 payload 太多容易开错版本。

## 开不了机的排查顺序

1. 有 `loader-log.txt` 吗？没有 → loader 没跑。
2. 有 `core ... has arrived` 吗？没有 → 内核核没启动，与内核驱动无关。
3. 有 `klog-full.txt` 吗？有 → 看末尾；`tl: a` 时间戳应单调递增。
4. 看 `stage: N` 序列定位死点（比 printf 更早）。
5. **连历史基线也启动不了 → 立即停软件排查**，彻底断电恢复设备。

详细教训见 `06-debug-guide.md` 第六节。

## 一次改动的最小闭环

```
改源码 → 构建 → 编译验证（时间戳/strings）
  → 改 ramdisk（rebuild_ramdisk.py）→ cmp_apfs.py 验证
  → pack_payload.py 预演 → --apply 写盘 → clean_usb.py --apply
  → 上机 → gpu_log.py 分析 → 记录到 gpu-fix-plan.md（追加一章）
```

**每一章实验记录都要写清：改了什么、预期、实测、结论；
结论被证伪时在后续章节更正，不改原文。**
