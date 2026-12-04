/** @file
  judyln SD 卡驱动：把 SDHCI 包装成 EFI_MMC_HOST_PROTOCOL，交给 EmbeddedPkg/MmcDxe。

  为什么是这个架构：
    EmbeddedPkg/Universal/MmcDxe 已经实现了 SD 卡的完整初始化状态机
    （CMD0/8/55/41/2/3/9/7/16、SCR、总线宽度切换、读写），
    它只要求宿主实现几个回调。所以驱动只需把 SDHCI 寄存器翻译成回调，
    再让现成的 PartitionDxe / Fat / DiskIoDxe 接上去 —— `map -r` 就能看到 fsN。

  启动依赖：
    本驱动只 PRODUCES 协议，不 CONSUMES 控制器。
    真正的消费者是 MmcDxe（EmbeddedPkg/Universal/MmcDxe），
    它必须和本驱动同时存在于固件里，否则装好协议也没人用。

  两代协议：
    EDK2 在 2022 年把 MMC_HOST_PROTOCOL 改成了"命令与数据分开"——
    SendCommand(This, Cmd, Arg) 不再带数据，缓冲区挪到 ReadBlockData/WriteBlockData。
    两代都要支持：Renegade 的树是旧代，新版 edk2 是新代。
    用 MMC_CMD_LONG_RESPONSE 这个只在新头里有的宏来判别。

  Copyright (c) 2026, judyln port. SPDX-License-Identifier: BSD-2-Clause-Patent
**/

#include "SdhciMmc.h"

#include <Library/UefiDriverEntryPoint.h>
#include <Library/DxeServicesTableLib.h>
#include <Protocol/GraphicsOutput.h>
#include <Protocol/SimpleFileSystem.h>
#include <Protocol/BlockIo.h>
#include <Protocol/MmcHost.h>
#include <Protocol/DevicePath.h>

//
// MMC_CMD_LONG_RESPONSE 只在 2022 之后的新版 MmcHost.h 里定义，
// 用它来区分两代回调签名，比硬记版本号可靠。
//
#if defined (MMC_CMD_LONG_RESPONSE)
#define SDHCI_MMC_NEW_API  1
#else
#define SDHCI_MMC_NEW_API  0
#endif

//
// 目标树（Renegade edk2-sdm845）的 MmcHost.h 是带 IsReadOnly/BuildDevicePath/
// NotifyState/IsMultiBlock 的扩展版。若你的树更老、编译报这些成员不存在，
// 把下面这个开关改成 0，做减法即可。
//
#define SDHCI_MMC_TREE_HAS_EXTENDED_HOST  1

//
// 首次上机时把这个打开：驱动加载时会把整条自检流程打印到屏幕，
// 等于免费的 bring-up 日志。稳定后关掉。
//
#ifndef JUDYLN_SELFTEST_ON_LOAD
#define JUDYLN_SELFTEST_ON_LOAD  1
#endif

//
// 安全 bring-up 模式（编译期开关）：
//   1. 不写 GCC 的任何寄存器 —— 0x14004/0x14008 这两个偏移没在真机验证过，
//      万一写错，关掉的是别的模块的时钟，整机会立刻挂死，而不是仅仅读卡失败。
//   2. 不做开机自检。
// 只在"确认固件能不能正常起来"时用，功能验证还是要关掉它。
//
#ifndef JUDYLN_SAFE_BRINGUP
#define JUDYLN_SAFE_BRINGUP  0
#endif

STATIC CONST EFI_GUID          mJudylnSdGuid = {
  0x4a1b7c30, 0x2e51, 0x4b0a, { 0x9c, 0x2d, 0x61, 0x0f, 0x3a, 0x88, 0xb5, 0x71 }
};

STATIC SDHCI_HOST              mHost;
STATIC UINT32                  mLastResponse[4];
STATIC BOOLEAN                 mHasResponse;

//
// MmcDxe 到底有没有调过 BuildDevicePath。放在条件编译之外：
// 它记录的是"上层有没有走到这一层"，与 MMC 接口新旧无关。
//
STATIC BOOLEAN                 mBuildDpCalled = FALSE;

#if SDHCI_MMC_NEW_API
//
// 新接口下 SendCommand 必须自己判断"这条命令带不带数据、带多少"，
// 因为长度要写进 SDHCI 的 Block Size / Block Count，且必须在命令寄存器之前写好。
// 同一个命令号在不同卡上语义不同，所以按卡类型 + 参数判别：
//
//   ACMD6(总线宽度, arg 0..3) vs CMD6(SWITCH_FUNC, arg 很大) —— 同号，一个有数据一个没有
//   CMD8：SD 是 SEND_IF_COND(无数据)；eMMC 是 SEND_EXT_CSD(512 字节)
//
typedef enum {
  JudylnCardUnknown = 0,
  JudylnCardSd,
  JudylnCardMmc
} JUDYLN_CARD_TYPE;

//
// MmcDxe 的 CheckCardsCallback 识别失败时不会往外传错误码，
// 这里自己记下第一个失败的命令号，事后用颜色报出来。
//
STATIC UINT8             mFirstFailCmd = 0xFF;
STATIC EFI_STATUS        mFirstFailStatus = EFI_SUCCESS;
STATIC UINT32            mFirstFailInt = 0;

STATIC JUDYLN_CARD_TYPE  mCardType = JudylnCardUnknown;
STATIC BOOLEAN           mDataPending;
STATIC UINT32            mPendingSize;     // 已发命令里写进 Block Count 的长度
STATIC BOOLEAN           mDeferred;        // 命令已记账、尚未发到硬件
STATIC UINT8             mDeferredIndex;
STATIC UINT32            mDeferredArg;
STATIC BOOLEAN           mDeferredRead;
#endif

//
// 无响应 / R3 之外的命令都带 CRC，具体判定在硬件层按命令号做，
// 这里只负责把命令映射成 SDHCI 的响应类型。
//
STATIC
UINT8
JudylnRespType (
  IN UINT8 Index
  )
{
  switch (Index) {
    case 0:
      return SDHCI_CMD_RESP_NONE;
    case 2:
    case 9:
      return SDHCI_CMD_RESP_LONG;        // R2, 136 bit
    case 7:
      //
      // 只有 CMD7 是 R1b。注意别把 CMD6 也算进来：SD 空间里
      // CMD6 = SWITCH_FUNC，ACMD6 = SET_BUS_WIDTH，两者都是 R1，
      // 按 R1b 发会让控制器等一个永远不会出现的 busy 而超时。
      //
      return SDHCI_CMD_RESP_SHORT_BUSY;  // R1b
    default:
      return SDHCI_CMD_RESP_SHORT;       // R1 / R3 / R6 / R7
  }
}

//
// ---- EFI_MMC_HOST_PROTOCOL 回调：与协议代次无关的部分
//

STATIC
BOOLEAN
EFIAPI
JudylnMmcIsCardPresent (
  IN EFI_MMC_HOST_PROTOCOL *This
  )
{
  return SdhciIsCardPresent (&mHost);
}

STATIC
EFI_STATUS
EFIAPI
JudylnMmcReceiveResponse (
  IN  EFI_MMC_HOST_PROTOCOL *This,
  IN  MMC_RESPONSE_TYPE      Type,
  OUT UINT32                *Buffer
  )
{
  if (Buffer == NULL) {
    return EFI_INVALID_PARAMETER;
  }
  if (!mHasResponse) {
    Buffer[0] = 0;
    return EFI_NOT_READY;
  }

  if (Type == MMC_RESPONSE_TYPE_R2) {
    CopyMem (Buffer, mLastResponse, 4 * sizeof (UINT32));
  } else {
    Buffer[0] = mLastResponse[0];
  }
  return EFI_SUCCESS;
}

