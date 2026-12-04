/** @file
  judyln 开机自动诊断落盘（零交互）。

  背景：G7 的实体按键在这个固件里没映射（Renegade 矩阵 Buttons=N），
  Shell 进不去、也打不了字；但 USB OTG 是通的。所以这里做成 DXE 驱动，
  在 ReadyToBoot 时自动把关键信息写到带 judyln.tag 的 U 盘根目录。

  产物（U 盘根目录）：
    test.txt     固定内容自检（这个都空 = 写入通道本身有问题）
    status.txt   每一步的返回码 / 字节数（定位用）
    memmap.txt   内存映射（XNU 适配的地基，最重要）

  Copyright (c) 2026, judyln port. SPDX-License-Identifier: BSD-2-Clause-Patent
**/

#include <Uefi.h>
#include <Library/UefiBootServicesTableLib.h>
#include <Library/UefiLib.h>
#include <Library/BaseLib.h>
#include <Library/BaseMemoryLib.h>
#include <Library/MemoryAllocationLib.h>
#include <Library/PrintLib.h>
#include <Protocol/SimpleFileSystem.h>
#include <Protocol/GraphicsOutput.h>
#include <Guid/EventGroup.h>
#include <Guid/FileInfo.h>
#include <Guid/FileSystemInfo.h>
#include <Library/DevicePathLib.h>

//
// 必须小于 PcdMaximumAsciiStringLength（MdePkg 默认 1000000）。
// BasePrintLib 里有 SAFE_PRINT_CONSTRAINT_CHECK(BufferSize <= ASCII_RSIZE_MAX)，
// 一旦传入的 BufferSize 超过这个上限，AsciiSPrint 直接返回 0 且一个字节都不写。
// 上一版这里写了 1MB(=1048576 > 1000000)，于是所有 AsciiSPrint 全部静默失效，
// 只剩手写的 AppendHex64 生效 —— 这就是 memmap.txt 变成一整行无分隔符十六进制的原因。
//
#define DUMP_TEXT_SIZE   (256U * 1024U)
#define PLAT_TEXT_SIZE   (64U * 1024U)
#define STATUS_TEXT_SIZE (8U * 1024U)

STATIC EFI_EVENT  mReadyToBootEvent;
STATIC EFI_HANDLE mTaggedHandle = NULL;
STATIC EFI_HANDLE mImageHandle  = NULL;
STATIC CHAR8      mStatus[STATUS_TEXT_SIZE];
STATIC UINTN      mStatusPos;

STATIC CONST CHAR8  mTestText[] =
  "AUTODUMP-OK\r\n"
  "If you can read this line, the U disk write path works.\r\n";

STATIC
VOID
Log (
  IN CONST CHAR8  *Format,
  ...
  )
{
  VA_LIST  Marker;
  UINTN    Left;

  if (mStatusPos >= (STATUS_TEXT_SIZE - 256)) {
    return;
  }
  Left = STATUS_TEXT_SIZE - mStatusPos;

  VA_START (Marker, Format);
  mStatusPos += AsciiVSPrint (mStatus + mStatusPos, Left, Format, Marker);
  VA_END (Marker);
}

