# judyln (LG G7) · UEFI 引导镜像与载荷移植工作区

本目录是基于 `boot-judyln.img` 的实际逆向结果建立的移植工作区。目标不是"再编一个 UEFI"，
而是把**已有的可用固件**接上你自己的载荷（XNU 内核 / 加载器），并解决"看不见"的问题。

---

## 一、先说结论：镜像已经可用，不用重做

`boot-judyln.img` 拆开后是 **Renegade edk2-sdm845 的 judyln 完整构建**（GitHub Actions 产出，
`RELEASE_GCC5`，路径里能看到 `Build/sdm845Pkg/RELEASE_GCC5/AARCH64/...`）。它不是玩具固件：

| 能力 | 固件内模块 | 意义 |
|---|---|---|
| UEFI Shell | `Shell` (987 KB, PE32) | 可以执行 `.nsh`、手动跑任意 `.efi` |
| U 盘 | `XhciDxe` + `UsbBusDxe` + `UsbMassStorageDxe` + `UsbMsdDxe` | USB-C 插 U 盘直接读 |
| 分区 / 文件系统 | `PartitionDxe` + `Fat` + `DiskIoDxe` + `FvSimpleFileSystem` | FAT32 / GPT 可读 |
| 手机存储 | `UFSDxe` + `UHALIOMMU`/`HWIODxeDriver` | 读写 boot/system/userdata 分区 |
| 显示 | `SimpleFbDxe` + `LogoDxe` + `GraphicsConsoleDxe` | framebuffer 与文字控制台 |
| 输入 | `ButtonsDxe`（音量/电源键）、`UsbKbDxe`、`UsbMouseDxe` | 无触摸也能操作菜单 |
| 启动菜单 | `SimpleInitMain`（7.9 MB，含 LVGL） | 会自动扫盘找 `\EFI\BOOT\BOOTAA64.EFI` |
| 设备模式 | `UsbfnDwc3Dxe` + `UsbConfigDxe` | USB 设备侧（fastboot 路线的基础） |
| 串口 | `SerialDxe` + `TerminalDxe` + `ConSplitterDxe` | 控制台文本会镜像到串口；物理口在 USB-C 的 SBU1/SBU2，免拆机 |
| 设备树 | `KernelFdtDxe` | 会读取镜像尾部追加的 FDT |

**它缺的从来不是固件，是"往固件里塞你的加载器"和"看见它"这两件事。** 所以本轮交付的是
工具链 + 载荷 + 串口方案，而不是又一个来历不明的 img。

镜像里**没有** XNU 相关组件，BootShim 也没有 `XNUP` 补丁。你现在有的是"一台能跑 UEFI 的 G7"，
不是"一台能跑 iOS 的 G7"。

---

## 二、交付物

```
judyln-port/
├── tools/jbootimg.py           拆包 / 校验 / 重打包 / 注入 DXE 驱动（纯标准库）
├── out/
│   ├── boot-judyln-sd.img          **成品**：原镜像 + SD 驱动 + MmcDxe + 自检工具（FV 80→83）
│   ├── SdhciMmcDxe.efi             32,768 B  AArch64 PE32+ 驱动
│   ├── MmcDxe.efi                  28,672 B  AArch64 PE32+ 协议栈
│   ├── SdProbe.efi                 24,576 B  AArch64 PE32+ 自检应用
│   ├── boot-judyln-repacked.img    重打包产物（功能等价，已全项校验）
│   ├── boot-judyln-test-inject.img 注入演示产物（塞了个 Shell 的 PE32 当占位，别刷）
│   └── unpacked/                   shim-fv.bin / inner-fv.bin / appended.dtb
├── esp/                        即插即用的 U 盘 ESP 载荷（含 sdprobe.nsh 零编译探测脚本）
├── drivers/                    **SD 卡驱动实现**
│   ├── SdhciMmcDxe/            SDHCI 硬件层 + MMC 协议适配 + 自检流程（4 个 .c）
│   ├── tests/sim/              SDHCI 模拟器：硬件层 31 项 + 协议层 36 项断言
│   ├── _syntaxcheck/           最小 EDK2 桩头，供 gcc -fsyntax-only
│   ├── pkg/JudylnSd.dsc        单独编三个 .efi 用的小平台描述（已实测通过）
│   ├── build.sh                接进 edk2-sdm845 + 出镜像
│   └── INTEGRATE.md            构建实录（含 7 个坑）与三个必须上机确认的点
├── uart/UART.md                调试通道总览：SBU 串口（免拆机）、屏幕回放、黑匣子、EDL
├── storage.md                  存储通道分析：为什么原厂固件读不了 SD、该用什么
├── sdcard-driver.md            SD 卡驱动方案与实施状态（含板级参数）
└── board/judyln.toml           从设备树 + DBG2 提取的真实板级参数
```

