/** @file
  SDHCI 主机控制器接口 —— judyln (LG G7 ThinQ, SDM845) SDCC2

  只做硬件层：寄存器访问、复位、时钟、供电、命令、PIO 数据搬运。
  不含 EDK2 MMC 协议，也不含板级 GPIO，方便被驱动和独立探针 App 共用。

  Copyright (c) 2026, judyln port. SPDX-License-Identifier: BSD-2-Clause-Patent
**/

#ifndef SDHCI_MMC_H_
#define SDHCI_MMC_H_

#include <Uefi.h>
#include <Library/BaseLib.h>
#include <Library/BaseMemoryLib.h>
#include <Library/IoLib.h>
#include <Library/DebugLib.h>
#include <Library/UefiBootServicesTableLib.h>
#include <Library/UefiLib.h>
#include <Library/MemoryAllocationLib.h>

//
// ---- judyln 板级常量（来源：boot-judyln.img 尾部 appended.dtb，见 board/judyln.toml）
//
#define JUDYLN_SDCC2_BASE      0x08804000ULL  // /soc/sdhci@8804000
#define JUDYLN_SDCC2_SIZE      0x1000

//
// GCC（Global Clock Controller）。偏移来自 Linux drivers/clk/qcom/gcc-sdm845.c:
//   gcc_sdcc2_apps_clk_src.cmd_rcgr = 0x1400c   → CFG/M/N/D 依次 +4/+8/+0xc/+0x10
// 分支 CBCR 的偏移是 0x14004/0x14008（Qualcomm 固定布局，CBCR 在 RCG 之前）。
// 这两个 CBCR 偏移**未经实物验证**，所以驱动里带形状检查，只读不打就退让。
//
#define JUDYLN_GCC_BASE        0x00100000ULL
//
// SDCC2 的时钟分两级，两级都要开：
//
//   gcc_sdcc2_apps_clk_src (RCG)  —— 时钟源，决定输出频率
//     CMD_RCGR  +0x00  bit0 = ROOT_EN
//     CFG_RCGR  +0x04  bits[10:8]=SRC_SEL, bits[4:0]=DIV-1, bits[13:12]=MODE
//     父时钟：0 = XO(19.2MHz)  5 = GPLL0  6 = GPLL0_EVEN  1 = GPLL4  2 = GPLL7
//
//   gcc_sdcc2_apps_clk / gcc_sdcc2_ahb_clk (CBCR) —— 门控
//     bit0 = 写 1 请求使能；**读回 1 表示仍在 halt，读回 0 才是真在跑**
//     （qcom 的 BRANCH_HALT 是反相的，这一点之前搞反了）
//
// 之前只开了 CBCR 没配 RCG —— 门开着但上游没水，
// 于是控制器拿不到时钟，CLOCK_CONTROL 的 stable 位永远不置，
// 表现就是 CMD0（最简单的一条命令）超时。
//
#define JUDYLN_GCC_SDCC2_BCR            0x14000
#define JUDYLN_GCC_SDCC2_APPS_CBCR      0x14004
#define JUDYLN_GCC_SDCC2_AHB_CBCR       0x14008
//
// RCG 的偏移以 U-Boot drivers/clk/qcom/clock-sdm845.c 为准：
//     #define SDCC2_APPS_CLK_CMD_RCGR 0x1400c
//     sdm845_rcg_addrs 里也有 0x0011400c // GCC_SDCC2_APPS
// RCG 寄存器组是 5 个连续 u32：CMD / CFG / M / N / D。
//
// 之前误写成 0x74004 —— 那个地址不属于 SDCC2，等于把时钟源配到了别人身上，
// 所以 SDCC2 的控制器一直拿不到时钟，寄存器读回来全是 0。
//
#define JUDYLN_GCC_SDCC2_APPS_RCGR_CMD  0x1400C
#define JUDYLN_GCC_SDCC2_APPS_RCGR_CFG  0x14010

//
// RCG2 的 CMD 寄存器位定义（以 dipper 的 sdm845 实测为准）：
//   bit0  = UPDATE    写 1 触发配置锁存，硬件完成后自动清零
//   bit1  = ROOT_EN   根开关，1 = 打开时钟源输出
//   bit31 = ROOT_OFF  1 = 根处于关闭/parked 态
// 之前把 bit0 当成了 ROOT_EN —— 只写 bit0 等于"请求更新"却没开根，
// 所以 RCG 一直没输出，命令发出去毫无动静。
//
#define JUDYLN_RCG_CMD_UPDATE   (1u << 0)
#define JUDYLN_RCG_CMD_ROOT_EN  (1u << 1)
#define JUDYLN_RCG_CMD_ROOT_OFF (1u << 31)

