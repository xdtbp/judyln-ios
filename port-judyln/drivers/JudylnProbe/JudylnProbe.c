/** @file
  JudylnProbe —— 从 U 盘直接运行的探测程序（放在 U 盘根目录改名 judyln-run.efi）。

  为什么要有它：固件里那个 AutoDumpDxe 已经把内存/平台/卷都倒出来了，
  但还有两件事没答案 —— 那块 UFS 磁盘的 GPT 分区到底叫什么名字、
  PCI 上挂了什么。而这两件事只能从固件内部问，Python 在 PC 上是问不到的。

  它同时兼任"免刷机通道"的验证：只要能跑起来并在屏幕上刷成绿色，
  就说明以后任何 EFI 程序都可以只换 U 盘文件、不用再刷 boot.img。

  产物（U 盘根目录，前提是根目录有 judyln.tag）：
    probe.txt   运行标记 + 每个阶段的返回码
    gpt.txt     UFS 磁盘的 GPT 分区表（含分区名）
    pci.txt     PCI 设备列表

  Copyright (c) 2026, judyln port. SPDX-License-Identifier: BSD-2-Clause-Patent
**/

#include <Uefi.h>
#include <Library/UefiBootServicesTableLib.h>
#include <Library/UefiLib.h>
#include <Library/BaseLib.h>
#include <Library/BaseMemoryLib.h>
#include <Library/MemoryAllocationLib.h>
#include <Protocol/SimpleFileSystem.h>
#include <Protocol/GraphicsOutput.h>
#include <Protocol/BlockIo.h>
#include <Protocol/PciIo.h>
#include <IndustryStandard/Pci.h>
#include <Guid/FileInfo.h>

#define TEXT_SIZE  (192U * 1024U)

typedef struct {
  CHAR8    *Buf;
  UINTN     Size;
  UINTN     Pos;
} TEXTBUF;

STATIC EFI_STATUS  mStageStatus;
STATIC UINTN       mStageId;

STATIC
VOID
TbStr (
  IN OUT TEXTBUF     *T,
  IN     CONST CHAR8 *S
  )
{
  if (S == NULL) {
    return;
  }
  while ((*S != '\0') && ((T->Pos + 1) < T->Size)) {
    T->Buf[T->Pos++] = *S++;
  }
  T->Buf[T->Pos] = '\0';
}

STATIC
VOID
TbUcs (
  IN OUT TEXTBUF      *T,
  IN     CONST CHAR16 *S
  )
{
  if (S == NULL) {
    return;
  }
  while ((*S != 0) && ((T->Pos + 1) < T->Size)) {
    T->Buf[T->Pos++] = ((*S >= 0x20) && (*S <= 0x7E)) ? (CHAR8)*S : '?';
    S++;
  }
  T->Buf[T->Pos] = '\0';
}

STATIC
VOID
TbDec (
  IN OUT TEXTBUF *T,
  IN     UINT64   V
  )
{
  CHAR8  Tmp[24];
  UINTN  N;

  N = 0;
  if (V == 0) {
    Tmp[N++] = '0';
  }
  while ((V != 0) && (N < sizeof (Tmp))) {
    Tmp[N++] = (CHAR8)('0' + (V % 10));
    V       /= 10;
  }
  while (N > 0) {
    N--;
    if ((T->Pos + 1) >= T->Size) {
      break;
    }
    T->Buf[T->Pos++] = Tmp[N];
  }
  T->Buf[T->Pos] = '\0';
}

STATIC
VOID
TbHex (
  IN OUT TEXTBUF *T,
  IN     UINT64   V,
  IN     UINTN    Digits
  )
{
  CONST CHAR8  Hex[] = "0123456789abcdef";
  UINTN        Index;

  for (Index = 0; Index < Digits; Index++) {
    if ((T->Pos + 1) >= T->Size) {
      break;
    }
    T->Buf[T->Pos++] = Hex[(V >> ((Digits - 1 - Index) * 4)) & 0xF];
  }
  T->Buf[T->Pos] = '\0';
}

