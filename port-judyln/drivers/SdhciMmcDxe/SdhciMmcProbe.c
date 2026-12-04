/** @file
  judyln SD 卡自检流程（不依赖 EDK2 MMC 协议）

  这条流程的存在意义：在把驱动接进 MmcDxe 之前，先用它证明
  "寄存器能读、命令能发、卡能应答、第 0 块能读"。
  四件事任一失败，问题定位范围立刻缩小到一层。

  Copyright (c) 2026, judyln port. SPDX-License-Identifier: BSD-2-Clause-Patent
**/

#include "SdhciMmc.h"

#define SD_CMD0    0
#define SD_CMD2    2
#define SD_CMD3    3
#define SD_CMD7    7
#define SD_CMD8    8
#define SD_CMD9    9
#define SD_CMD16   16
#define SD_CMD17   17
#define SD_CMD55   55
#define SD_ACMD41  41

#define SD_CMD8_CHECK_PATTERN  0x1AA
#define SD_OCR_HCS             0x40000000   // Card Capacity Status
#define SD_OCR_BUSY            0x80000000

UINT32  gSdRca       = 0;
UINT64  gSdLastBlock = 0;
UINT32  gSelfTestStage = 0;

STATIC
VOID
ProbePrintResponse (
  IN CONST CHAR16 *Tag,
  IN UINT32       *Resp,
  IN UINTN         Count
  )
{
  UINTN Index;

  Print (L"  %s:", Tag);
  for (Index = 0; Index < Count; Index++) {
    Print (L" %08x", Resp[Index]);
  }
  Print (L"\n");
}

