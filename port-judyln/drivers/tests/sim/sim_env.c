/*
 * SDHCI 寄存器模拟器 + 驱动逻辑回归测试（x86_64 宿主机运行）
 *
 * 目的：在没有 AArch64 工具链、没有真机的情况下，把
 *   SdhciInit / SdhciSendCommand / SdhciPioRead / SdhciMmcSelfTest
 * 这条链真正执行一遍，验证：
 *   - 复位与时钟轮询能收敛
 *   - 分频计算正确（200 MHz base -> 400 kHz 应是 div=250）
 *   - 短响应落在 Response[0]，R2 四字重排不越界
 *   - CMD17 的 PIO 读能拿满 512 字节并保住 MBR 签名
 *
 * 它不验证"真硬件行为"，只验证代码逻辑自洽。
 */

#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <stdarg.h>

#include "sim_env.h"
#include <Library/DxeServicesTableLib.h>

/* ---- EDK2 运行时桩 ---- */
static EFI_BOOT_SERVICES   mBs;
EFI_BOOT_SERVICES         *gBS = &mBs;
EFI_SYSTEM_TABLE          *gST = NULL;

static EFI_STATUS EFIAPI StubStall (UINTN Microseconds) { return EFI_SUCCESS; }

void *
AllocatePool (UINTN Size)
{
  return calloc (1, Size);
}

void
FreePool (void *Buffer)
{
  free (Buffer);
}

void *
ZeroMem (void *Buffer, UINTN Size)
{
  memset (Buffer, 0, Size);
  return Buffer;
}

void *
CopyMem (void *Dst, const void *Src, UINTN Len)
{
  return memcpy (Dst, Src, Len);
}

void
CopyGuid (EFI_GUID *Dst, const EFI_GUID *Src)
{
  memcpy (Dst, Src, sizeof (*Dst));
}

void
MemoryFence (void)
{
}

/* ---- 精简 Print：够用即可，支持 %s %d %x %r + 宽度/补零 ---- */
UINTN
Print (const CHAR16 *Format, ...)
{
  char  out[1024];
  char *o = out;
  va_list ap;

  va_start (ap, Format);
  for (const CHAR16 *f = Format; *f != 0 && o < out + sizeof (out) - 8; f++) {
    if (*f != '%') {
      if (*f < 0x80) {
        *o++ = (char)*f;
      } else if (*f < 0x800) {
        *o++ = (char)(0xC0 | (*f >> 6));
        *o++ = (char)(0x80 | (*f & 0x3F));
      } else {
        *o++ = (char)(0xE0 | (*f >> 12));
        *o++ = (char)(0x80 | ((*f >> 6) & 0x3F));
        *o++ = (char)(0x80 | (*f & 0x3F));
      }
      continue;
    }
    f++;
    int width = 0;
    int zero  = 0;
    if (*f == '0') { zero = 1; f++; }
    while (*f >= '0' && *f <= '9') { width = width * 10 + (*f - '0'); f++; }
    char tmp[64];
    switch (*f) {
      case 's': {
        const CHAR16 *s = va_arg (ap, const CHAR16 *);
        while (*s) {
          if (*s < 0x80) {
            *o++ = (char)*s;
          } else if (*s < 0x800) {
            *o++ = (char)(0xC0 | (*s >> 6));
            *o++ = (char)(0x80 | (*s & 0x3F));
          } else {
            *o++ = (char)(0xE0 | (*s >> 12));
            *o++ = (char)(0x80 | ((*s >> 6) & 0x3F));
            *o++ = (char)(0x80 | (*s & 0x3F));
          }
          s++;
        }
        break;
      }
      case 'd': {
        int v = va_arg (ap, int);
        snprintf (tmp, sizeof (tmp), "%d", v);
        int pad = width - (int)strlen (tmp);
        while (pad-- > 0) { *o++ = zero ? '0' : ' '; }
        strcpy (o, tmp); o += strlen (tmp);
        break;
      }
      case 'x': {
        unsigned v = va_arg (ap, unsigned);
        snprintf (tmp, sizeof (tmp), "%x", v);
        int pad = width - (int)strlen (tmp);
        while (pad-- > 0) { *o++ = '0'; }
        strcpy (o, tmp); o += strlen (tmp);
        break;
      }
      case 'r': {
        (void)va_arg (ap, int);
        strcpy (o, "Ok"); o += 2;
        break;
      }
      case '%': *o++ = '%'; break;
      default: break;
    }
  }
  va_end (ap);
  *o = 0;
  fputs (out, stdout);
  return (UINTN)(o - out);
}

