# 给 judyln 的 UEFI 加 SD 卡挂载

> **状态：已编译出 AArch64 EFI 并注入镜像，等待上机验证。**
>
> | 部件 | 文件 / 产物 | 状态 |
> |---|---|---|
> | SDHCI 硬件层 | `drivers/SdhciMmcDxe/SdhciMmcHw.c` | 硬件层 31 项断言 + 真机编译器通过 |
> | MMC 协议适配 | `drivers/SdhciMmcDxe/SdhciMmcDxe.c` | 新旧两代协议都实现，AArch64 编译通过 |
> | 自检流程 | `drivers/SdhciMmcDxe/SdhciMmcProbe.c` | 同上（CMD0/8/55/41/2/3/9/7/16/55/51/17） |
> | 自检 App | `drivers/SdhciMmcDxe/SdProbe.c` | `out/SdProbe.efi` 24,576 B |
> | 协议适配层 | `drivers/SdhciMmcDxe/SdhciMmcDxe.c` | 适配层 36 项断言（含多块/子块/延迟发命令/陈旧状态） |
> | 驱动 / 协议栈 | `out/SdhciMmcDxe.efi`、`out/MmcDxe.efi` | 32,768 B / 28,672 B，AArch64 PE32+ |
> | 成品镜像 | `out/boot-judyln-sd.img` | 6,166,528 B，sha256 `b52baa5e…`，FV 80→83 文件，校验全过 |
> | 零编译探测 | `esp/sdprobe.nsh` | 现在就能在 Shell 里跑 |
>
> **未验证的三件事**（必须在真机上确认，见 `drivers/INTEGRATE.md` 第 7 节）：
> `0x14004/0x14008` 两个 GCC 分支偏移、R2 长响应的字节排列、PM8998 L21/L13 是否已由 ABL 上电。

---

## 1. 三条路线，选中间那条

| 路线 | 做法 | 代码量 | 风险 |
|---|---|---|---|
| A. 伪装 PCI | 仿 `XhciPciEmulation`，把 SDCC2 的 MMIO 包成 PciIO，复用 `SdMmcPciHcDxe` | ~600 行（含 `PciRootBridgeIo`） | 要重写一套根桥，坑多 |
| **B. 走 MmcDxe（推荐）** | 实现 `EFI_MMC_HOST_PROTOCOL`，复用 `EmbeddedPkg/Universal/MmcDxe` | **~400 行** | 只需操作 SDHCI 寄存器 |
| C. 全自己写 | SDHCI + 卡初始化 + 块设备全手写 | ~1800 行 | 不建议 |

**选 B** 的理由：`MmcDxe` 已经把 SD 卡的初始化状态机（CMD0/CMD8/ACMD41/CMD2/CMD3/CMD9/CMD7、
SCR 读取、总线宽度切换、多块读写）全做完了，只向外要五个回调：

```c
EFI_MMC_HOST_PROTOCOL {
  MmcBuildDevicePath
  MmcNotifyState          // 插拔/卡状态
  MmcReceiveResponse
  MmcReadBlockData
  MmcWriteBlockData
  MmcSendCommand
  MmcSetIos              // 时钟/总线宽度/电压
}
```

我们只需要用 SDHCI 寄存器把这五个填满。这正是 SDM845 SDCC2 唯一需要我们做的事。

固件里已有的 `PartitionDxe` + `Fat` + `DiskIoDxe` 会在 `MmcDxe` 之上自动接起来，
**不需要改这三个**，`map -r` 就能看到 `fsN`。

---

## 2. 板级参数（从 `appended.dtb` 提取，不是推测）

### 控制器