STATIC
VOID
TbGuid (
  IN OUT TEXTBUF *T,
  IN     UINT8   *G
  )
{
  UINTN  Index;

  for (Index = 0; Index < 16; Index++) {
    TbHex (T, G[Index], 2);
    if ((Index == 3) || (Index == 5) || (Index == 7) || (Index == 9)) {
      TbStr (T, "-");
    }
  }
}

STATIC
VOID
FillScreen (
  IN EFI_GRAPHICS_OUTPUT_PROTOCOL *Gop,
  IN UINT8                         R,
  IN UINT8                         G,
  IN UINT8                         B
  )
{
  EFI_GRAPHICS_OUTPUT_BLT_PIXEL  Pixel;

  if ((Gop == NULL) || (Gop->Mode == NULL) || (Gop->Mode->Info == NULL)) {
    return;
  }
  Pixel.Red      = R;
  Pixel.Green    = G;
  Pixel.Blue     = B;
  Pixel.Reserved = 0;
  Gop->Blt (
         Gop,
         &Pixel,
         EfiBltVideoFill,
         0,
         0,
         0,
         0,
         Gop->Mode->Info->HorizontalResolution,
         Gop->Mode->Info->VerticalResolution,
         0
         );
}

STATIC
VOID
Blink (
  IN EFI_GRAPHICS_OUTPUT_PROTOCOL *Gop,
  IN UINTN                         Times
  )
{
  UINTN  Index;

  for (Index = 0; Index < Times; Index++) {
    FillScreen (Gop, 255, 255, 255);
    gBS->Stall (180000);
    FillScreen (Gop, 0, 0, 0);
    gBS->Stall (180000);
  }
}

STATIC
EFI_STATUS
WriteOut (
  IN EFI_FILE_PROTOCOL *Root,
  IN CHAR16            *Name,
  IN TEXTBUF           *T
  )
{
  EFI_STATUS         Status;
  EFI_FILE_PROTOCOL *File;
  UINTN              Size;

  File   = NULL;
  Status = Root->Open (Root, &File, Name, EFI_FILE_MODE_READ | EFI_FILE_MODE_WRITE, 0);
  if (!EFI_ERROR (Status) && (File != NULL)) {
    File->Delete (File);
  }

  File   = NULL;
  Status = Root->Open (
                   Root,
                   &File,
                   Name,
                   EFI_FILE_MODE_CREATE | EFI_FILE_MODE_WRITE | EFI_FILE_MODE_READ,
                   0
                   );
  if (EFI_ERROR (Status) || (File == NULL)) {
    return Status;
  }

  Size   = T->Pos;
  Status = File->Write (File, &Size, T->Buf);
  File->Flush (File);
  File->Close (File);
  return Status;
}

STATIC
EFI_STATUS
FindTaggedRoot (
  OUT EFI_FILE_PROTOCOL **Root
  )
{
  EFI_STATUS                       Status;
  EFI_HANDLE                      *Handles;
  UINTN                            Count;
  UINTN                            Index;
  EFI_SIMPLE_FILE_SYSTEM_PROTOCOL *Fs;
  EFI_FILE_PROTOCOL               *Vol;
  EFI_FILE_PROTOCOL               *Tag;

  *Root   = NULL;
  Handles = NULL;
  Count   = 0;

  Status = gBS->LocateHandleBuffer (ByProtocol, &gEfiSimpleFileSystemProtocolGuid, NULL, &Count, &Handles);
  if (EFI_ERROR (Status) || (Handles == NULL)) {
    return EFI_NOT_FOUND;
  }

  for (Index = 0; Index < Count; Index++) {
    Fs = NULL;
    if (EFI_ERROR (gBS->HandleProtocol (Handles[Index], &gEfiSimpleFileSystemProtocolGuid, (VOID **)&Fs)) || (Fs == NULL)) {
      continue;
    }
    Vol = NULL;
    if (EFI_ERROR (Fs->OpenVolume (Fs, &Vol)) || (Vol == NULL)) {
      continue;
    }
    Tag = NULL;
    if (!EFI_ERROR (Vol->Open (Vol, &Tag, L"judyln.tag", EFI_FILE_MODE_READ, 0)) && (Tag != NULL)) {
      Tag->Close (Tag);
      *Root = Vol;
      FreePool (Handles);
      return EFI_SUCCESS;
    }
    Vol->Close (Vol);
  }

  FreePool (Handles);
  return EFI_NOT_FOUND;
}