EFI_STATUS
SdhciMmcSelfTest (
  IN SDHCI_HOST *Host
  )
{
  EFI_STATUS Status;
  UINT32     Resp[4];
  UINT32     Ocr;
  UINT32     Rca;
  UINT32     Csd[4];
  UINT8      *Block;
  UINTN      Index;
  UINTN      Retry;

  gSelfTestStage = 1;
  Print (L"\n=== judyln SD 自检 ===\n");

  ZeroMem (Host, sizeof (*Host));
  Host->Base     = (UINTN)JUDYLN_SDCC2_BASE;
  Host->GccBase  = (UINTN)JUDYLN_GCC_BASE;
  Host->TlmmBase = (UINTN)JUDYLN_TLMM_BASE;

  SdhciDumpRegisters (Host);

  if (!SdhciIsCardPresent (Host)) {
    //
    // 卡检测只当"优化"，不当判据。
    // CD 脚到底是不是 GPIO126、有没有被 ABL 复用，都是未验证的假设；
    // 真正的判据是后面 CMD8/ACMD41 有没有回应，所以这里只警告不返回。
    //
    Print (L"[warn] 卡检测为 absent（CD 脚可能不是 GPIO126），仍继续尝试\n");
  } else {
    Print (L"[ok]   卡检测 present\n");
  }

  Status = SdhciInit (Host);
  if (EFI_ERROR (Status)) {
    //
    // 别无条件写 2：SdhciInit 内部会给出更具体的码
    // （17 复位不自清 / 18 时钟 stable / 19 寄存器窗口读不到），
    // 覆盖掉就等于把答案抹了。
    //
    if (gSelfTestStage < 2) {
      gSelfTestStage = 2;
    }
    Print (L"[FAIL] SdhciInit: %r (stage=%d)\n", Status, gSelfTestStage);
    if (Status == EFI_UNSUPPORTED) {
      Print (L"       CAPABILITIES 里 base clock 为 0 —— 寄存器窗口没真正打开。\n");
      Print (L"       下一步：查 GCC 的 SDCC2_AHB_CBCR 是否使能（见上面 dump 的 0x14008）。\n");
    }
    return Status;
  }
  Print (L"[ok]   控制器初始化, base clock %d MHz, 当前 %d Hz\n",
         Host->BaseClockHz / 1000000U, Host->CurrentClockHz);

  //
  // CMD0：复位到 idle。无响应、无 CRC、无 index 检查。
  //
  Status = SdhciSendCommand (Host, SD_CMD0, 0, SDHCI_CMD_RESP_NONE, 0, FALSE, NULL, NULL);
  if (EFI_ERROR (Status)) {
    if (gSelfTestStage < 3) {
      gSelfTestStage = 3;
    }
    Print (L"[FAIL] CMD0: %r\n", Status);
    return Status;
  }
  Print (L"[ok]   CMD0\n");

  //
  // CMD8：探电压。回 R7，里面的 check pattern 必须原样回显。
  // 这是"命令通道真的通了"最硬的证据。
  //
  ZeroMem (Resp, sizeof (Resp));
  Status = SdhciSendCommand (Host, SD_CMD8, SD_CMD8_CHECK_PATTERN,
                             SDHCI_CMD_RESP_SHORT, 0, FALSE, NULL, Resp);
  if (EFI_ERROR (Status)) {
    gSelfTestStage = 4;
    Print (L"[FAIL] CMD8: %r —— 卡没应答，多半是没供电（PM8998 L21）\n", Status);
    return Status;
  }
  ProbePrintResponse (L"CMD8", Resp, 1);
  if ((Resp[0] & 0xFFF) != SD_CMD8_CHECK_PATTERN) {
    Print (L"[warn] CMD8 回显不匹配（可能不是 SD 卡，或 2.0 之前的卡）\n");
  } else {
    Print (L"[ok]   CMD8 回显 0x1AA 正确\n");
  }

  //
  // ACMD41：等卡上电完成。bit31 = busy。
  //
  Ocr    = 0;
  Status = EFI_TIMEOUT;
  for (Retry = 0; Retry < 20; Retry++) {
    SdhciSendCommand (Host, SD_CMD55, 0, SDHCI_CMD_RESP_SHORT, 0, FALSE, NULL, Resp);
    Status = SdhciSendCommand (Host, SD_ACMD41, 0x40FF8000,
                               SDHCI_CMD_RESP_SHORT, 0, FALSE, NULL, Resp);
    if (EFI_ERROR (Status)) {
      gSelfTestStage = 5;
      Print (L"[FAIL] ACMD41: %r\n", Status);
      return Status;
    }
    Ocr = Resp[0];
    if ((Ocr & SD_OCR_BUSY) != 0) {
      break;
    }
    gBS->Stall (20000);
  }
  ProbePrintResponse (L"ACMD41", Resp, 1);
  if ((Ocr & SD_OCR_BUSY) == 0) {
    gSelfTestStage = 5;
    Print (L"[FAIL] ACMD41 20 次都没退出 busy\n");
    return EFI_TIMEOUT;
  }
  Print (L"[ok]   ACMD41 完成, OCR=0x%08x, %s\n", Ocr,
         (Ocr & SD_OCR_HCS) ? L"SDHC/SDXC (块寻址)" : L"SDSC (字节寻址)");

  //
  // CMD2：取 CID。R2，136 bit。
  //
  ZeroMem (Resp, sizeof (Resp));
  Status = SdhciSendCommand (Host, SD_CMD2, 0, SDHCI_CMD_RESP_LONG, 0, FALSE, NULL, Resp);
  if (EFI_ERROR (Status)) {
    gSelfTestStage = 6;
    Print (L"[FAIL] CMD2: %r\n", Status);
    return Status;
  }
  ProbePrintResponse (L"CID", Resp, 4);
  Print (L"       Manufacturer ID = 0x%02x\n", (Resp[0] >> 24) & 0xFF);

  //
  // CMD3：要 RCA。
  //
  Status = SdhciSendCommand (Host, SD_CMD3, 0, SDHCI_CMD_RESP_SHORT, 0, FALSE, NULL, Resp);
  if (EFI_ERROR (Status)) {
    gSelfTestStage = 7;
    Print (L"[FAIL] CMD3: %r\n", Status);
    return Status;
  }
  Rca      = Resp[0] >> 16;
  gSdRca   = Rca;
  Print (L"[ok]   CMD3, RCA = 0x%04x\n", Rca);

  //
  // CMD9：取 CSD，算容量。
  //
  ZeroMem (Csd, sizeof (Csd));
  Status = SdhciSendCommand (Host, SD_CMD9, Rca << 16, SDHCI_CMD_RESP_LONG, 0, FALSE, NULL, Csd);
  if (EFI_ERROR (Status)) {
    gSelfTestStage = 8;
    Print (L"[FAIL] CMD9: %r\n", Status);
    return Status;
  }
  ProbePrintResponse (L"CSD", Csd, 4);
  if (((Csd[0] >> 30) & 0x03) == 1) {
    UINT32 CSize = (Csd[1] >> 8) & 0x3FFFFF;
    gSdLastBlock = (UINT64)(CSize + 1) * 1024 - 1;   // (CSize+1) * 512KB / 512B
    Print (L"       CSD v2.0, C_SIZE=0x%06x, 容量约 %d MB, LastBlock=0x%lx\n",
           CSize, (UINT32)(CSize + 1) / 2, gSdLastBlock);
  } else {
    Print (L"       CSD v1.0（老卡），容量需要按 v1 公式另算\n");
  }

  //
  // CMD7：选中，进 transfer state。
  //
  Status = SdhciSendCommand (Host, SD_CMD7, Rca << 16, SDHCI_CMD_RESP_SHORT_BUSY,
                             0, FALSE, NULL, Resp);
  if (EFI_ERROR (Status)) {
    gSelfTestStage = 9;
    Print (L"[FAIL] CMD7: %r\n", Status);
    return Status;
  }
  Print (L"[ok]   CMD7 选中\n");

  //
  // CMD16：块长 512。
  //
  Status = SdhciSendCommand (Host, SD_CMD16, 512, SDHCI_CMD_RESP_SHORT, 0, FALSE, NULL, Resp);
  if (EFI_ERROR (Status)) {
    gSelfTestStage = 10;
    Print (L"[FAIL] CMD16: %r\n", Status);
    return Status;
  }
  Print (L"[ok]   CMD16 块长 512\n");

  //
  // CMD55 + ACMD51：读 8 字节 SCR。这条专门验证"子块传输"，
  // 和 CMD17 的整块路径不同，缺了它上 FAT 之前就会卡住。
  //
  {
    UINT8 Scr[8];
    ZeroMem (Scr, sizeof (Scr));
    Status = SdhciSendCommand (Host, SD_CMD55, Rca << 16, SDHCI_CMD_RESP_SHORT,
                               0, FALSE, NULL, Resp);
    if (EFI_ERROR (Status)) {
      gSelfTestStage = 11;
      Print (L"[FAIL] CMD55(读 SCR 前): %r\n", Status);
      return Status;
    }
    Status = SdhciSendCommand (Host, 51, 0, SDHCI_CMD_RESP_SHORT,
                               sizeof (Scr), TRUE, Scr, Resp);
    if (EFI_ERROR (Status)) {
      Print (L"[warn] ACMD51 读 SCR 失败: %r（子块传输有问题，但整块可能仍可用）\n", Status);
    } else {
      Print (L"[ok]   ACMD51 读到 SCR: %02x %02x %02x %02x  (SD_SPEC=%d)\n",
             Scr[0], Scr[1], Scr[2], Scr[3], Scr[0] & 0x0F);
    }
  }

  //
  // CMD17：读第 0 块。能读到 MBR 签名就说明数据通路也通了。
  //
  Block = AllocatePool (SDHCI_BLOCK_SIZE_512);
  if (Block == NULL) {
    gSelfTestStage = 12;
    return EFI_OUT_OF_RESOURCES;
  }
  ZeroMem (Block, SDHCI_BLOCK_SIZE_512);
  Status = SdhciSendCommand (Host, SD_CMD17, 0, SDHCI_CMD_RESP_SHORT,
                             SDHCI_BLOCK_SIZE_512, TRUE, Block, Resp);
  if (EFI_ERROR (Status)) {
    gSelfTestStage = 13;
    Print (L"[FAIL] CMD17: %r —— 命令通了但数据没通\n", Status);
    FreePool (Block);
    return Status;
  }

  Print (L"[ok]   CMD17 读到 512 字节\n");
  Print (L"       前 32 字节:");
  for (Index = 0; Index < 32; Index++) {
    Print (L" %02x", Block[Index]);
  }
  Print (L"\n");
  if ((Block[510] == 0x55) && (Block[511] == 0xAA)) {
    Print (L"       MBR 签名 55AA 存在 -> 这是一张带分区表的卡，UEFI 侧可以直接挂 FAT\n");
  } else {
    Print (L"       没有 55AA 签名 -> 卡是空的或用了别的格式（GPT 也会先有 MBR 保护分区，\n");
    Print (L"       若也没有，说明卡没格式化）\n");
  }

  FreePool (Block);

  Print (L"=== 自检通过：控制器 + 命令通道 + 数据通道 全部可用 ===\n\n");
  gSelfTestStage = 0;
  return EFI_SUCCESS;
}
