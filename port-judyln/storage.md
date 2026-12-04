# 存储通道：SD 卡为什么用不了，以及该用什么

> 结论先行：**这个固件读不了 SD 卡**，不是配置问题，是缺驱动。
> 但 SD 卡本来就承担不了这个角色，所以不用为它花时间。

---

## 1. 三块存储，两个阶段

| 通道 | UEFI 阶段 | XNU 阶段 | 证据 |
|---|---|---|---|
| **UFS**（机身 128/256 GB） | ✅ 可读写 | ⚠️ 需驱动 | 固件有 `UFSDxe`；dipper 补丁里有 `hackios.ufs` |
| **USB**（OTG） | ✅ 可读写 | ❌ 无 | `XhciDxe` + `UsbMassStorageDxe` + `UsbBusDxe` |
| **SD 卡**（microSD 槽） | ❌ **无驱动** | ❌ **无驱动** | 见下 |

DTB 里 SD 控制器是在的、而且启用了：

```
/soc/sdhci@8804000
  compatible = qcom,sdhci-msm-v5
  reg        = 0x8804000, 0x1000
  status     = "ok"
  cd-gpios   = (有卡检测脚)
```

也就是说 **Android 能用这张卡，是因为 Android 内核有 `qcom,sdhci-msm-v5` 驱动**；
UEFI 侧没有对应实现，卡插着也只是一个没人认领的控制器。

## 2. 证据：固件里确实没有 SD/MMC 主机控制器驱动

把内层固件卷的 78 个有名字的模块全列出来，存储相关的只有：

```
DiskIoDxe            PartitionDxe          Fat
FvSimpleFileSystem   UFSDxe                UsbMassStorageDxe
UsbMsdDxe            LinuxSimpleMassStorage
```

**没有** `SdMmcDxe` / `SdhciDxe` / `EmmcDxe` / `SdDxe` 任何一个。

在整卷里搜 `sdmmc` 只命中 1 次，出处是 `SimpleInitMain` 的字符串 `DiskInfoSdMmcInterface` ——
那是 edk2 `DiskInfo` 协议里一个 GUID 的**名字常量**（枚举磁盘类型用的），
任何编译进 DiskInfo 支持的模块都会带这个字符串，**不代表存在 SD 驱动**。

搜 `sdhc` 的 24 次命中全部落在 `LinuxSimpleMassStorage`，那是它内嵌的 Linux 内核镜像里的
`qcom,sdm845-sdhci` 设备树字符串，属于引导 Linux 用的载荷，跟 UEFI 自己读卡无关。

## 3. 这不是 judyln 的问题，是整个 sdm845 移植都没有

Renegade 官方兼容性矩阵的列是：
`USB / UFS / Display / UEFI / Buttons / Touchscreen / WiFi / Bluetooth / Battery /
Charge / Virtualization / GPU / LTE / Audio / Location / Sensors / Camera / NFC`

**没有 SD 这一列**。换句话说，从 polaris 到 dipper 到 judyln，几十台机器，
没有一台的 UEFI 支持 SD 卡。这是共性的技术债，不是这台机器的缺陷。

## 4. 要补上得花多少

不是"改个开关"，要写平台驱动：

| 项 | 内容 | 难度 |
|---|---|---|
| 时钟 | GCC 里 SDCC2 的 RCG + CBCR，`qcom,sdhci-msm-v5` 还有 DLL/校准寄存器 | 中 |
| GPIO | SDC2_CLK/CMD/DATA0-3 的 TLMM 功能选择、驱动强度、pull | 中 |
| 供电 | PM8998 的 LDO 给 vmmc(2.95 V) / vqmmc(1.8–3.3 V)，要经 SPMI/RPMH | **高** |
| 卡检测 | `cd-gpios` 中断或轮询 | 低 |
| 协议栈 | 接 edk2 `SdMmcPassThru`，复用上层 `SdDxe` | 低 |

难点在供电：`PmicDxe` 存在，但没对外暴露"给我把 LDO 设成 2.95 V"这种接口，
得自己走 SPMI 寄存器。而 SD 卡在 3.3 V 和 1.8 V 之间切换（UHS-I）时序错了就是读卡失败，
**没有串口的情况下这类问题基本调不出来**。

投入产出比很差 —— 因为就算做出来，它也只能当 U 盘用，而 U 盘 20 块钱。

**但如果你想自己做**：可行，约 400 行，走 `EmbeddedPkg/Universal/MmcDxe` + 自写 SDHCI host protocol。
板级参数已全部提取，实施阶段和验收信号见 **`sdcard-driver.md`**。

## 5. 所以该用什么

按"省事程度"排序：

### ✅ 首选：SD 卡 + 十块钱读卡器 = U 盘

你手上已经有卡了，缺的只是一个 **microSD → USB-A 读卡器**（¥10 左右，便利店都有）。
插上就是标准 U 盘，走 `UsbMassStorageDxe`，这条路已验证可用。

比买 U 盘还省，而且这张卡以后还能给相机/车机用。

### ✅ 次选：任何闲置 U 盘

手机店、便利店、家里抽屉，8 GB 就够（ESP 全部内容不到 10 KB）。

### ⚠️ 备选：不用外设，纯屏幕

不插任何东西也能验证 UEFI 起来了，只是**带不出 `memmap`**。
`memmap` 输出几百行，屏幕滚完就没了。可以退化成：

```
Shell> memmap -b          # brief 模式，行数少很多
```

然后拍照。分辨率 1440×2880，一屏能看四十来行，`-b` 模式大概 4–6 屏拍得完。
缺点是手动抄，容易错。

### ❌ 不要用：往 `modem` 分区写文件

`modem` 在高通机型上通常是 FAT16（G7 未实测确认），UEFI 的 `Fat` 驱动确实能写。
但那是基带固件分区，写坏了轻则无信号、重则开机卡死。
你有 9008 包能救，但没必要为了省一个读卡器走这条路。

---

## 6. 顺带记两件事

**一、没有按键也能操作菜单。**
Renegade 矩阵里 judyln 的 `Buttons` 标的是 `N`，而 SimpleInit 是图形菜单。
但固件里有 **`UsbKbDxe`** 和 **`UsbMouseDxe`** ——
插一个 USB 键盘（或带键盘的 hub），方向键 + 回车就能选菜单，不需要手机按键。

另外 `SimpleInitMain` 里有 `Auto boot in %d seconds`，
即使完全不操作，倒计时结束也会自动启动默认项，不会卡死。

**二、SD 卡从 UEFI 到 XNU 都用不上。**
XNU 侧同样没有 SD 驱动（dipper 的两万五千行补丁里没有 SD 相关），
所以这张卡在整个项目里都不会成为根设备。
未来 XNU 的根是 **UFS 上的 darwin 分区**，跟 SD 卡无关。