/**
  读一块磁盘的 GPT 分区表。只对"整盘"句柄有意义（分区句柄的 LBA1 不是 GPT 头）。
**/
STATIC
VOID
DumpOneDiskGpt (
  IN OUT TEXTBUF       *T,
  IN     EFI_BLOCK_IO  *Bio
  )
{
  EFI_STATUS  Status;
  UINT8      *Hdr;
  UINT8      *Entries;
  UINT64      EntryLba;
  UINT32      EntryCount;
  UINT32      EntrySize;
  UINTN       Total;
  UINTN       Index;
  UINT8      *E;
  UINTN       BlockSize;

  if (Bio->Media == NULL) {
    return;
  }
  BlockSize = Bio->Media->BlockSize;
  if ((BlockSize < 512) || (BlockSize > 65536)) {
    return;
  }

  Hdr = AllocatePool (BlockSize);
  if (Hdr == NULL) {
    return;
  }
  ZeroMem (Hdr, BlockSize);
  //
  // 注意：读的字节数必须是块大小的整数倍。UFS 的块是 4096，
  // 上一版写死 512 直接被驱动拒掉，所以一条都没读出来。
  //
  Status = Bio->ReadBlocks (Bio, Bio->Media->MediaId, 1, BlockSize, Hdr);
  if (EFI_ERROR (Status) || (CompareMem (Hdr, "EFI PART", 8) != 0)) {
    FreePool (Hdr);
    return;
  }

  TbStr (T, "  disk: last LBA ");
  TbDec (T, Bio->Media->LastBlock);
  TbStr (T, "  block ");
  TbDec (T, BlockSize);
  TbStr (T, "  present=");
  TbDec (T, Bio->Media->MediaPresent ? 1 : 0);
  TbStr (T, "  removable=");
  TbDec (T, Bio->Media->RemovableMedia ? 1 : 0);
  TbStr (T, "\r\n");

  EntryLba   = *(UINT64 *)(Hdr + 72);
  EntryCount = *(UINT32 *)(Hdr + 80);
  EntrySize  = *(UINT32 *)(Hdr + 84);

  TbStr (T, "  gpt: entries at LBA ");
  TbDec (T, EntryLba);
  TbStr (T, ", count ");
  TbDec (T, EntryCount);
  TbStr (T, ", size ");
  TbDec (T, EntrySize);
  TbStr (T, "\r\n");

  if ((EntryCount == 0) || (EntryCount > 512) || (EntrySize < 128) || (EntrySize > 1024)) {
    TbStr (T, "  gpt: implausible header, skip\r\n");
    FreePool (Hdr);
    return;
  }

  Total = EntryCount * EntrySize;
  Total = (Total + BlockSize - 1) / BlockSize * BlockSize;

  Entries = AllocatePool (Total);
  if (Entries == NULL) {
    FreePool (Hdr);
    return;
  }
  ZeroMem (Entries, Total);
  Status = Bio->ReadBlocks (Bio, Bio->Media->MediaId, EntryLba, Total, Entries);
  if (EFI_ERROR (Status)) {
    TbStr (T, "  gpt: read entries FAILED\r\n");
    FreePool (Entries);
    FreePool (Hdr);
    return;
  }
  FreePool (Hdr);

  for (Index = 0; Index < EntryCount; Index++) {
    E = Entries + Index * EntrySize;
    //
    // 类型 GUID 全 0 = 空条目
    //
    {
      UINTN  Z;
      UINTN  NonZero;

      NonZero = 0;
      for (Z = 0; Z < 16; Z++) {
        if (E[Z] != 0) {
          NonZero++;
        }
      }
      if (NonZero == 0) {
        continue;
      }
    }

    TbStr (T, "  #");
    TbDec (T, Index + 1);
    TbStr (T, "  LBA ");
    TbDec (T, *(UINT64 *)(E + 32));
    TbStr (T, " + ");
    TbDec (T, *(UINT64 *)(E + 40) - *(UINT64 *)(E + 32) + 1);
    TbStr (T, "  ");
    TbUcs (T, (CHAR16 *)(E + 56));
    TbStr (T, "  type ");
    TbGuid (T, E);
    TbStr (T, "\r\n");
  }

  FreePool (Entries);
}