/* ---- MMIO：4 KiB 假寄存器堆 ---- */
#define REG_SIZE 0x1000
static UINT8  gRegs[REG_SIZE];
static UINT32 gInt;
static UINT32 gArg;

static UINT32 gTotalBytes;      /* 本次数据总长 */
static UINT32 gConsumed;        /* 已搬字节 */
static UINT8  gBlock[512];
static int    gFifoReady;
static int    gCmdLog[64];
static int    gCmdCount;

static UINT32
RegRead (UINTN Off, int Bytes)
{
  UINT32 v = 0;
  for (int i = 0; i < Bytes; i++) {
    v |= (UINT32)gRegs[(Off + i) % REG_SIZE] << (8 * i);
  }
  return v;
}

static void
RegWrite (UINTN Off, UINT32 v, int Bytes)
{
  for (int i = 0; i < Bytes; i++) {
    gRegs[(Off + i) % REG_SIZE] = (UINT8)(v >> (8 * i));
  }
}

static void
FillBlock (UINT32 BlockIndex)
{
  memset (gBlock, 0, sizeof (gBlock));
  if (BlockIndex == 0) {
    gBlock[0] = 0xEB; gBlock[1] = 0x3C; gBlock[2] = 0x90;
    gBlock[510] = 0x55;
    gBlock[511] = 0xAA;
  } else if (BlockIndex == 0xFF) {
    /* 子块（SCR 之类）：0x08 开头，方便识别 */
    gBlock[0] = 0x08; gBlock[1] = 0x35;
  } else {
    for (int i = 0; i < 512; i++) {
      gBlock[i] = (UINT8)(BlockIndex + i);
    }
  }
}

static UINT32 gWriteTotal;
static UINT32 gWriteConsumed;
static int    gWriting;

static void
StartWriteTransfer (UINT32 TotalBytes)
{
  gWriting       = 1;
  gWriteTotal    = TotalBytes;
  gWriteConsumed = 0;
}

static void
StartDataTransfer (UINT32 TotalBytes)
{
  gTotalBytes = TotalBytes;
  gConsumed   = 0;
  FillBlock (TotalBytes < 512 ? 0xFF : 0);
  gFifoReady  = 1;
}

static void
HandleCommand (UINT16 Cmd)
{
  UINT8  Index = (UINT8)(Cmd >> 8);
  UINT8  Resp  = (UINT8)(Cmd & 0x03);
  UINT32 W[4]  = { 0, 0, 0, 0 };

  gCmdLog[gCmdCount < 64 ? gCmdCount : 63] = Index;
  gCmdCount++;

  switch (Index) {
    case 0:  break;
    case 8:  W[0] = gArg & 0xFFF; break;
    case 55: W[0] = 0x00000920; break;            /* APP_CMD 置位 */
    case 41: W[0] = 0xC0FF8000; break;            /* busy + HCS */
    case 3:  W[0] = 0x12340000 | 0x500; break;    /* RCA=0x1234 */
    case 7:  W[0] = 0x00000900; break;
    case 16: W[0] = 0x00000900; break;
    case 17:
    case 18:
    case 24:
    case 25:
    case 51: {
      /* 长度由驱动写进 BLOCK_SIZE / BLOCK_COUNT，按寄存器还原才叫仿真 */
      UINT32 Bsz   = RegRead (SDHCI_BLOCK_SIZE, 2) & 0xFFF;
      UINT32 Cnt   = RegRead (SDHCI_BLOCK_COUNT, 2);
      UINT32 Total = Cnt ? Cnt * Bsz : Bsz;
      BOOLEAN Rd   = (RegRead (SDHCI_TRANSFER_MODE, 2) & SDHCI_TRNS_READ) != 0;

      W[0] = 0x00000900;
      if (Total != 0) {
        if (Rd) {
          StartDataTransfer (Total);
        } else {
          StartWriteTransfer (Total);
        }
      }
      break;
    }
    case 2:
      W[0] = 0x11223344; W[1] = 0x55667788; W[2] = 0x99AABBCC; W[3] = 0xDDEEFF00;
      break;
    case 9:
      W[0] = 0x400E0032; W[1] = 0x5F590000; W[2] = 0x1E0A7F80; W[3] = 0x0A400000;
      break;
    default: W[0] = 0x00000900; break;
  }

  if (Resp == SDHCI_CMD_RESP_NONE) {
    gInt |= SDHCI_INT_RESPONSE;
    return;
  }

  if (Resp == SDHCI_CMD_RESP_LONG) {
    /*
     * 直接把 W[0..3] 当成硬件 RESPONSE[0..12] 的原始内容。
     * 这样测试检验的是"驱动读哪四个字、怎么移位"，而不是模拟器自己的编码。
     */
    RegWrite (SDHCI_RESPONSE + 0,  W[0], 4);
    RegWrite (SDHCI_RESPONSE + 4,  W[1], 4);
    RegWrite (SDHCI_RESPONSE + 8,  W[2], 4);
    RegWrite (SDHCI_RESPONSE + 12, W[3], 4);
  } else {
    RegWrite (SDHCI_RESPONSE, W[0], 4);
  }
  gInt |= SDHCI_INT_RESPONSE;
}