| 项 | 值 | 来源 |
|---|---|---|
| 基址 | **`0x08804000`** | `reg = <0x8804000 0x1000>` |
| 窗口 | 4 KiB | 同上 |
| 型号 | `qcom,sdhci-msm-v5`（SDHCI 5.0 兼容） | `compatible` |
| 总线宽度 | 4-bit | `qcom,bus-width = <4>` |
| 中断 | **SPI 204**（主）、**SPI 222**（wakeup） | `interrupts = <0 0xcc 0>, <0 0xde 0>` |
| 支持频率 | 400k / 20M / 25M / 50M / 100M / **201.6M** | `qcom,clk-rates` |
| 最大速率 | 201.6 MHz（SDR104） | `qcom,devfreq,freq-table` |

### 供电

| 项 | 值 | 来源 |
|---|---|---|
| **VCC**（卡供电） | **PM8998_L21**，2.95 V | `vdd-supply = <&rpmh-regulator-ldoa21>` |
| **VCCQ**（IO 供电） | **PM8998_L13**，1.8 V ↔ 2.96 V | `vdd-io-supply = <&rpmh-regulator-ldoa13>` |
| VCC 目标 | L21 @ 2 950 000 µV | `qcom,vdd-voltage-level = <0x2d0370>` |
| VCCQ 双档 | 1.8 V / 2.96 V | `qcom,vdd-io-voltage-level = <0x1b9680 0x2d2a80>` |

> VCCQ 双档 = 支持 UHS-I。**不切 1.8 V 也能用，只是卡在 High Speed（50 MHz）而不是 SDR104**。
> 第一版可以先固定 2.96 V，跳过 voltage switch 流程，成功率更高。

### GPIO（TLMM）

| 功能 | 目标 | 配置 |
|---|---|---|
| **卡检测 CD** | **GPIO126**（低有效） | `cd-gpios = <&tlmm 126 GPIO_ACTIVE_LOW>`；LG 的 dtsi 里叫 `sd_card_det_n`，pull-up，drive 2mA |
| SDC2_CLK | `sdc2_clk` 专用 pad | drive 16mA，无偏置 |
| SDC2_CMD | `sdc2_cmd` 专用 pad | drive 10mA，pull-up |
| SDC2_DATA0–3 | `sdc2_data` 专用 pad | drive 10mA，pull-up |

> **一个容易搞错的地方**：`sdc2_clk` / `sdc2_cmd` / `sdc2_data` **不是 GPIO 号**，
> 是 TLMM 里的专用 pad（binding 明确写着它们"只支持 bias 和 drive-strength，不支持 mux"，
> 而 gpio0–gpio149 才支持 mux）。所以不存在"SD 卡用 GPIO 99–104"这种说法。
>
> **第一版建议完全跳过这三组配置**，假设 ABL 已经把 pad 留在 SDC 功能态。
> 只有读卡失败、且怀疑信号完整性时再补 drive-strength。

只有 **CD 那一个是真 GPIO**（126），这也是唯一需要我们自己配的引脚。

### 时钟

| 项 | 值 |
|---|---|
| SDCC2_APPS_CLK | GCC clock ID **0x70** |
| SDCC2_AHB_CLK | GCC clock ID **0x71** |
| 参考时钟 | 201.6 MHz（对应 `clk-rates` 上限） |

---

## 3. 阶段 0：先探测，不写一行代码（5 分钟，现在就能做）

这个控制器**现在就是通电的**（Android 在用），而且 SDCC2 的 MMIO 在 UEFI 里没被任何人占。
所以进 Shell 直接读寄存器，就能判断三件事：MMIO 通不通、时钟开没开、供电在不在。

固件里的 Shell 是完整版（已确认含 `dmem` / `mm` / `devtree` / `bcfg`，987 KB），这些命令都能用。

### 先做一个对照实验（重要）

```
dmem 0x0A84000 0x20
```

UART 基址，**已知被 `SerialDxe` 映射过**。这里应该能读到非全 0 / 非全 F 的值。
然后再读 SD 控制器：

```
dmem 0x08804000 0x100
```

