/*
 * 模拟器环境：EDK2 运行时桩 + 4 KiB 假 SDHCI 寄存器堆。
 * main.c（硬件层回归）和 api.c（协议适配层测试）共用。
 */
#ifndef SIM_ENV_H_
#define SIM_ENV_H_

#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <stdarg.h>

#include "SdhciMmc.h"

extern EFI_BOOT_SERVICES   *gBS;
extern EFI_SYSTEM_TABLE    *gST;

UINTN   Print (const CHAR16 *Format, ...);
void   *AllocatePool (UINTN Size);
void    FreePool (void *Buffer);
void   *ZeroMem (void *Buffer, UINTN Size);
void   *CopyMem (void *Dst, const void *Src, UINTN Len);
void    CopyGuid (EFI_GUID *Dst, const EFI_GUID *Src);
void    MemoryFence (void);

UINT8   MmioRead8  (UINTN A);
UINT16  MmioRead16 (UINTN A);
UINT32  MmioRead32 (UINTN A);
void    MmioWrite8  (UINTN A, UINT8 V);
void    MmioWrite16 (UINTN A, UINT16 V);
void    MmioWrite32 (UINTN A, UINT32 V);

void    sim_reset (void);
void    sim_init_gcd (void);
int     sim_cmd_count (void);
int     sim_last_cmd (void);

#endif
