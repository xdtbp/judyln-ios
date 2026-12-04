# G7 (judyln) 调试通道：不拆机怎么做

> 本文件替换旧版。旧版把 `0x00A90000` 当成唯一候选串口基址、并说"想调试必须焊"，两条都不准确，
> 已按镜像里的 **DBG2 / DSDT** 证据和 postmarketOS 社区实测重写。

## 0. 直接回答

**有。一根线，插在 USB-C 口上，不用拆机、不用焊手机。**

G7 的 UART **本来就被引到 USB-C 的 SBU1 / SBU2 两个边带脚上**，postmarketOS 的机型页对此写得很明确：

> UART is accessible with a standard USB Cereal adapter. (UART RX is SBU1 and UART TX is SBU2 of the USB-C port.)

需要的是一个 **USB-Cereal** 类适配器：一头是 USB-C 公头插进 G7，内部把 SBU1/SBU2 接到 USB-UART 桥，
另一头在你电脑上就是一个普通串口。它不碰 D+/D-，所以和 USB 数据（fastboot/adb）互不影响，板上还带一个 pass-through 口。

**但先别急着买。** 你现在的处境里，"没有串口"其实不是最痛的瓶颈——真正的问题是
"内核挂了不返回，日志留在内存里没人捞"。这件事不用线也能解。见第 3、4 节。

---

## 1. 四条通道，按"今天就能用"排序

| # | 通道 | 需要什么 | 能看到哪一级 | 挂死时能看到吗 | 成本 |
|---|---|---|---|---|---|
| A | 屏幕控制台 | 什么都不用 | UEFI 全程；XNU 只要 framebuffer 通 | 部分（屏幕停在最后一行） | 0 |
| B | 内核日志落盘 / 内存保留 | 改 loader 几十行 | XNU 全程 | **能**（重启后回放） | 0 |
| C | USB-C SBU 串口 | 一个 USB-Cereal（¥300 或自制 ¥50） | XBL → ABL → UEFI → XNU 全程 | 能（如果 XNU 的 putc 接到了串口） | 低 |
| D | EDL 9008 内存取证 | 你已有 9008 包 | 事后快照 | 能，但是尸体解剖 | 0 |

排序理由：A 已经具备（你这版固件里 `SimpleFbDxe` + `GraphicsConsoleDxe` + `ConSplitterDxe` 齐全）；
B 是 dipper 那边已经跑通的机制，移植成本最低；C 才是"锦上添花但确实好用"；D 是兜底。

---

## 2. USB-C 串口（通道 C，免拆机）

### 2.1 买现成的

| 选项 | 说明 | 价格 |
|---|---|---|
| **USB-Cereal**（Soldered 出品，Google 开源设计） | 三个口：DUT / pass-through / debug；滑动开关选 1.8 V 或 3.3 V；FT232RNQ 或 CP2102N；最高 3 Mbps | ~$49 + 运费 |
| 自制：USB-C 公头 breakout + CP2102N 模块 | 需要把 SBU1/SBU2 引到 breakout 的焊盘上，**焊的是转接板，不是手机** | ¥40–60 |

自制要点：CP2102N 的 `VIO` 接 1.8 V 才能出 1.8 V 电平；用 3.3 V 模块 + 电阻分压只能救"手机→电脑"这个方向
（而且很多 3.3 V 模块的 VIH=2.31 V，读 1.8 V 高电平本来就不保证），反方向会把 3.3 V 打进 1.8 V 域。稳妥用 1.8 V 模块或 TXS0102。

**不要** 去买"USB-TTL 串口线"直接接 SBU——那是 5 V/3.3 V 的，插上就是给 SoC 的 IO 上刑。

### 2.2 接法与方向

```
G7 SBU2 (TX) ──────► 适配器 RX
G7 SBU1 (RX) ◄────── 适配器 TX      （只看日志时可不接）
GND          ──────  GND
```

三条硬规则：

1. **USB-C 插头有方向**。SBU1/SBU2 只存在于连接器的一面，而 USB-Cereal **没有自动换向**。
   没输出第一件事是把插头翻个面再插。