STATIC
EFI_STATUS
EFIAPI
JudylnMmcSetIos (
  IN EFI_MMC_HOST_PROTOCOL *This,
  IN UINT32                 BusClockFreq,
  IN UINT32                 BusWidth,
  IN UINT32                 TimingMode
  )
{
  EFI_STATUS Status;

  //
  // 顺序很重要：先把总线和速率模式配好，最后再提时钟。
  // 反过来会在"已经 50 MHz 但还没置高速位"的窗口里跑命令。
  //
  Status = SdhciSetBusWidth (&mHost, BusWidth);
  if (EFI_ERROR (Status)) {
    return Status;
  }

  Status = SdhciSetHighSpeed (&mHost, (BOOLEAN)(BusClockFreq > 25000000U));
  if (EFI_ERROR (Status)) {
    return Status;
  }

  Status = SdhciSetBusClock (&mHost, BusClockFreq);
  if (EFI_ERROR (Status)) {
    Print (L"SdhciMmc: 设时钟 %d Hz 失败: %r\n", BusClockFreq, Status);
    return Status;
  }

  DEBUG ((DEBUG_INFO, "SdhciMmc: SetIos %d Hz / %d bit (timing %d)\n",
          BusClockFreq, BusWidth, TimingMode));
  return EFI_SUCCESS;
}

#if SDHCI_MMC_TREE_HAS_EXTENDED_HOST
STATIC
BOOLEAN
EFIAPI
JudylnMmcIsReadOnly (
  IN EFI_MMC_HOST_PROTOCOL *This
  )
{
  return FALSE;
}

STATIC
EFI_STATUS
EFIAPI
JudylnMmcBuildDevicePath (
  IN  EFI_MMC_HOST_PROTOCOL      *This,
  OUT EFI_DEVICE_PATH_PROTOCOL  **DevicePath
  )
{
  EFI_DEVICE_PATH_PROTOCOL *Path;
  EFI_DEVICE_PATH_PROTOCOL *End;
  VENDOR_DEVICE_PATH       *Vendor;
  UINT16                   Len;

  mBuildDpCalled = TRUE;

  if (DevicePath == NULL) {
    return EFI_INVALID_PARAMETER;
  }

  //
  // 用硬件厂商节点，避免依赖 MSG_MMC_DP / MMC_DEVICE_PATH 在不同
  // edk2 版本里的差异。MmcDxe 只需要"有一个设备路径"。
  //
  //
  // 注意长度：VENDOR_DEVICE_PATH 里的 Data[1] 是给变长数据预留的，
  // 不带数据时节点长度必须是 sizeof(Header) + sizeof(Guid) == 20。
  // 之前写成 sizeof(VENDOR_DEVICE_PATH) = 21，多出 1 字节，
  // 经过 AppendDevicePathNode 之后 END 节点就错位了，
  // MmcDxe 的 InstallMultipleProtocolInterfaces 会因此失败，
  // CreateMmcHostInstance 返回 NULL，BlockIo 就永远建不出来。
  //
  Len = (UINT16)(sizeof (EFI_DEVICE_PATH_PROTOCOL) + sizeof (EFI_GUID));

  Path = AllocatePool ((UINTN)Len + sizeof (EFI_DEVICE_PATH_PROTOCOL));
  if (Path == NULL) {
    return EFI_OUT_OF_RESOURCES;
  }

  Vendor                   = (VENDOR_DEVICE_PATH *)Path;
  Vendor->Header.Type      = HARDWARE_DEVICE_PATH;
  Vendor->Header.SubType   = HW_VENDOR_DP;
  CopyGuid (&Vendor->Guid, &mJudylnSdGuid);
  Vendor->Header.Length[0] = (UINT8)(Len & 0xFF);
  Vendor->Header.Length[1] = (UINT8)(Len >> 8);

  End            = (EFI_DEVICE_PATH_PROTOCOL *)((UINT8 *)Path + Len);
  End->Type      = END_DEVICE_PATH_TYPE;
  End->SubType   = END_ENTIRE_DEVICE_PATH_SUBTYPE;
  End->Length[0] = sizeof (EFI_DEVICE_PATH_PROTOCOL);
  End->Length[1] = 0;

  *DevicePath = Path;
  return EFI_SUCCESS;
}

STATIC
EFI_STATUS
EFIAPI
JudylnMmcNotifyState (
  IN EFI_MMC_HOST_PROTOCOL *This,
  IN MMC_STATE              State
  )
{
  return EFI_SUCCESS;
}
#endif

//
// ---- 命令与数据：两代接口各一套实现
//
#if SDHCI_MMC_NEW_API

/**
  新接口：只发命令，数据留给 ReadBlockData/WriteBlockData。

  这里必须提前决定"这条命令带不带数据"，因为 SDHCI 的 Block Size / Count
  必须在写 Command 寄存器之前就配好，事后补不了。
**/
STATIC
EFI_STATUS
EFIAPI
JudylnMmcSendCommand (
  IN EFI_MMC_HOST_PROTOCOL *This,
  IN MMC_CMD                Cmd,
  IN UINT32                 Arg
  )
{
  EFI_STATUS Status;
  UINT8      Index;
  UINT32     DataSize;
  BOOLEAN    DataRead;

  Index    = (UINT8)(Cmd & 0xFFFF);
  DataSize = 0;
  DataRead = FALSE;

  //
  // 每条新命令都先把"上一次的数据事务"状态清干净。
  // 不清的话，若上一条多块命令发了却没走到 ReadBlockData（比如上层中途放弃），
  // 残留的 mDeferred 会让下一次 ReadBlockData 重发那条旧命令。
  //
  mDeferred    = FALSE;
  mDataPending = FALSE;
  mHasResponse = FALSE;
  mPendingSize = 0;

  //
  // 先更新卡类型：CMD1 是 MMC 独有，ACMD41/CMD55 是 SD 独有。
  // 拿不准的时候一律"无数据"，宁可少发数据也不要多发。
  //
  if (Index == 1) {
    mCardType = JudylnCardMmc;
  } else if ((Index == 41) || (Index == 55)) {
    mCardType = JudylnCardSd;
  }

  switch (Index) {
    case 17:
      DataSize = SDHCI_BLOCK_SIZE_512;
      DataRead = TRUE;
      break;
    case 24:
      DataSize = SDHCI_BLOCK_SIZE_512;
      DataRead = FALSE;
      break;
    case 18:
    case 25:
      //
      // 多块命令的块数要到 ReadBlockData 才知道，而 SDHCI 的 Block Count
      // 必须在写 Command 寄存器之前定死 —— 所以这里只记账，不发命令，
      // 等 ReadBlockData 拿到 Length 再一次性发出去。
      //
      mDeferred      = TRUE;
      mDeferredIndex = Index;
      mDeferredArg   = Arg;
      mDeferredRead  = (BOOLEAN)(Index == 18);
      return EFI_SUCCESS;
    case 51:
      DataSize = 8;                 // SCR
      DataRead = TRUE;
      break;
    case 6:
      //
      // arg <= 3 是 ACMD6(SET_BUS_WIDTH)，无数据；
      // 否则是 CMD6(SWITCH_FUNC)，读 64 字节状态。
      //
      if ((mCardType == JudylnCardSd) && (Arg > 3)) {
        DataSize = 64;
        DataRead = TRUE;
      }
      break;
    case 8:
      //
      // SD 的 CMD8 是 SEND_IF_COND，无数据；eMMC 的 CMD8 要读 512 字节 EXT_CSD。
      //
      if (mCardType == JudylnCardMmc) {
        DataSize = SDHCI_BLOCK_SIZE_512;
        DataRead = TRUE;
      }
      break;
    default:
      break;
  }

  mHasResponse = FALSE;
  mDataPending = (BOOLEAN)(DataSize != 0);
  mPendingSize = DataSize;

  Status = SdhciSendCommandDeferred (
             &mHost,
             Index,
             Arg,
             JudylnRespType (Index),
             DataSize,
             DataRead,
             mLastResponse
             );
  if (!EFI_ERROR (Status) && (JudylnRespType (Index) != SDHCI_CMD_RESP_NONE)) {
    mHasResponse = TRUE;
  }
  if (EFI_ERROR (Status)) {
    if (mFirstFailCmd == 0xFF) {
      mFirstFailCmd    = Index;
      mFirstFailStatus = Status;
      mFirstFailInt    = mHost.LastIntStatus;
    }
    Print (L"SdhciMmc: CMD%d(arg=0x%08x) 失败: %r (INT=0x%08x)\n",
           Index, Arg, Status, mHost.LastIntStatus);
  }

  return Status;
}