- 两个都能读 → 内存映射没问题，继续
- UART 能读、SDCC2 一读就卡死/重启 → **SDCC2 这段 MMIO 没被 `sdm845Dxe` 覆盖**，
  要先在 DXE 里 `gDS->AddMemorySpace()` + `gDS->SetMemorySpaceAttributes()`，
  这属于已知问题，不是坏消息

> 卡死不会损坏任何东西，强制重启即可 —— 这是纯读操作。

### 精确读三个值

```
mm 0x088040FE -w 2 -n 1      # Host Controller Version
mm 0x08804040 -w 4 -n 2      # Capabilities（低 32 位 / 高 32 位）
mm 0x08804024 -w 4 -n 1      # Present State
```

`mm` 的 `-w` 是宽度、`-n` 是连续个数，地址写在最前面。

### 判读表

| `Version`（0xFE） | `Capabilities[0]` bits[15:8]（Base Clock MHz） | 结论 | 下一步 |
|---|---|---|---|
| `0xFFFF` 或 `0x0000` | — | MMIO 通了但控制器没上电，或被时钟门控挡着 | 先配 GCC 时钟（把阶段 2 提前） |
| 合理值（如 `0x0005` / `0x0500`） | **0** | 寄存器能读，但**时钟没开** | 配 SDCC2 时钟，这是真正耗时的部分 |
| 合理值 | **200** 或 **201** | **时钟已开**，直接能干活 | 跳到阶段 3，省掉最麻烦的一步 |

如果 `Base Clock = 0` 但 Version 正常，说明 ABL 留了门控没开 —— 这很常见，
因为 ABL 只从 UFS 引导，从来不碰 SD 卡。

### 再顺手确认 TLMM 可访问

```
dmem 0x03400000 0x20
```

`pinctrl@03400000`（TLMM）的头 32 字节。能读到值就说明 GPIO 控制器这段 MMIO 是映射的，
后面配 GPIO126 才有戏。

> **不建议在阶段 0 手工去读 GPIO126 的电平**：TLMM 里 GPIO n 的配置寄存器偏移
> 是 `0x1000 * (n/16)` 还是别的排布，随 SoC 代次变，没有权威文档时靠猜十有八九是错的，
> 读错地址还可能触发总线异常。这一项交给阶段 2 的驱动去读，Shell 阶段只确认基址可访问。
>
> 之所以值得单独验一次 TLMM，是因为 **Card Inserted 是纯 GPIO 电平**：
> 不需要时钟、不需要发命令，是整个工程里唯一能独立自证的环节。
> 等驱动写好后，`Present State` bit16 会随插拔翻转 —— 那一刻就证明 GPIO 配对了。

---

## 4. 阶段划分与验收信号

| 阶段 | 内容 | 验收信号 | 预估 |
|---|---|---|---|
| **0** | Shell peek 寄存器 | 三个值拍下来 | 5 分钟 |
| **1** | 编译环境 | Docker 里 `build.sh -d judyln` 出 `boot_judyln.img` | 1 小时（首次拉源码） |
| **2** | 时钟 + GPIO + CD 探测 | 插卡后 `Present State` bit16（Card Inserted）随插拔变化 | 半天 |
| **3** | `SdhciMmcHostDxe` + `MmcDxe` | `map -r` 出现新的 `fsN`，`fsN:` 能 `ls` | 1–2 天 |
| **4** | 接到 ESP 流程 | `startup.nsh` 从 SD 卡跑起来 | 半小时 |

**阶段 2 的验收信号设计得很关键**：`Present State` bit16「Card Inserted」是纯 GPIO 直读，
不依赖时钟、不依赖命令通道。所以它能单独验证 CD 引脚和 GPIO 配置对不对 ——
**这是整个工程里唯一一个不需要串口就能自证的环节**。

---

## 5. 实际实现的代码结构