### 校验值

| 文件 | 大小 | SHA256 |
|---|---|---|
| boot-judyln.img（原始） | 6,174,720 | `cc96b89521c7838146a2f66894d37915b3da269d6fb6f75c9610e24b155812e6` |
| boot-judyln-repacked.img | 6,156,288 | `7c7ac4838fe8f5e8aec1f66b3dd02169d3e2ae7c584a38f5996467a478e90176` |
| boot-judyln-test-inject.img | 6,369,280 | `f48177059fc0fe6c82eeacd2d4a1345e6a7b0a073c6502772c8ea42737443f77` |

`boot-judyln-repacked.img` 已通过 `verify` 全项：外层/内层固件卷校验和、80 个 FFS 文件头校验、
LZMA 往返一致、内层卷与 DTB 与原始**逐字节相同**。它的意义是**证明拆-改-封回路可用**，
真机第一刷仍建议先刷原始镜像（排除工具引入的变量）。

---

## 三、镜像结构（已实测，非推测）

```
偏移 0         Android boot v1 header，page_size=2048，ramdisk_size=1（1 字节占位）
偏移 2048      kernel 区 6,169,882 B：
                 gzip(BootShim 32 KiB || FV 0x5F8000)   ← 解压后正好 0x600000
                 紧跟 gzip 流结尾的 FDT 721,936 B（d00dfeed，被 KernelFdtDxe 读取）
外层 FV @0x8000  长度 0x5F8000，块 1528×0x1000，含 2 个文件：
                 ├ 3e401783-…  SEC 核心 0x8938（PEI→DXE 交接 + 嵌套 FV 段）
                 └ 9e21fd93-…  固件卷镜像 0x52C0EE
                     └ GUID 段 ee4e5898-…（LZMA）→ 内层 FV 27,405,512 B，80 个文件
```

内层卷 80 个文件里，72 个带 UI 名（`UFSDxe`、`SimpleInitMain`、`Shell`…），LZMA props `0x5D`、
字典 16 MiB。外层卷尾部还有 **0xC25F0（约 796 KB）空余**，所以注入小体积驱动不必动 LogoDxe。

---

## 四、刷写与回滚（A/B 槽）

G7 是 A/B 设备，`boot_a` / `boot_b` 并存，这是免费的保险：

```bash
# 刷到 slot a，Android 留在 slot b
fastboot flash boot_a boot-judyln-repacked.img
fastboot --set-active=a
fastboot reboot

# 回滚
fastboot --set-active=b
```

如果 ABL 拒绝 `fastboot flash boot_a`（LG 原厂 ABL 常见），走 9008：

1. 用你的 firehose / QFIL 包，目标分区选 `boot_a`（LUN 与起始块以你包里的 `rawprogram` 为准）；
2. 写完不要动 `vbmeta`，已解锁设备不校验；
3. 变砖就走 EDL 回刷 `boot_a` + `abl_a`，不要碰 `xbl`/`tz`。

**第一刷不要动 `dtbo`、`vbmeta`、`system`。** 这三样一旦改，回 Android 就要另花时间。

---

## 五、三条可用通道（按"零成本"排序）

### 通道 1：USB 盘上的 ESP —— 今天就能跑，不用重编任何东西