/**
  在所有的 SimpleFileSystem 里找带 judyln.tag 的那个卷。
**/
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
  EFI_FILE_PROTOCOL               *VolRoot;
  EFI_FILE_PROTOCOL               *Tag;

  *Root   = NULL;
  Handles = NULL;
  Count   = 0;

  Status = gBS->LocateHandleBuffer (
                  ByProtocol,
                  &gEfiSimpleFileSystemProtocolGuid,
                  NULL,
                  &Count,
                  &Handles
                  );
  if (EFI_ERROR (Status) || (Handles == NULL)) {
    Log ("LocateHandleBuffer(SimpleFS) = %r\r\n", Status);
    return EFI_NOT_FOUND;
  }

  Log ("SimpleFS handles = %d\r\n", (UINT32)Count);

  for (Index = 0; Index < Count; Index++) {
    Fs = NULL;
    Status = gBS->HandleProtocol (
                    Handles[Index],
                    &gEfiSimpleFileSystemProtocolGuid,
                    (VOID **)&Fs
                    );
    if (EFI_ERROR (Status) || (Fs == NULL)) {
      continue;
    }

    VolRoot = NULL;
    Status  = Fs->OpenVolume (Fs, &VolRoot);
    if (EFI_ERROR (Status) || (VolRoot == NULL)) {
      Log ("  [%d] OpenVolume = %r\r\n", (UINT32)Index, Status);
      continue;
    }

    Tag    = NULL;
    Status = VolRoot->Open (VolRoot, &Tag, L"judyln.tag", EFI_FILE_MODE_READ, 0);
    if (!EFI_ERROR (Status)) {
      Tag->Close (Tag);
      Log ("  [%d] judyln.tag FOUND\r\n", (UINT32)Index);
      *Root         = VolRoot;
      mTaggedHandle = Handles[Index];
      FreePool (Handles);
      return EFI_SUCCESS;
    }

    Log ("  [%d] no tag (%r)\r\n", (UINT32)Index, Status);
    VolRoot->Close (VolRoot);
  }

  FreePool (Handles);
  return EFI_NOT_FOUND;
}

/**
  写文件：先删旧的，再新建，写完 Flush，再关，最后重新打开核对大小。
  每一步都记进 mStatus，便于定位"文件建出来但 0 字节"这类问题。
**/
STATIC
EFI_STATUS
WriteTextFile (
  IN EFI_FILE_PROTOCOL *Root,
  IN CHAR16            *Name,
  IN CHAR8             *Data,
  IN UINTN              Len
  )
{
  EFI_STATUS         Status;
  EFI_FILE_PROTOCOL *File;
  EFI_FILE_PROTOCOL *Check;
  EFI_FILE_INFO     *Info;
  UINTN              Size;
  UINTN              InfoSize;
  UINT8              InfoBuf[512];
  UINTN              Written;

  Written = 0;

  //
  // 1) 先删掉旧文件（存在才删），避免旧的大小/内容干扰
  //
  File   = NULL;
  Status = Root->Open (Root, &File, Name, EFI_FILE_MODE_READ | EFI_FILE_MODE_WRITE, 0);
  if (!EFI_ERROR (Status) && (File != NULL)) {
    File->Delete (File);          // Delete 会同时关闭句柄
  }

  //
  // 2) 新建
  //
  File   = NULL;
  Status = Root->Open (
                   Root,
                   &File,
                   Name,
                   EFI_FILE_MODE_CREATE | EFI_FILE_MODE_WRITE | EFI_FILE_MODE_READ,
                   0
                   );
  Log ("%S: open=%r", Name, Status);
  if (EFI_ERROR (Status) || (File == NULL)) {
    Log ("\r\n");
    return Status;
  }

  //
  // 3) 写
  //
  Size   = Len;
  Status = File->Write (File, &Size, Data);
  Written = Size;
  Log (" write=%r %d/%d", Status, (UINT32)Written, (UINT32)Len);

  //
  // 4) Flush（有些 FAT 实现不显式 flush 就只更新目录项、数据不落盘）
  //
  if (!EFI_ERROR (Status)) {
    EFI_STATUS FlushStatus = File->Flush (File);
    Log (" flush=%r", FlushStatus);
  }

  //
  // 5) 关闭
  //
  {
    EFI_STATUS CloseStatus = File->Close (File);
    Log (" close=%r", CloseStatus);
  }

  //
  // 6) 重新打开核对大小（这个数字最说明问题）
  //
  Check  = NULL;
  Status = Root->Open (Root, &Check, Name, EFI_FILE_MODE_READ, 0);
  if (!EFI_ERROR (Status) && (Check != NULL)) {
    InfoSize = sizeof (InfoBuf);
    Info     = (EFI_FILE_INFO *)InfoBuf;
    if (!EFI_ERROR (Check->GetInfo (Check, &gEfiFileInfoGuid, &InfoSize, Info))) {
      Log (" size=%d", (UINT32)Info->FileSize);
    } else {
      Log (" GetInfo FAIL");
    }
    Check->Close (Check);
  } else {
    Log (" reopen=%r", Status);
  }

  Log ("\r\n");
  return EFI_SUCCESS;
}

