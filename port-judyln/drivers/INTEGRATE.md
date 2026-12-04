# 接进 edk2-sdm845 并出镜像

> **状态：已实测编译通过。** 三个 AArch64 PE 已经产出并注入镜像：
>
> | 产物 | 大小 | 类型 | 说明 |
> |---|---|---|---|
> | `out/MmcDxe.efi` | 28,672 B | EFI boot service driver | 协议栈消费者 |
> | `out/SdhciMmcDxe.efi` | 32,768 B | EFI boot service driver | 我们的主机驱动 |
> | `out/SdProbe.efi` | 24,576 B | EFI application | 自检工具 |
> | `out/boot-judyln-sd.img` | 6,166,528 B | Android boot v1 | 标准版：上面三个已注入（FV 80 → 83） |
> | `out/boot-judyln-sd-safe.img` | 6,166,528 B | Android boot v1 | 安全版：驱动不写 GCC、不自检 |
> | `out/boot-judyln-probe.img` | 6,166,528 B | Android boot v1 | 对照版：只加 SdProbe（不自动运行） |
>
> 镜像 sha256 标准版 `b52baa5e88ffb4a313afbf756cc16353017e2ede69d2bf0ddd190b08fe4ba6f7`
> 安全版 `65186be888b86625c57115be0914b9b4e648218b00b4968b05cb58f707e7391b`
> 对照版 `658b212a0659c53f290b369f1051903211a05ea3190e4beb17321c36bf6826f7`
>
> 注入结果是可复现的（FFS 的 GUID 由"名字+内容"派生，不是随机数）。

---

## 0. 已实测的构建路径（Ubuntu 24.04 / WSL2）

不需要 Renegade 整包树，只编三个模块就够：

```bash
# 1) 依赖
apt install -y gcc-aarch64-linux-gnu binutils-aarch64-linux-gnu uuid-dev acpica-tools nasm

# 2) 源码（github 不通时用 gitee 镜像）
git clone --depth 1 --branch edk2-stable202408 https://gitee.com/mirrors/edk2 ~/edk2
cd ~/edk2 && make -C BaseTools -j$(nproc)

# 3) 放入模块与小平台描述
cp -r <本项目>/drivers/SdhciMmcDxe  JudylnSd/Driver/
cp <本项目>/drivers/pkg/JudylnSd.dsc JudylnSd/pkg/

# 4) 构建（前缀必须显式给，否则会用宿主 gcc）
export WORKSPACE=~/edk2 GCC5_AARCH64_PREFIX=aarch64-linux-gnu-
. ./edksetup.sh
build -p JudylnSd/pkg/JudylnSd.dsc -a AARCH64 -t GCC5 -b RELEASE -n 24
```

产物在 `Build/JudylnSd/RELEASE_GCC5/AARCH64/`。

### 这条路上踩到的 5 个坑（都已写进 DSC，或用目录占位绕过）

| 现象 | 原因 | 处理 |
|---|---|---|
| `Instance of library class [RegisterFilterLib] is not found` | 2023 之后新增的库类 | DSC `[LibraryClasses]` 加 `RegisterFilterLibNull` |
| `File/directory not found: MdePkg/.../mipisyst/library/include` | 子模块目录空（浅克隆没拉） | 建空目录即可，不编那个库 |
| `File/directory not found: MdeModulePkg/.../brotli/c/include` | 同上 | 同上 |
| `Makefile: BrotliCompress.o Error 1` | `BaseTools/Source/C/BrotliCompress/brotli` 是子模块 | 不需要它，只编 `GenFw/GenSec/GenFfs/GenFv/GenCrc32` 即可 |
| `unrecognized option '-mlittle-endian'` | `GCC5_AARCH64_PREFIX` 为空 → 用了宿主 gcc | 构建前 `export GCC5_AARCH64_PREFIX=aarch64-linux-gnu-` |
| `undefined reference to __stack_chk_guard` | Ubuntu 的 gcc 默认开栈保护/PIE | DSC 里 `-fno-stack-protector -fno-pie` |
| `undefined reference to memcpy` | gcc 把结构体拷贝优化成 memcpy，而 EDK2 不带 C 库 | DSC 里挂 `NULL\|ArmPkg/Library/CompilerIntrinsicsLib/CompilerIntrinsicsLib.inf` |

### 两代 MMC 协议的差异（这版驱动都支持）

EDK2 在 2022 年改了 `EFI_MMC_HOST_PROTOCOL`：

- 旧：`SendCommand(This, Cmd, Arg, Type, DataSize, Buffer)` —— 数据随命令一起传
- 新：`SendCommand(This, Cmd, Arg)` + 独立的 `ReadBlockData/WriteBlockData`

驱动用 `MMC_CMD_LONG_RESPONSE` 这个只在新头里出现的宏来判别，两条分支都实现。
新接口下额外要处理三件事（因为块大小必须在发命令前写死）：