UINT8  MmioRead8  (UINTN A) { return (UINT8)RegRead (A, 1); }

UINT16
MmioRead16 (UINTN A)
{
  if ((A - (UINTN)JUDYLN_SDCC2_BASE) == SDHCI_HOST_VERSION) {
    return 0x0500;
  }
  return (UINT16)RegRead (A - (UINTN)JUDYLN_SDCC2_BASE, 2);
}
UINT32 MmioRead32 (UINTN A);

UINT32
MmioRead32 (UINTN A)
{
  UINTN Off = A - (UINTN)JUDYLN_SDCC2_BASE;

  if (A >= (UINTN)JUDYLN_TLMM_BASE && A < (UINTN)JUDYLN_TLMM_BASE + 0x100000) {
    /* GPIO126 的 IO 寄存器返回低电平（卡在位，低有效） */
    if ((A % 0x1000) == 4) {
      return 0x00000000;    /* bit1 = 输入 = 0 -> 低电平 -> present */
    }
    return 0x00000003;
  }
  if (A >= (UINTN)JUDYLN_GCC_BASE && A < (UINTN)JUDYLN_GCC_BASE + 0x100000) {
    return 0x80000000;      /* CBCR 形态：停振 */
  }

  switch (Off) {
    case SDHCI_HOST_VERSION: return 0x0500;
    case SDHCI_CAPABILITIES: return (200u << 8) | (512u << 16) | 0x2F;
    case SDHCI_PRESENT_STATE: return 0;
    case SDHCI_INT_STATUS:
      /* DATA_AVAIL 是电平台电平：只要 FIFO 里有数据就一直为 1 */
      return gInt | (gFifoReady ? SDHCI_INT_DATA_AVAIL : 0) |
             ((gWriting && (gWriteConsumed < gWriteTotal)) ? SDHCI_INT_SPACE_AVAIL : 0);
    case SDHCI_BUFFER: {
      UINT32 v = 0;
      UINT32 Rest = gConsumed % 512;

      if (Rest == 0 && gConsumed != 0 && gConsumed < gTotalBytes) {
        FillBlock (gConsumed / 512);   /* 跨块时换内容 */
      }
      for (int i = 0; i < 4; i++) {
        v |= (UINT32)gBlock[(Rest + i) % 512] << (8 * i);
      }
      gConsumed += 4;
      if (gConsumed >= gTotalBytes) {
        gFifoReady = 0;
        gInt      |= SDHCI_INT_DATA_END;
      }
      return v;
    }
    default: return RegRead (Off, 4);
  }
}

void MmioWrite8  (UINTN A, UINT8 V);
void MmioWrite16 (UINTN A, UINT16 V);
void MmioWrite32 (UINTN A, UINT32 V);

void
MmioWrite8 (UINTN A, UINT8 V)
{
  UINTN Off = A - (UINTN)JUDYLN_SDCC2_BASE;
  if (Off == SDHCI_SOFTWARE_RESET) {
    RegWrite (Off, 0, 1);   /* 自清零 */
    gInt = 0;
    return;
  }
  RegWrite (Off, V, 1);
}

void
MmioWrite16 (UINTN A, UINT16 V)
{
  UINTN Off = A - (UINTN)JUDYLN_SDCC2_BASE;
  if (Off == SDHCI_COMMAND) {
    RegWrite (Off, V, 2);
    HandleCommand (V);
    return;
  }
  if (Off == SDHCI_CLOCK_CONTROL) {
    if ((V & SDHCI_CLOCK_INT_EN) != 0) {
      V |= SDHCI_CLOCK_INT_STABLE;     /* 立刻稳定，省掉等待 */
    }
    RegWrite (Off, V, 2);
    return;
  }
  RegWrite (Off, V, 2);
}