/**
  把内存映射写成 memmap.txt（地址用十进制 + 手工十六进制，不依赖格式化细节）。
**/
STATIC
VOID
AppendHex64 (
  IN CHAR8   *Buf,
  IN UINTN    BufSize,
  IN UINTN   *Pos,
  IN UINT64   Value,
  IN UINTN    Digits
  )
{
  CONST CHAR8  Hex[] = "0123456789abcdef";
  UINTN        Index;

  if ((*Pos + Digits + 1) >= BufSize) {
    return;
  }
  for (Index = 0; Index < Digits; Index++) {
    Buf[*Pos + Index] = Hex[(Value >> ((Digits - 1 - Index) * 4)) & 0xF];
  }
  *Pos += Digits;
  Buf[*Pos] = '\0';
}

//
// 下面四个是手写的追加函数。
// 为什么不用 AsciiSPrint 的 %s / %S：实测这两个转换会破坏缓冲区
// （输出被"隔一个取一个"，整段文本乱掉），而 %d / %x / %g 都正常。
// 字符串一律走这里，数字也走这里，彻底绕开 PrintLib 的字符串路径。
//
STATIC
VOID
AppStr (
  IN CHAR8        *Buf,
  IN UINTN         BufSize,
  IN UINTN        *Pos,
  IN CONST CHAR8  *S
  )
{
  if (S == NULL) {
    return;
  }
  while ((*S != '\0') && ((*Pos + 1) < BufSize)) {
    Buf[*Pos] = *S;
    (*Pos)++;
    S++;
  }
  Buf[*Pos] = '\0';
}

STATIC
VOID
AppUcs (
  IN CHAR8         *Buf,
  IN UINTN          BufSize,
  IN UINTN         *Pos,
  IN CONST CHAR16  *S
  )
{
  if (S == NULL) {
    return;
  }
  while ((*S != 0) && ((*Pos + 1) < BufSize)) {
    if ((*S >= 0x20) && (*S <= 0x7E)) {
      Buf[*Pos] = (CHAR8)*S;
    } else {
      Buf[*Pos] = '?';
    }
    (*Pos)++;
    S++;
  }
  Buf[*Pos] = '\0';
}

STATIC
VOID
AppDec (
  IN CHAR8   *Buf,
  IN UINTN    BufSize,
  IN UINTN   *Pos,
  IN UINT64   Value
  )
{
  CHAR8  Tmp[24];
  UINTN  N;

  N = 0;
  if (Value == 0) {
    Tmp[N++] = '0';
  }
  while ((Value != 0) && (N < sizeof (Tmp))) {
    Tmp[N++] = (CHAR8)('0' + (Value % 10));
    Value   /= 10;
  }
  while ((N > 0) && ((*Pos + 1) < BufSize)) {
    N--;
    Buf[*Pos] = Tmp[N];
    (*Pos)++;
  }
  Buf[*Pos] = '\0';
}

/**
  把一个文件从源卷整块复制到 U 盘（用于把 LOGFS 里的 cfg、分区里的 verinfo 带出来）。
**/
STATIC
VOID
CopyFileToOut (
  IN EFI_FILE_PROTOCOL *VolRoot,
  IN CHAR16            *Name,
  IN EFI_FILE_PROTOCOL *Out,
  IN CHAR16            *OutName
  )
{
  EFI_STATUS         Status;
  EFI_FILE_PROTOCOL *Src;
  UINT8             *Buf;
  UINTN              Size;

  Src = NULL;
  if (EFI_ERROR (VolRoot->Open (VolRoot, &Src, Name, EFI_FILE_MODE_READ, 0)) || (Src == NULL)) {
    return;
  }

  Buf = AllocatePool (64 * 1024);
  if (Buf == NULL) {
    Src->Close (Src);
    return;
  }

  Size   = 64 * 1024;
  Status = Src->Read (Src, &Size, Buf);
  Src->Close (Src);
  if (!EFI_ERROR (Status) && (Size > 0)) {
    WriteTextFile (Out, OutName, (CHAR8 *)Buf, Size);
  }
  FreePool (Buf);
}