STATIC
EFI_STATUS
EFIAPI
JudylnMmcReadBlockData (
  IN EFI_MMC_HOST_PROTOCOL *This,
  IN EFI_LBA                Lba,
  IN UINTN                  Length,
  IN UINT32                 *Buffer
  )
{
  EFI_STATUS Status;

  if (mDeferred) {
    mDeferred = FALSE;
    mDataPending = FALSE;
    if ((Length == 0) || ((Length % SDHCI_BLOCK_SIZE_512) != 0)) {
      return EFI_INVALID_PARAMETER;
    }
    if (!mDeferredRead) {
      return EFI_DEVICE_ERROR;
    }
    Status = SdhciSendCommand (
               &mHost, mDeferredIndex, mDeferredArg,
               JudylnRespType (mDeferredIndex),
               (UINT32)Length, TRUE, Buffer, mLastResponse
               );
    if (EFI_ERROR (Status)) {
      Print (L"SdhciMmc: CMD%d(%d 字节) 失败: %r (INT=0x%08x)\n",
             mDeferredIndex, (UINT32)Length, Status, mHost.LastIntStatus);
    }
    return Status;
  }

  if (!mDataPending) {
    return EFI_NOT_READY;
  }
  mDataPending = FALSE;

  //
  // 长度必须和发命令时写进 Block Count 的一致，否则会等一段永远不会来的数据。
  //
  if ((UINT32)Length != mPendingSize) {
    Print (L"SdhciMmc: 读长度不一致 期望 %d 实际 %d\n", mPendingSize, (UINT32)Length);
    return EFI_INVALID_PARAMETER;
  }

  Status = SdhciTransferData (&mHost, (UINT32)Length, TRUE, Buffer);
  if (EFI_ERROR (Status)) {
    Print (L"SdhciMmc: 读 LBA %d (%d 字节) 失败: %r\n", (UINT32)Lba, (UINT32)Length, Status);
  }
  return Status;
}

STATIC
EFI_STATUS
EFIAPI
JudylnMmcWriteBlockData (
  IN EFI_MMC_HOST_PROTOCOL *This,
  IN EFI_LBA                Lba,
  IN UINTN                  Length,
  IN UINT32                 *Buffer
  )
{
  EFI_STATUS Status;

  if (mDeferred) {
    mDeferred = FALSE;
    mDataPending = FALSE;
    if ((Length == 0) || ((Length % SDHCI_BLOCK_SIZE_512) != 0) || mDeferredRead) {
      return EFI_INVALID_PARAMETER;
    }
    Status = SdhciSendCommand (
               &mHost, mDeferredIndex, mDeferredArg,
               JudylnRespType (mDeferredIndex),
               (UINT32)Length, FALSE, Buffer, mLastResponse
               );
    if (EFI_ERROR (Status)) {
      Print (L"SdhciMmc: CMD%d(%d 字节) 写失败: %r (INT=0x%08x)\n",
             mDeferredIndex, (UINT32)Length, Status, mHost.LastIntStatus);
    }
    return Status;
  }

  if (!mDataPending) {
    return EFI_NOT_READY;
  }
  mDataPending = FALSE;

  if ((UINT32)Length != mPendingSize) {
    Print (L"SdhciMmc: 写长度不一致 期望 %d 实际 %d\n", mPendingSize, (UINT32)Length);
    return EFI_INVALID_PARAMETER;
  }

  Status = SdhciTransferData (&mHost, (UINT32)Length, FALSE, Buffer);
  if (EFI_ERROR (Status)) {
    Print (L"SdhciMmc: 写 LBA %d (%d 字节) 失败: %r\n", (UINT32)Lba, (UINT32)Length, Status);
  }
  return Status;
}

STATIC
BOOLEAN
EFIAPI
JudylnMmcIsMultiBlock (
  IN EFI_MMC_HOST_PROTOCOL *This
  )
{
  //
  // 必须返回 TRUE。
  // 返回 FALSE 看着更简单（每块一条 CMD17），但 MmcDxe 的块循环并不重新计算
  // RemainingBlock：第一轮之后 BlockCount 会变成 0，于是第二轮拿 CMD18 去读
  // 0 个块，BytesRemaining 永远减不到 0 —— 死循环。
  // 所以按多块走，把块数问题交给上面的"延迟发命令"处理。
  //
  return TRUE;
}

#else   // ---- 旧接口：SendCommand 自带 DataSize/Buffer ----

STATIC
EFI_STATUS
EFIAPI
JudylnMmcSendCommand (
  IN EFI_MMC_HOST_PROTOCOL *This,
  IN UINT32                 Cmd,
  IN UINT32                 Arg,
  IN MMC_RESPONSE_TYPE      Type,
  IN UINT32                 DataSize,
  IN UINT32                 *Buffer
  )
{
  EFI_STATUS Status;
  UINT8      Index;
  BOOLEAN    IsRead;

  Index = (UINT8)(Cmd & 0x3F);

  //
  // 数据方向：只有 CMD24/25 是写，其余带数据的命令都是读
  // （CMD17/18 读块、ACMD51 读 8 字节 SCR、CMD6 读 64 字节 SWITCH 状态）。
  //
  IsRead = !((Index == 24) || (Index == 25));

  mHasResponse = FALSE;
  Status = SdhciSendCommand (
             &mHost,
             Index,
             Arg,
             JudylnRespType (Index),
             DataSize,
             IsRead,
             (VOID *)Buffer,
             mLastResponse
             );
  if (!EFI_ERROR (Status) && (JudylnRespType (Index) != SDHCI_CMD_RESP_NONE)) {
    mHasResponse = TRUE;
  }
  if (EFI_ERROR (Status)) {
    Print (L"SdhciMmc: CMD%d(arg=0x%08x,data=%d) 失败: %r (INT=0x%08x)\n",
           Index, Arg, DataSize, Status, mHost.LastIntStatus);
  }

  return Status;
}

STATIC
EFI_STATUS
EFIAPI
JudylnMmcReadBlockData (
  IN EFI_MMC_HOST_PROTOCOL *This,
  IN UINT32                 Lba,
  IN UINT32                 Length,
  IN UINT32                 *Buffer
  )
{
  //
  // 旧接口下 PIO 已经在 SendCommand 里跟着命令一起做完了，
  // 这里保持空实现，避免和 MmcDxe 的状态机重复消费同一批数据。
  //
  return EFI_SUCCESS;
}

STATIC
EFI_STATUS
EFIAPI
JudylnMmcWriteBlockData (
  IN EFI_MMC_HOST_PROTOCOL *This,
  IN UINT32                 Lba,
  IN UINT32                 Length,
  IN UINT32                 *Buffer
  )
{
  return EFI_SUCCESS;
}

STATIC
BOOLEAN
EFIAPI
JudylnMmcIsMultiBlock (
  IN EFI_MMC_HOST_PROTOCOL *This
  )
{
  return TRUE;
}

#endif  // SDHCI_MMC_NEW_API

STATIC EFI_MMC_HOST_PROTOCOL mMmcHost = {
  .Revision        = MMC_HOST_PROTOCOL_REVISION,
  .IsCardPresent   = JudylnMmcIsCardPresent,
#if SDHCI_MMC_TREE_HAS_EXTENDED_HOST
  .IsReadOnly      = JudylnMmcIsReadOnly,
  .BuildDevicePath = JudylnMmcBuildDevicePath,
  .NotifyState     = JudylnMmcNotifyState,
#endif
  .SendCommand     = JudylnMmcSendCommand,
  .ReceiveResponse = JudylnMmcReceiveResponse,
  .ReadBlockData   = JudylnMmcReadBlockData,
  .WriteBlockData  = JudylnMmcWriteBlockData,
  .SetIos          = JudylnMmcSetIos,
#if SDHCI_MMC_TREE_HAS_EXTENDED_HOST
  .IsMultiBlock    = JudylnMmcIsMultiBlock,
#endif
};

//
// ---- 板级初始化
//