```
drivers/
├── SdhciMmcDxe/
│   ├── SdhciMmc.h            寄存器定义 + 板级常量 + 对外接口
│   ├── SdhciMmcHw.c          SDHCI 硬件层：复位/时钟/供电/命令/PIO（约 520 行）
│   ├── SdhciMmcDxe.c         EFI_MMC_HOST_PROTOCOL 适配 + 驱动入口 + GCC/GPIO 配置
│   ├── SdhciMmcProbe.c       自检流程（CMD0/8/55/41/2/3/9/7/16/17），不依赖 MmcDxe
│   ├── SdProbe.c             UEFI Application 入口（Shell 里可单独跑）
│   ├── SdhciMmcDxe.inf       驱动模块
│   └── SdProbe.inf           自检工具模块
├── tests/sim/main.c          SDHCI 寄存器模拟器 + 回归断言（x86 上跑）
├── _syntaxcheck/             最小 EDK2 桩头，供 gcc -fsyntax-only 使用
└── build.sh                  接进 edk2-sdm845 并出镜像
```

### 四个关键设计决定

| 决定 | 理由 |
|---|---|
| **全轮询，不用中断** | UEFI 阶段没有 GIC 中断服务可用，轮询最简单；SDHCI 的 `INT_STATUS` 在 `INT_ENABLE=0` 时照样置位 |
| **PIO，不配 ADMA** | 少写一套描述符环；SD 卡带宽瓶颈在卡本身，放日志/载荷完全够 |
| **命令与数据在 `SendCommand` 内一次做完** | MmcDxe 会在 `SendCommand` 之后紧接调 `ReadBlockData`，分两处做状态机极易对不上；把后者做成空实现最稳 |
| **CRC 校验按命令号判断** | CMD1/CMD41 是 R3（无 CRC），按响应类型判断会一律加 CRC 而产生假 CRC 错误 |

还有一个安全阀：**驱动入口先读卡检测，无卡直接 `return EFI_SUCCESS` 退出**。
万一控制器那段 MMIO 挂死，拔掉卡就能正常开机，不会陷入启动循环。

### 初始化顺序（照 SDHCI 规范）

```
1. 读 Version(0xFE) 与 Capabilities(0x40)，base clock = CAP[15:8] MHz；
   为 0 直接返回 EFI_UNSUPPORTED —— 说明寄存器窗口没真正打开
2. Software Reset(0x2F bit0=1)，轮询等自清
3. 上电 0x29 = 0x0E|0x01（3.3 V + Bus Power），等 5 ms
4. Timeout Control 0x2E = 0x0E；Host Control 0x28 = 0x01（1-bit、PIO）
5. 时钟：分频 = base/(2*目标)，写 0x2C 的 bit15:8 + bit7:6，等 bit1 稳定，再置 bit2
6. 之后交给 MmcDxe：CMD0/8/55/41/2/3/9/7/16，再按需 SetIos 提频到 25/50 MHz + 4-bit
```

---

## 6. 编译：已打通

WSL2（Ubuntu 24.04）里装了 `gcc-aarch64-linux-gnu`，从 gitee 镜像拉了
`edk2-stable202408`，用 `drivers/pkg/JudylnSd.dsc` 单独编三个模块，**已成功**：

```
out/MmcDxe.efi         28672 B  PE32+ EFI boot service driver, Aarch64
out/SdhciMmcDxe.efi    32768 B  PE32+ EFI boot service driver, Aarch64
out/SdProbe.efi        24576 B  PE32+ EFI application,        Aarch64
```

完整步骤与踩过的 7 个坑见 `drivers/INTEGRATE.md` 第 0 节。

另外本地还有两层不需要 ARM 工具链的验证（都能随时复现）：

```bash
# 1) 语法 + 类型检查（用 _syntaxcheck 里的最小 EDK2 桩头）
gcc -fsyntax-only -std=gnu99 -Wall -Wextra \
    -I _syntaxcheck -I SdhciMmcDxe SdhciMmcDxe/*.c

# 2) 逻辑回归：模拟 SDHCI 寄存器模型，把驱动完整跑一遍
gcc -std=gnu11 -I _syntaxcheck -I SdhciMmcDxe \
    tests/sim/main.c SdhciMmcDxe/SdhciMmcHw.c SdhciMmcDxe/SdhciMmcProbe.c -o sim
./sim     # 23 项断言，当前全绿
```