STATIC
VOID
DumpMemoryMap (
  IN EFI_FILE_PROTOCOL *Root
  )
{
  EFI_STATUS             Status;
  UINTN                  MapSize;
  UINTN                  MapKey;
  UINTN                  DescSize;
  UINT32                 DescVer;
  EFI_MEMORY_DESCRIPTOR *Map;
  CHAR8                 *Text;
  UINTN                  Pos;
  UINTN                  Index;
  UINTN                  Count;
  EFI_MEMORY_DESCRIPTOR *Desc;
  UINT64                 Pages;

  MapSize  = 0;
  Map      = NULL;
  DescSize = 0;

  Status = gBS->GetMemoryMap (&MapSize, NULL, &MapKey, &DescSize, &DescVer);
  Log ("GetMemoryMap probe=%r size=%d descsize=%d\r\n",
       Status, (UINT32)MapSize, (UINT32)DescSize);

  if (DescSize == 0) {
    DescSize = sizeof (EFI_MEMORY_DESCRIPTOR);
  }
  MapSize += DescSize * 64;

  Map = AllocatePool (MapSize);
  if (Map == NULL) {
    Log ("alloc map FAIL\r\n");
    return;
  }

  Status = gBS->GetMemoryMap (&MapSize, Map, &MapKey, &DescSize, &DescVer);
  if (EFI_ERROR (Status)) {
    Log ("GetMemoryMap retry, bigger buffer\r\n");
    FreePool (Map);
    MapSize += DescSize * 256;
    Map      = AllocatePool (MapSize);
    if (Map == NULL) {
      return;
    }
    Status = gBS->GetMemoryMap (&MapSize, Map, &MapKey, &DescSize, &DescVer);
    if (EFI_ERROR (Status)) {
      Log ("GetMemoryMap FAIL %r\r\n", Status);
      FreePool (Map);
      return;
    }
  }

  Text = AllocatePool (DUMP_TEXT_SIZE);
  if (Text == NULL) {
    FreePool (Map);
    return;
  }

  Pos = 0;
  Pos += AsciiSPrint (
           Text + Pos,
           DUMP_TEXT_SIZE - Pos,
           "Type       Start             End               #Pages            Attributes\r\n"
           "=========  ================  ================  ================  ================\r\n"
           );

  Count = MapSize / DescSize;
  for (Index = 0; Index < Count && Pos < (DUMP_TEXT_SIZE - 512); Index++) {
    Desc  = (EFI_MEMORY_DESCRIPTOR *)((UINT8 *)Map + Index * DescSize);
    Pages = Desc->NumberOfPages;

    Pos += AsciiSPrint (Text + Pos, DUMP_TEXT_SIZE - Pos, "%9d  0x", (UINT32)Desc->Type);
    AppendHex64 (Text, DUMP_TEXT_SIZE, &Pos, Desc->PhysicalStart, 16);
    Pos += AsciiSPrint (Text + Pos, DUMP_TEXT_SIZE - Pos, "  0x");
    AppendHex64 (Text, DUMP_TEXT_SIZE, &Pos, Desc->PhysicalStart + (Pages << 12) - 1, 16);
    Pos += AsciiSPrint (Text + Pos, DUMP_TEXT_SIZE - Pos, "  0x");
    AppendHex64 (Text, DUMP_TEXT_SIZE, &Pos, Pages, 16);
    Pos += AsciiSPrint (Text + Pos, DUMP_TEXT_SIZE - Pos, "  0x");
    AppendHex64 (Text, DUMP_TEXT_SIZE, &Pos, Desc->Attribute, 16);
    Pos += AsciiSPrint (Text + Pos, DUMP_TEXT_SIZE - Pos, "\r\n");
  }

  Pos += AsciiSPrint (
           Text + Pos,
           DUMP_TEXT_SIZE - Pos,
           "# descriptors = %d, desc size = %d, version = %d, map key = 0x%x\r\n",
           (UINT32)Count,
           (UINT32)DescSize,
           DescVer,
           (UINT32)MapKey
           );

  Log ("memmap text len=%d, descs=%d\r\n", (UINT32)Pos, (UINT32)Count);
  WriteTextFile (Root, L"memmap.txt", Text, Pos);

  FreePool (Text);
  FreePool (Map);
}

