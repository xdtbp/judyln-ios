/** @file
  SDHCI 硬件层实现（judyln / SDM845 SDCC2）

  设计取舍：
  1. 全部用轮询，不用中断。UEFI 阶段没有中断控制器驱动来配合，轮询最省事也最好调。
  2. 数据搬运走 PIO（逐块轮询 + 整块读 FIFO），不配 ADMA 描述符。
     SD 卡的瓶颈在卡本身，PIO 对"放日志/放 payload"这个用途完全够。
  3. 命令与数据一次做完（SendCommand 内部完成搬运）。
     MmcDxe 会在 SendCommand 之后紧接调用 ReadBlockData，我们把后者做成空实现，
     避免两处状态机对不上——这是本项目最容易踩的坑之一。

  Copyright (c) 2026, judyln port. SPDX-License-Identifier: BSD-2-Clause-Patent
**/

#include "SdhciMmc.h"

//
// 顺序不能反：DxeServicesTableLib.h 只声明 gDS，它引用的
// EFI_DXE_SERVICES / EFI_GCD_MEMORY_SPACE_DESCRIPTOR 来自 PiDxeCis.h。
//
#include <Pi/PiDxeCis.h>
#include <Library/DxeServicesTableLib.h>

#define SDHCI_TIMEOUT_RESET_US   100000
#define SDHCI_TIMEOUT_CLOCK_US   100000
//
// 命令超时从 1s 拉到 3s 的原因：SDHCI 的"命令无响应"靠数据超时计数器
// （TIMEOUT_CONTROL 决定，TMCLK 走时）来报 Command Timeout Error(bit16)。
// 如果 TMCLK 偏慢，1 秒可能还没走到那个点，软件就先行退出、把 bit16 漏掉，
// 于是"时钟活着但卡没电"会被误判成"时钟死了"。3 秒给足余量。
//
#define SDHCI_TIMEOUT_CMD_US     3000000
#define SDHCI_TIMEOUT_DATA_US    2000000

//
// 命令期间 PRESENT_STATE 的 bit0/bit1 累计器（只累计这两位）。
//
// 为什么要累计而不是"写完命令读一次"：400kHz 下一个 SD 时钟是 2.5µs，
// 控制器把 CMD_INHIBIT 抬起来比寄存器写入慢，紧接着读多半还是 0，
// 会把"命令其实发出去了"误判成"压根没执行"——而这两件事的排查方向完全相反。
// 在整个等待循环里按位 OR，只要中途出现过就算数。
//
// bit0 = CMD_INHIBIT 出现过  → 控制器确实接走并执行了这条命令
// bit1 = DAT_INHIBIT 出现过  → 数据线忙过
//
UINT32  gSdStateAfterCmd = 0;

//
// ---- 寄存器访问
//
UINT8
SdhciRead8 (
  SDHCI_HOST *Host,
  UINTN       Off
  )
{
  return MmioRead8 (Host->Base + Off);
}

UINT16
SdhciRead16 (
  SDHCI_HOST *Host,
  UINTN       Off
  )
{
  return MmioRead16 (Host->Base + Off);
}

UINT32
SdhciRead32 (
  SDHCI_HOST *Host,
  UINTN       Off
  )
{
  return MmioRead32 (Host->Base + Off);
}

VOID
SdhciWrite8 (
  SDHCI_HOST *Host,
  UINTN       Off,
  UINT8       Value
  )
{
  MmioWrite8 (Host->Base + Off, Value);
  MemoryFence ();
}

VOID
SdhciWrite16 (
  SDHCI_HOST *Host,
  UINTN       Off,
  UINT16      Value
  )
{
  MmioWrite16 (Host->Base + Off, Value);
  MemoryFence ();
}

VOID
SdhciWrite32 (
  SDHCI_HOST *Host,
  UINTN       Off,
  UINT32      Value
  )
{
  MmioWrite32 (Host->Base + Off, Value);
  MemoryFence ();
}

//
// ---- 内部工具
//

/**
  轮询 INT_STATUS 直到出现 Mask 或错误位。

  @param[out] Status  最后一次读到的 INT_STATUS（调用方负责写回清除）
**/
STATIC
EFI_STATUS
SdhciWaitInt (
  IN  SDHCI_HOST *Host,
  IN  UINT32      Mask,
  IN  UINT32      TimeoutUs,
  OUT UINT32     *Status
  )
{
  UINT32 Elapsed;
  UINT32 Val;

  Elapsed = 0;
  Val     = 0;
  while (Elapsed < TimeoutUs) {
    //
    // 顺手累计"控制器有没有在执行"这两个抑制位（见 gSdStateAfterCmd 注释）。
    //
    gSdStateAfterCmd |= (SdhciRead32 (Host, SDHCI_PRESENT_STATE) & 0x3U);
    Val = SdhciRead32 (Host, SDHCI_INT_STATUS);
    if ((Val & SDHCI_INT_ERR_MASK) != 0) {
      Host->LastIntStatus = Val;
      if (Status != NULL) {
        *Status = Val;
      }
      return EFI_DEVICE_ERROR;
    }
    if ((Val & Mask) != 0) {
      if (Status != NULL) {
        *Status = Val;
      }
      return EFI_SUCCESS;
    }
    gBS->Stall (10);
    Elapsed += 10;
  }

  Host->LastIntStatus = Val;
  if (Status != NULL) {
    *Status = Val;
  }
  return EFI_TIMEOUT;
}

