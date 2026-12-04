/** @file
  judyln SD 自检工具入口。

  用法（UEFI Shell）:
    fsN:\SdProbe.efi

  输出分三段：
    1. 寄存器快照（SDHCI / GCC / TLMM）
    2. 卡检测
    3. CMD0 → CMD8 → ACMD41 → CMD2 → CMD3 → CMD9 → CMD7 → CMD16 → CMD17

  任何一段失败都会明确打印卡在哪，配合 sdcard-driver.md 的阶段表定位。

  Copyright (c) 2026, judyln port. SPDX-License-Identifier: BSD-2-Clause-Patent
**/

#include "SdhciMmc.h"

#include <Protocol/GraphicsOutput.h>


/**
  用整屏颜色报告状态。

  为什么不用 Print：DXE 驱动的 Depex 只要是 TRUE 就会在很早执行，
  那时 ConOut 还没有接上 GraphicsConsole，Print 的内容直接丢了 ——
  屏幕上只会剩下 DXE 异常处理器自己画的字。
  直接刷 framebuffer 不依赖任何控制台协议，一定能被看见。

  颜色约定（由浅入深，停在哪一步就停在哪个颜色）：
    蓝  程序开始
    红  SDCC2 没有映射到 GCD，已放弃（不会去读，所以不会崩）
    青  映射正常，准备读 VERSION
    绿  VERSION 读成功
    黄  Capabilities 读成功
    白  完整自检跑完
**/
STATIC
VOID
JudylnFillScreen (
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
         0, 0, 0, 0,
         Gop->Mode->Info->HorizontalResolution,
         Gop->Mode->Info->VerticalResolution,
         0
         );
}