//
// TLMM（pinctrl）。sdm845 每个 GPIO 占 0x1000，CTL 在 +0，IO 在 +4。
//   CTL[1:0] = PU/PDE, CTL[4:2] = FUNC_SEL, CTL[8:6] = DRV, CTL[9] = OE
//   IO[1]    = 引脚输入电平
//
#define JUDYLN_TLMM_BASE       0x03400000ULL
#define JUDYLN_TLMM_GPIO_STRIDE  0x1000
#define JUDYLN_SD_CD_GPIO      126          // LG dtsi: sd_card_det_n, ACTIVE_LOW
#define JUDYLN_SD_CD_ACTIVE_LOW 1

//
// ---- SDHCI 寄存器（SD Host Controller Simplified Spec 3.0，偏移同 Linux sdhci.h）
//
#define SDHCI_DMA_ADDRESS      0x00
#define SDHCI_BLOCK_SIZE       0x04
#define SDHCI_BLOCK_COUNT      0x06
#define SDHCI_ARGUMENT         0x08
#define SDHCI_TRANSFER_MODE    0x0C
#define SDHCI_COMMAND          0x0E
#define SDHCI_RESPONSE         0x10
#define SDHCI_BUFFER           0x20
#define SDHCI_PRESENT_STATE    0x24
#define SDHCI_HOST_CONTROL     0x28
#define SDHCI_POWER_CONTROL    0x29
#define SDHCI_CLOCK_CONTROL    0x2C
#define SDHCI_TIMEOUT_CONTROL  0x2E
#define SDHCI_SOFTWARE_RESET   0x2F
#define SDHCI_INT_STATUS       0x30
#define SDHCI_INT_ENABLE       0x34
#define SDHCI_SIGNAL_ENABLE    0x38
#define SDHCI_HOST_CONTROL2    0x3E
#define SDHCI_CAPABILITIES     0x40
#define SDHCI_CAPABILITIES_1   0x44
#define SDHCI_HOST_VERSION     0xFE

//
// sdhci-msm v5（sdm845）厂商寄存器。偏移来自 Linux drivers/mmc/host/sdhci-msm.c：
//   core_vendor_spec = 0x20C（MCI 老控制器是 0x10C，v5 是 0x20C）
// 上电复位值 0xA9C，含 CORE_HC_MCLK_SEL_DFLT=(2<<8) 等默认项。
// 若 ABL 把它改乱（比如 IO pad 电源开关、MCLK 选择），命令引擎可能拿不到时钟。
//
#define SDHCI_MSM_VENDOR_SPEC            0x20C
#define SDHCI_MSM_VENDOR_SPEC_POR_VAL    0xA9C

// Transfer Mode
#define SDHCI_TRNS_DMA         0x0001
#define SDHCI_TRNS_BLK_CNT_EN  0x0002
#define SDHCI_TRNS_AUTO_CMD12  0x0004
#define SDHCI_TRNS_READ        0x0010
#define SDHCI_TRNS_MULTI       0x0020

// Command（低 2 位是响应类型）
#define SDHCI_CMD_RESP_NONE       0x00
#define SDHCI_CMD_RESP_LONG       0x01   // 136 bit，R2
#define SDHCI_CMD_RESP_SHORT      0x02   // 48 bit
#define SDHCI_CMD_RESP_SHORT_BUSY 0x03   // 48 bit + busy，R1b
#define SDHCI_CMD_CRC             0x08
#define SDHCI_CMD_INDEX           0x10
#define SDHCI_CMD_DATA            0x20

// Present State
#define SDHCI_CMD_INHIBIT      0x00000001
#define SDHCI_DAT_INHIBIT      0x00000002
#define SDHCI_BUF_WRITE_READY  0x00000400
#define SDHCI_BUF_READ_READY   0x00000800

// Host Control
#define SDHCI_CTRL_LED         0x01
#define SDHCI_CTRL_4BITBUS     0x02
#define SDHCI_CTRL_HISPD       0x04
#define SDHCI_CTRL_DMA_MASK    0x18

// Power Control
#define SDHCI_POWER_ON         0x01
#define SDHCI_POWER_180        0x0A
#define SDHCI_POWER_300        0x0C
#define SDHCI_POWER_330        0x0E