STATIC
EFI_STATUS
SdhciWaitInhibit (
  IN SDHCI_HOST *Host,
  IN UINT32      Mask,
  IN UINT32      TimeoutUs
  )
{
  UINT32 Elapsed;
  UINT32 State;

  Elapsed = 0;
  while (Elapsed < TimeoutUs) {
    State = SdhciRead32 (Host, SDHCI_PRESENT_STATE);
    if ((State & Mask) == 0) {
      return EFI_SUCCESS;
    }
    gBS->Stall (10);
    Elapsed += 10;
  }
  return EFI_TIMEOUT;
}

/**
  哪些命令有 CRC 字段。SD 规格里 CMD0 无响应，CMD1/CMD41 是 R3（无 CRC），
  其余有响应的命令都带 CRC7 —— 按命令号判断比按响应类型判断更省事，也避免
  "ACMD41 被当成普通短响应" 这种假 CRC 错误。
**/
STATIC
BOOLEAN
SdhciCmdHasCrc (
  IN UINT8 Index
  )
{
  switch (Index) {
    case 0:    // 无响应
    case 1:    // R3
    case 41:   // R3
      return FALSE;
    default:
      return TRUE;
  }
}

/**
  R2（136 bit）在 SDHCI 里的排布是错位的：响应从 RESPONSE[0] 的 bit8 开始，
  所以要按 Linux sdhci_read_rsp_136 的方式重排，才能得到 MmcDxe 期望的
  Response[0] = CID bits[127:96]。
**/
STATIC
VOID
SdhciReadResponse (
  IN  SDHCI_HOST *Host,
  IN  UINT8       RespType,
  OUT UINT32     *Response
  )
{
  UINT32 R0;
  UINT32 R1;
  UINT32 R2;
  UINT32 R3;

  if (Response == NULL) {
    return;
  }
  ZeroMem (Response, 4 * sizeof (UINT32));

  if (RespType == SDHCI_CMD_RESP_NONE) {
    return;
  }

  if (RespType == SDHCI_CMD_RESP_LONG) {
    R0 = SdhciRead32 (Host, SDHCI_RESPONSE + 0);
    R1 = SdhciRead32 (Host, SDHCI_RESPONSE + 4);
    R2 = SdhciRead32 (Host, SDHCI_RESPONSE + 8);
    R3 = SdhciRead32 (Host, SDHCI_RESPONSE + 12);
    Response[0] = (R2 >> 24) | (R3 << 8);
    Response[1] = (R1 >> 24) | (R2 << 8);
    Response[2] = (R0 >> 24) | (R1 << 8);
    Response[3] = (R0 << 8);
    return;
  }

  Response[0] = SdhciRead32 (Host, SDHCI_RESPONSE);
}

/**
  PIO 搬运：一次把 ByteCount 字节搬完（读或写）。

  两种传输都要支持：
    - 整块（512 的整数倍）：BLOCK_COUNT 使能，按块推进
    - 子块（如 ACMD51 读 SCR 只要 8 字节）：不使能 BLOCK_COUNT，靠字节数收尾

  每次循环最多搬 512 字节（= 一个块），因为控制器 FIFO 至少能容纳一个块大小。
  不在中途清 DATA_AVAIL/SPACE_AVAIL —— 它们是电平指示，清不清都会重新置位，
  少写一次寄存器少一处出错机会。
**/
STATIC
EFI_STATUS
SdhciPioTransfer (
  IN SDHCI_HOST *Host,
  IN UINT32      ByteCount,
  IN BOOLEAN     IsRead,
  IN OUT VOID   *Buffer
  )
{
  EFI_STATUS Status;
  UINT32     Status2;
  UINT32     Remaining;
  UINT32     Chunk;
  UINT32     Index;
  UINT32     *Ptr;
  UINT32     ReadyBit;

  if (Buffer == NULL) {
    return EFI_INVALID_PARAMETER;
  }

  Ptr      = (UINT32 *)Buffer;
  Remaining = (ByteCount + 3) / sizeof (UINT32);
  ReadyBit = IsRead ? SDHCI_INT_DATA_AVAIL : SDHCI_INT_SPACE_AVAIL;

  while (Remaining > 0) {
    Status = SdhciWaitInt (Host, ReadyBit, SDHCI_TIMEOUT_DATA_US, &Status2);
    if (EFI_ERROR (Status)) {
      return Status;
    }

    Chunk = Remaining > (SDHCI_BLOCK_SIZE_512 / sizeof (UINT32))
              ? (SDHCI_BLOCK_SIZE_512 / sizeof (UINT32))
              : Remaining;
    for (Index = 0; Index < Chunk; Index++) {
      if (IsRead) {
        Ptr[Index] = SdhciRead32 (Host, SDHCI_BUFFER);
      } else {
        SdhciWrite32 (Host, SDHCI_BUFFER, Ptr[Index]);
      }
    }
    Ptr       += Chunk;
    Remaining -= Chunk;
  }

  Status = SdhciWaitInt (Host, SDHCI_INT_DATA_END, SDHCI_TIMEOUT_DATA_US, &Status2);
  SdhciWrite32 (Host, SDHCI_INT_STATUS, Status2 | SDHCI_INT_RESPONSE);
  return Status;
}