1. `ACMD51` 只有 8 字节，走子块传输；
2. `ACMD6`（设总线宽度）和 `CMD6`（SWITCH_FUNC）同号，靠参数大小区分有没有数据；
3. `CMD8` 在 SD 上无数据、在 eMMC 上要读 512 字节 EXT_CSD，靠卡类型区分。

### 多块命令必须"延迟发命令"

新接口下 `IsMultiBlock` **必须返回 TRUE**，这一点踩过坑：

一开始返回 FALSE，想让 MmcDxe 按块发 CMD17，看起来更简单。但 `MmcIoBlocks` 的块循环
并不重新计算 `RemainingBlock` —— 第一轮之后 `BlockCount` 变成 0，第二轮就拿 CMD18 去读
0 个块，`BytesRemaining` 永远减不到 0，**死循环**。

所以按多块走，随之而来的问题是：CMD18/25 的块数要到 `ReadBlockData` 才知道，
而 SDHCI 的 Block Count 必须在写 Command 寄存器之前定死。解法是

- `SendCommand(18/25)` 只记账、不发命令，直接返回成功；
- `ReadBlockData/WriteBlockData` 拿到 `Length` 后再一次性发命令 + 搬数据。

`MmcTransferBlock` 在 `SendCommand` 之后不会调 `ReceiveResponse`，所以延迟是安全的。
这条逻辑有专门的单元测试兜底（`tests/sim/api.c`，36 项断言）。

---

## 1. 接进 Renegade 整包树（手工版）

`build.sh` 会做这些事；如果它在你那棵树上报错（路径/代号不一样），照下面手工来。

---

## 2. 放文件

```
<Sdm845Root>/
└── SdhciMmcPkg/
    ├── Driver/SdhciMmcDxe/
    │   ├── SdhciMmc.h
    │   ├── SdhciMmcHw.c
    │   ├── SdhciMmcProbe.c
    │   ├── SdhciMmcDxe.c
    │   └── SdhciMmcDxe.inf
    └── Application/SdProbe/
        ├── SdProbe.c
        └── SdProbe.inf
```

`SdProbe.inf` 里的 `[Sources]` 用相对路径复用驱动源码：

```
  ../../Driver/SdhciMmcDxe/SdhciMmc.h
  ../../Driver/SdhciMmcDxe/SdhciMmcHw.c
  ../../Driver/SdhciMmcDxe/SdhciMmcProbe.c
  SdProbe.c
```

## 3. 改 `Platform/LGE/sdm845/judyln.dsc`

在 `[Components.common]` 里加三行：

```
  SdhciMmcPkg/Driver/SdhciMmcDxe/SdhciMmcDxe.inf
  SdhciMmcPkg/Application/SdProbe/SdProbe.inf
  EmbeddedPkg/Universal/MmcDxe/MmcDxe.inf
```

**第三行不能省。** 我们的驱动只 `PRODUCES` `EFI_MMC_HOST_PROTOCOL`，
真正去读卡、建 `BlockIo`、挂 FAT 的是 `MmcDxe`；没有它，协议装好也没人用，
`map -r` 不会出现新的 `fsN`。

如果构建报 `EmbeddedPkg not found`，在同一个 dsc 的 `[Packages]` 段加：

```
  EmbeddedPkg/EmbeddedPkg.dec
```

## 4. 改 `Platform/LGE/sdm845/judyln.fdf.inc`

末尾加：

```
INF SdhciMmcPkg/Driver/SdhciMmcDxe/SdhciMmcDxe.inf
INF SdhciMmcPkg/Application/SdProbe/SdProbe.inf
INF EmbeddedPkg/Universal/MmcDxe/MmcDxe.inf
```

## 5. 编

```bash
cd <Sdm845Root>
docker-compose run --rm edk2 ./build.sh -d judyln
# 或本机（需 gcc-aarch64-linux-gnu）
./build.sh -d judyln
```

产物：

```
Build/judyln/RELEASE_GCC5/AARCH64/SdhciMmcDxe.efi
Build/judyln/RELEASE_GCC5/AARCH64/SdProbe.efi
Build/judyln/RELEASE_GCC5/FV/SDM845_EFI.fd        (整包)
```

整包刷机就是原来的流程。**只想加驱动、不动其它东西**，用注入：

```bash
python3 ../tools/jbootimg.py inject boot-judyln.img \
    --efi Build/judyln/RELEASE_GCC5/AARCH64/MmcDxe.efi      --name MmcDxe \
    --efi Build/judyln/RELEASE_GCC5/AARCH64/SdhciMmcDxe.efi --name SdhciMmcDxe \
    --efi Build/judyln/RELEASE_GCC5/AARCH64/SdProbe.efi     --name SdProbe \
    -o boot-judyln-sd.img
```

顺序有讲究：`MmcDxe` 放前面，注入后 FV 里的排列和 dispatch 顺序更自然。

---

## 6. 上机后的验证顺序

