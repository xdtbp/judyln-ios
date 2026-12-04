/** @file
  空壳 UEFI 应用：只往控制台打一行字就返回，不碰任何硬件。

  为什么要有它：
    固件卷里一旦多出一个 EFI_FV_FILETYPE_APPLICATION，Renegade 的 SimpleInit
    会扫描到它并可能直接执行。要判断"注入进去的应用会不会被自动执行"、
    以及"应用执行本身会不会把固件搞挂"，就需要一个绝对无害的载荷 ——
    它连一个 MMIO 都不读。跑完立刻返回，固件应当继续正常启动。

  判读：
    看到这行字 + 固件继续启动  -> 应用会被自动执行，SdProbe 崩是因为它碰了硬件
    看到这行字后就停住/崩      -> 应用执行本身有问题（PE 加载/重定位）
    根本看不到这行字就崩       -> 与这个应用无关，是固件卷里多一个文件导致的问题

  Copyright (c) 2026, judyln port. SPDX-License-Identifier: BSD-2-Clause-Patent
**/

#include <Uefi.h>
#include <Library/UefiLib.h>
#include <Library/UefiApplicationEntryPoint.h>

EFI_STATUS
EFIAPI
UefiMain (
  IN EFI_HANDLE        ImageHandle,
  IN EFI_SYSTEM_TABLE  *SystemTable
  )
{
  Print (L"\r\n[JudylnHello] injected app is running\r\n");
  Print (L"[JudylnHello] no hardware touched, returning now\r\n");
  return EFI_SUCCESS;
}