//
// ---- 对外接口
//

EFI_STATUS
SdhciSetBusClock (
  IN SDHCI_HOST *Host,
  IN UINT32      Hz
  )
{
  UINT32  Div;
  UINT16  Val;
  UINT32  Elapsed;

  //
  // Hz == 0 的含义是"只改总线宽度，别动时钟"。
  // MmcDxe 识别 eMMC 时会发 SetIos(0, 1, ...)，如果真把 SD 时钟关掉，
  // 后面所有命令都会超时 —— 所以这里必须什么都不做。
  //
  if (Hz == 0) {
    return EFI_SUCCESS;
  }

  Val = SdhciRead16 (Host, SDHCI_CLOCK_CONTROL);
  Val &= (UINT16)~(SDHCI_CLOCK_SD_EN | SDHCI_CLOCK_INT_EN);
  SdhciWrite16 (Host, SDHCI_CLOCK_CONTROL, Val);
  gBS->Stall (1000);

  if (Host->BaseClockHz == 0) {
    return EFI_UNSUPPORTED;
  }

  //
  // SDCLK = BaseClock / (2 * Div)
  //
  Div = Host->BaseClockHz / (2 * Hz);
  if (Div == 0) {
    Div = 1;
  }
  if (Div > 1023) {
    Div = 1023;
  }

  //
  // SDHCI 的 10 位分频是**分裂**在两个字段里的：
  //     bits[7:6]  = Div 的低 2 位
  //     bits[15:8] = Div 的高 8 位
  //
  // 之前写成 (Div << 8)，等于把 Div 整体放进 bits[15:8]，
  // 硬件按 (Div << 2) 解读 —— Div=24 变成 96，
  // 19.2MHz 下实际只有 100kHz（规范下限），命令必然超时。
  //
  Val = (UINT16)((((Div >> 2) & 0xFF) << 8) |
                 ((Div & 0x03) << 6) |
                 SDHCI_CLOCK_INT_EN);
  SdhciWrite16 (Host, SDHCI_CLOCK_CONTROL, Val);

  Elapsed = 0;
  while (Elapsed < SDHCI_TIMEOUT_CLOCK_US) {
    Val = SdhciRead16 (Host, SDHCI_CLOCK_CONTROL);
    if ((Val & SDHCI_CLOCK_INT_STABLE) != 0) {
      break;
    }
    gBS->Stall (100);
    Elapsed += 100;
  }
  if ((Val & SDHCI_CLOCK_INT_STABLE) == 0) {
    return EFI_TIMEOUT;
  }

  SdhciWrite16 (Host, SDHCI_CLOCK_CONTROL, (UINT16)(Val | SDHCI_CLOCK_SD_EN));
  gBS->Stall (1000);

  Host->CurrentClockHz = Host->BaseClockHz / (2 * Div);
  return EFI_SUCCESS;
}

EFI_STATUS
SdhciSetBusWidth (
  IN SDHCI_HOST *Host,
  IN UINT32      Width
  )
{
  UINT8 Val;

  Val = SdhciRead8 (Host, SDHCI_HOST_CONTROL);
  Val &= (UINT8)~(SDHCI_CTRL_4BITBUS | SDHCI_CTRL_DMA_MASK);
  //
  // SD 卡最多 4-bit。eMMC 的 8-bit 在 HOST_CONTROL 里表达不了（要 HOST_CONTROL2），
  // 我们也不支持 eMMC，所以 >= 4 一律按 4-bit 处理，避免"请求 8 反而掉回 1-bit"。
  //
  if (Width >= 4) {
    Val |= SDHCI_CTRL_4BITBUS;
  }
  SdhciWrite8 (Host, SDHCI_HOST_CONTROL, Val);
  return EFI_SUCCESS;
}