| 步骤 | 命令 | 看到什么就算过 |
|---|---|---|
| 1 | Shell 里 `fs0:\sdprobe.nsh`（或内置 FV 里的 `SdProbe`） | 打出 SDHCI/GCC/TLMM 三组寄存器，且 `card present` |
| 2 | 同上 | `CMD8 回显 0x1AA 正确` |
| 3 | 同上 | `ACMD41 完成`，且 `SDHC/SDXC` |
| 4 | 同上 | `CMD17 读到 512 字节`，且 `55AA` 在 510/511 |
| 5 | 重启，看驱动自己的打印 | `已安装 MMC Host 协议` + `MmcDxe 已绑定` |
| 6 | `map -r` | 多出 `fsN`（通常是 `fs1`） |
| 7 | `fsN:` + `ls` | 列出卡上的文件 |

到第 7 步，SD 卡就是可用的 ESP 了。

---

## 7. 三个必须在真机确认的点

代码逻辑已经在模拟器里过了 67 项断言（硬件层 31 + 协议层 36），但下面三件事模拟器管不了：

### 6.1 GCC 分支时钟偏移 `0x14004` / `0x14008`

来自 Linux `gcc-sdm845.c` 的块布局推断（`gcc_sdcc2_apps_clk_src.cmd_rcgr = 0x1400c`，
CBCR 在 RCG 之前）。**驱动里带了形状检查**：读到的值既不是 0、bit31 又没置位时，
不写，只打印"形态可疑"。

验证：`sdprobe.nsh` 的第 [4] 段。若两个值都是 `0x80000000`（停振）或 `0x00000000`，
基本可以放心；若出现奇怪值（如 `0x00000001` 之外还带一堆位），说明偏移不对 ——
那就把 `JudylnEnableGccBranch` 的两次调用注释掉，改用"只读不写"跑一遍看能否读到 Version。

### 6.2 R2 长响应的字节排列

`SdhciReadResponse` 用的是 Linux `sdhci_read_rsp_136` 的排列。**EDK2 部分驱动用
另一种（逐字 SwapBytes32）**，两者不可能同时正确。真机上只要看一行：

```
CID: ...   Manufacturer ID = 0x?? 
```

`0x01`–`0x1B` 是正常厂商号（SanDisk=0x03、Samsung=0x1B、Kingston=0x41(不在此范围)…）。
如果打出来是 `0xEE` 这类明显离谱的值，就是排列错了，把
`SdhciReadResponse` 的 `LONG` 分支换成：

```c
Response[0] = SwapBytes32 (SdhciRead32 (Host, SDHCI_RESPONSE + 0x0C));
Response[1] = SwapBytes32 (SdhciRead32 (Host, SDHCI_RESPONSE + 0x08));
Response[2] = SwapBytes32 (SdhciRead32 (Host, SDHCI_RESPONSE + 0x04));
Response[3] = SwapBytes32 (SdhciRead32 (Host, SDHCI_RESPONSE + 0x00));
```

同时 CSD 解码也会跟着对/错：`CSD v2.0, C_SIZE=...` 那行的容量要和卡上印的一致。

### 6.3 PM8998 的 L21 / L13 有没有上电

驱动只打开了 SDHCI 自己的 `BUS_POWER` 位，**真正给卡供电的是 PMIC 的 LDO**：

- VCC = **PM8998_L21** @ 2.95 V
- VCCQ = **PM8998_L13** @ 1.8 / 2.96 V

ABL 只从 UFS 引导，很可能根本没开这两路。判断方法很直接：

- `sdprobe.nsh` 第 [1] 段能读到正常 Version（说明 SDCC2 的 AHB 时钟是开的）
- 但第 [2] 段 `base clock` 正常、`CMD8` 却没回应 → **十有八九是卡没供电**

这种情况的解法按成本排序：

1. 在驱动里加 PMIC 调用（需要你树里 `PmicDxe` 暴露的协议，不同树接口不同），
2. 或者从 ABL 侧配置（改 `boot_images` 的 LDO 默认状态，需重刷 xbl），
3. 或者先接受"SD 卡只能读、不能冷启动识别"，作为临时验证手段。

---

## 8. 已知坑

- **`map -r` 后 `fsN` 编号可能变**：`startup.nsh` 已经改成按 `judyln.tag` 找盘，不依赖固定编号。
- **别用 exFAT**：UEFI 的 `Fat` 驱动只认 FAT32/FAT16。
- **`SdProbe` 会重跑完整初始化**，包括 CMD0 复位。在已经由驱动接管过卡的情况下再跑，
  可能让 MmcDxe 的缓存状态失效 —— 报错就重启一次再看。
- **`JUDYLN_SELFTEST_ON_LOAD`** 默认开着（`SdhciMmcDxe.c` 顶部）。稳定后改成 0，
  免得每次开机都打印一大段。
- **FFS 段必须 4 字节对齐**。`tools/jbootimg.py` 早期版本没补这个 padding，
  `MmcDxe`（名字 6 字符 → UI 段 18 字节）的 PE32 段就错位了，卷解析会读到非法段类型
  `0x5A`；`SdhciMmcDxe`/`SdProbe` 因为长度恰好对齐才没暴露。现在 `build_section`
  会补 0，且注入前会重新解析自检一遍。