void
MmioWrite32 (UINTN A, UINT32 V)
{
  UINTN Off = A - (UINTN)JUDYLN_SDCC2_BASE;

  if (A >= (UINTN)JUDYLN_GCC_BASE && A < (UINTN)JUDYLN_GCC_BASE + 0x100000) {
    RegWrite (A - (UINTN)JUDYLN_GCC_BASE, V, 4);
    return;
  }
  if (A >= (UINTN)JUDYLN_TLMM_BASE && A < (UINTN)JUDYLN_TLMM_BASE + 0x100000) {
    RegWrite ((A - (UINTN)JUDYLN_TLMM_BASE) % REG_SIZE, V, 4);
    return;
  }

  switch (Off) {
    case SDHCI_INT_STATUS:
      /* 写 1 清除；DATA_AVAIL 是电平，不参与清除 */
      gInt &= ~(V & ~(UINT32)SDHCI_INT_DATA_AVAIL);
      break;
    case SDHCI_BUFFER:
      if (gWriting) {
        gWriteConsumed += 4;
        if (gWriteConsumed >= gWriteTotal) {
          gWriting = 0;
          gInt    |= SDHCI_INT_DATA_END;
        }
      }
      break;
    case SDHCI_ARGUMENT:
      gArg = V;
      RegWrite (Off, V, 4);
      break;
    default:
      RegWrite (Off, V, 4);
      break;
  }
}


/* ---- 复位模拟器状态 ---- */
void
sim_reset (void)
{
  memset (gRegs, 0, sizeof (gRegs));
  gInt = 0;
  gArg = 0;
  gTotalBytes = 0;
  gConsumed = 0;
  gFifoReady = 0;
  gWriting = 0;
  gWriteTotal = 0;
  gWriteConsumed = 0;
  gCmdCount = 0;
  gBS->Stall = StubStall;
  sim_init_gcd ();
}

int
sim_cmd_count (void)
{
  return gCmdCount;
}

int
sim_last_cmd (void)
{
  return gCmdCount > 0 ? gCmdLog[(gCmdCount - 1) % 64] : -1;
}

/* 驱动要引用的协议 GUID（模拟器里给个定义即可，值无所谓） */
EFI_GUID gEmbeddedMmcHostProtocolGuid = {
  0x3e591c00, 0x9e4a, 0x11df, { 0x92, 0x44, 0x00, 0x02, 0xA5, 0xD5, 0xC5, 0x1B }
};
EFI_GUID gEfiDevicePathProtocolGuid = {
  0x09576e91, 0x6d3f, 0x11d2, { 0x8e, 0x39, 0x00, 0xa0, 0xc9, 0x69, 0x72, 0x3b }
};

/* ---- GCD 桩：模拟器里所有地址都当作已映射的 MMIO ---- */
static EFI_DXE_SERVICES  mDs;

EFI_DXE_SERVICES *gDS = &mDs;

static
EFI_STATUS
StubGetMemorySpaceDescriptor (
  UINTN                             BaseAddress,
  EFI_GCD_MEMORY_SPACE_DESCRIPTOR  *Descriptor
  )
{
  Descriptor->GcdMemoryType = EfiGcdMemoryTypeMemoryMappedIo;
  Descriptor->BaseAddress   = BaseAddress;
  Descriptor->Length        = 0x1000;
  Descriptor->Capabilities  = 0;
  Descriptor->Attributes    = 0;
  Descriptor->ImageHandle   = NULL;
  Descriptor->DeviceHandle  = NULL;
  return EFI_SUCCESS;
}

void
sim_init_gcd (void)
{
  mDs.GetMemorySpaceDescriptor = StubGetMemorySpaceDescriptor;
}

/* 驱动引用的另外三个协议 GUID */
EFI_GUID gEfiGraphicsOutputProtocolGuid = {
  0x9042a9de, 0x23dc, 0x4a38, { 0x96, 0xfb, 0x7a, 0xde, 0xd0, 0x80, 0x51, 0x6a }
};
EFI_GUID gEfiSimpleFileSystemProtocolGuid = {
  0x964e5b22, 0x6459, 0x11d2, { 0x8e, 0x39, 0x00, 0xa0, 0xc9, 0x69, 0x72, 0x3b }
};
EFI_GUID gEfiBlockIoProtocolGuid = {
  0x964e5b21, 0x6459, 0x11d2, { 0x8e, 0x39, 0x00, 0xa0, 0xc9, 0x69, 0x72, 0x3b }
};
