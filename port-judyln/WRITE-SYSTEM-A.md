# 写 system.apfs 到 system_a —— 操作说明

> 方案 A 路径 1 的最后一步（需要你在手机上操作）。
> 这一步会**覆盖 Android 的 system_a 分区**（system_b 还在，且有 9008 包兜底，可逆）。

## 一、先准备

- 源文件：`H:\Hackios\起步文件\ios165-artifacts\system.apfs`（2,492,203,008 字节 = 2.49GB）
- 目标分区：`system_a`（LBA 593670，1161216 块 × 4096 = 4.43GB）
- 手机进 **fastboot 模式**（关机 → 按住音量下 + 电源，或 `adb reboot bootloader`）

## 二、写入（首选 fastboot）

```bash
fastboot flash system_a system.apfs
```

要点：
- 分区名用 `system_a`（GPT 分区名）。
- 若报 `unknown partition`，试 `fastboot getvar all` 看实际分区名（可能是 `system`）。
- 文件是 raw APFS（非 Android sparse），fastboot 会提示但通常能直接写。
- 写完后 `fastboot reboot`（或继续下一步刷 boot）。

## 三、备选：EDL/9008

如果 fastboot 不认 system_a，走 EDL（你有 9008 包），用 qdl + firehose：
- 加载 `prog_ufs_firehose_8998.mbn`（你的 9008 包里应该有）
- 用 rawprogram 把 system.apfs 写到 system_a 的 LBA 区间（593670 起）

这一步我可以在你确认走 EDL 后，帮你从 9008 包里解析出 firehose 文件和分区配置。

## 四、写完后：U 盘文件

U 盘根目录放这四个（已全部生成在 `judyln-port/out/`）：

| U 盘文件名 | 来源 | 说明 |
|---|---|---|
| `judyln-run.efi` | 现有的 staging（不用换） | 自动加载 payload + loader |
| `loader.efi` | `loader-systema.efi` 改名 | 新版，支持 system_a + bootdisk |
| `payload.bin` | `payload-systema.bin` 改名 | 内核 + 引导盘 + root + cmdline |

插上开机，走完 staging → loader → XNU 链路。

## 五、预期

- 屏幕：绿 → 深蓝 → 红（这一轮结束，日志已落盘）
- U 盘会生成 `loader-log.txt`，重点看：
  - `ufs: ... partitions ... /dev/ufs_system_a` → UFS 驱动认到 system_a 了
  - `mount the iOS volume read only` → init 挂上了 system.apfs
  - 之后是 switch_root + `exec /sbin/launchd.ios` → 真 launchd 启动

## 六、风险与回滚

- system_a 被覆盖后，Android 单槽不可用；system_b 仍在。
- 回滚：`fastboot flash system_a <原 system.img>`，或用 9008 包整体救砖。