/**
  使能 GCC 里的 SDCC2 分支时钟。

  写之前做形状检查：CBCR 的形态是 bit0=EN、bit31=停振状态。
  如果读到的值既不是 0、bit31 又没置位，说明这个偏移不是 CBCR，
  宁可不写也不要瞎写 —— 在 GCC 上写错一个寄存器会连带其它模块。
**/
#if !JUDYLN_SAFE_BRINGUP
/**
  打开 GCC 里的一个分支时钟（CBCR）。

  **bit0 = 1 表示已使能，写 1 就是使能请求。**

  这个语义被搞反过两次，代价是好几轮真机试验：
  原来写成"bit0 == 0 就认为已在运行，直接 return"，于是每次读到的都是 0
  （= 未使能），每次都直接返回、一次都没真正写过 —— SDCC2 的门控从来没开过。

  决定性证据（同一次点阵）：
      GCC_UFS_PHY_AXI_CBCR = 0x4111   ← UFS 正在被 UEFI 使用，bit0=1
      GCC_SDCC2_APPS_CBCR  = 0x4110   ← 只差 bit0，说明 bit0 就是 enable

  @retval TRUE   已使能
  @retval FALSE  写了但读回仍为 0
**/
STATIC
BOOLEAN
JudylnGccBranchOn (
  IN UINT32        Offset,
  IN CONST CHAR16 *Name
  )
{
  UINT32 Before;
  UINT32 After;
  UINTN  Retry;

  Before = MmioRead32 ((UINTN)JUDYLN_GCC_BASE + Offset);

  //
  // 0x4110 这类位是 CBCR 的固定状态位，保留它们，只动 bit0。
  //
  if ((Before & 0x1) != 0) {
    Print (L"  GCC %-12s 0x%08x 已使能\n", Name, Before);
    return TRUE;
  }

  MmioWrite32 ((UINTN)JUDYLN_GCC_BASE + Offset, Before | 0x1);
  MemoryFence ();

  for (Retry = 0; Retry < 200; Retry++) {
    gBS->Stall (500);
    After = MmioRead32 ((UINTN)JUDYLN_GCC_BASE + Offset);
    if ((After & 0x1) != 0) {
      Print (L"  GCC %-12s 0x%08x -> 0x%08x 已使能\n", Name, Before, After);
      return TRUE;
    }
  }

  After = MmioRead32 ((UINTN)JUDYLN_GCC_BASE + Offset);
  Print (L"  GCC %-12s 0x%08x -> 0x%08x 使能失败\n", Name, Before, After);
  return FALSE;
}

/**
  配置 SDCC2 的时钟源（RCG）。

  这是之前漏掉的一环：只开了门控，却没配时钟源，
  相当于门开着但水管里没水。

  做法保守 —— 只有当 ROOT_EN 没使能、或 SRC_SEL 指向 XO 时，
  才按"XO 19.2 MHz 不分频"重配；别人配过的（比如 ABL 选了 GPLL0）一律不动。

  19.2 MHz 对 SD 初始化绰绰有余：400 kHz 只需分频 24，SDHCI 上限是 1023。

  @retval TRUE   ROOT_EN 已使能
  @retval FALSE  配了但没生效
**/
STATIC
BOOLEAN
JudylnGccSdcc2ClockSource (
  VOID
  )
{
  UINT32 Cmd;
  UINT32 Cfg;
  UINTN  Retry;

  Cmd = MmioRead32 ((UINTN)JUDYLN_GCC_BASE + JUDYLN_GCC_SDCC2_APPS_RCGR_CMD);
  Cfg = MmioRead32 ((UINTN)JUDYLN_GCC_BASE + JUDYLN_GCC_SDCC2_APPS_RCGR_CFG);

  Print (L"  GCC SDCC2_RCG     CMD=0x%08x CFG=0x%08x\n", Cmd, Cfg);

  //
  // 已经配好才不动：SRC_DIV 非 0（有效分频）+ 根不在 parked 态（bit31=0）。
  // 注意不能只看根开关 —— 上一版把 CFG 写成了 0（无效分频），
  // 若这里只看根状态就会跳过修复、把坏配置留下去。
  //
  if (((Cfg & 0x1F) != 0) && ((Cmd & JUDYLN_RCG_CMD_ROOT_OFF) == 0)) {
    Print (L"  GCC SDCC2_RCG     已配置(SRC_DIV 非 0)，不动\n");
    if ((Cfg & 0x700) == 0) {
      gSdForcedBaseClock = 19200000;
    }
    return TRUE;
  }

  //
  // CFG：SRC_SEL=0(XO/TCXO) | MODE=0(单沿整数分频) | SRC_DIV=1(÷1) → 19.2MHz
  //
  // SRC_DIV 字段是"半整数分频器"，编码为 2*h-1（h 是整数分频比）。
  // 分频比 1 → 字段 1；分频比 2 → 字段 3 ……
  // Linux 的 freq_tbl 里 19.2MHz 是 F(19200000, TCXO, 1, 0, 0) → 字段=1。
  // 之前写成 0 —— 字段 0 对应的分频比是 0.5，甚至可能被硬件当成"无效/无输出"，
  // 这正是"时钟配置看起来全对、命令却纹丝不动"的元凶。
  //
  MmioWrite32 ((UINTN)JUDYLN_GCC_BASE + JUDYLN_GCC_SDCC2_APPS_RCGR_CFG, 0x00000001);
  MemoryFence ();

  //
  // CMD：bit1=ROOT_EN 打开根 + bit0=UPDATE 触发配置锁存。
  // （ROOT_EN 是"强制开根"，对 SDCC2 这种非 shared 时钟其实可有可无，
  //  真正开根的是后面 APPS 分支的使能；一起置上无害，dipper 补丁也这么干。）
  //
  MmioWrite32 ((UINTN)JUDYLN_GCC_BASE + JUDYLN_GCC_SDCC2_APPS_RCGR_CMD,
               Cmd | JUDYLN_RCG_CMD_ROOT_EN | JUDYLN_RCG_CMD_UPDATE);
  MemoryFence ();

  //
  // 只等 UPDATE(bit0) 自清 = 新 CFG 已被硬件锁存。
  // ROOT_OFF(bit31) 此刻还不会清 —— 根要等后面的 APPS 分支使能才真正打开，
  // 在这里等 ROOT_OFF 只会白等 100ms。
  //
  for (Retry = 0; Retry < 200; Retry++) {
    gBS->Stall (500);
    Cmd = MmioRead32 ((UINTN)JUDYLN_GCC_BASE + JUDYLN_GCC_SDCC2_APPS_RCGR_CMD);
    if ((Cmd & JUDYLN_RCG_CMD_UPDATE) == 0) {
      break;
    }
  }

  Cmd = MmioRead32 ((UINTN)JUDYLN_GCC_BASE + JUDYLN_GCC_SDCC2_APPS_RCGR_CMD);
  Cfg = MmioRead32 ((UINTN)JUDYLN_GCC_BASE + JUDYLN_GCC_SDCC2_APPS_RCGR_CFG);
  Print (L"  GCC SDCC2_RCG     -> CMD=0x%08x CFG=0x%08x\n", Cmd, Cfg);

  gSdForcedBaseClock = 19200000;
  return (Cmd & JUDYLN_RCG_CMD_UPDATE) == 0;
}

/**
  SDCC2 的 block reset：做一次完整的 assert→deassert 脉冲。

  GCC 里每个外设有一个 BCR（Block Control Register），bit0 = BLK_ARES。
  这一位为 1 时，整个控制器被按在复位态：寄存器照样能读（AHB 域供电），
  但内部逻辑完全不运行。

  Linux 的 sdhci_msm_gcc_reset() 会主动 assert 200µs 再 deassert 200µs，
  强制控制器进入已知状态；之前这里只"看到没复位就不碰"，若控制器卡在
  半复位态（比如 ABL 遗留）就漏过去了。改成无条件脉冲，最稳妥。
**/
STATIC
BOOLEAN
JudylnGccSdcc2DeassertReset (
  VOID
  )
{
  UINT32 Bcr;
  UINT32 After;

  Bcr = MmioRead32 ((UINTN)JUDYLN_GCC_BASE + JUDYLN_GCC_SDCC2_BCR);
  Print (L"  GCC SDCC2_BCR     = 0x%08x\n", Bcr);

  //
  // assert（按进复位）
  //
  MmioWrite32 ((UINTN)JUDYLN_GCC_BASE + JUDYLN_GCC_SDCC2_BCR, Bcr | 0x1U);
  MemoryFence ();
  gBS->Stall (200);

  //
  // deassert（解除复位）
  //
  MmioWrite32 ((UINTN)JUDYLN_GCC_BASE + JUDYLN_GCC_SDCC2_BCR, Bcr & ~0x1U);
  MemoryFence ();
  gBS->Stall (200);

  After = MmioRead32 ((UINTN)JUDYLN_GCC_BASE + JUDYLN_GCC_SDCC2_BCR);
  Print (L"  GCC SDCC2_BCR     0x%08x -> 脉冲 -> 0x%08x\n", Bcr, After);
  return (After & 0x1) == 0;
}

