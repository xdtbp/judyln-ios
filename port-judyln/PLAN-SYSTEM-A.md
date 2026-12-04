# 方案 A：借 system_a 跑 iOS 16.5 用户空间 —— 完整技术方案

> 目标：把用户 QEMU 配方的 iOS 16.5 用户空间（system.apfs）写到 LG G7 的 system_a 分区，
> 让内核挂载它、跑到 SpringBoard。
> 日期：2026-11-01

---

## 一、两套模式（本质区别，必须分清）

dipper 项目有两套互不兼容的 root/系统卷机制：

| 维度 | QEMU（用户手上） | flash（dipper 手机） |
|---|---|---|
| 系统卷 | `system.apfs` 单卷 2.49G，cryptex 合并成目录 `System/Cryptexes/{App,OS}` | `rootfs.apfs`(5.24G) + `cryptex-os`(2.54G) + `cryptex-app`(10M) 三卷拼接 = `darwin.img` 7.79G |
| `/sbin/launchd` | stage0（自制 34KB） | Apple 的 |
| 真 launchd | `/sbin/launchd.ios`（525KB） | `/sbin/launchd` |
| root 来源 | `system.apfs` 是 md0（rdres 内存 0x948c0000） | `flashboot.apfs` 是 md0(ramdisk)，init 挂 ufs 分区到 /flash 后 switch_root |
| 引导 ramdisk | `root.apfs`(4M,"redwood"卷) 挂 /redwood，含 `/sbin/init`+LaunchDaemons | `flashboot.apfs` 含 stage0+firmware+挂载点+OS/App cryptex |

**结论：用户手上是 QEMU 配方，dipper 手机是 flash 配方，不能直接互换。**

---

## 二、容量矛盾（方案 A 的根本障碍）

- judyln `system_a` = LBA 593670 + 1161216 块(4096) = **4.43 GiB**
- dipper `darwin.img` = 8,365,539,328 字节 = **7.79 GiB** → **放不下 system_a**
- 用户 QEMU `system.apfs` = 2.49 GiB → **能放进 system_a** ✅

所以方案 A 唯一可行 = **用用户的 QEMU 版 system.apfs（2.49G）放 UFS system_a**。

---

## 三、内核机制（已彻底确认）

1. **内核 bsd_init 找 `/sbin/launchd`**（`bsd/kern/kern_exec.c` `load_init_program`，标准 XNU，未 patch）。
2. **`root_apfs=ufs_<分区名>`** 是 userland `init.c` 读的 boot-arg（`flash_root()`），不是内核。
3. **`redwood_ufs.c`**：内核不碰 UFS，loader 常驻 core0 用 UFSDxe 代读（共享页 `ufs_shared_pa=`）。
   每个 GPT 分区呈现为 `/dev/ufs_<name>`（块）+ `/dev/rufs_<name>`（字符）。`ufs_entry(name)` 按 strcmp 精确匹配分区名。
4. **`redwood_ufs_init()` 在 `bsd_init.c:986` 调用，`vfs_mountroot` 在 876** → redwood_ufs 在 root 挂载**之后**才初始化。
   → **内核早期无法挂 UFS root**（rd=ufs_system_a 不可行）。
5. `init.c` 的 `flash_root("/dev/ufs_<name>")`：mount 到 /flash → synthetic/bind_dir → `sysctl kern.redwood_switch_root` → `flash_root_mode=1`。
6. `init.c` exec 逻辑（1225 行）：`if (flash_root_mode && argv[1]=="/sbin/launchd.ios") argv[1]="/sbin/launchd"`。
   → flash 模式 exec Apple launchd，QEMU 模式 exec launchd.ios。

---

## 四、正确路径（仿 flash 模式 + 适配 stage0 版 system.apfs）

用户 QEMU 版 system.apfs 里 `/sbin/launchd`=stage0、真 launchd 是 `/sbin/launchd.ios`。
所以走 flash 流程时，**switch_root 后必须 exec launchd.ios 而不是 launchd**，且 cryptex 已合并成目录、无需 mount_cryptex。

### 步骤清单

| # | 步骤 | 状态 | 说明 |
|---|---|---|---|
| 1 | 改 `redwood_ufs.c`（LBA/名字） | ✅ 完成 | UFS_DARWIN_FIRST=593670, BLOCKS=1161216, "darwin"→"system_a" |
| 2 | 改 `loader.c`（BLOCK_DARWIN_*） | ✅ 完成 | FIRST=593670, LAST=1754885, name→"system_a" |
| 3 | 编译内核 + loader | ✅ 完成 | kernel-systema.macho / loader-systema.efi |
| 4 | 构造引导 ramdisk（flashboot 角色） | ⏳ 待做 | 需含 /sbin/launchd=stage0 + /sbin/init + firmware |
| 5 | 改 `init.c` flash_root 适配 stage0 版 | ⏳ 待做 | exec launchd.ios 而非 launchd；跳过 mount_cryptex |
| 6 | 编译 userland（init） | ⏳ 待做 | 需 theos 工具链 + iOS SDK |
| 7 | 写 system.apfs → system_a | ⏳ 待用户 | fastboot / EDL，2.49G |
| 8 | 打包 payload + cmdline | ⏳ 待做 | kernel + ramdisk + `root_apfs=ufs_system_a ufs=2` |
| 9 | 真机迭代 | ⏳ 待验证 | 看日志定位 |

---

## 五、system_a 分区信息（gpt.txt 实测）

```
#22  LBA 593670  + 1161216  system_a  type 11b0d797-da54-3548-b3c4-917ad6e73d74
#23  LBA 1754886 + 1161216  system_b  type d46c0377-d503-bb42-8ed1-37e5a88baa34
system_a 结束 LBA = 1754885（与 system_b 起始衔接）
块大小 4096（UFS LUN0）
```

system_a 的 type GUID 是 Android 的（不是 APFS 的 7c3457ef），unique GUID 未知。
→ 写 system.apfs 到 system_a 后，type GUID 不变（仍是 Android），这影响 loader 的 `block_is_darwin`
写保护校验（会拒绝写），但不影响读。第一阶段只读系统卷，可接受。

---

## 六、用户 QEMU 配方（H:\Hackios\起步文件\ios165-artifacts）

- `system.apfs` 2492203008B（2.49G，608448 块）单卷"System"，含 `sbin/launchd`(stage0 34K) +
  `sbin/launchd.ios`(525K) + `usr/libexec/backboardd` + `SpringBoard.app` +
  `System/Cryptexes/{App,OS}`（cryptex 已合并成目录）
- `root.apfs` 4194304B（4M）卷"redwood"，含 `/sbin/init`(52K) + LaunchDaemons + bin/*_test，**无 launchd**
- `payload.bin`: kernel + ramdisk=root.apfs + cmdline(loader_return_after=1800...cpus=4) + rdres=948c0000(system.apfs 内存地址)

---

## 七、待决策点

1. **引导 ramdisk 怎么造**：从 system.apfs 提取 stage0（/sbin/launchd）+ root.apfs 的 init，
   用 mkapfs.py 造一个 flashboot 等价物；还是复用 root.apfs 并补一个 /sbin/launchd（stage0 副本）。
2. **写 system_a 的方式**：fastboot `flash system_a system.apfs`，还是 EDL，还是 U 盘 loader 写。
3. **风险确认**：覆盖 system_a 后 Android 单槽不可用（system_b 还在 + 9008 兜底）。