STATIC
EFI_STATUS
DumpGpt (
  IN EFI_FILE_PROTOCOL *Root
  )
{
  EFI_STATUS    Status;
  EFI_HANDLE   *Handles;
  UINTN         Count;
  UINTN         Index;
  EFI_BLOCK_IO *Bio;
  TEXTBUF       G;
  TEXTBUF       B;
  UINTN         WholeDisks;
  UINTN         GptDisks;
  UINTN         Before;

  Handles = NULL;
  Count   = 0;

  G.Buf  = AllocatePool (TEXT_SIZE);
  G.Size = TEXT_SIZE;
  G.Pos  = 0;
  B.Buf  = AllocatePool (TEXT_SIZE);
  B.Size = TEXT_SIZE;
  B.Pos  = 0;
  if ((G.Buf == NULL) || (B.Buf == NULL)) {
    if (G.Buf != NULL) {
      FreePool (G.Buf);
    }
    if (B.Buf != NULL) {
      FreePool (B.Buf);
    }
    return EFI_OUT_OF_RESOURCES;
  }
  G.Buf[0] = '\0';
  B.Buf[0] = '\0';

  TbStr (&G, "GPT scan v2\r\n\r\n");
  TbStr (&B, "BlockIo handles v2\r\n\r\n");

  Status = gBS->LocateHandleBuffer (ByProtocol, &gEfiBlockIoProtocolGuid, NULL, &Count, &Handles);
  if (EFI_ERROR (Status) || (Handles == NULL)) {
    TbStr (&G, "no BlockIo handles\r\n");
    WriteOut (Root, L"gpt.txt", &G);
    FreePool (G.Buf);
    FreePool (B.Buf);
    return EFI_NOT_FOUND;
  }

  TbStr (&B, "count = ");
  TbDec (&B, Count);
  TbStr (&B, "\r\n\r\n");
  TbStr (&G, "BlockIo handles = ");
  TbDec (&G, Count);
  TbStr (&G, "\r\n\r\n");

  WholeDisks = 0;
  GptDisks   = 0;

  for (Index = 0; Index < Count; Index++) {
    Bio = NULL;
    if (EFI_ERROR (gBS->HandleProtocol (Handles[Index], &gEfiBlockIoProtocolGuid, (VOID **)&Bio)) || (Bio == NULL)) {
      continue;
    }
    if (Bio->Media == NULL) {
      continue;
    }

    TbStr (&B, "#");
    TbDec (&B, Index);
    TbStr (&B, "  logical=");
    TbDec (&B, Bio->Media->LogicalPartition ? 1 : 0);
    TbStr (&B, "  lastLba=");
    TbDec (&B, Bio->Media->LastBlock);
    TbStr (&B, "  block=");
    TbDec (&B, Bio->Media->BlockSize);
    TbStr (&B, "  present=");
    TbDec (&B, Bio->Media->MediaPresent ? 1 : 0);
    if (!Bio->Media->LogicalPartition) {
      WholeDisks++;
      TbStr (&B, "  <WHOLE DISK>");
    }
    TbStr (&B, "\r\n");

    Before = G.Pos;
    DumpOneDiskGpt (&G, Bio);
    if (G.Pos != Before) {
      GptDisks++;
      TbStr (&B, "    -> GPT header OK\r\n");
    }
  }

  TbStr (&G, "whole disks = ");
  TbDec (&G, WholeDisks);
  TbStr (&G, ", gpt headers found = ");
  TbDec (&G, GptDisks);
  TbStr (&G, "\r\n");
  TbStr (&B, "\r\nwhole disks = ");
  TbDec (&B, WholeDisks);
  TbStr (&B, ", gpt headers found = ");
  TbDec (&B, GptDisks);
  TbStr (&B, "\r\n");

  Status = WriteOut (Root, L"gpt.txt", &G);
  WriteOut (Root, L"block.txt", &B);

  FreePool (Handles);
  FreePool (G.Buf);
  FreePool (B.Buf);
  return Status;
}