`SimpleInitMain` 的字符串里有 `bootaa64.efi`、`\EFI\BOOT\`、`\EFI\`、`.*\.efi$`，说明它启动时会
扫所有 FAT 卷找 `.efi`。所以：

1. 一块 **FAT32** 盘（U 盘，或 **microSD + USB 读卡器**；**直接插手机里的 SD 卡不行**，
   固件没有 SD/MMC 控制器驱动，见 `storage.md`），根目录放 `EFI/BOOT/BOOTAA64.EFI`；
2. 插上，开机，SimpleInit 菜单里会多出一项；
3. 用 **USB 键盘**方向键选、回车确认（judyln 的实体按键在 Renegade 矩阵里标 `N`，
   但固件带 `UsbKbDxe`/`UsbMouseDxe`；不操作也行，菜单有 `Auto boot in %d seconds` 倒计时）。

`esp/` 目录里已经放好骨架和 `startup.nsh`，拷到 U 盘根目录即可。
这条通道的价值：**换载荷不用重新刷 boot 分区**，改 U 盘就行。

### 通道 2：UEFI Shell —— 固件自带，能跑脚本

FV 里有完整的 `Shell`（987 KB）。进去以后可以 `map -r`、`fs0:`、`load xxx.efi`、
`memmap`（**这是测真实内存布局最快的手段**，不要信 DTB 里写的 8 GiB）。

### 通道 3：UART —— **免拆机**，插在 USB-C 上

见 `uart/UART.md`。要点：G7 的 UART 已经引到 USB-C 的 **SBU1/SBU2** 边带脚上（postmarketOS 机型页有实测记录），
用一个 USB-Cereal 类适配器插上就有，不用焊手机。固件里的 `SerialDxe` + `TerminalDxe` + `ConSplitterDxe`
会把 **ConOut 文本**（Shell、SimpleInit 的字）镜像到串口——注意这不是 `DebugLib`，所以不依赖 RELEASE 构建的调试开关。
调试口参数从 DBG2 表里读出来了：`\_SB.UARD` @ `0x00A84000`，115200 8N1，1.8 V。

---

## 六、板级真实参数（从 `appended.dtb` 提取，供写驱动用）

| 项 | 值 | 说明 |
|---|---|---|
| model | `Qualcomm Technologies, Inc. SDM845 V2.1 - LG Electronics, judyln_lao rev_1.0` | |
| 面板 | **SW49408 / SW49409**，`1440×2880`，cmd mode，**DSC**，60 fps | DTB 里的模式；机身标称 3120 高，需实机 `memmap`/framebuffer 复核 |
| DSI 时序 | hfp 168 / hbp 88 / hpw 16，vfp 9 / vbp ~0 / vpw 1 | 另一组 1440×2160 模式：hfp=hbp=188 |
| MDSS | `qcom,mdss_mdp@ae00000`（0x81D40） | DSI PLL `@ae94a00`、`@ae96a00` |
| 触控（主） | `i2c@a98000` 下 `synaptics_s3707@20`，`synaptics,s3707` | **I2C SE14，从地址 0x20**，与 polaris 同 SE、同地址 |
| 触控（备） | `spi@894000` 下 `lge,sw49408/49409/49410` | 同机型不同 SKU 的另一套触控 |
| UFS | `ufshc@1d84000`、`ufsphy@1d87000`（qmp-v3）、`ufsice@1d90000` | XNU 块设备直接照这个写 |
| 内存 | `/memory` 声明 0x80000000+0x80000000 与 0x100000000+0xFC8A0000 | **声明值与实机不符，必须实测** |
| 安全区 | `hyp@85700000`、`xbl@85E00000`、`removed@85FC0000`、`qseecom@B2000000` | 做内存映射时避开 |

---

## 七、下一步（按依赖顺序）

1. **跑通通道 1**：U 盘 ESP → 进 SimpleInit → 确认能启动外部 `.efi`。这一步验证完，
   后面所有载荷迭代都不用再刷机。
2. **量真实内存**：Shell 里 `memmap`，把结果写进 `board/judyln.toml`，覆盖 DTB 的声明值。
3. **编 xnuloader**：拿 dipper 的 `XnuLoaderPkg`（`XnuLoaderDxe.c`）在 Linux 上编出 PE32，
   然后：
   ```bash
   python tools/jbootimg.py inject boot-judyln.img \
       --efi XnuLoaderDxe.efi --name "XNU Loader" -o boot-judyln-xnu.img
   ```
   工具会自动包 FFS、算 8 位校验、按需扩展内层卷、重压 LZMA、重写 FV 头与 boot 头。
4. **内核**：XNU 侧用 dipper 的补丁体系（同 SDM845），只换第五节那张表的板级常数。
5. **调试通道**：先做屏幕回放 + U 盘 `KLOG.TXT`（零成本、挂了也能拿到尸体），
   再插 USB-Cereal 看早期输出。**别把"买串口"当成第一步**，见 `uart/UART.md`。

---

## 八、工具用法

```bash
python tools/jbootimg.py info   boot-judyln.img      # 结构 + 校验现状
python tools/jbootimg.py verify boot-judyln.img      # 全项自检，退出码 0/1
python tools/jbootimg.py unpack boot-judyln.img -o work
python tools/jbootimg.py repack work --base boot-judyln.img -o new.img
python tools/jbootimg.py inject boot-judyln.img --efi x.efi --name "名字" -o out.img
```

`inject` 结束后会自动回读并跑一遍 `verify`，不通过会直接报错。
注入的驱动是标准 FFS `DRIVER` 类型、`TRUE` depex（无依赖表达式），DXE 阶段会被自动派发。
如果需要它在特定阶段执行，把 `.efi` 先用 edk2 的 `GenDepex` 处理成带 depex 的 FFS 再注入。

---

## 九、边界与风险

- 本工作区只改 `boot` 分区内容，不碰 GPT、不动 `userdata`，Android 随时可回。
- 注入的驱动跑在 DXE 阶段，有完整物理内存访问权限 —— **一个野指针就能让 UEFI 卡死**，
  但卡死不等于砖，长按电源重启或 EDL 重刷即可。
- `boot-judyln-test-inject.img` 是链路演示，里面的"载荷"是从固件里抠出来的 Shell，
  刷了只会多一个重复的 Shell，没有任何意义，**不要当真机验证用**。