/**
  高速模式（SDHCI HOST_CONTROL bit2）。SD 在 25 MHz 以上必须置这一位，
  否则时序余量不足、读块会零星 CRC 错误。
**/
EFI_STATUS
SdhciSetHighSpeed (
  IN SDHCI_HOST *Host,
  IN BOOLEAN     Enable
  )
{
  UINT8 Val;

  Val = SdhciRead8 (Host, SDHCI_HOST_CONTROL);
  if (Enable) {
    Val |= SDHCI_CTRL_HISPD;
  } else {
    Val &= (UINT8)~SDHCI_CTRL_HISPD;
  }
  SdhciWrite8 (Host, SDHCI_HOST_CONTROL, Val);
  return EFI_SUCCESS;
}

EFI_STATUS
SdhciInit (
  IN SDHCI_HOST *Host
  )
{
  EFI_STATUS Status;
  UINT32     Elapsed;
  UINT32     Cap;
  UINT8      Power;

  Host->Initialized = FALSE;

  Host->Version = SdhciRead16 (Host, SDHCI_HOST_VERSION);
  Cap           = SdhciRead32 (Host, SDHCI_CAPABILITIES);
  Host->Capabilities  = Cap;
  Host->Capabilities1 = SdhciRead32 (Host, SDHCI_CAPABILITIES_1);

  DEBUG ((
    DEBUG_INFO,
    "SdhciMmc: version=0x%04x cap=0x%08x cap1=0x%08x\n",
    Host->Version, Host->Capabilities, Host->Capabilities1
    ));

  //
  // base clock 为 0 说明寄存器窗口没真正打开（AHB 门控没开 / 段没映射）。
  // 这种情况硬算分频只会白费时间，直接上报，交给上层打印证据。
  //
  //
  // CAP 全 0 / 全 1 是"寄存器窗口根本读不到东西"的硬指标：
  // AHB 门控没开、该段没映射、或者控制器被按在 block reset 里。
  // 这种情况下继续往下走没有任何意义（后面每条命令都会超时），
  // 直接上报 stage 19，把"窗口无效"和"窗口有效但控制器不动"分开。
  //
  if ((Cap == 0x00000000U) || (Cap == 0xFFFFFFFFU)) {
    gSelfTestStage = 19;
    Print (L"SdhciMmc: CAP=0x%08x，寄存器窗口无效（门控/映射/复位）\n", Cap);
    return EFI_DEVICE_ERROR;
  }

  Host->BaseClockHz = SDHCI_CAP_BASE_MHZ (Cap) * 1000000U;

  //
  // 我们自己配过时钟源时，实际输入频率是确定的（XO 19.2MHz），
  // 而 CAP 报的往往是硬连线常量。以实配值为准，否则分频会差一个数量级。
  //
  if (gSdForcedBaseClock != 0) {
    Print (L"SdhciMmc: CAP 报 base=%d MHz，改用实配 %d Hz\n",
           SDHCI_CAP_BASE_MHZ (Cap), gSdForcedBaseClock);
    Host->BaseClockHz = gSdForcedBaseClock;
  }

  if (Host->BaseClockHz == 0) {
    //
    // CAP 有值但 base clock 字段为 0：CAP 通常是硬连线常量，
    // 这里只是拿不到频率，算不了分频，按 200MHz 假定即可。
    //
    Print (L"SdhciMmc: CAP=0x%08x 无 base clock，按 200MHz 假定\n", Cap);
    Host->BaseClockHz = 200000000U;
  }

  //
  // 恢复 sdhci-msm 厂商寄存器到上电复位值（0xA9C）。
  // ABL 可能把 CORE_HC_MCLK_SEL / IO pad 电源开关等改乱，
  // 若 MCLK 选择指向不存在的源，命令引擎会拿不到时钟 —— 这正是
  // "寄存器能读、INT_STABLE 都置了、命令却纹丝不动"的一种成因。
  //
  SdhciWrite32 (Host, SDHCI_MSM_VENDOR_SPEC, SDHCI_MSM_VENDOR_SPEC_POR_VAL);

  SdhciWrite8 (Host, SDHCI_SOFTWARE_RESET, SDHCI_RESET_ALL);
  Elapsed = 0;
  while (Elapsed < SDHCI_TIMEOUT_RESET_US) {
    if ((SdhciRead8 (Host, SDHCI_SOFTWARE_RESET) & SDHCI_RESET_ALL) == 0) {
      break;
    }
    gBS->Stall (100);
    Elapsed += 100;
  }
  if (Elapsed >= SDHCI_TIMEOUT_RESET_US) {
    //
    // 复位不自清说明控制器根本没在跑 —— 没有时钟时，内部状态机不会动。
    // 这比"CMD0 超时"信息量大得多，所以这里明确失败。
    //
    gSelfTestStage = 17;
    Print (L"SdhciMmc: 软件复位不自清（时钟没通）\n");
    return EFI_TIMEOUT;
  }

  //
  // 3.3V 上电。注意：这只打开控制器侧的 BUS_POWER，
  // 真正给卡供电的是 PM8998 的 L21（见 sdcard-driver.md）。
  //
  Power = SDHCI_POWER_330 | SDHCI_POWER_ON;
  SdhciWrite8 (Host, SDHCI_POWER_CONTROL, Power);
  gBS->Stall (5000);

  SdhciWrite8 (Host, SDHCI_TIMEOUT_CONTROL, 0x0E);
  SdhciWrite8 (Host, SDHCI_HOST_CONTROL, SDHCI_CTRL_LED);
  SdhciWrite32 (Host, SDHCI_INT_ENABLE, 0);
  SdhciWrite32 (Host, SDHCI_SIGNAL_ENABLE, 0);
  SdhciWrite32 (Host, SDHCI_INT_STATUS, SDHCI_INT_ALL);

  Status = SdhciSetBusClock (Host, 400000);
  if (EFI_ERROR (Status)) {
    //
    // 等不到内部时钟稳定位 = 上游时钟没进来。
    // 这条能独立成立，不需要靠 CMD0 超时去间接反映。
    //
    gSelfTestStage = 18;
    Print (L"SdhciMmc: 内部时钟稳定位等不到（%r），时钟源没配通\n", Status);
    return Status;
  }

  Host->Initialized = TRUE;
  return EFI_SUCCESS;
}