模拟器验证的是：复位/时钟轮询收敛、分频算出 250（200 MHz → 400 kHz）、
短响应落在 `Response[0]`、R2 四字排列、单块/多块 PIO 读、MBR 签名。
**它不能验证真硬件行为**，只证明代码逻辑自洽。

### 出固件的三条路

**路线 1（推荐，改固件）**

```bash
git clone https://github.com/edk2-porting/edk2-sdm845 --depth=1
cd edk2-sdm845
/path/to/drivers/build.sh build .        # 自动拷模块 + 改 judyln.dsc/.fdf.inc
```

脚本会往 `Platform/LGE/sdm845/judyln.dsc` 的 `[Components.common]` 和
`judyln.fdf.inc` 各加三行：

```
SdhciMmcPkg/Driver/SdhciMmcDxe/SdhciMmcDxe.inf
SdhciMmcPkg/Application/SdProbe/SdProbe.inf
EmbeddedPkg/Universal/MmcDxe/MmcDxe.inf        ← 必须加，否则没人消费我们的协议
```

**路线 2（不改固件，注入现有镜像）**

```bash
/path/to/drivers/build.sh inject .
# 产物 out/boot-judyln-sd.img = 原镜像 + SdhciMmcDxe.efi + SdProbe.efi + MmcDxe.efi
```

`tools/jbootimg.py inject` 已支持一次注入多个 EFI（实测 80 → 82 个文件，全部校验通过）。
注意这条路的 EFI 必须是**独立无依赖**的 PE32；EDK2 生成的就是。

**路线 3（先不编译，只探测）**

把 `esp/sdprobe.nsh` 拷到 U 盘根目录，进 Shell 跑 `fsN://sdprobe.nsh`，
只读不写，5 分钟就能拿到 `[1][2][4][5][6]` 五组数字。

> 注意：整包重建**会丢掉**现有镜像里 `SimpleInit` 的 LVGL 资源和菜单配置。
> 只想加驱动就用路线 2。

---

## 7. 先说清楚这个功能能带来什么、不能带来什么

**能**：
- SD 卡当 ESP：`startup.nsh`、载荷 `.efi`、日志都放卡上，改东西不用刷机、不用拔 U 盘
- 大容量：放 iOS IPSW（几个 GB）、内核调试符号、多次 boot 的日志快照
- 不影响 UFS 上的 Android

**不能**：
- **XNU 侧仍然读不到 SD 卡**。dipper 的两万五千行补丁里没有 SD 驱动，
  未来的根设备是 **UFS 上的 darwin 分区**，跟 SD 卡无关。
- 不能当数据盘给 Android 用（Android 有自己的内核驱动，跟 UEFI 这套互不相干）

所以它的定位是：**一个方便的调试载荷盘**，不是"给手机扩容"。

---

## 8. 如果最后调不通，回退方案是什么

按成本从低到高：

1. **固定 3.3 V、单线（1-bit）、400 kHz** 起步。慢，但 SD 卡在最低速下几乎一定认。
   很多 SDHCI 移植的第一次成功都是这么来的。
2. **跳过 UHS-I**（不切 VCCQ 1.8 V）。省掉 voltage switch 流程，SDR104 不要了。
3. **CD 用轮询不用中断**。省掉 GIC 配置，`MmcNotifyState` 里每 100 ms 查一次 GPIO126。
4. 全部失败 → U 盘 / 读卡器（已经在用）。

---

## 9. 一句话

技术上完全可行，400 行左右，`MmcDxe` 帮我们干掉了 80% 的工作。
但**先花五分钟做阶段 0**：如果 `Base Clock` 是 0，说明时钟要自己配，
那才是真正耗时的部分；如果已经是 200，这事半天就能见结果。