/**
  SDCC2 上电顺序：AHB 门控 -> 解除 block reset -> 时钟源 -> APPS 门控。


  顺序不能反：门控先开而时钟源没配，控制器会锁在一个半死状态，
  后面再补配时钟源往往要重新复位才能恢复。
**/
STATIC
VOID
JudylnSdcc2ClocksOn (
  VOID
  )
{
  //
  // 四步全部执行，**不因为中间某一步返回失败就中止**。
  //
  // 踩过的坑：RCG 写完读回 ROOT_EN 是 0，我据此判定"时钟源失败"直接 return，
  // 结果后面的 APPS 门控根本没人去开 —— 自己把控制器彻底断粮了。
  // RCG 的 CMD 寄存器在某些 qcom 实现上读回不反映 ROOT_EN，
  // 拿它当闸门是不可靠的。
  //
  // 真正的判据只有一个：控制器寄存器能不能读出有效值（见 SdhciInit 的 CAP 检查）。
  //
  JudylnGccBranchOn (JUDYLN_GCC_SDCC2_AHB_CBCR, L"SDCC2_AHB");
  JudylnGccSdcc2DeassertReset ();
  JudylnGccSdcc2ClockSource ();
  JudylnGccBranchOn (JUDYLN_GCC_SDCC2_APPS_CBCR, L"SDCC2_APPS");
}
#endif  // !JUDYLN_SAFE_BRINGUP

/**
  把 GPIO126 配成上拉输入，用于卡检测。

  只改 pull(bit1:0)=3 和 OE(bit9)=0，FUNC_SEL 与驱动强度原样保留。
**/
STATIC
VOID
JudylnConfigureCardDetect (
  VOID
  )
{
  //
  // TLMM 没映射就绝不能往下走：下面每一次 MmioWrite32 都是一次 data abort。
  //
  if (!SdhciMmioMapped (JUDYLN_TLMM_BASE)) {
    return;
  }

  UINTN  CtlAddr;
  UINT32 Ctl;
  UINT32 New;

  CtlAddr = (UINTN)JUDYLN_TLMM_BASE + JUDYLN_TLMM_GPIO_STRIDE * JUDYLN_SD_CD_GPIO;
  Ctl     = MmioRead32 (CtlAddr);
  New     = (Ctl & ~0x00000203U) | 0x00000003U;

  if (New != Ctl) {
    MmioWrite32 (CtlAddr, New);
    MemoryFence ();
    gBS->Stall (100);
  }
  Print (L"  GPIO%d CTL 0x%08x -> 0x%08x\n", JUDYLN_SD_CD_GPIO, Ctl, MmioRead32 (CtlAddr));
}

//
// ---- 入口
//


/**
  数一下当前有多少个 SimpleFileSystem。

  用它来判断 SD 卡到底只是"有了 BlockIo"还是"真的挂上了文件系统"：
  PartitionDxe 和 Fat 会在 BDS 的 ConnectAll 里自动绑上去，
  只要 SD 卡上有 FAT 分区，这个数字就会增加。
**/
STATIC
VOID
JudylnFill (
  IN UINT8  R,
  IN UINT8  G,
  IN UINT8  B
  );

STATIC
VOID
JudylnProbeNewBlocks (
  IN EFI_HANDLE *Before,
  IN UINTN       BeforeCount
  );


/**
  对"绑定之后新出现的 BlockIo"读一次 LBA 0，判断分区表在不在。

  只在"文件系统数量没变多"时才调用 —— 那就是分区层没认出来，
  读一下 LBA0 就能区分是数据通路问题还是卡上没分区表：

    橙  读 LBA0 失败 —— PIO 层有问题
    青  读到了但没有 0x55AA —— 卡上没分区表（裸格式化）
    白  读到了且有 0x55AA —— 分区表在，只是分区不是 FAT
    紫  一个 BlockIo 都没新增 —— 块设备根本没建出来
**/
STATIC
VOID
JudylnProbeNewBlocks (
  IN EFI_HANDLE *Before,
  IN UINTN       BeforeCount
  )
{
  EFI_STATUS             Status;
  EFI_HANDLE             *After;
  UINTN                  AfterCount;
  UINTN                  Index;
  UINTN                  j;
  UINTN                  NewIndex;
  UINTN                  NewCount;
  BOOLEAN                IsNew;
  EFI_BLOCK_IO_PROTOCOL  *Bio;
  UINT8                  *Buf;

  After      = NULL;
  AfterCount = 0;
  Status     = gBS->LocateHandleBuffer (
                      ByProtocol, &gEfiBlockIoProtocolGuid, NULL,
                      &AfterCount, &After
                      );
  if (EFI_ERROR (Status) || (After == NULL)) {
    return;
  }

  NewIndex = (UINTN)-1;
  NewCount = 0;
  for (Index = 0; Index < AfterCount; Index++) {
    IsNew = TRUE;
    for (j = 0; j < BeforeCount; j++) {
      if (Before[j] == After[Index]) {
        IsNew = FALSE;
        break;
      }
    }
    if (IsNew) {
      if (NewIndex == (UINTN)-1) {
        NewIndex = Index;
      }
      NewCount++;
    }
  }

  Print (L"SdhciMmcDxe: BlockIo %d -> %d，新增 %d\n",
         (UINT32)BeforeCount, (UINT32)AfterCount, (UINT32)NewCount);

  if (NewIndex == (UINTN)-1) {
    JudylnFill (128, 0, 128);              // 紫：一个都没新增
    FreePool (After);
    return;
  }

  Status = gBS->HandleProtocol (After[NewIndex], &gEfiBlockIoProtocolGuid, (VOID **)&Bio);
  if (EFI_ERROR (Status) || (Bio->Media == NULL) || (Bio->Media->BlockSize == 0)) {
    JudylnFill (0, 0, 128);                // 深蓝：Media 没填好
    FreePool (After);
    return;
  }

  Buf = AllocatePool ((UINTN)Bio->Media->BlockSize);
  if (Buf == NULL) {
    FreePool (After);
    return;
  }

  Status = Bio->ReadBlocks (Bio, Bio->Media->MediaId, 0, (UINTN)Bio->Media->BlockSize, Buf);
  if (EFI_ERROR (Status)) {
    Print (L"SdhciMmcDxe: 读 LBA0 失败 %r\n", Status);
    JudylnFill (255, 128, 0);              // 橙：读块失败
  } else if ((Buf[510] == 0x55) && (Buf[511] == 0xAA)) {
    Print (L"SdhciMmcDxe: LBA0 有 0x55AA，分区表存在\n");
    JudylnFill (255, 255, 255);            // 白：分区表在
  } else {
    Print (L"SdhciMmcDxe: LBA0 无 0x55AA（首 8 字节 %02x %02x %02x %02x %02x %02x %02x %02x）\n",
           Buf[0], Buf[1], Buf[2], Buf[3], Buf[4], Buf[5], Buf[6], Buf[7]);
    JudylnFill (0, 255, 255);              // 青：读到了但没分区表
  }

  FreePool (Buf);
  FreePool (After);
}

STATIC
UINTN
JudylnCountFs (
  VOID
  )
{
  EFI_STATUS  Status;
  UINTN       Count;
  EFI_HANDLE  *Handles;

  Count   = 0;
  Handles = NULL;
  Status  = gBS->LocateHandleBuffer (
                   ByProtocol,
                   &gEfiSimpleFileSystemProtocolGuid,
                   NULL,
                   &Count,
                   &Handles
                   );
  if (!EFI_ERROR (Status) && (Handles != NULL)) {
    FreePool (Handles);
    return Count;
  }
  return 0;
}

STATIC
VOID
JudylnFill (
  IN UINT8  R,
  IN UINT8  G,
  IN UINT8  B
  )
{
  EFI_STATUS                     Status;
  EFI_GRAPHICS_OUTPUT_PROTOCOL   *Gop;
  EFI_GRAPHICS_OUTPUT_BLT_PIXEL  Pixel;

  Gop    = NULL;
  Status = gBS->LocateProtocol (&gEfiGraphicsOutputProtocolGuid, NULL, (VOID **)&Gop);
  if (EFI_ERROR (Status) || (Gop == NULL) || (Gop->Mode == NULL) || (Gop->Mode->Info == NULL)) {
    return;
  }

  Pixel.Red      = R;
  Pixel.Green    = G;
  Pixel.Blue     = B;
  Pixel.Reserved = 0;

  Gop->Blt (
         Gop, &Pixel, EfiBltVideoFill, 0, 0, 0, 0,
         Gop->Mode->Info->HorizontalResolution,
         Gop->Mode->Info->VerticalResolution,
         0
         );
}