2. **电平选 1.8 V**。SDM845 的 IO 是 1.8 V 域。
3. **两边 TX/RX 交叉**不成立时，先怀疑方向再看波特率。pOS 记的是 RX=SBU1、TX=SBU2；适配器厂家的丝印
   常按"适配器自身视角"标，两者容易反。现象是"完全静默"而不是"乱码"，所以先翻面/对调，再怀疑波特率。

### 2.3 固件自己声明的串口参数（从镜像里读出来的，不是猜的）

我在内层固件卷的 `AcpiTables` 里解析到了 **DBG2** 表（Microsoft Debug Port Table v2，就是"我的调试口在哪"的官方声明）：

| 项 | 值 | 来源 |
|---|---|---|
| 设备 | `\_SB.UARD` | DBG2 第 0 个设备的名字空间字符串 |
| MMIO | `0x00A84000`，16 KiB 窗口 | DBG2 的 GAS + DSDT 里的 `Memory32Fixed(0xA84000, 0x4000)` |
| 寄存器宽度 | 32 bit | DBG2 GAS |
| 波特率 | **115200 8N1** | DSDT 里唯一一处 `00 c2 01 00`(=115200)，紧邻 `\_SB.UAR7` 的描述符 |
| 控制器 | SDM845 GENI/QUP（BLSP） | 固件内有 26 处 `BLSP_1`/`BLSP_2` 时钟名 |

顺带纠正旧版：`0x00A90000` 那个"命中 47 次"是假的证据——`00 00 A9 00` 这种字节组合在任何二进制里都满地都是。
真正的位置是 `0xA84000`。

### 2.4 能看到什么

| 阶段 | 会不会有字 | 说明 |
|---|---|---|
| XBL / ABL | **大概率有** | 高通 bootloader 默认把 debug UART 配上；这也是 pOS 敢写"accessible"的前提 |
| UEFI DXE | **有** | 你这版固件里 `SerialDxe` + `TerminalDxe` + `ConSplitterDxe` 齐全，控制台文本会被**镜像**到串口。注意这是 ConOut 的输出，不是 DebugLib——所以 Shell、SimpleInit 的字都会出去 |
| XNU | 取决于你 | 要让 XNU 打串口，得给 loader 的 platform 填上 `.uart = <base>`（dipper 填的是 `0`，因为它压根没有串口），并让 `loader_log_putc` 同时写 GENI TX FIFO |

最后一条很关键：**串口能不能出 XNU 的字，是你代码决定的，不是硬件决定的**。硬件只管把线通到 SBU。

### 2.5 五步验证

1. 插上（先只接 GND + G7 TX → 适配器 RX），开 `115200 8N1`，无流控。
2. 按住音量上 + 插 USB 进 fastboot，看有没有字；再正常开机看一次。
3. **判据**：logo 之前出现可读文本 = 通了。乱码 = 波特率不对（试 921600 / 460800）。
   全静默 = 方向/翻面问题，或者原厂 ABL 没配这个口（那就退到通道 A/B）。
4. 通了以后刷 `boot-judyln.img`，看 UEFI 阶段是否继续出字。这里应该能看到 Shell 提示符和 SimpleInit 的文字。
5. 记录：把每次输出的第一行和最后一行存下来，后面换固件时对比。

---

## 3. 黑匣子：让日志活过崩溃（通道 B）

这是 dipper-xnu 那边已经实现、而 G7 更需要的东西。它的 loader 里有两段现成机制：

1. **`loader_log_putc()`**：内核里的 `printf` 同时往 loader 维护的日志缓冲区写一份。
   代码注释写得很直白：*"it is the only log that comes back when the kernel [hangs]"*。
2. **内核返回后回放**：如果内核 panic 后返回 loader，loader 会把整段日志打到控制台，
   并且会跳过 stackshot 那种二进制噪声（`[N bytes of binary data left out]`），保证 panic 那几行留在屏幕最下面。

G7 上可以再加一条更硬的：**让日志活过重启**。两条路，任选：

### 3.1 落到 U 盘（零风险，推荐先做）

loader 本来就是从 U 盘读内核的，`EFI_SIMPLE_FILE_SYSTEM_PROTOCOL` 已经在手里，加一个写文件不过二十行：