EFI_STATUS
EFIAPI
SdProbeEntry (
  IN EFI_HANDLE       ImageHandle,
  IN EFI_SYSTEM_TABLE *SystemTable
  )
{
  SDHCI_HOST                    Host;
  EFI_STATUS                    Status;
  EFI_INPUT_KEY                 Key;
  EFI_GRAPHICS_OUTPUT_PROTOCOL  *Gop;
  UINT16                        Ver;
  UINT32                        Cap;

  Gop    = NULL;
  Status = gBS->LocateProtocol (&gEfiGraphicsOutputProtocolGuid, NULL, (VOID **)&Gop);

  //
  // 阶段 0：蓝屏。看到蓝色就说明程序已经在跑，且 framebuffer 可写。
  //
  JudylnFillScreen (Gop, 0, 0, 255);
  gBS->Stall (3000000);

  ZeroMem (&Host, sizeof (Host));
  Host.Base     = (UINTN)JUDYLN_SDCC2_BASE;
  Host.GccBase  = (UINTN)JUDYLN_GCC_BASE;
  Host.TlmmBase = (UINTN)JUDYLN_TLMM_BASE;

  //
  // 阶段 1：在 GCD 里查 SDCC2 有没有登记成 MMIO。
  // 没登记就绝不能读，否则就是 data abort。
  //
  if (!SdhciMmioMapped (JUDYLN_SDCC2_BASE)) {
    JudylnFillScreen (Gop, 255, 0, 0);      // 红：地址未映射
    gBS->Stall (15000000);
    return EFI_SUCCESS;
  }

  //
  // 阶段 2：青屏，然后读 VERSION。
  //
  JudylnFillScreen (Gop, 0, 255, 255);
  gBS->Stall (2000000);

  Ver = MmioRead16 (JUDYLN_SDCC2_BASE + 0xFE);
  Print (L"SdProbe: VERSION = 0x%04x\n", Ver);

  //
  // 阶段 3：绿屏 = VERSION 读到了。
  //
  JudylnFillScreen (Gop, 0, 255, 0);
  gBS->Stall (3000000);

  Cap = MmioRead32 (JUDYLN_SDCC2_BASE + 0x40);
  Print (L"SdProbe: CAP = 0x%08x\n", Cap);

  //
  // 阶段 4：黄屏 = Capabilities 也读到了。
  //
  JudylnFillScreen (Gop, 255, 255, 0);
  gBS->Stall (3000000);

  //
  // 阶段 4.5：单独报告 TLMM。SelfTest 第一步就要读 GPIO126 做卡检测，
  // 而 TLMM 没映射时那一下就 data abort —— 所以先把它单独标出来。
  //
  if (!SdhciMmioMapped (JUDYLN_TLMM_BASE)) {
    JudylnFillScreen (Gop, 255, 128, 0);    // 橙：TLMM 未映射，跳过卡检测继续
    gBS->Stall (5000000);
  } else {
    JudylnFillScreen (Gop, 128, 0, 128);    // 紫：TLMM 也可读
    gBS->Stall (3000000);
  }

  Print (
    L"SdProbe: SDCC2 mapped=%d TLMM mapped=%d GCC mapped=%d\n",
    SdhciMmioMapped (JUDYLN_SDCC2_BASE),
    SdhciMmioMapped (JUDYLN_TLMM_BASE),
    SdhciMmioMapped (JUDYLN_GCC_BASE)
    );

  Status = SdhciMmcSelfTest (&Host);

  //
  // 阶段 5：用颜色区分"跑完"和"成功"。
  // 这一步很关键 —— 自检会一路打印 FAIL 但依然跑到底，所以只看到白屏
  // 并不能说明卡认出来了。真正的判据是 SdhciMmcSelfTest 的返回值。
  //
  if (EFI_ERROR (Status)) {
    Print (L"SdProbe: 自检失败 %r\n", Status);
    JudylnFillScreen (Gop, 255, 0, 255);    // 品红：跑了但失败
  } else {
    Print (L"SdProbe: 自检通过，卡可用\n");
    JudylnFillScreen (Gop, 255, 255, 255);  // 白：全通
  }
  gBS->Stall (15000000);

#ifdef SDPROBE_AUTORUN
  gBS->Stall (2000000);
#endif
  Print (
    L"    SDCC2 0x%08x=%d  TLMM 0x%08x=%d  GCC 0x%08x=%d\n",
    (UINT32)JUDYLN_SDCC2_BASE, SdhciMmioMapped (JUDYLN_SDCC2_BASE),
    (UINT32)JUDYLN_TLMM_BASE,  SdhciMmioMapped (JUDYLN_TLMM_BASE),
    (UINT32)JUDYLN_GCC_BASE,   SdhciMmioMapped (JUDYLN_GCC_BASE)
    );

  ZeroMem (&Host, sizeof (Host));
  Host.Base     = (UINTN)JUDYLN_SDCC2_BASE;
  Host.GccBase  = (UINTN)JUDYLN_GCC_BASE;
  Host.TlmmBase = (UINTN)JUDYLN_TLMM_BASE;

  if (!SdhciMmioMapped (JUDYLN_SDCC2_BASE)) {
    //
    // 这里必须先停。SDCC2 没登记成 MMIO 时读它就是一个 data abort，
    // 整机会停在异常界面 —— 那比"什么都没测到"糟糕得多。
    //
    Print (L"\n[FAIL] SDCC2 没有映射到 MMIO 空间，不能继续。\n");
    Print (L"       说明 sdm845Dxe 没把这一段登记进 GCD；\n");
    Print (L"       要跑 SD 卡就得先在驱动里 gDS->AddMemorySpace 补上。\n");
    Status = EFI_DEVICE_ERROR;
  } else {
    UINT16 Ver;

    Print (L"[2] 读 SDHCI VERSION (0x%08x)...\n", (UINT32)(JUDYLN_SDCC2_BASE + 0xFE));
#ifdef SDPROBE_AUTORUN
    gBS->Stall (3000000);
#endif
    Ver = MmioRead16 (JUDYLN_SDCC2_BASE + 0xFE);
    Print (L"    version = 0x%04x\n", Ver);
#ifdef SDPROBE_AUTORUN
    gBS->Stall (3000000);
#endif

    Print (L"[3] 读 Capabilities (0x%08x)...\n", (UINT32)(JUDYLN_SDCC2_BASE + 0x40));
#ifdef SDPROBE_AUTORUN
    gBS->Stall (3000000);
#endif
    Print (
      L"    CAP = 0x%08x 0x%08x\n",
      MmioRead32 (JUDYLN_SDCC2_BASE + 0x40),
      MmioRead32 (JUDYLN_SDCC2_BASE + 0x44)
      );
#ifdef SDPROBE_AUTORUN
    gBS->Stall (3000000);
#endif

    Print (L"[4] 进入完整自检...\n");
#ifdef SDPROBE_AUTORUN
    gBS->Stall (2000000);
#endif
    Status = SdhciMmcSelfTest (&Host);
  }

#ifdef SDPROBE_AUTORUN
  //
  // 作为 DXE 驱动在开机过程中自动运行时，**绝对不能**无限等按键 ——
  // 那会把整条启动链卡死。这里用固定停顿，留出拍照时间就继续。
  //
  (VOID)Key;
  Print (L"\n=== 诊断结束，20 秒后继续启动（现在拍照）===\n");
  gBS->Stall (20000000);
#else
  //
  // 屏幕内容容易被 Shell 的滚动冲掉，停一下让人拍照。
  // ConIn 不存在时（非常早的 DXE 阶段）直接跳过。
  //
  if ((gST != NULL) && (gST->ConIn != NULL) && (gST->ConIn->WaitForKey != NULL)) {
    Print (L"\n按任意键继续 ...\n");
    gBS->WaitForEvent (1, &gST->ConIn->WaitForKey, NULL);
    gST->ConIn->ReadKeyStroke (gST->ConIn, &Key);
  }
#endif

  return Status;
}