STATIC
VOID
DumpPci (
  IN OUT TEXTBUF *T
  )
{
  EFI_STATUS    Status;
  EFI_HANDLE   *Handles;
  UINTN         Count;
  UINTN         Index;
  EFI_PCI_IO_PROTOCOL  *PciIo;
  PCI_TYPE00            Pci;
  UINTN                 Seg;
  UINTN                 Bus;
  UINTN                 Dev;
  UINTN                 Func;

  Handles = NULL;
  Count   = 0;
  TbStr (T, "PCI devices\r\n\r\n");

  Status = gBS->LocateHandleBuffer (ByProtocol, &gEfiPciIoProtocolGuid, NULL, &Count, &Handles);
  if (EFI_ERROR (Status) || (Handles == NULL)) {
    TbStr (T, "no PciIo handles\r\n");
    return;
  }

  TbStr (T, "PciIo handles = ");
  TbDec (T, Count);
  TbStr (T, "\r\n\r\n");

  for (Index = 0; Index < Count; Index++) {
    PciIo = NULL;
    if (EFI_ERROR (gBS->HandleProtocol (Handles[Index], &gEfiPciIoProtocolGuid, (VOID **)&PciIo)) || (PciIo == NULL)) {
      continue;
    }
    ZeroMem (&Pci, sizeof (Pci));
    if (EFI_ERROR (PciIo->Pci.Read (PciIo, EfiPciIoWidthUint32, 0, sizeof (Pci) / 4, &Pci))) {
      continue;
    }

    Seg = 0;
    Bus = 0;
    Dev = 0;
    Func = 0;
    PciIo->GetLocation (PciIo, &Seg, &Bus, &Dev, &Func);

    TbStr (T, "  ");
    TbHex (T, Bus, 2);
    TbStr (T, ":");
    TbHex (T, Dev, 2);
    TbStr (T, ".");
    TbHex (T, Func, 2);
    TbStr (T, "  vend ");
    TbHex (T, Pci.Hdr.VendorId, 4);
    TbStr (T, " dev ");
    TbHex (T, Pci.Hdr.DeviceId, 4);
    TbStr (T, "  class ");
    TbHex (T, Pci.Hdr.ClassCode[2], 2);
    TbStr (T, ":");
    TbHex (T, Pci.Hdr.ClassCode[1], 2);
    TbStr (T, ":");
    TbHex (T, Pci.Hdr.ClassCode[0], 2);

    if ((Pci.Hdr.ClassCode[2] == 0x02) && (Pci.Hdr.ClassCode[1] == 0x80)) {
      TbStr (T, "  (other bridge)");
    } else if ((Pci.Hdr.ClassCode[2] == 0x06)) {
      TbStr (T, "  (bridge)");
    } else if ((Pci.Hdr.ClassCode[2] == 0x0C) && (Pci.Hdr.ClassCode[1] == 0x03)) {
      TbStr (T, "  (USB controller)");
    } else if ((Pci.Hdr.ClassCode[2] == 0x08) && (Pci.Hdr.ClassCode[1] == 0x06)) {
      TbStr (T, "  (SD host controller?)");
    }
    TbStr (T, "\r\n");
  }

  FreePool (Handles);
}