```c
/* 在 loader.c 的日志回放处调用；未在本机编译，按 edk2 的接口写的 */
static void log_to_usb(const char *tag, const char *buf, uint64_t len)
{
    efi_simple_file_system *fs = NULL;
    efi_file *root = NULL, *f = NULL;

    if (EFI_ERROR(BS->locate_protocol(&sfsp_guid, NULL, (void **)&fs))) return;
    if (EFI_ERROR(fs->open_volume(fs, &root))) return;
    /* CREATE|WRITE|READ，已存在则截断 */
    if (EFI_ERROR(root->open(root, &f, L"KLOG.TXT",
            EFI_FILE_MODE_CREATE | EFI_FILE_MODE_WRITE | EFI_FILE_MODE_READ, 0))) { root->close(root); return; }
    f->set_position(f, 0);
    f->write(f, &len, (void *)buf);
    /* 追加一行标记，方便区分是哪一次启动 */
    f->set_position(f, len);
    f->write(f, &(uint64_t){ strlen(tag) }, (void *)tag);
    f->close(f);
    root->close(root);
}
```

每次启动前把旧的 `KLOG.TXT` 改名成 `KLOG.PREV`，就得到"上一次崩在哪"的完整记录。
**U 盘必须是 FAT32**，且写完要 `flush`（`f->flush(f)`），否则拔盘可能丢尾巴。

### 3.2 留在内存里，靠热复位捞（不用 U 盘）

panic 后走 PSCI `SYSTEM_RESET`（热复位）时，DDR 通常进 self-refresh、内容保留。做法：

1. 在内存里挑一块 64 KiB 的保留区（写进 ADT 的 `memory-region`，别让 XNU 分配器碰到），
   开头放魔数 `0x4B4C4F47`（"KLOG"）+ 序号 + 长度，后面是环形文本；
2. XNU 的 putc 同时写这块区域；
3. XnuLoader 每次启动**先**读这块区域，魔数对得上就先把上一轮的日志打到屏幕 / 写进 U 盘，再清魔数、启动内核。

注意两点：**必须校验魔数 + 序号**（冷启动时那块内存是随机内容，别把垃圾当日志）；
**断电会丢**——所以它能救"panic 后自动重启"，救不了"拔电池"。

### 3.3 已经现成的：屏幕回放

不改任何代码也能拿到一部分：dipper 的 loader 在"No log partition"分支里，会把内核日志直接打到 UEFI 控制台
（也就是屏幕）。G7 没有专用 log 分区，正好走这条分支。前提是**内核能返回**（panic 后 reboot 到 loader）。
这条是免费的，值得先试。

---

## 4. 通道 D：EDL 9008 内存取证

你有 9008 包，这是最硬的兜底：panic 之后（或挂死后强按电源 15 s），进 EDL，
用 firehose 把 DDR 读出来，在 dump 里搜 `panic(cpu`、`Debugger called`、`Kernel trap`。

前提是 LG 的 firehose programmer 允许对 DDR 地址空间做 `read`（很多 programmer 只允许 UFS 分区）。
先用 `peek` 探一个已知地址验证权限，再决定要不要 dump 整片——4–6 GiB 全量很慢，优先只读低 1 GiB
（内核和 kalloc 区通常在那儿）。

---

## 5. 移植时最容易踩的两个坑

1. **`fb_base` 撞车**。dipper 的 platform 表用 `fb_base` 区分设备，填的是 `0x9D400000`；
   **G7 的 framebuffer 也在 `0x9D400000`**（sdm845-lge-common 的 `framebuffer@9d400000`）。
   直接照抄会把自己认成 Mi 8，连带套上 `.no_log_write = 1`、`.uart = 0`、`vtimer_intid = 19` 这三条。
   judyln 的条目必须再加一条更硬的判据：镜像尾部 FDT 的 `model` 含 `judyln`，或读 SMBIOS。
2. **串口基址要写进 platform**。`loader_log_putc` 有没有地方可去，取决于 `.uart` 字段。
   dipper 填 0（它没串口），G7 填 `0x00A84000`，否则线插上了也没有一个字节往外走。

---

## 6. 一句话总结

**不用拆机，也不用焊：G7 的串口就在 USB-C 的 SBU1/SBU2 上，一个 USB-Cereal 插上就有。**
但比串口更值钱的是"日志能活过崩溃"——先把屏幕回放和 U 盘 `KLOG.TXT` 做出来，再考虑买线。
线解决的是"看得更早"，黑匣子解决的是"挂了还有尸体"。