// Clock Control
#define SDHCI_CLOCK_INT_EN     0x0001
#define SDHCI_CLOCK_INT_STABLE 0x0002
#define SDHCI_CLOCK_SD_EN      0x0004

// Software Reset
#define SDHCI_RESET_ALL        0x01
#define SDHCI_RESET_CMD        0x02
#define SDHCI_RESET_DATA       0x04

// Interrupt Status
#define SDHCI_INT_RESPONSE      0x00000001
#define SDHCI_INT_DATA_END      0x00000002
#define SDHCI_INT_SPACE_AVAIL   0x00000010
#define SDHCI_INT_DATA_AVAIL    0x00000020
#define SDHCI_INT_ERROR         0x00008000
#define SDHCI_INT_TIMEOUT       0x00010000
#define SDHCI_INT_CRC           0x00020000
#define SDHCI_INT_END_BIT       0x00040000
#define SDHCI_INT_INDEX         0x00080000
#define SDHCI_INT_DATA_TIMEOUT  0x00100000
#define SDHCI_INT_DATA_CRC      0x00200000
#define SDHCI_INT_DATA_END_BIT  0x00400000
#define SDHCI_INT_CURRENT_LIMIT 0x00800000
#define SDHCI_INT_ACMD12_ERR    0x01000000
#define SDHCI_INT_ADMA          0x02000000
#define SDHCI_INT_ALL           0xFFFFFFFF
#define SDHCI_INT_ERR_MASK      (SDHCI_INT_ERROR | SDHCI_INT_TIMEOUT | SDHCI_INT_CRC | \
                                 SDHCI_INT_END_BIT | SDHCI_INT_INDEX | SDHCI_INT_DATA_TIMEOUT | \
                                 SDHCI_INT_DATA_CRC | SDHCI_INT_DATA_END_BIT | \
                                 SDHCI_INT_CURRENT_LIMIT | SDHCI_INT_ADMA)

#define SDHCI_CAP_BASE_MHZ(c)   (((c) >> 8) & 0xFF)
#define SDHCI_CAP_MAX_BLK(c)    (((c) >> 16) & 0x3FF)

#define SDHCI_BLOCK_SIZE_512    512

typedef struct {
  UINTN     Base;             // SDCC2 MMIO 基址
  UINTN     GccBase;
  UINTN     TlmmBase;
  UINT16    Version;
  UINT32    Capabilities;
  UINT32    Capabilities1;
  UINT32    BaseClockHz;
  UINT32    CurrentClockHz;
  UINT32    LastIntStatus;
  BOOLEAN   Initialized;
} SDHCI_HOST;

/**
  读/写 SDHCI 寄存器。

  @param[in] Host  主机实例
  @param[in] Off   寄存器偏移
**/
UINT8   SdhciRead8  (SDHCI_HOST *Host, UINTN Off);
UINT16  SdhciRead16 (SDHCI_HOST *Host, UINTN Off);
UINT32  SdhciRead32 (SDHCI_HOST *Host, UINTN Off);
VOID    SdhciWrite8 (SDHCI_HOST *Host, UINTN Off, UINT8 Value);
VOID    SdhciWrite16(SDHCI_HOST *Host, UINTN Off, UINT16 Value);
VOID    SdhciWrite32(SDHCI_HOST *Host, UINTN Off, UINT32 Value);

/**
  初始化控制器：探测版本、软复位、上电（3.3V）、超时寄存器、400 kHz 时钟、1-bit 总线。

  @retval EFI_SUCCESS       初始化完成
  @retval EFI_UNSUPPORTED   Capabilities 不可读（寄存器窗口没通 / 时钟被门控）
  @retval EFI_TIMEOUT       复位或时钟稳定超时
**/
EFI_STATUS
SdhciInit (
  IN SDHCI_HOST *Host
  );

/**
  设置 SD 时钟。

  @param[in] Hz  目标频率；0 表示只关时钟
**/
EFI_STATUS
SdhciSetBusClock (
  IN SDHCI_HOST *Host,
  IN UINT32     Hz
  );

/**
  高速模式开关（HOST_CONTROL bit2）。25 MHz 以上必须打开。
**/
EFI_STATUS
SdhciSetHighSpeed (
  IN SDHCI_HOST *Host,
  IN BOOLEAN     Enable
  );

/**
  设置总线位宽（1 或 4）。

  @param[in] Width  1 / 4
**/
EFI_STATUS
SdhciSetBusWidth (
  IN SDHCI_HOST *Host,
  IN UINT32     Width
  );