/**
  平台快照：UEFI 配置表（能看出有没有设备树 / ACPI）、GOP 帧缓冲、内存汇总。
  这些是往 XNU 走的时候马上要用到的东西（framebuffer 基址、DT 地址、内存总量）。
**/
STATIC
VOID
DumpPlatform (
  IN EFI_FILE_PROTOCOL *Root
  )
{
  EFI_STATUS                            Status;
  CHAR8                                *Text;
  UINTN                                 Pos;
  UINTN                                 Index;
  UINTN                                 Limit;
  EFI_GRAPHICS_OUTPUT_PROTOCOL         *Gop;
  EFI_GRAPHICS_OUTPUT_MODE_INFORMATION *Info;
  EFI_MEMORY_DESCRIPTOR                *Map;
  UINTN                                 MapSize;
  UINTN                                 MapKey;
  UINTN                                 DescSize;
  UINT32                                DescVer;
  UINT64                                TotalPages;

  Text = AllocatePool (PLAT_TEXT_SIZE);
  if (Text == NULL) {
    return;
  }

  Pos   = 0;
  Limit = PLAT_TEXT_SIZE - 512;

#define AP(...)  do { if (Pos < Limit) { Pos += AsciiSPrint (Text + Pos, PLAT_TEXT_SIZE - Pos, __VA_ARGS__); } } while (0)

  AP ("judyln platform snapshot\r\n");
  AP ("UEFI revision   : 0x%08x\r\n", (UINT32)gST->Hdr.Revision);
  AP ("config tables   : %d\r\n", (UINT32)gST->NumberOfTableEntries);

  for (Index = 0; Index < gST->NumberOfTableEntries; Index++) {
    AP (
      "  [%2d] %g  ptr=0x%016lx\r\n",
      (UINT32)Index,
      &gST->ConfigurationTable[Index].VendorGuid,
      (UINT64)(UINTN)gST->ConfigurationTable[Index].VendorTable
      );
  }

  //
  // 帧缓冲：XNU 的 display 驱动要直接拿这个地址
  //
  Gop = NULL;
  Status = gBS->LocateProtocol (&gEfiGraphicsOutputProtocolGuid, NULL, (VOID **)&Gop);
  if (!EFI_ERROR (Status) && (Gop != NULL) && (Gop->Mode != NULL) && (Gop->Mode->Info != NULL)) {
    Info = Gop->Mode->Info;
    AP ("\r\nGOP mode        : %d / max %d\r\n", (UINT32)Gop->Mode->Mode, (UINT32)Gop->Mode->MaxMode);
    AP (
      "  resolution    : %d x %d, stride %d, pixel fmt %d\r\n",
      Info->HorizontalResolution,
      Info->VerticalResolution,
      Info->PixelsPerScanLine,
      (UINT32)Info->PixelFormat
      );
    AP ("  framebuffer   : base=0x%016lx size=0x%lx\r\n", (UINT64)Gop->Mode->FrameBufferBase, (UINT64)Gop->Mode->FrameBufferSize);
  } else {
    AP ("\r\nGOP             : unavailable (%r)\r\n", Status);
  }

  //
  // 内存汇总：把所有页数加起来，对照 4GB DRAM 窗口看缺口
  //
  MapSize = 0;
  Status  = gBS->GetMemoryMap (&MapSize, NULL, &MapKey, &DescSize, &DescVer);
  if (Status == EFI_BUFFER_TOO_SMALL) {
    MapSize += DescSize * 32;
    Map     = AllocatePool (MapSize);
    if (Map != NULL) {
      Status = gBS->GetMemoryMap (&MapSize, Map, &MapKey, &DescSize, &DescVer);
      if (!EFI_ERROR (Status)) {
        TotalPages = 0;
        Limit      = MapSize / DescSize;
        for (Index = 0; Index < Limit; Index++) {
          TotalPages += ((EFI_MEMORY_DESCRIPTOR *)((UINT8 *)Map + Index * DescSize))->NumberOfPages;
        }
        AP ("\r\nmemory          : %d descriptors, %d MB mapped\r\n", (UINT32)Limit, (UINT32)(TotalPages * 4 / 1024));
        AP ("  desc size     : %d, version %d\r\n", (UINT32)DescSize, DescVer);
      }
      FreePool (Map);
    }
  }

#undef AP

  WriteTextFile (Root, L"plat.txt", Text, Pos);
  FreePool (Text);
}