/**
  报告自检停在第几步。

  这台机器看不到任何文字（DXE 的 Print 在 SimpleInit 画界面后被覆盖，
  又进不了 Shell、OTG 也不可用），所以用最笨但最可靠的方式：

    绿常亮        = 全部通过
    红常亮 2.5 秒 = 失败，紧接着**闪白 N 下**，N 就是停在的步骤号
    最后停在红色  = 方便你确认拍完照再断电

  步骤号含义见 SdhciMmcProbe.c 里的 gSelfTestStage。
**/
/**
  画一个实心矩形。
**/
STATIC
VOID
JudylnFillRect (
  IN EFI_GRAPHICS_OUTPUT_PROTOCOL *Gop,
  IN UINTN                         X,
  IN UINTN                         Y,
  IN UINTN                         W,
  IN UINTN                         H,
  IN UINT8                         R,
  IN UINT8                         G,
  IN UINT8                         B
  )
{
  EFI_GRAPHICS_OUTPUT_BLT_PIXEL  Pixel;

  if ((Gop == NULL) || (Gop->Mode == NULL) || (Gop->Mode->Info == NULL)) {
    return;
  }
  if ((W == 0) || (H == 0)) {
    return;
  }

  Pixel.Red      = R;
  Pixel.Green    = G;
  Pixel.Blue     = B;
  Pixel.Reserved = 0;
  Gop->Blt (Gop, &Pixel, EfiBltVideoFill, 0, 0, X, Y, W, H, 0);
}

/**
  把一段寄存器值画成一行 16 格的点阵（高位在左）。

  为什么会走到这一步：这台机器看不到任何文字（DXE 的 Print 在 SimpleInit
  画完界面后就被覆盖，Shell 进不去，OTG 也不可用），一维的颜色只能传
  "停在第几步"，传不了"寄存器里到底是什么"。

  点阵是二维的 —— 一张照片能带回 16 bit。六行就是六个寄存器。

  读数方法：每行从左到右是 bit15..bit0，亮格子=1，暗格子=0。
**/
STATIC
VOID
JudylnShowBits (
  IN EFI_GRAPHICS_OUTPUT_PROTOCOL *Gop,
  IN UINTN                         Row,
  IN UINT16                        Value,
  IN UINT8                         R,
  IN UINT8                         G,
  IN UINT8                         B
  )
{
  UINTN Margin;
  UINTN CellW;
  UINTN CellH;
  UINTN Index;
  UINTN X;
  UINTN Y;

  if ((Gop == NULL) || (Gop->Mode == NULL) || (Gop->Mode->Info == NULL)) {
    return;
  }

  Margin = Gop->Mode->Info->HorizontalResolution / 12;
  CellW  = (Gop->Mode->Info->HorizontalResolution - 2 * Margin) / 16 - 8;
  //
  // 9 行（0..8），回到 1/10 屏高，格子更大、更好数。
  //
  CellH  = Gop->Mode->Info->VerticalResolution / 10;
  Y      = Margin / 2 + Row * CellH;

  for (Index = 0; Index < 16; Index++) {
    //
    // 每 4 格插一道空隙，肉眼好数：4 格一组就是一位十六进制。
    //
    X = Margin + Index * (CellW + 8) + (Index / 4) * 10;
    if (((Value >> (15 - Index)) & 0x1) != 0) {
      JudylnFillRect (Gop, X, Y + 6, CellW, CellH - 12, R, G, B);
    } else {
      //
      // 暗格子画成深灰而不是纯黑，这样能看清"这里是 0"而不是"没画"。
      //
      JudylnFillRect (Gop, X, Y + 6, CellW, CellH - 12, 30, 30, 30);
    }
  }
}

/**
  失败时把六个关键寄存器的低 16 位画出来。

  行序（从上到下）：
    0  SDHCI VERSION (0xFE)
    1  SDHCI CAPABILITIES (0x40) 低 16 位
    2  SDHCI CLOCK_CONTROL (0x2C)
    3  GCC SDCC2 BCR      (+0x14000)
    4  GCC SDCC2 APPS CBCR (+0x14004)
    5  GCC SDCC2 AHB CBCR  (+0x14008)
    6  GCC SDCC2 RCG CMD   (+0x74004)

  对照能读出：窗口读不读得到（全 0/全 1）、复位有没有解除、
  门控是不是真的在跑（bit0 应为 0）、时钟源配没配（ROOT_EN 应为 1）。
**/
STATIC
VOID
JudylnShowRegisterMap (
  VOID
  )
{
  EFI_STATUS                    Status;
  EFI_GRAPHICS_OUTPUT_PROTOCOL  *Gop;

  Gop    = NULL;
  Status = gBS->LocateProtocol (&gEfiGraphicsOutputProtocolGuid, NULL, (VOID **)&Gop);
  if (EFI_ERROR (Status) || (Gop == NULL)) {
    return;
  }

  JudylnFillRect (
    Gop, 0, 0,
    Gop->Mode->Info->HorizontalResolution,
    Gop->Mode->Info->VerticalResolution,
    0, 0, 0
    );

  //
  // 行序（从上到下，每行 16 格 = bit15..bit0）：
  //   1 白    gSdLastInt 低16     CMD8 失败瞬间的中断状态（bit0=完成, bit15=错误）
  //   2 白    gSdLastInt 高16     bit16 = Command Timeout Error ← 判决位
  //   3 蓝    RCG CMD 低16 (+0x1400C)   bit0=UPDATE, bit1=ROOT_EN(根开关)
  //   4 蓝    RCG CFG (+0x14010)         bits[4:0]=SRC_DIV(应为 1), bits[10:8]=SRC_SEL
  //   5 绿    APPS CBCR 低16             bit0=使能
  //   6 绿    APPS CBCR 高16             bit31=CLK_OFF(1=分支关)
  //   7 蓝    RCG CMD 高16               bit31=ROOT_OFF(1=根还关着)
  //   8 青    CLOCK_CONTROL              应为 0x0607
  //   9 蓝    标志位  见下
  //
  // 第 9 行标志位：
  //   bit0  gSdCmd0Done（CMD0 有没有 Command Complete）
  //   bit1  SdhciIsCardPresent()（GPIO126 判定）
  //   bit2  Host->Initialized
  //   bit3  gSdCmdInhibitCleared（CMD8 超时前命令已被移位发出 = 时钟在跑）
  //   bit7:4  gSelfTestStage & 0xF
  //   bit11:8 gSdFailCmd & 0xF（8 = CMD8）
  //   bit15 恒为 1
  //
  {
    UINT16 Flags;
    UINT32 Apps;

    JudylnShowBits (Gop, 0, (UINT16)gSdLastInt, 255, 255, 255);
    JudylnShowBits (Gop, 1, (UINT16)(gSdLastInt >> 16), 255, 255, 255);

    if (SdhciMmioMapped (JUDYLN_GCC_BASE)) {
      JudylnShowBits (Gop, 2, (UINT16)MmioRead32 ((UINTN)JUDYLN_GCC_BASE + JUDYLN_GCC_SDCC2_APPS_RCGR_CMD), 0, 64, 255);
      JudylnShowBits (Gop, 3, (UINT16)MmioRead32 ((UINTN)JUDYLN_GCC_BASE + JUDYLN_GCC_SDCC2_APPS_RCGR_CFG), 0, 64, 255);
      Apps = MmioRead32 ((UINTN)JUDYLN_GCC_BASE + JUDYLN_GCC_SDCC2_APPS_CBCR);
      JudylnShowBits (Gop, 4, (UINT16)Apps, 0, 255, 0);
      JudylnShowBits (Gop, 5, (UINT16)(Apps >> 16), 0, 255, 0);
      JudylnShowBits (Gop, 6, (UINT16)(MmioRead32 ((UINTN)JUDYLN_GCC_BASE + JUDYLN_GCC_SDCC2_APPS_RCGR_CMD) >> 16), 0, 64, 255);
    }

    if (SdhciMmioMapped (JUDYLN_SDCC2_BASE)) {
      JudylnShowBits (Gop, 7, MmioRead16 ((UINTN)JUDYLN_SDCC2_BASE + SDHCI_CLOCK_CONTROL), 0, 255, 255);
    }

    Flags = (UINT16)0x8000;
    if (gSdCmd0Done) {
      Flags |= 0x0001;
    }
    if (SdhciIsCardPresent (&mHost)) {
      Flags |= 0x0002;
    }
    if (mHost.Initialized) {
      Flags |= 0x0004;
    }
    if (gSdCmdInhibitCleared) {
      Flags |= 0x0008;   // bit3 = CMD8 超时前 CMD_INHIBIT 已清（命令发出去了）
    }
    Flags |= (UINT16)((gSelfTestStage & 0x0F) << 4);
    Flags |= (UINT16)((gSdFailCmd & 0x0F) << 8);
    JudylnShowBits (Gop, 8, Flags, 0, 64, 255);
  }

  gBS->Stall (30000000);
}