/**
  发命令。TransferNow = TRUE 时在同一次调用里把数据搬完（旧版 MMC 协议）；
  FALSE 时只发命令，数据留给 SdhciTransferData（新版 MMC 协议把两者拆开了）。
**/
STATIC
EFI_STATUS
SdhciDoCommand (
  IN     SDHCI_HOST *Host,
  IN     UINT8       Index,
  IN     UINT32      Argument,
  IN     UINT8       RespType,
  IN     UINT32      DataSize,
  IN     BOOLEAN     DataRead,
  IN OUT VOID       *Buffer,
  OUT    UINT32     *Response,  OPTIONAL
  IN     BOOLEAN     TransferNow
  )
{
  EFI_STATUS Status;
  UINT32     Cmd;
  UINT32     IntStatus;
  UINT32     Blocks;
  UINT32     BlockSize;

  if (!Host->Initialized) {
    return EFI_NOT_READY;
  }

  Blocks = 0;
  BlockSize = 0;
  if (DataSize != 0) {
    if (TransferNow && (Buffer == NULL)) {
      return EFI_INVALID_PARAMETER;
    }
    if ((DataSize % SDHCI_BLOCK_SIZE_512) == 0) {
      BlockSize = SDHCI_BLOCK_SIZE_512;
      Blocks    = DataSize / SDHCI_BLOCK_SIZE_512;
    } else if ((DataSize < SDHCI_BLOCK_SIZE_512) &&
               ((DataSize % sizeof (UINT32)) == 0))
    {
      //
      // 子块传输：ACMD51 读 SCR 只有 8 字节，走这条分支。
      // 不使能 BLOCK_COUNT，长度由 BLOCK_SIZE 自己收尾。
      //
      BlockSize = DataSize;
      Blocks    = 0;
    } else {
      return EFI_INVALID_PARAMETER;
    }
  }

  Status = SdhciWaitInhibit (Host, SDHCI_CMD_INHIBIT | (DataSize ? SDHCI_DAT_INHIBIT : 0),
                             SDHCI_TIMEOUT_CMD_US);
  if (EFI_ERROR (Status)) {
    gSelfTestStage = 21;      // CMD_INHIBIT 清不掉：控制器还在忙/没时钟
    Print (L"SdhciMmc: CMD%d CMD_INHIBIT 超时 (PRESENT_STATE=0x%08x)\n",
           Index, SdhciRead32 (Host, SDHCI_PRESENT_STATE));
    return Status;
  }

  SdhciWrite32 (Host, SDHCI_INT_STATUS, SDHCI_INT_ALL);
  SdhciWrite32 (Host, SDHCI_ARGUMENT, Argument);

  if (DataSize != 0) {
    SdhciWrite16 (Host, SDHCI_BLOCK_SIZE, (UINT16)BlockSize);
    SdhciWrite16 (Host, SDHCI_BLOCK_COUNT, (UINT16)Blocks);
    //
    // 单块/子块就别开 MULTI 和 BLK_CNT_EN，某些控制器对单块传 MULTI 会挂住。
    //
    //
    // 多块传输必须开 Auto CMD12。
    // 块数走完后控制器会停时钟，但卡仍停在 data 状态；不发 CMD12，卡回不到 TRAN，
    // MmcDxe 在传输后那轮 CMD13 轮询（上限 10000 次）会一直看到非 TRAN 状态，
    // 每次读都白等一两秒。开了 Auto CMD12，控制器在块数用完时自动发 CMD12。
    //
    SdhciWrite16 (
      Host,
      SDHCI_TRANSFER_MODE,
      (UINT16)((Blocks > 1 ? (SDHCI_TRNS_BLK_CNT_EN | SDHCI_TRNS_MULTI | SDHCI_TRNS_AUTO_CMD12) : 0) |
               (DataRead ? SDHCI_TRNS_READ : 0))
      );
  }

  Cmd = ((UINT32)Index << 8) | (RespType & 0x03);
  if ((RespType != SDHCI_CMD_RESP_NONE) && SdhciCmdHasCrc (Index)) {
    Cmd |= SDHCI_CMD_CRC | SDHCI_CMD_INDEX;
  }
  if (DataSize != 0) {
    Cmd |= SDHCI_CMD_DATA;
  }
  SdhciWrite16 (Host, SDHCI_COMMAND, (UINT16)Cmd);

  //
  // 写完命令寄存器就把"抑制位累计器"清零，下面的等待循环会往里 OR。
  // 为什么不在这一行直接读一次：400kHz 下控制器要过一个 SD 时钟（2.5µs）
  // 才把 CMD_INHIBIT 抬起来，紧接着读多半还是 0，会把"命令其实发了"
  // 误判成"没发"。所以在整个等待期间按位累计，才靠得住。
  //
  gSdStateAfterCmd = 0;

  //
  // CMD0 的 COMMAND 寄存器值就是 0x0000（命令号 0 + 无响应 + 无 CRC + 无 index）。
  //
  // 这一条必须真的发出去：CMD8 只在卡处于 idle 状态才响应，而卡从 Android
  // 热重启过来时可能停在 transfer 状态 —— 那样 CMD8 超时，看起来和"没供电"
  // 一模一样，会带偏整条排查方向。
  //
  // 所以这里不能一写了之，要确认 Command Complete 真的来了：
  // 没来就重写一次（有些控制器对"写 0"需要第二次才认）。
  //
  if (Index == 0) {
    UINTN Try;

    for (Try = 0; Try < 3; Try++) {
      Status = SdhciWaitInt (Host, SDHCI_INT_RESPONSE, 20000, &IntStatus);
      if (!EFI_ERROR (Status)) {
        gSdCmd0Done = 1;
        SdhciWrite32 (Host, SDHCI_INT_STATUS, SDHCI_INT_RESPONSE);
        return EFI_SUCCESS;
      }
      //
      // 没完成：清状态后重写一次 COMMAND。
      //
      SdhciWrite32 (Host, SDHCI_INT_STATUS, SDHCI_INT_ALL);
      SdhciWrite16 (Host, SDHCI_COMMAND, (UINT16)Cmd);
    }

    //
    // 三次都没等到：CMD0 很可能根本没执行，卡不在 idle。
    // 记下来，但不中止 —— 让 CMD8 去给出最终判据。
    //
    gSdCmd0Done = 0;
    Print (L"SdhciMmc: CMD0 没有 Command Complete (INT=0x%08x PRESENT=0x%08x)\n",
           SdhciRead32 (Host, SDHCI_INT_STATUS),
           SdhciRead32 (Host, SDHCI_PRESENT_STATE));
    return EFI_SUCCESS;
  }

  Status = SdhciWaitInt (Host, SDHCI_INT_RESPONSE, SDHCI_TIMEOUT_CMD_US, &IntStatus);
  if (EFI_ERROR (Status)) {
    gSelfTestStage = 22;      // 命令发出去了，但 Command Complete 没来
    gSdLastInt = IntStatus;
    //
    // 在软件复位之前抓 CMD_INHIBIT：它还挂 1 = 命令没被移位（时钟没到命令引擎）；
    // 已经清 0 = 命令发出去了，卡只是没应答。
    //
    gSdCmdInhibitCleared =
      (SdhciRead32 (Host, SDHCI_PRESENT_STATE) & SDHCI_CMD_INHIBIT) == 0;
    Print (L"SdhciMmc: CMD%d 完成超时 (CMD=0x%04x INT=0x%08x CLK=0x%04x 移位=%d)\n",
           Index, Cmd, IntStatus, SdhciRead16 (Host, SDHCI_CLOCK_CONTROL),
           gSdCmdInhibitCleared);
    SdhciWrite32 (Host, SDHCI_INT_STATUS, IntStatus);
    SdhciWrite8 (Host, SDHCI_SOFTWARE_RESET, SDHCI_RESET_CMD | SDHCI_RESET_DATA);
    return Status;
  }
  SdhciWrite32 (Host, SDHCI_INT_STATUS, SDHCI_INT_RESPONSE);

  SdhciReadResponse (Host, (UINT8)(RespType & 0x03), Response);

  if (DataSize != 0 && TransferNow) {
    Status = SdhciPioTransfer (Host, DataSize, DataRead, Buffer);
    if (EFI_ERROR (Status)) {
      SdhciWrite8 (Host, SDHCI_SOFTWARE_RESET, SDHCI_RESET_CMD | SDHCI_RESET_DATA);
      return Status;
    }
  }

  return EFI_SUCCESS;
}