/**
  枚举固件能看见的所有文件系统卷：设备路径、总量/剩余、是否只读、根目录前若干项。
  目的是搞清楚"除了 U 盘，手机内部有没有可写载体"（UFS 分区 / ESP）。
**/
STATIC
VOID
DumpVolumes (
  IN EFI_FILE_PROTOCOL *Out
  )
{
  EFI_STATUS                        Status;
  CHAR8                            *Text;
  UINTN                             Pos;
  UINTN                             Limit;
  UINTN                             Index;
  UINTN                             Entry;
  EFI_HANDLE                       *Handles;
  UINTN                             Count;
  EFI_SIMPLE_FILE_SYSTEM_PROTOCOL  *Fs;
  EFI_FILE_PROTOCOL                *Root;
  EFI_FILE_PROTOCOL                *Dir;
  EFI_FILE_SYSTEM_INFO             *SysInfo;
  UINT8                             SysBuf[512];
  UINTN                             SysSize;
  EFI_FILE_INFO                    *Info;
  CHAR16                           *PathText;
  UINT8                            *EntryBuf;
  UINTN                             EntryBufSize;
  BOOLEAN                           CloseDir;

  Text   = AllocatePool (PLAT_TEXT_SIZE);
  EntryBuf = AllocatePool (4096);
  if ((Text == NULL) || (EntryBuf == NULL)) {
    if (Text != NULL) {
      FreePool (Text);
    }
    if (EntryBuf != NULL) {
      FreePool (EntryBuf);
    }
    return;
  }

  Pos   = 0;
  Limit = PLAT_TEXT_SIZE - 512;

#define VP(...)  do { if (Pos < Limit) { Pos += AsciiSPrint (Text + Pos, PLAT_TEXT_SIZE - Pos, __VA_ARGS__); } } while (0)

  VP ("judyln volume list\r\n");

  Handles = NULL;
  Count   = 0;
  Status  = gBS->LocateHandleBuffer (ByProtocol, &gEfiSimpleFileSystemProtocolGuid, NULL, &Count, &Handles);
  if (EFI_ERROR (Status) || (Handles == NULL)) {
    VP ("LocateHandleBuffer = %r\r\n", Status);
    WriteTextFile (Out, L"vols.txt", Text, Pos);
    FreePool (Text);
    FreePool (EntryBuf);
    return;
  }

  VP ("volumes = %d\r\n\r\n", (UINT32)Count);

  for (Index = 0; Index < Count; Index++) {
    Fs = NULL;
    if (EFI_ERROR (gBS->HandleProtocol (Handles[Index], &gEfiSimpleFileSystemProtocolGuid, (VOID **)&Fs)) || (Fs == NULL)) {
      continue;
    }

    PathText = ConvertDevicePathToText (DevicePathFromHandle (Handles[Index]), FALSE, FALSE);
    VP ("[%d] ", (UINT32)Index);
    AppUcs (Text, PLAT_TEXT_SIZE, &Pos, (PathText != NULL) ? PathText : L"(no device path)");
    AppStr (Text, PLAT_TEXT_SIZE, &Pos, "\r\n");
    if (PathText != NULL) {
      FreePool (PathText);
    }

    Root = NULL;
    if (EFI_ERROR (Fs->OpenVolume (Fs, &Root)) || (Root == NULL)) {
      VP ("    OpenVolume FAILED\r\n\r\n");
      continue;
    }

    SysSize = sizeof (SysBuf);
    SysInfo = (EFI_FILE_SYSTEM_INFO *)SysBuf;
    if (!EFI_ERROR (Root->GetInfo (Root, &gEfiFileSystemInfoGuid, &SysSize, SysInfo))) {
      AppStr (Text, PLAT_TEXT_SIZE, &Pos, "    label=");
      AppUcs (Text, PLAT_TEXT_SIZE, &Pos, SysInfo->VolumeLabel);
      AppStr (Text, PLAT_TEXT_SIZE, &Pos, "  total=");
      AppDec (Text, PLAT_TEXT_SIZE, &Pos, SysInfo->VolumeSize / (1024 * 1024));
      AppStr (Text, PLAT_TEXT_SIZE, &Pos, " MB  free=");
      AppDec (Text, PLAT_TEXT_SIZE, &Pos, SysInfo->FreeSpace / (1024 * 1024));
      AppStr (Text, PLAT_TEXT_SIZE, &Pos, " MB  readonly=");
      AppDec (Text, PLAT_TEXT_SIZE, &Pos, (SysInfo->ReadOnly != FALSE) ? 1 : 0);
      AppStr (Text, PLAT_TEXT_SIZE, &Pos, "  block=");
      AppDec (Text, PLAT_TEXT_SIZE, &Pos, SysInfo->BlockSize);
      AppStr (Text, PLAT_TEXT_SIZE, &Pos, "\r\n");
    } else {
      VP ("    FileSystemInfo unavailable\r\n");
    }

    //
    // 根目录前 24 项：够判断"这是不是 ESP / 有没有 EFI 目录"
    // 先用 Open(".") 拿一个独立目录句柄；有的 FAT 实现不认 "."，
    // 那就退回用 OpenVolume 给的根句柄本身（它也是目录句柄）。
    //
    Dir      = NULL;
    CloseDir = TRUE;
    if (EFI_ERROR (Root->Open (Root, &Dir, L".", EFI_FILE_MODE_READ, 0)) || (Dir == NULL)) {
      Dir      = Root;
      CloseDir = FALSE;
    }

    if (Dir != NULL) {
      Dir->SetPosition (Dir, 0);
      for (Entry = 0; Entry < 24; Entry++) {
        EntryBufSize = 4096;
        ZeroMem (EntryBuf, 4096);
        if (EFI_ERROR (Dir->Read (Dir, &EntryBufSize, EntryBuf))) {
          break;
        }
        if (EntryBufSize == 0) {
          break;
        }
        Info = (EFI_FILE_INFO *)EntryBuf;
        AppStr (Text, PLAT_TEXT_SIZE, &Pos, "    ");
        AppUcs (Text, PLAT_TEXT_SIZE, &Pos, Info->FileName);
        AppStr (
          Text,
          PLAT_TEXT_SIZE,
          &Pos,
          ((Info->Attribute & EFI_FILE_DIRECTORY) != 0) ? "  <DIR>  " : "  "
          );
        AppDec (Text, PLAT_TEXT_SIZE, &Pos, Info->FileSize);
        AppStr (Text, PLAT_TEXT_SIZE, &Pos, " bytes\r\n");
      }
      if (CloseDir) {
        Dir->Close (Dir);
      }
    } else {
      VP ("    cannot open root directory\r\n");
    }

    //
    // 顺手把 LOGFS 里的 SimpleInit 配置、以及各分区里的 verinfo 带出来
    // （不用再想办法在手机上读它们）
    //
    CopyFileToOut (Root, L"simpleinit.uefi.cfg", Out, L"logfs-simpleinit.cfg");
    {
      CHAR16        VName[32];
      UINTN         N;
      CONST CHAR16  *P;

      N = 0;
      P = L"part";
      while (*P != 0) {
        VName[N++] = *P++;
      }
      VName[N++] = (CHAR16)(L'0' + (Index % 10));
      P          = L"-verinfo.bin";
      while (*P != 0) {
        VName[N++] = *P++;
      }
      VName[N] = 0;
      CopyFileToOut (Root, L"verinfo", Out, VName);
    }

    VP ("\r\n");
    Root->Close (Root);
  }

#undef VP

  WriteTextFile (Out, L"vols.txt", Text, Pos);
  FreePool (Handles);
  FreePool (EntryBuf);
  FreePool (Text);
}