STATIC
VOID
JudylnReportStage (
  IN UINT32  Stage
  )
{
  UINT32 Index;

  if (Stage == 0) {
    JudylnFill (0, 255, 0);
    gBS->Stall (8000000);
    return;
  }

  JudylnFill (255, 0, 0);
  gBS->Stall (2500000);

  for (Index = 0; (Index < Stage) && (Index < 25); Index++) {
    JudylnFill (255, 255, 255);
    gBS->Stall (300000);
    JudylnFill (0, 0, 0);
    gBS->Stall (500000);
  }

  JudylnFill (255, 0, 0);
  gBS->Stall (2000000);

  //
  // 闪完再画寄存器点阵并停住 —— 一张照片能带回六个寄存器的实际值，
  // 比继续猜"到底是时钟还是复位"有用得多。
  //
  JudylnShowRegisterMap ();
}



//
// ---- 自己实现 BlockIo ----
//
// 不走 MmcDxe 的原因：它的 MmcDriverBindingStart 只把实例挂进池子就返回
// EFI_SUCCESS，真正的识别在 CheckCardsCallback 里，失败了也不往外传错误码；
// CreateMmcHostInstance 里任何一步失败就返回 NULL，Start 照样返回成功。
// 结果就是"驱动说绑上了，但 BlockIo 永远建不出来"，而且无从调试。
//
// 而 SdhciMmcSelfTest 已经把整条识别流程跑通过，把它的结果直接接成
// BlockIo 反而更短、更可控：少一个模块、少一层 DriverBinding。
//
STATIC EFI_BLOCK_IO_MEDIA mBlockMedia = {
  .MediaId          = 0,
  .RemovableMedia   = TRUE,
  .MediaPresent     = TRUE,
  .LogicalPartition = FALSE,
  .ReadOnly         = FALSE,
  .WriteCaching     = FALSE,
  .BlockSize        = 512,
  .IoAlign          = 0,
  .LastBlock        = 0
};

STATIC EFI_BLOCK_IO_PROTOCOL mBlockIo;

STATIC
EFI_STATUS
EFIAPI
JudylnBlockReset (
  IN EFI_BLOCK_IO_PROTOCOL *This,
  IN BOOLEAN                ExtendedVerification
  )
{
  UINT32 Resp[4];

  SdhciSendCommand (&mHost, 0, 0, SDHCI_CMD_RESP_NONE, 0, FALSE, NULL, NULL);
  SdhciSendCommand (&mHost, 7, gSdRca << 16, SDHCI_CMD_RESP_SHORT_BUSY,
                    0, FALSE, NULL, Resp);
  return EFI_SUCCESS;
}

STATIC
EFI_STATUS
EFIAPI
JudylnBlockReadBlocks (
  IN  EFI_BLOCK_IO_PROTOCOL *This,
  IN  UINT32                 MediaId,
  IN  EFI_LBA                Lba,
  IN  UINTN                  BufferSize,
  OUT VOID                  *Buffer
  )
{
  EFI_STATUS Status;
  UINT32     Resp[4];
  UINT64     Blocks;

  if ((Buffer == NULL) || ((BufferSize % 512) != 0)) {
    return EFI_INVALID_PARAMETER;
  }
  if (BufferSize == 0) {
    return EFI_SUCCESS;
  }

  Blocks = BufferSize / 512;
  if ((Lba + Blocks - 1) > mBlockMedia.LastBlock) {
    return EFI_INVALID_PARAMETER;
  }

  if (Blocks == 1) {
    return SdhciSendCommand (&mHost, 17, (UINT32)Lba, SDHCI_CMD_RESP_SHORT,
                             512, TRUE, Buffer, Resp);
  }

  Status = SdhciSendCommand (&mHost, 18, (UINT32)Lba, SDHCI_CMD_RESP_SHORT,
                             (UINT32)BufferSize, TRUE, Buffer, Resp);
  //
  // 多块读完后卡停在 data state，补一条 CMD12 让它回 tran。
  // 控制器开了 Auto CMD12 时这条会返回 illegal command —— 无害，忽略。
  //
  SdhciSendCommand (&mHost, 12, 0, SDHCI_CMD_RESP_SHORT_BUSY, 0, FALSE, NULL, Resp);
  return Status;
}

STATIC
EFI_STATUS
EFIAPI
JudylnBlockWriteBlocks (
  IN EFI_BLOCK_IO_PROTOCOL *This,
  IN UINT32                 MediaId,
  IN EFI_LBA                Lba,
  IN UINTN                  BufferSize,
  IN VOID                  *Buffer
  )
{
  EFI_STATUS Status;
  UINT32     Resp[4];
  UINT64     Blocks;

  if ((Buffer == NULL) || ((BufferSize % 512) != 0)) {
    return EFI_INVALID_PARAMETER;
  }
  if (BufferSize == 0) {
    return EFI_SUCCESS;
  }

  Blocks = BufferSize / 512;
  if ((Lba + Blocks - 1) > mBlockMedia.LastBlock) {
    return EFI_INVALID_PARAMETER;
  }

  if (Blocks == 1) {
    return SdhciSendCommand (&mHost, 24, (UINT32)Lba, SDHCI_CMD_RESP_SHORT,
                             512, FALSE, Buffer, Resp);
  }

  Status = SdhciSendCommand (&mHost, 25, (UINT32)Lba, SDHCI_CMD_RESP_SHORT,
                             (UINT32)BufferSize, FALSE, Buffer, Resp);
  SdhciSendCommand (&mHost, 12, 0, SDHCI_CMD_RESP_SHORT_BUSY, 0, FALSE, NULL, Resp);
  return Status;
}

STATIC
EFI_STATUS
EFIAPI
JudylnBlockFlushBlocks (
  IN EFI_BLOCK_IO_PROTOCOL *This
  )
{
  return EFI_SUCCESS;
}

STATIC
VOID
JudylnInitBlockIo (
  VOID
  )
{
  mBlockMedia.LastBlock       = gSdLastBlock;
  mBlockIo.Revision           = EFI_BLOCK_IO_INTERFACE_REVISION;
  mBlockIo.Media              = &mBlockMedia;
  mBlockIo.Reset              = JudylnBlockReset;
  mBlockIo.ReadBlocks         = JudylnBlockReadBlocks;
  mBlockIo.WriteBlocks        = JudylnBlockWriteBlocks;
  mBlockIo.FlushBlocks        = JudylnBlockFlushBlocks;
}