EFI_STATUS
EFIAPI
JudylnProbeEntry (
  IN EFI_HANDLE        ImageHandle,
  IN EFI_SYSTEM_TABLE  *SystemTable
  )
{
  EFI_STATUS                       Status;
  EFI_GRAPHICS_OUTPUT_PROTOCOL    *Gop;
  EFI_FILE_PROTOCOL               *Root;
  TEXTBUF                          T;

  mStageStatus = EFI_SUCCESS;
  mStageId     = 0;

  Gop = NULL;
  gBS->LocateProtocol (&gEfiGraphicsOutputProtocolGuid, NULL, (VOID **)&Gop);
  FillScreen (Gop, 0, 0, 0);

  //
  // 1) 找带 judyln.tag 的卷
  //
  Status = FindTaggedRoot (&Root);
  if (EFI_ERROR (Status)) {
    //
    // 找不到卷：闪 1 下白，然后红灯常亮
    //
    Blink (Gop, 1);
    FillScreen (Gop, 255, 0, 0);
    return Status;
  }
  mStageId++;

  T.Buf  = AllocatePool (TEXT_SIZE);
  T.Size = TEXT_SIZE;
  T.Pos  = 0;
  if (T.Buf == NULL) {
    Root->Close (Root);
    Blink (Gop, 2);
    FillScreen (Gop, 255, 0, 0);
    return EFI_OUT_OF_RESOURCES;
  }
  T.Buf[0] = '\0';

  TbStr (&T, "JUDYLN PROBE RAN\r\n");
  TbStr (&T, "从 U 盘直接运行的 EFI 程序，没有刷机。\r\n");
  TbStr (&T, "banner: judyln-probe v2\r\n\r\n");

  if (Gop != NULL && Gop->Mode != NULL && Gop->Mode->Info != NULL) {
    TbStr (&T, "GOP ");
    TbDec (&T, Gop->Mode->Info->HorizontalResolution);
    TbStr (&T, "x");
    TbDec (&T, Gop->Mode->Info->VerticalResolution);
    TbStr (&T, " fb=");
    TbHex (&T, Gop->Mode->FrameBufferBase, 16);
    TbStr (&T, "\r\n\r\n");
  }

  //
  // 2) GPT（内部自己写 gpt.txt 和 block.txt）
  //
  Status = DumpGpt (Root);
  if (EFI_ERROR (Status)) {
    mStageStatus = Status;
  }
  mStageId++;

  //
  // 3) PCI（复用同一个缓冲区，先清空）
  //
  T.Pos     = 0;
  T.Buf[0]  = '\0';
  DumpPci (&T);
  Status = WriteOut (Root, L"pci.txt", &T);
  if (EFI_ERROR (Status)) {
    mStageStatus = Status;
  }
  mStageId++;

  //
  // 4) 运行标记
  //
  T.Pos    = 0;
  T.Buf[0] = '\0';
  TbStr (&T, "JUDYLN PROBE RAN\r\n\r\n");
  TbStr (&T, "stages completed = ");
  TbDec (&T, mStageId);
  TbStr (&T, "  (1=找到U盘 2=gpt.txt 3=pci.txt)\r\n");
  TbStr (&T, "last write status = ");
  TbDec (&T, (UINT64)(UINTN)mStageStatus);
  TbStr (&T, "\r\n");
  WriteOut (Root, L"probe.txt", &T);

  FreePool (T.Buf);
  Root->Close (Root);

  //
  // 屏幕结论：绿 = 全部成功；否则闪 N 下白再红屏。
  //
  if (EFI_ERROR (mStageStatus)) {
    Blink (Gop, 3);
    FillScreen (Gop, 255, 0, 0);
    gBS->Stall (10000000);
    return mStageStatus;
  }

  Blink (Gop, 2);
  FillScreen (Gop, 0, 200, 0);
  //
  // 绿屏停 10 秒再返回：返回后固件会继续启动并重画屏幕，
  // 留一段时间让"跑成功了"这个事实看得见。
  //
  gBS->Stall (10000000);
  return EFI_SUCCESS;
}