//
// 命令成败的最终记录点。
//
// 之前这套记录放在协议层 JudylnMmcSendCommand 里，但驱动实际走的是
// SdhciMmcSelfTest → SdhciSendCommand（硬件层），协议层根本没被调用，
// 所以"第一个失败命令"永远是 0xFF —— 分诊颜色因此永远是粉色。
// 现在下沉到这一层，任何调用路径都逃不掉。
//
UINT8       gSdFailCmd    = 0xFF;
EFI_STATUS  gSdFailStatus = EFI_SUCCESS;
UINT32      gSdFailInt    = 0;
UINT8       gSdLastOkCmd  = 0xFF;
UINT32      gSdForcedBaseClock = 0;
BOOLEAN     gSdCmd0Done = FALSE;
UINT32      gSdLastInt = 0;
//
// CMD8 超时那一刻、软件复位之前，PRESENT_STATE 的 CMD_INHIBIT(bit0) 是否已经清掉。
//   TRUE  = 命令已经被控制器移位发出去了（SDCLK 在跑），只是没等到应答
//   FALSE = 命令还卡在 CMD_INHIBIT（时钟根本没到命令引擎）
// 这是区分"时钟活着但卡没电"和"时钟死了"的唯一硬判据。
//
BOOLEAN     gSdCmdInhibitCleared = FALSE;