/**
  确保一段外设地址在 GCD 里登记成可访问的 MMIO。

  judyln 的 sdm845Dxe 只登记了 SDCC2，TLMM 和 GCC 都是 NonExistent ——
  读它们就是 data abort。所以驱动必须自己补：
      NonExistent     -> AddMemorySpace 新建
      已存在但类型不对 -> SetMemorySpaceAttributes 改成 UC
  这两段都在 DDR（0x80000000）以下，属于外设区，改成 MMIO 是安全的。
**/
STATIC
BOOLEAN
JudylnEnsureMmio (
  IN UINTN Base,
  IN UINTN Length
  )
{
  EFI_STATUS                       Status;
  EFI_GCD_MEMORY_SPACE_DESCRIPTOR  Desc;

  if (gDS == NULL) {
    return FALSE;
  }

  Status = gDS->GetMemorySpaceDescriptor (Base, &Desc);
  if (!EFI_ERROR (Status) && (Desc.GcdMemoryType != EfiGcdMemoryTypeNonExistent)) {
    //
    // 已经登记过也要再设一次属性 —— 这一步是必须的。
    //
    // 寄存器窗口如果用 Normal Cacheable 映射，读会先命中 D-Cache，
    // cache 里是 0 就永远读到 0，看起来和"硬件没响应"一模一样。
    // 而纯读操作既不会 fault 也不会有任何异常，最难查。
    //
    // 实测：GCC 被我们设成 UC 后能读到 0x4440 这种有意义的值，
    // 而 SDCC2 由 sdm845Dxe 自己映射、属性未知，三个寄存器全读 0。
    //
    Status = gDS->SetMemorySpaceAttributes (Base, Length, EFI_MEMORY_UC);
    if (EFI_ERROR (Status)) {
      Print (L"SdhciMmcDxe: SetMemorySpaceAttributes 0x%08x 失败 %r\n",
             (UINT32)Base, Status);
    }
    return SdhciMmioMapped (Base);
  }

  Status = gDS->AddMemorySpace (
                 EfiGcdMemoryTypeMemoryMappedIo,
                 Base,
                 Length,
                 EFI_MEMORY_UC
                 );
  if (EFI_ERROR (Status)) {
    Print (L"SdhciMmcDxe: AddMemorySpace 0x%08x 失败 %r\n", (UINT32)Base, Status);
    return FALSE;
  }

  gDS->SetMemorySpaceAttributes (Base, Length, EFI_MEMORY_UC);
  Print (L"SdhciMmcDxe: 已补登记 MMIO 0x%08x..0x%08x\n",
         (UINT32)Base, (UINT32)(Base + Length));
  return TRUE;
}

EFI_STATUS
EFIAPI
SdhciMmcDxeEntry (
  IN EFI_HANDLE        ImageHandle,
  IN EFI_SYSTEM_TABLE *SystemTable
  )
{
  EFI_STATUS                Status;
  EFI_DEVICE_PATH_PROTOCOL  *DevicePath;
  EFI_HANDLE                Handle;
  UINTN                     FsBefore;
  UINTN                     FsAfter;
  EFI_HANDLE                *BioBefore;
  UINTN                     BioBeforeCount;

  ZeroMem (&mHost, sizeof (mHost));
  mHost.Base     = (UINTN)JUDYLN_SDCC2_BASE;
  mHost.GccBase  = (UINTN)JUDYLN_GCC_BASE;
  mHost.TlmmBase = (UINTN)JUDYLN_TLMM_BASE;

  Print (L"\nSdhciMmcDxe: judyln SDCC2 @0x%08x\n", (UINT32)mHost.Base);

  FsBefore       = JudylnCountFs ();
  BioBefore      = NULL;
  BioBeforeCount = 0;
  gBS->LocateHandleBuffer (
         ByProtocol, &gEfiBlockIoProtocolGuid, NULL,
         &BioBeforeCount, &BioBefore
         );

  //
  // 先把 TLMM 和 GCC 补登记进来。sdm845Dxe 没登记这两段，
  // 而 TLMM 要读卡检测、GCC 要开 SDCC2 时钟，缺一个都跑不起来。
  //
  //
  // 整个 SDCC 段（0x08800000 起 64 KiB，含 SDCC1 和 SDCC2）都要显式设成 UC。
  //
  // SDCC2 由 sdm845Dxe 自己映射，属性不一定是 Device 类型；如果是 Cacheable，
  // 读寄存器会命中 cache 而永远读回 0，表现和"控制器没响应"完全一样，
  // 而且不 fault、无异常，是最难查的一类问题。
  //
  // 从 0x08800000 起而不是从 SDCC2 起：SDCC1 在同一段里，
  // 后者正好当对照 —— SDCC1 有值而 SDCC2 为 0，就是 SDCC2 单独异常。
  //
  JudylnEnsureMmio (0x08800000, 0x00010000);
  JudylnEnsureMmio (JUDYLN_TLMM_BASE,  0x01000000);
  JudylnEnsureMmio (JUDYLN_GCC_BASE,   0x00100000);

  //
  // 三段窗口分级：SDCC2 必需，TLMM/GCC 缺了能降级。
  //
  if (!SdhciMmioMapped (JUDYLN_SDCC2_BASE)) {
    JudylnReportStage (1);
    Print (L"SdhciMmcDxe: SDCC2 0x%08x 未映射，放弃\n", (UINT32)JUDYLN_SDCC2_BASE);
    if (BioBefore != NULL) {
      FreePool (BioBefore);
    }
    return EFI_SUCCESS;
  }
  if (!SdhciMmioMapped (JUDYLN_TLMM_BASE)) {
    Print (L"SdhciMmcDxe: TLMM 未映射，跳过卡检测\n");
  }
  if (!SdhciMmioMapped (JUDYLN_GCC_BASE)) {
    Print (L"SdhciMmcDxe: GCC 未映射，跳过时钟配置\n");
  } else {
#if !JUDYLN_SAFE_BRINGUP
    JudylnSdcc2ClocksOn ();
#else
    Print (L"  [安全模式] 跳过 GCC 写入\n");
#endif
  }

  JudylnConfigureCardDetect ();

  //
  // 直接跑完整识别流程：CMD0/8/55/41/2/3/9/7/16。
  // 这套流程在诊断镜像里已经验证能一路跑完，而且会把 RCA 和容量
  // 写进 gSdRca / gSdLastBlock，正好拿来建 BlockIo。
  //
  Status = SdhciMmcSelfTest (&mHost);
  if (EFI_ERROR (Status)) {
    Print (L"SdhciMmcDxe: 识别失败 %r, stage=%d, 首个失败 CMD=%d\n",
           Status, gSelfTestStage, gSdFailCmd);
    JudylnReportStage (gSelfTestStage);
    if (BioBefore != NULL) {
      FreePool (BioBefore);
    }
    return EFI_SUCCESS;
  }

  Print (L"SdhciMmcDxe: 识别成功, RCA=0x%04x, LastBlock=0x%lx\n",
         gSdRca, gSdLastBlock);

  JudylnInitBlockIo ();

  Status = JudylnMmcBuildDevicePath (&mMmcHost, &DevicePath);
  if (EFI_ERROR (Status)) {
    DevicePath = NULL;
  }

  Handle = NULL;
  if (DevicePath != NULL) {
    Status = gBS->InstallMultipleProtocolInterfaces (
                    &Handle,
                    &gEfiBlockIoProtocolGuid,    &mBlockIo,
                    &gEfiDevicePathProtocolGuid, DevicePath,
                    NULL
                    );
  } else {
    Status = gBS->InstallMultipleProtocolInterfaces (
                    &Handle,
                    &gEfiBlockIoProtocolGuid, &mBlockIo,
                    NULL
                    );
  }
  if (EFI_ERROR (Status)) {
    Print (L"SdhciMmcDxe: 安装 BlockIo 失败 %r\n", Status);
    JudylnFill (255, 0, 0);
    if (BioBefore != NULL) {
      FreePool (BioBefore);
    }
    return EFI_SUCCESS;
  }
  Print (L"SdhciMmcDxe: BlockIo 已安装\n");

  //
  // 主动连一次，让 PartitionDxe 立刻去读分区表、Fat 再挂文件系统。
  // 不等 BDS 的 ConnectAll：那样这次统计就看不到变化了。
  //
  Status = gBS->ConnectController (Handle, NULL, NULL, TRUE);
  Print (L"SdhciMmcDxe: ConnectController = %r\n", Status);

  gBS->Stall (4000000);
  FsAfter = JudylnCountFs ();
  Print (L"SdhciMmcDxe: 文件系统数量 %d -> %d\n", (UINT32)FsBefore, (UINT32)FsAfter);

  if (FsAfter > FsBefore) {
    JudylnFill (255, 255, 255);            // 白：文件系统挂上了
  } else {
    JudylnFill (0, 255, 0);                // 绿：只到 BlockIo
    JudylnProbeNewBlocks (BioBefore, BioBeforeCount);
  }

  if (BioBefore != NULL) {
    FreePool (BioBefore);
  }

  return EFI_SUCCESS;
}