/**
  如果 U 盘根目录有 judyln-run.efi，就在这里把它加载并运行。
  这样以后测试任何 EFI 程序都只换 U 盘上的文件，不用再刷 boot.img。
**/
STATIC
VOID
TryLaunch (
  VOID
  )
{
  EFI_STATUS                        Status;
  EFI_SIMPLE_FILE_SYSTEM_PROTOCOL  *Fs;
  EFI_FILE_PROTOCOL                *Root;
  EFI_FILE_PROTOCOL                *File;
  EFI_DEVICE_PATH_PROTOCOL         *Dp;
  EFI_HANDLE                        AppHandle;

  if (mTaggedHandle == NULL) {
    return;
  }

  Fs = NULL;
  if (EFI_ERROR (gBS->HandleProtocol (mTaggedHandle, &gEfiSimpleFileSystemProtocolGuid, (VOID **)&Fs)) || (Fs == NULL)) {
    return;
  }

  Root = NULL;
  if (EFI_ERROR (Fs->OpenVolume (Fs, &Root)) || (Root == NULL)) {
    return;
  }

  File = NULL;
  Status = Root->Open (Root, &File, L"judyln-run.efi", EFI_FILE_MODE_READ, 0);
  Root->Close (Root);
  if (EFI_ERROR (Status) || (File == NULL)) {
    return;
  }
  File->Close (File);

  Dp = FileDevicePath (mTaggedHandle, L"judyln-run.efi");
  if (Dp == NULL) {
    return;
  }

  AppHandle = NULL;
  Status    = gBS->LoadImage (FALSE, mImageHandle, Dp, NULL, 0, &AppHandle);
  FreePool (Dp);
  if (EFI_ERROR (Status) || (AppHandle == NULL)) {
    return;
  }

  gBS->StartImage (AppHandle, NULL, NULL);
}