STATIC
VOID
SdhciRecordResult (
  IN SDHCI_HOST *Host,
  IN UINT8       Index,
  IN EFI_STATUS  Status
  )
{
  if (EFI_ERROR (Status)) {
    if (gSdFailCmd == 0xFF) {
      gSdFailCmd    = Index;
      gSdFailStatus = Status;
      gSdFailInt    = Host->LastIntStatus;
    }
  } else {
    gSdLastOkCmd = Index;
  }
}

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
  )
{
  EFI_STATUS Status;

  Status = SdhciDoCommand (Host, Index, Argument, RespType, DataSize, DataRead,
                           Buffer, Response, TRUE);
  SdhciRecordResult (Host, Index, Status);
  return Status;
}

EFI_STATUS
SdhciSendCommandDeferred (
  IN     SDHCI_HOST *Host,
  IN     UINT8       Index,
  IN     UINT32      Argument,
  IN     UINT8       RespType,
  IN     UINT32      DataSize,
  IN     BOOLEAN     DataRead,
  OUT    UINT32     *Response   OPTIONAL
  )
{
  EFI_STATUS Status;

  Status = SdhciDoCommand (Host, Index, Argument, RespType, DataSize, DataRead,
                           NULL, Response, FALSE);
  SdhciRecordResult (Host, Index, Status);
  return Status;
}

EFI_STATUS
SdhciTransferData (
  IN SDHCI_HOST *Host,
  IN UINT32      ByteCount,
  IN BOOLEAN     IsRead,
  IN OUT VOID   *Buffer
  )
{
  return SdhciPioTransfer (Host, ByteCount, IsRead, Buffer);
}

BOOLEAN
SdhciIsCardPresent (
  IN SDHCI_HOST *Host
  )
{
  UINT32 Io;
  UINT32 Level;

  //
  // TLMM 没有登记进 GCD 时**绝对不能读** —— 那是 data abort，整机会停在异常界面。
  // 这时直接假设"有卡"：卡检测只是优化，真正的判据是后面 CMD8/ACMD41 有没有回应。
  //
  if (!SdhciMmioMapped (Host->TlmmBase)) {
    return TRUE;
  }

  //
  // GPIO126 的 IO 寄存器：bit1 = 输入电平
  //
  Io    = MmioRead32 (Host->TlmmBase + JUDYLN_TLMM_GPIO_STRIDE * JUDYLN_SD_CD_GPIO + 4);
  Level = (Io >> 1) & 1;

#if JUDYLN_SD_CD_ACTIVE_LOW
  return (BOOLEAN)(Level == 0);
#else
  return (BOOLEAN)(Level != 0);
#endif
}