/**
  发一条命令，必要时在同一次调用里完成 PIO 数据搬运。

  @param[in]  Host      主机实例
  @param[in]  Index     命令号（0..63）
  @param[in]  Argument  参数
  @param[in]  RespType  SDHCI_CMD_RESP_*
  @param[in]  DataSize  数据字节数（0 表示无数据；必须是 512 的整数倍）
  @param[in]  DataRead  TRUE = 卡→主机；FALSE = 主机→卡
  @param[in,out] Buffer 数据缓冲区
  @param[out] Response  4 个 32 位响应字；短响应只在 [0]
**/
EFI_STATUS
SdhciSendCommand (
  IN     SDHCI_HOST *Host,
  IN     UINT8       Index,
  IN     UINT32      Argument,
  IN     UINT8       RespType,
  IN     UINT32      DataSize,
  IN     BOOLEAN     DataRead,
  IN OUT VOID       *Buffer,
  OUT    UINT32     *Response   OPTIONAL
  );

/**
  判断一段物理地址在 GCD 里是否已登记为可访问的 MMIO。

  UEFI 里访问未映射地址是同步异常（AArch64 上是 data abort），
  异常处理器会把整机停下来 —— 看起来就像"固件被搞挂了"。
  所以碰任何寄存器之前都要先问一句。
**/
//
// 自检过程算出来的卡参数，供驱动直接拿去建 BlockIo。
// 有这两个值就不用再走 MmcDxe 那条会吞掉错误码的路。
//
extern UINT32  gSdRca;
extern UINT64  gSdLastBlock;
extern UINT32  gSelfTestStage;

//
// 命令成败的记录（定义在 SdhciMmcHw.c 的 SdhciSendCommand 里）。
// 放在硬件层是因为驱动走的是 SelfTest → SdhciSendCommand，
// 协议层根本不会被调用，记在那儿等于没记。
//
extern UINT8       gSdFailCmd;
extern EFI_STATUS  gSdFailStatus;
extern UINT32      gSdFailInt;
extern UINT8       gSdLastOkCmd;

//
// 我们自己配了 SDCC2 的时钟源时，实际输入频率是已知的（XO 19.2MHz）。
// CAP 里的 base clock 往往是硬连线常量，跟板上真实输入不一定一致；
// 拿它算分频会让实际时钟差一个数量级，SD 初始化照样失败。
// 非 0 时以这个值为准。
//
extern UINT32      gSdForcedBaseClock;
extern BOOLEAN     gSdCmd0Done;
extern UINT32      gSdLastInt;
extern UINT32      gSdStateAfterCmd;
extern BOOLEAN     gSdCmdInhibitCleared;

BOOLEAN
SdhciMmioMapped (
  IN UINTN Address
  );

/**
  只发命令、不搬数据（新版 EDK2 的 MMC_HOST_PROTOCOL 把两者拆开了）。
  数据随后由 SdhciTransferData 搬运。

  @param[in]  DataSize  数据字节数；只用它来配置块大小与传输模式，此次不搬运
**/
EFI_STATUS
SdhciSendCommandDeferred (
  IN  SDHCI_HOST *Host,
  IN  UINT8       Index,
  IN  UINT32      Argument,
  IN  UINT8       RespType,
  IN  UINT32      DataSize,
  IN  BOOLEAN     DataRead,
  OUT UINT32     *Response   OPTIONAL
  );

/**
  只搬数据（配合 SdhciSendCommandDeferred 使用）。
**/
EFI_STATUS
SdhciTransferData (
  IN     SDHCI_HOST *Host,
  IN     UINT32      ByteCount,
  IN     BOOLEAN     IsRead,
  IN OUT VOID       *Buffer
  );

/**
  读卡检测脚（TLMM GPIO126，低有效）。不碰控制器，纯 GPIO。

  @retval TRUE   有卡
**/
BOOLEAN
SdhciIsCardPresent (
  IN SDHCI_HOST *Host
  );

/**
  把 SDHCI + GCC 关键寄存器打到控制台，供现场判读。
**/
VOID
SdhciDumpRegisters (
  IN SDHCI_HOST *Host
  );

/**
  完整自检：初始化 + CMD0/8/55/41/2/3/9/7/16/17，全流程逐条打印。
  不依赖 MmcDxe，可以在 Shell 里单独跑（SdProbe.efi）。

  @retval EFI_SUCCESS  走到了"能读第 0 块"，卡是活的
**/
EFI_STATUS
SdhciMmcSelfTest (
  IN SDHCI_HOST *Host
  );

#endif // SDHCI_MMC_H_