STATIC
VOID
EFIAPI
OnReadyToBoot (
  IN EFI_EVENT Event,
  IN VOID     *Context
  )
{
  EFI_STATUS         Status;
  EFI_FILE_PROTOCOL *Root;
  UINTN              Retry;

  Root = NULL;
  ZeroMem (mStatus, sizeof (mStatus));
  mStatusPos = 0;

  for (Retry = 0; Retry < 100; Retry++) {
    Status = FindTaggedRoot (&Root);
    if (!EFI_ERROR (Status) && (Root != NULL)) {
      break;
    }
    gBS->Stall (100000);
  }

  if ((Root == NULL) || EFI_ERROR (Status)) {
    //
    // 找不到卷就什么也写不了；这一轮不写 status（没地方写）
    //
    return;
  }

  //
  // 自检文件：固定内容。这个都空，说明写入通道本身不通。
  //
  WriteTextFile (
    Root,
    L"test.txt",
    (CHAR8 *)mTestText,
    sizeof (mTestText) - 1
    );

  DumpMemoryMap (Root);
  DumpPlatform (Root);
  DumpVolumes (Root);

  Log ("\r\n-- end --\r\n");
  WriteTextFile (Root, L"status.txt", mStatus, mStatusPos);

  Root->Close (Root);

  TryLaunch ();
}

EFI_STATUS
EFIAPI
AutoDumpDxeEntry (
  IN EFI_HANDLE        ImageHandle,
  IN EFI_SYSTEM_TABLE *SystemTable
  )
{
  EFI_STATUS  Status;

  mReadyToBootEvent = NULL;
  mStatusPos        = 0;
  mImageHandle      = ImageHandle;

  Status = gBS->CreateEventEx (
                  EVT_NOTIFY_SIGNAL,
                  TPL_CALLBACK,
                  OnReadyToBoot,
                  NULL,
                  &gEfiEventReadyToBootGuid,
                  &mReadyToBootEvent
                  );

  return Status;
}