VOID
SdhciDumpRegisters (
  IN SDHCI_HOST *Host
  )
{
  UINT32 Ctl;
  UINT16 Ver;
  UINT32 Cap;
  UINT32 Cap1;

  Ctl = 0;
  if (SdhciMmioMapped (Host->TlmmBase)) {
    Ctl = MmioRead32 (Host->TlmmBase + JUDYLN_TLMM_GPIO_STRIDE * JUDYLN_SD_CD_GPIO);
  } else {
    Print (L"[warn] TLMM 0x%08x 未映射，跳过卡检测寄存器\n", (UINT32)Host->TlmmBase);
  }

  //
  // 全部从寄存器现读，不用缓存值 —— 这样初始化之前调用也能看到真实状态，
  // 而这正是最需要快照的时候。
  //
  Ver  = SdhciRead16 (Host, SDHCI_HOST_VERSION);
  Cap  = SdhciRead32 (Host, SDHCI_CAPABILITIES);
  Cap1 = SdhciRead32 (Host, SDHCI_CAPABILITIES_1);

  Print (L"SDHCI  @0x%08x  version=0x%04x\n", (UINT32)Host->Base, Ver);
  Print (L"  CAP   = 0x%08x  (base clock %d MHz, max blk %d)\n",
         Cap, SDHCI_CAP_BASE_MHZ (Cap), SDHCI_CAP_MAX_BLK (Cap));
  Print (L"  CAP1  = 0x%08x  PRESENT_STATE = 0x%08x  INT_STATUS = 0x%08x\n",
         Cap1,
         SdhciRead32 (Host, SDHCI_PRESENT_STATE),
         SdhciRead32 (Host, SDHCI_INT_STATUS));
  Print (L"  POWER = 0x%02x  CLOCK = 0x%04x  HOSTCTL = 0x%02x  HOSTCTL2 = 0x%04x\n",
         SdhciRead8 (Host, SDHCI_POWER_CONTROL),
         SdhciRead16 (Host, SDHCI_CLOCK_CONTROL),
         SdhciRead8 (Host, SDHCI_HOST_CONTROL),
         SdhciRead16 (Host, SDHCI_HOST_CONTROL2));
  Print (L"GCC    @0x%08x\n", (UINT32)Host->GccBase);
  Print (L"  SDCC2_APPS_CBCR(0x%03x) = 0x%08x\n", JUDYLN_GCC_SDCC2_APPS_CBCR,
         MmioRead32 (Host->GccBase + JUDYLN_GCC_SDCC2_APPS_CBCR));
  Print (L"  SDCC2_AHB_CBCR (0x%03x) = 0x%08x\n", JUDYLN_GCC_SDCC2_AHB_CBCR,
         MmioRead32 (Host->GccBase + JUDYLN_GCC_SDCC2_AHB_CBCR));
  Print (L"  SDCC2_RCG CMD(+0x%03x) = 0x%08x   CFG(+0x%03x) = 0x%08x\n",
         JUDYLN_GCC_SDCC2_APPS_RCGR_CMD,
         MmioRead32 (Host->GccBase + JUDYLN_GCC_SDCC2_APPS_RCGR_CMD),
         JUDYLN_GCC_SDCC2_APPS_RCGR_CFG,
         MmioRead32 (Host->GccBase + JUDYLN_GCC_SDCC2_APPS_RCGR_CFG));
  Print (L"TLMM   @0x%08x  GPIO%d CTL=0x%08x IO=0x%08x  -> card %s\n",
         (UINT32)Host->TlmmBase, JUDYLN_SD_CD_GPIO, Ctl,
         SdhciMmioMapped (Host->TlmmBase)
           ? MmioRead32 (Host->TlmmBase + JUDYLN_TLMM_GPIO_STRIDE * JUDYLN_SD_CD_GPIO + 4)
           : 0,
         SdhciIsCardPresent (Host) ? L"present" : L"absent");
}

/**
  判断一段物理地址在 GCD 里是否已登记为可访问的 MMIO。
**/
BOOLEAN
SdhciMmioMapped (
  IN UINTN Address
  )
{
  EFI_STATUS                       Status;
  EFI_GCD_MEMORY_SPACE_DESCRIPTOR  Desc;

  if (gDS == NULL) {
    return FALSE;
  }
  Status = gDS->GetMemorySpaceDescriptor (Address, &Desc);
  if (EFI_ERROR (Status)) {
    return FALSE;
  }
  if (Desc.GcdMemoryType == EfiGcdMemoryTypeNonExistent) {
    return FALSE;
  }
  if ((Desc.Attributes & EFI_MEMORY_RP) != 0) {
    return FALSE;
  }
  return TRUE;
}
