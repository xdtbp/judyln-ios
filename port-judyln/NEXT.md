# 现在该干什么

**今晚只做一件事：让 G7 跑起 UEFI，并在 U 盘上带走一份 `memmap.txt`。**
不编内核、不建 darwin、不碰 GPT。

理由：后面每一步（XNU 内存映射、ADT、显示驱动、串口定位）都要以实测内存布局为地基，
而这一步不需要编译、不需要串口、失败了也没有任何损失。

---

## 第 0 步 · 准备一块 FAT32 盘（10 分钟，完全不动手机）

> **手机里那张 SD 卡在 UEFI 下用不了** —— 固件没有 SD/MMC 控制器驱动。
> 详见 `storage.md`。但你不需要买 U 盘：**SD 卡 + 十块钱的 microSD→USB 读卡器就是 U 盘**。
>
> 如果实在没有任何可写盘，也能干活，见本节末尾的"无盘方案"。

1. 准备一块 FAT32 盘：读卡器插 SD 卡，或任意闲置 U 盘。格式化选 **FAT32**（不要 exFAT，`Fat` 驱动不认）。
2. 把 `esp/` 目录里的**全部内容**（不是目录本身）拷到**根目录**。
   拷完根目录应该长这样：

   ```
   U盘根/
   ├── judyln.tag          ← 脚本靠它认卷，别删
   ├── README.txt
   ├── startup.nsh
   ├── diag.nsh
   └── EFI/BOOT/           ← 现在只有占位说明，以后放 BOOTAA64.EFI
   ```

3. 顺手核对要刷的镜像（应该是这个值，不对就别刷）：

   ```
   boot-judyln.img   6,174,720 B
   sha256 cc96b89521c7838146a2f66894d37915b3da269d6fb6f75c9610e24b155812e6
   ```

### 无盘方案（一块盘都没有时）

不改流程，只改第 2 步的取证方式：

- 进 Shell 后跑 `memmap -b`（brief 模式），**拍照**。
- `-b` 模式下大概 4–6 屏，一屏四十来行，1440×2880 拍得清。
- 把照片发我，我按图上数字还原。

代价是手动、易错、拍不全。**只要有任何一块 8 GB 以上的旧盘，就别用这个方案。**

---

## 第 1 步 · 把 UEFI 写进 `boot_a`（20 分钟，本阶段唯一的风险动作）

你有 9008 包，所以这一步最坏也只是重刷。两条路，按你机器的状态选：

### 路 A：bootloader 已解锁，fastboot 肯写

```bash
fastboot getvar current-slot                 # 记下现在是 a 还是 b
fastboot getvar all | grep partition-type:boot   # 确认分区名是 boot_a 还是 boot
fastboot flash boot_a boot-judyln.img        # 若报错就试 boot
fastboot --set-active=a                      # 确保从 a 槽启动（a 槽现在装的是 UEFI）
fastboot reboot
```

**先备份**（能省一次 EDL）：`fastboot fetch boot_a boot_a-backup.img`
（`fetch` 不支持的话用 `edl r boot_a boot_a-backup.img`）

### 路 B：fastboot 拒绝（G7 原厂 ABL 的常态）

社区记录过 G7 "fastboot 既不 flash 也不 boot"，那就走 EDL：

```bash
edl printgpt                 # 存下来！找 boot_a 的 LUN 和起始扇区
edl r boot_a boot_a-backup.img
edl w boot_a boot-judyln.img
```

不同版本子命令名可能是 `w` / `write`，LUN 不对时加 `--lun N`。写完直接断电重启，不用 `set-active`
（原 slot 就是 a 的话，本来就从 a 起）。

### 回滚

Android 原封不动留在 **b 槽**。想回 Android：`fastboot --set-active=b` 然后重启。
一条命令，这就是 G7 的 A/B 布局白送的安全网。

---

## 验收：看到什么算什么

| 现象 | 结论 | 下一步 |
|---|---|---|
| 出现 SimpleInit 菜单，或 UEFI Shell 提示符 `Shell>` | **成功**，UEFI 在跑 | 进第 2 步 |
| 屏幕亮但停在 LG logo > 20 s | 大概是 avb/vbmeta 或没解锁 | 确认解锁状态；先回 `b` 槽确认机器没变砖 |
| 完全黑屏、无背光 | boot_a 写的位置不对，或镜像没写全 | 从备份恢复，重新核对分区名/LUN |
| 反复重启进 recovery/9008 | 同上 | 直接 EDL 写回备份 |

---

## 第 2 步 · 在 Shell 里跑诊断（5 分钟）

> **菜单不用手机按键也能操作。** judyln 的实体按键在这个固件下大概率没映射好，
> 但固件带 `UsbKbDxe` + `UsbMouseDxe`：插个 USB 键盘，方向键 + 回车即可选菜单。
> 完全不操作也不会卡死 —— SimpleInit 有 `Auto boot in %d seconds` 自动倒计时。

1. 插上盘（先插盘再开机，或开机后再插然后 `map -r`）。
2. 敲 `map -r`，看你的盘是 `fs0` 还是 `fs1`。
   注意：固件自身的 `FvSimpleFileSystem` 也可能占掉 `fs0`，所以别猜，用 `judyln.tag` 认盘。
3. 执行 `fsN:\diag.nsh`（N 换成实际数字；不确定就直接跑 `fsN:\startup.nsh`，它会自己找）。
4. 屏幕会打印 `done. 文件在 fsN 根目录: ...`。

**验收**：U 盘根目录出现 7 个 txt：`memmap / handles / serial / gop / pci / maps / smbios`。

### 没有盘时，手打这三条（拍屏幕）

```
map -r
memmap -b
dh -p ConOut
```

`-b` 是 brief 模式，输出比默认短得多。`dh -p ConOut` 只出几行，用来确认控制台协议确实挂上了。
三条的输出全部拍照即可，其他几项（`gop`/`pci`/`smbios`）优先级低，可以跳过。

---

## 第 3 步 · 把结果发我

把 `memmap.txt`、`gop.txt`、`serial.txt`、`handles.txt` 四个发回来。

我拿到之后能直接做三件事：
1. 按真实内存改写 `board/judyln.toml` 的保留区（现在那份是按 DTB 推的，DTB 声称 8 GiB 是假的）；
2. 写出 `platform_judyln` 条目（含 `.uart = 0x00A84000`，并避开 `fb_base` 撞车那个坑）；
3. 给你一份"在 Docker 里编 xnuloader"的具体命令——你机器上有 Docker 但没有 aarch64 工具链，
   这条路比装交叉编译环境省事。

---

## 这三件事现在别做

1. **别改 GPT 建 darwin 分区**。那是 dipper 的方案，G7 是 A/B + 动态分区，改错了要整机重刷。
2. **别刷 `dtbo_a` / `vbmeta_a`**。先确认 UEFI 能起来，再谈别的；一次只改一个变量。
3. **别拿 3.3 V 的 USB-TTL 怼 SBU 脚**。要接就 1.8 V 档，接反了是烧 IO，不是重启能解决的。
