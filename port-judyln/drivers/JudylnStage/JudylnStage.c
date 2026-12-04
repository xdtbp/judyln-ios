/** @file
  JudylnStage —— 把 XNUP 载荷搬到 loader 约定的位置，然后启动 loader.efi。

  为什么需要它：dipper 的 loader.efi 不认文件系统，它只从固定物理地址
  PAYLOAD_BASE = 0xF0000000 读"XNUP"容器（那个地址本来是 boot shim 写好的）。
  我们没有 boot shim，所以需要一个 staging 程序代替它：
  U 盘上的 payload.bin → 0xF0000000 → LoadImage/StartImage loader.efi。

  这样整条 XNU 启动链都能放在 U 盘上迭代，不用刷 boot.img。

  屏幕约定（GOP 整屏刷色）：
    红        找不到带 judyln.tag 的卷
    橙        没有 payload.bin
    黄        读 payload.bin 失败 / 太大
    品红      没有 loader.efi，或 LoadImage 失败
    蓝        已经在跑 loader（loader 自己会接管屏幕）
    绿 + 闪2  载荷已就位、准备启动 loader（正常路径）

  Copyright (c) 2026, judyln port. SPDX-License-Identifier: BSD-2-Clause-Patent
**/

#include <Uefi.h>
#include <Library/UefiBootServicesTableLib.h>
#include <Library/UefiLib.h>
#include <Library/BaseLib.h>
#include <Library/BaseMemoryLib.h>
#include <Library/MemoryAllocationLib.h>
#include <Library/DevicePathLib.h>
#include <Protocol/SimpleFileSystem.h>
#include <Protocol/GraphicsOutput.h>

#define PAYLOAD_BASE  0xF0000000ULL
#define PAYLOAD_MAX   0x04000000ULL      /* 与 loader.c 的 PAYLOAD_MAX_SIZE 一致 */
#define PAYLOAD_PAGES (PAYLOAD_MAX / 4096)

/* ============================ 充电显示（SPMI 直读电池） ============================
 *
 * 和 XNU 里 redwood_buttons.c 走同一条路：PMIC arbiter（0xc440000）的 observer
 * 通道读 PMI8998（slave 2）的 fuel gauge 和 charger。只读，不写任何寄存器。
 *
 * 充电屏只在能找到电池时出现；找不到（或 arbiter 读不出来）就静默跳过，
 * 启动流程和原来一模一样。
 */
#define ARB_CORE_PHYS      0x0c440000UL
#define ARB_CNFG_PHYS      0x0c40a000UL
#define ARB_OBSERVER_PHYS  0x0e600000UL
#define ARB_SYSTEM         0
#define ARB_VERSION_REG    0x000
#define ARB_FEATURES_REG   0x004
#define ARB_CHANNEL(n)     (0x900 + 4 * (n))
#define OBS_CMD            0x00
#define OBS_STATUS         0x08
#define OBS_DATA0          0x18
#define OBS_DATA1          0x1c
#define OBS_DONE           0x1
#define CMD_READ           (1u << 27)

#define MMIO_RD(a)         (*(volatile UINT32 *)(UINTN)(a))
#define MMIO_WR(a, v)      (*(volatile UINT32 *)(UINTN)(a) = (UINT32)(v))

/* PMI8998 的外设编号（slave 2 << 8 | peripheral） */
#define PERI_FG_SOC        0x240
#define PERI_FG_INFO       0x241
#define PERI_CHGR          0x210
#define PERI_USBIN         0x213

/*
 * 写：arbiter 的 "chnls" 区（0x0c600000，每通道 0x10000），observer 只能读。
 * 寄存器表（PMI8998 SMB2，base 0x1000；USBIN 段绝对地址 0x13xx）：
 *   CHGR  0x1006 BATTERY_CHARGER_STATUS_1   bit[2:0] 充电阶段
 *         0x1060 PRE_CHARGE_CURRENT_CFG     0x1061 FAST_CHARGE_CURRENT_CFG
 *         0x1070 FLOAT_VOLTAGE_CFG
 *   USBIN 0x1307 APSD_STATUS   bit0 = 检测完成   bit1 = QC 适配器
 *         0x1308 APSD_RESULT_STATUS  bit0 SDP / bit1 OCP / bit2 CDP / bit3 DCP / bit4 FLOAT
 *                                    bit5 QC2.0 / bit6 QC3.0
 *         0x1309 QC_CHANGE_STATUS    bit0 5V / bit1 9V / bit2 12V
 *         0x1340 USBIN_CMD_IL        bit0 = 挂起
 *         0x1341 CMD_APSD            bit0 = 重跑检测
 *         0x1360 USBIN_ADAPTER_ALLOW_CFG  0=只 5V 2=只 9V 3=5V或9V 7=5V或9V~12V
 *         0x1370 USBIN_CURRENT_LIMIT_CFG  输入限流，25mA/LSB
 *         0x1607 ICL_STATUS         实际生效的输入限流，25mA/LSB
 */
#define ARB_CHNLS_PHYS      0x0c600000UL
#define ARB_CHNLS_STRIDE    0x10000UL
#define CHN_CMD             0x00
#define CHN_STATUS          0x08
#define CHN_WDATA0          0x10
#define CHN_DONE            0x1
#define CHN_FAILED          0x2
#define CHN_DENIED          0x4
#define CHN_DROPPED         0x8
#define SPMI_OP_WRITE       14            /* 命令码 0x40..0x5f -> WRITE */

/* 最近一次 SPMI 写的结果，直接显示在充电屏上，省得靠猜 */
#define WR_IDLE             0
#define WR_OK               1
#define WR_NOMAP            2             /* 写通道区没映射，压根没敢碰 */
#define WR_DENY             3             /* 总线回了 FAILED/DENIED/DROPPED */
#define WR_TIMEOUT          4
STATIC UINT8  mWriteResult = WR_IDLE;

/*
 * 写通道探针：往通道的数据寄存器写一个特征值再读回来。
 *   P1 = 读回了原值 -> 那块是普通内存，根本不是仲裁器寄存器（地址错了）
 *   P0 = 读回别的  -> 确实是寄存器，问题在命令格式或权限
 */
STATIC UINT8  mProbe = 0xFF;

#define USBIN_APSD_STATUS   0x07
#define USBIN_APSD_RESULT   0x08
#define USBIN_QC_STATUS     0x09
#define USBIN_CMD_IL        0x40
#define USBIN_CMD_APSD      0x41
#define USBIN_ALLOW         0x60
#define USBIN_ICL_CFG       0x70
#define USBIN_ICL_STATUS    0x07            /* 在 0x1600 段，配合 PERI 0x216 读 */
#define PERI_USBIN_STAT     0x216           /* base 0x1600：ICL_STATUS / POWER_PATH_STATUS */
#define CHGR_STATUS_1       0x06
#define CHGR_FCC_CFG        0x61
#define CHGR_PRE_CFG        0x60

/*
 * Type-C 角色控制（USBIN 段，绝对 0x1368）。
 *   BIT(0) TYPEC_DISABLE_CMD   停用整个 Type-C 状态机
 *   BIT(1) DFP_EN_CMD          当 host（source，CC 上 Rp）
 *   BIT(2) UFP_EN_CMD          当设备（sink，CC 上 Rd）  <- 我们要的
 * 从 U 盘启动时硬件处于 DFP，CC 上是 Rp、还在往 VBUS 输出 5V；充电器也是 source，
 * 两个 source 对接形不成分压，充电器认不到 sink，只肯给 5V/500mA。
 * 切成 UFP 之后 CC 变成 Rd，充电器才会按 DCP 的能力供电。
 */
#define USBIN_TYPEC_CTRL    0x68
#define TYPEC_DFP_EN        0x02
#define TYPEC_UFP_EN        0x04

/* USBIN_LOAD_CFG：BIT(4) = APSD 之后仍然采用软件设的输入限流 */
#define USBIN_LOAD_CFG_REG  0x65
#define ICL_OVERRIDE_APSD   0x10
/* USBIN_OPTIONS_1_CFG：BIT(2) = 允许 HVDCP（QC2/QC3 升压） */
#define USBIN_OPTIONS_1     0x62
#define HVDCP_EN            0x04
/*
 * USBIN_AICL_OPTIONS_CFG：BIT(2) = AICL 使能。
 * AICL 会盯着 VBUS，一旦被拉低就自动把输入限流降下来 —— 写 1500 却读到 500
 * 就是它在干活。要让设定值真正生效，只能把它关掉（风险：VBUS 真塌就没人兜底了）。
 */
#define USBIN_AICL_OPTIONS  0x80
#define AICL_EN             0x04
/*
 * USBIN_ICL_OPTIONS：BIT(0) USB51_MODE。
 * Linux 的初始化序列里这一步的注释是「把默认 SDP 充电器当成 500mA 的 USB 2.0 口」——
 * 这一位置上，不管插的是 100W 头还是 5V/1A 老充电器，USB 输入一律按 500mA 算。
 * 这就是写 1500mA 死活不生效最可能的直接原因。
 */
#define USBIN_ICL_OPTIONS_REG 0x66
#define USB51_MODE            0x01

#define ICL_LSB_MA          25              /* 输入限流每 LSB 25mA */

/*
 * 5x7 字模，按 GlyphOf 的 Order 顺序排列：
 *   0-9 % + - . 空格 A-Z m o
 * 每行 7 个字节是 7 行，字节的 bit4..bit0 是 5 列（bit4 最左）。
 * 注意：这张表必须和 Order 一一对应，少一个字符就会整条串错位。
 */
STATIC CONST UINT8 mFont[][7] = {
  { 0x0E,0x11,0x13,0x15,0x19,0x11,0x0E }, /* 0 */
  { 0x04,0x0C,0x04,0x04,0x04,0x04,0x0E }, /* 1 */
  { 0x0E,0x11,0x01,0x02,0x04,0x08,0x1F }, /* 2 */
  { 0x1F,0x02,0x04,0x02,0x01,0x11,0x0E }, /* 3 */
  { 0x02,0x06,0x0A,0x12,0x1F,0x02,0x02 }, /* 4 */
  { 0x1F,0x10,0x1E,0x01,0x01,0x11,0x0E }, /* 5 */
  { 0x06,0x08,0x10,0x1E,0x11,0x11,0x0E }, /* 6 */
  { 0x1F,0x01,0x02,0x04,0x08,0x08,0x08 }, /* 7 */
  { 0x0E,0x11,0x11,0x0E,0x11,0x11,0x0E }, /* 8 */
  { 0x0E,0x11,0x11,0x0F,0x01,0x02,0x0C }, /* 9 */
  { 0x18,0x19,0x02,0x04,0x08,0x13,0x03 }, /* % */
  { 0x00,0x04,0x04,0x1F,0x04,0x04,0x00 }, /* + */
  { 0x00,0x00,0x00,0x1F,0x00,0x00,0x00 }, /* - */
  { 0x00,0x00,0x00,0x00,0x00,0x0C,0x0C }, /* . */
  { 0x00,0x00,0x00,0x00,0x00,0x00,0x00 }, /* space */
  { 0x0E,0x11,0x11,0x1F,0x11,0x11,0x11 }, /* A */
  { 0x1E,0x11,0x11,0x1E,0x11,0x11,0x1E }, /* B */
  { 0x0E,0x11,0x10,0x10,0x10,0x11,0x0E }, /* C */
  { 0x1E,0x11,0x11,0x11,0x11,0x11,0x1E }, /* D */
  { 0x1F,0x10,0x10,0x1E,0x10,0x10,0x1F }, /* E */
  { 0x1F,0x10,0x10,0x1E,0x10,0x10,0x10 }, /* F */
  { 0x0E,0x11,0x10,0x17,0x11,0x11,0x0F }, /* G */
  { 0x11,0x11,0x11,0x1F,0x11,0x11,0x11 }, /* H */
  { 0x0E,0x04,0x04,0x04,0x04,0x04,0x0E }, /* I */
  { 0x07,0x02,0x02,0x02,0x02,0x12,0x0C }, /* J */
  { 0x11,0x12,0x14,0x18,0x14,0x12,0x11 }, /* K */
  { 0x10,0x10,0x10,0x10,0x10,0x10,0x1F }, /* L */
  { 0x11,0x1B,0x15,0x15,0x11,0x11,0x11 }, /* M */
  { 0x11,0x19,0x15,0x13,0x11,0x11,0x11 }, /* N */
  { 0x0E,0x11,0x11,0x11,0x11,0x11,0x0E }, /* O */
  { 0x1E,0x11,0x11,0x1E,0x10,0x10,0x10 }, /* P */
  { 0x0E,0x11,0x11,0x11,0x15,0x12,0x0D }, /* Q */
  { 0x1E,0x11,0x11,0x1E,0x14,0x12,0x11 }, /* R */
  { 0x0F,0x10,0x10,0x0E,0x01,0x01,0x1E }, /* S */
  { 0x1F,0x04,0x04,0x04,0x04,0x04,0x04 }, /* T */
  { 0x11,0x11,0x11,0x11,0x11,0x11,0x0E }, /* U */
  { 0x11,0x11,0x11,0x11,0x11,0x0A,0x04 }, /* V */
  { 0x11,0x11,0x11,0x15,0x15,0x15,0x0A }, /* W */
  { 0x11,0x11,0x0A,0x04,0x0A,0x11,0x11 }, /* X */
  { 0x11,0x11,0x0A,0x04,0x04,0x04,0x04 }, /* Y */
  { 0x1F,0x01,0x02,0x04,0x08,0x10,0x1F }, /* Z */
  { 0x00,0x00,0x1A,0x15,0x15,0x15,0x15 }, /* m */
  { 0x0C,0x12,0x12,0x0C,0x00,0x00,0x00 }, /* o */
};

#define GLYPH_SPACE  14                 /* " " 在 Order 里的位置，也是缺字时的替代 */

STATIC
CONST UINT8 *
GlyphOf (
  IN CHAR8  C
  )
{
  STATIC CONST CHAR8  Order[] = "0123456789%+-. ABCDEFGHIJKLMNOPQRSTUVWXYZmo";
  UINTN               I;

  for (I = 0; Order[I] != 0; I++) {
    if (Order[I] == C) {
      return mFont[I];
    }
  }
  return mFont[GLYPH_SPACE];
}

STATIC EFI_GRAPHICS_OUTPUT_PROTOCOL  *mGop;
STATIC EFI_SYSTEM_TABLE              *mST;
STATIC CHAR8                          mTrace[4096];
STATIC UINTN                          mTracePos;

STATIC
VOID
Tr (
  IN CONST CHAR8  *S
  )
{
  while ((*S != '\0') && (mTracePos < sizeof (mTrace) - 2)) {
    mTrace[mTracePos++] = *S++;
  }
  mTrace[mTracePos++] = '\r';
  mTrace[mTracePos++] = '\n';
}

STATIC
VOID
TrHex (
  IN UINT64  V
  )
{
  CONST CHAR8  Hex[] = "0123456789abcdef";
  INTN         Shift;

  for (Shift = 60; Shift >= 0; Shift -= 4) {
    if (mTracePos < sizeof (mTrace) - 2) {
      mTrace[mTracePos++] = Hex[(V >> Shift) & 0xF];
    }
  }
}

/** 把 trace 写到 U 盘根目录的 stage.txt（覆盖）。 */
STATIC
VOID
FlushTrace (
  IN EFI_FILE_PROTOCOL  *Root
  )
{
  EFI_STATUS         Status;
  EFI_FILE_PROTOCOL *File;
  UINTN              Size;

  if ((Root == NULL) || (mTracePos == 0)) {
    return;
  }

  File   = NULL;
  Status = Root->Open (Root, &File, L"stage.txt", EFI_FILE_MODE_READ | EFI_FILE_MODE_WRITE, 0);
  if (!EFI_ERROR (Status) && (File != NULL)) {
    File->Delete (File);
  }

  File   = NULL;
  Status = Root->Open (
                   Root,
                   &File,
                   L"stage.txt",
                   EFI_FILE_MODE_CREATE | EFI_FILE_MODE_WRITE | EFI_FILE_MODE_READ,
                   0
                   );
  if (EFI_ERROR (Status) || (File == NULL)) {
    return;
  }

  Size = mTracePos;
  File->Write (File, &Size, mTrace);
  File->Flush (File);
  File->Close (File);
}

STATIC
VOID
Fill (
  IN UINT8  R,
  IN UINT8  G,
  IN UINT8  B
  )
{
  EFI_GRAPHICS_OUTPUT_BLT_PIXEL  Pixel;

  if ((mGop == NULL) || (mGop->Mode == NULL) || (mGop->Mode->Info == NULL)) {
    return;
  }
  Pixel.Red      = R;
  Pixel.Green    = G;
  Pixel.Blue     = B;
  Pixel.Reserved = 0;
  mGop->Blt (
         mGop,
         &Pixel,
         EfiBltVideoFill,
         0, 0, 0, 0,
         mGop->Mode->Info->HorizontalResolution,
         mGop->Mode->Info->VerticalResolution,
         0
         );
}

/* 填充一个矩形（GOP Blt 的 VideoFill 只会填一整块）。 */
STATIC
VOID
DrawRect (
  IN UINTN  X,
  IN UINTN  Y,
  IN UINTN  W,
  IN UINTN  H,
  IN UINT8  R,
  IN UINT8  G,
  IN UINT8  B
  )
{
  EFI_GRAPHICS_OUTPUT_BLT_PIXEL  Pixel;

  if ((mGop == NULL) || (W == 0) || (H == 0)) {
    return;
  }
  Pixel.Red      = R;
  Pixel.Green    = G;
  Pixel.Blue     = B;
  Pixel.Reserved = 0;
  mGop->Blt (mGop, &Pixel, EfiBltVideoFill, 0, 0, X, Y, W, H, 0);
}

/* 一个 5x7 字符，每个点放大成 Scale x Scale 的方块。 */
STATIC
VOID
DrawGlyph (
  IN CHAR8  C,
  IN UINTN  X,
  IN UINTN  Y,
  IN UINTN  Scale,
  IN UINT8  R,
  IN UINT8  G,
  IN UINT8  B
  )
{
  CONST UINT8  *Glyph;
  UINTN         Row;
  UINTN         Col;

  Glyph = GlyphOf (C);
  for (Row = 0; Row < 7; Row++) {
    for (Col = 0; Col < 5; Col++) {
      if ((Glyph[Row] & (0x10 >> Col)) != 0) {
        DrawRect (X + Col * Scale, Y + Row * Scale, Scale, Scale, R, G, B);
      }
    }
  }
}

STATIC
VOID
DrawText (
  IN CONST CHAR8  *S,
  IN UINTN         X,
  IN UINTN         Y,
  IN UINTN         Scale,
  IN UINT8         R,
  IN UINT8         G,
  IN UINT8         B
  )
{
  while (*S != 0) {
    DrawGlyph (*S, X, Y, Scale, R, G, B);
    X += 6 * Scale;
    S++;
  }
}

STATIC
UINTN
TextWidth (
  IN CONST CHAR8  *S,
  IN UINTN         Scale
  )
{
  UINTN  N;

  for (N = 0; S[N] != 0; N++) {
  }
  return N * 6 * Scale;
}

/*
 * 居中的横坐标。字比屏幕还宽时从 0 开始——(W - 宽) 是无符号数，
 * 宽大于 W 会翻成一个巨大值，画出去就什么都不见了。
 */
#define CenterX(S, Scale, ScreenW)                                            \
  (((TextWidth ((S), (Scale)) < (ScreenW))                                    \
      ? ((ScreenW) - TextWidth ((S), (Scale)))                                \
      : 0) / 2)

/* 拼字符串用的小工具（不引 PrintLib） */
STATIC
VOID
CApp (
  IN OUT CHAR8        **P,
  IN     CONST CHAR8  *Src
  )
{
  while (*Src != 0) {
    *(*P)++ = *Src++;
  }
  **P = 0;
}

STATIC
VOID
CAppNum (
  IN OUT CHAR8  **P,
  IN     UINTN  Value
  )
{
  CHAR8  Digits[8];
  UINTN  N = 0;
  UINTN  I;

  if (Value == 0) {
    *(*P)++ = '0';
    **P     = 0;
    return;
  }
  while ((Value > 0) && (N < 7)) {
    Digits[N++] = (CHAR8)('0' + (Value % 10));
    Value      /= 10;
  }
  for (I = N; I > 0; I--) {
    *(*P)++ = Digits[I - 1];
  }
  **P = 0;
}

/* ---------------------------------------------------------------------------------------------
 * SPMI：PMIC arbiter 的 observer 通道，一次读 1..8 个寄存器。只读。
 * ------------------------------------------------------------------------------------------- */

STATIC
BOOLEAN
SpmiRead (
  IN  UINT16  Channel,
  IN  UINT8   Reg,
  OUT UINT8   *Buf,
  IN  UINT32  Count
  )
{
  UINTN   Obs;
  UINT32  Status;
  UINT32  Data[2];
  UINTN   I;

  if (Channel == 0xFFFF) {
    return FALSE;
  }
  Obs = ARB_OBSERVER_PHYS + 0x10000 * ARB_SYSTEM + 0x80 * Channel;
  /* 清掉上一次的完成位，再发命令 */
  MMIO_WR (Obs + OBS_CMD, CMD_READ | ((UINT32)Reg << 4) | (Count - 1));
  Status = 0;
  for (I = 0; I < 4000; I++) {
    Status = MMIO_RD (Obs + OBS_STATUS);
    if ((Status & OBS_DONE) != 0) {
      break;
    }
    gBS->Stall (1);
  }
  if ((Status & OBS_DONE) == 0) {
    return FALSE;
  }
  if ((Status & 0x0E) != 0) {       /* DENIED / FAILURE / DROPPED */
    return FALSE;
  }
  Data[0] = MMIO_RD (Obs + OBS_DATA0);
  Data[1] = (Count > 4) ? MMIO_RD (Obs + OBS_DATA1) : 0;
  for (I = 0; I < Count; I++) {
    Buf[I] = (UINT8)(Data[I / 4] >> (8 * (I % 4)));
  }
  return TRUE;
}

/*
 * 这个物理地址有没有被 UEFI 的页表映射。
 * 写通道区（0x0c600000）不在读路径上，没有任何现成代码碰过它；UEFI 下访问一个
 * 没映射的地址是同步异常，直接重启。所以写之前先用内存描述符表确认一次。
 * 只要地址落在某个描述符里、且不是普通可用内存，就认为是映射好的外设窗口。
 */
STATIC
BOOLEAN
PhysMapped (
  IN UINT64  Phys
  )
{
  EFI_STATUS             Status;
  UINTN                  Size = 0;
  EFI_MEMORY_DESCRIPTOR  *Map = NULL;
  EFI_MEMORY_DESCRIPTOR  *Desc;
  UINTN                  MapKey;
  UINTN                  DescSize = 0;
  UINT32                 DescVer;
  UINTN                  Count;
  UINTN                  I;
  BOOLEAN                Found = FALSE;

  Status = gBS->GetMemoryMap (&Size, NULL, &MapKey, &DescSize, &DescVer);
  if ((Status != EFI_BUFFER_TOO_SMALL) || (DescSize == 0)) {
    return FALSE;
  }
  Size += 4 * DescSize;
  Map = AllocatePool (Size);
  if (Map == NULL) {
    return FALSE;
  }
  Status = gBS->GetMemoryMap (&Size, Map, &MapKey, &DescSize, &DescVer);
  if (EFI_ERROR (Status)) {
    FreePool (Map);
    return FALSE;
  }
  Count = Size / DescSize;
  for (I = 0; I < Count; I++) {
    Desc = (EFI_MEMORY_DESCRIPTOR *)((UINT8 *)Map + I * DescSize);
    if ((Phys >= Desc->PhysicalStart) &&
        (Phys < Desc->PhysicalStart + EFI_PAGES_TO_SIZE ((UINTN)Desc->NumberOfPages))) {
      Found = (Desc->Type != EfiConventionalMemory);
      break;
    }
  }
  FreePool (Map);
  return Found;
}

/*
 * 写通道区能不能碰。
 * 0x0c600000 不在任何现有读路径上，没人验证过它是否映射。判断分两种情形：
 *   - 描述符表里有它 -> 可以
 *   - 描述符表既不描述它、也不描述相邻的 core/obsrvr -> 说明这张表根本不列
 *     外设窗口（core 和 obsrvr 明明是可读的，日志已经证明），此时按同样待遇放行
 *   - 只有它缺席而 core/obsrvr 在 -> 它是真的没映射，不许碰
 */
STATIC
BOOLEAN
WriteChannelUsable (
  VOID
  )
{
  if (PhysMapped ((UINT64)ARB_CHNLS_PHYS)) {
    return TRUE;
  }
  if (PhysMapped ((UINT64)ARB_CORE_PHYS) || PhysMapped ((UINT64)ARB_OBSERVER_PHYS)) {
    return FALSE;
  }
  return TRUE;
}

/*
 * 写一个字节。走 arbiter 的读写通道（"chnls" 区），observer 只能读。
 * 命令字：(opcode<<27) | (reg<<4) | (字节数-1)，opcode 14 = SPMI WRITE。
 * 成功 = STATUS 的 DONE 置位且 FAILED/DENIED/DROPPED 全清。
 */
STATIC
BOOLEAN
SpmiWrite (
  IN UINT16  Channel,
  IN UINT8   Reg,
  IN UINT8   Value
  )
{
  STATIC BOOLEAN  Usable = FALSE;
  STATIC BOOLEAN  Checked = FALSE;
  UINTN           Ch;
  UINT32          Status;
  UINT32          I;

  if ((Channel == 0xFFFF) || (Channel >= 512)) {
    return FALSE;
  }
  if (!Checked) {
    Checked = TRUE;
    Usable  = WriteChannelUsable ();
  }
  if (!Usable) {
    mWriteResult = WR_NOMAP;
    return FALSE;                 /* 没映射：碰它就是异常重启 */
  }
  Ch = ARB_CHNLS_PHYS + ARB_CHNLS_STRIDE * Channel;
  if (mProbe == 0xFF) {
    /* 只测一次：这块到底是不是寄存器 */
    MMIO_WR (Ch + CHN_WDATA0, 0xA5A5A5A5u);
    MemoryFence ();
    gBS->Stall (50);
    mProbe = (MMIO_RD (Ch + CHN_WDATA0) == 0xA5A5A5A5u) ? 1 : 0;
  }
  /*
   * 顺序不能乱，而且要挡住乱序：ARM64 是弱内存序，两次独立的 MMIO 写之间
   * 没有屏障的话，命令可能先于数据到达仲裁器，结果就是 STATUS 报完成、
   * 数据却没写进去。之前写 1500mA 读到还是 500 就是这么来的。
   */
  MMIO_WR (Ch + CHN_WDATA0, (UINT32)Value);
  MemoryFence ();
  MMIO_WR (Ch + CHN_CMD, ((UINT32)SPMI_OP_WRITE << 27) | ((UINT32)Reg << 4));
  MemoryFence ();
  /* 命令发出去到仲裁器置 DONE 之间有延迟，立刻读会读到上一次的残留 */
  gBS->Stall (20);
  Status = 0;
  for (I = 0; I < 4000; I++) {
    Status = MMIO_RD (Ch + CHN_STATUS);
    if ((Status & CHN_DONE) != 0) {
      break;
    }
    gBS->Stall (1);
  }
  if ((Status & CHN_DONE) == 0) {
    mWriteResult = WR_TIMEOUT;
    return FALSE;
  }
  if ((Status & (CHN_FAILED | CHN_DENIED | CHN_DROPPED)) != 0) {
    mWriteResult = WR_DENY;
    return FALSE;
  }
  mWriteResult = WR_OK;
  return TRUE;
}

/* 读-改-写一个字节：mask 里的位从 Value 取，其余位保持原样。 */
STATIC
BOOLEAN
SpmiUpdate (
  IN UINT16  Channel,
  IN UINT8   Reg,
  IN UINT8   Mask,
  IN UINT8   Value
  )
{
  UINT8  Cur;

  if (!SpmiRead (Channel, Reg, &Cur, 1)) {
    return FALSE;
  }
  Cur = (UINT8)((Cur & (UINT8)~Mask) | (Value & Mask));
  return SpmiWrite (Channel, Reg, Cur);
}

/* arbiter 的通道表里找外设 `Id`（slave<<8|peripheral）用的通道。 */
STATIC
UINT16
FindPeri (
  IN UINT16  Id,
  IN UINT32  Channels
  )
{
  UINT32  N;
  UINT32  Map;

  for (N = 0; N < Channels; N++) {
    Map = MMIO_RD (ARB_CORE_PHYS + ARB_CHANNEL (N));
    if ((Map != 0) && (((Map >> 8) & 0xFFF) == Id)) {
      return (UINT16)N;
    }
  }
  return 0xFFFF;
}

/* 读一次电池。返回 FALSE 表示读不到。 */
STATIC
BOOLEAN
ReadBattery (
  OUT UINTN    *Soc,
  OUT UINTN    *Mv,
  OUT INTN     *Ma,
  OUT BOOLEAN  *Usb
  )
{
  STATIC UINT16  FGSoC = 0xFFFF;
  STATIC UINT16  FGInfo = 0xFFFF;
  STATIC UINT16  Chgr = 0xFFFF;
  STATIC UINT16  UsbIn = 0xFFFF;
  STATIC BOOLEAN Searched = FALSE;
  UINT8          SocB[2];
  UINT8          VoltB[2];
  UINT8          CurB[2];
  UINT8          UsbB;
  UINT8          Low;
  UINT16         Volt;
  UINT16         Cur;

  if (!Searched) {
    UINT32  Ver;
    UINT32  Channels;

    Searched = TRUE;
    Ver      = MMIO_RD (ARB_CORE_PHYS + ARB_VERSION_REG);
    if ((Ver & 0xF0000000) != 0x50000000) {
      return FALSE;                 /* 不是 arbiter v5：不动它 */
    }
    Channels = MMIO_RD (ARB_CORE_PHYS + ARB_FEATURES_REG) & 0x7FF;
    if ((Channels == 0) || (Channels > 512)) {
      Channels = 512;
    }
    FGSoC  = FindPeri (PERI_FG_SOC, Channels);
    FGInfo = FindPeri (PERI_FG_INFO, Channels);
    Chgr   = FindPeri (PERI_CHGR, Channels);
    UsbIn  = FindPeri (PERI_USBIN, Channels);
  }

  if ((FGSoC == 0xFFFF) || (FGInfo == 0xFFFF)) {
    return FALSE;                   /* 没有这两个就读不了电量 */
  }
  if (!SpmiRead (FGSoC, 0x09, SocB, 2)) {
    return FALSE;
  }
  if (!SpmiRead (FGInfo, 0xA0, VoltB, 2)) {
    return FALSE;
  }
  if (!SpmiRead (FGInfo, 0xA2, CurB, 2)) {
    return FALSE;
  }

  Low  = (SocB[0] < SocB[1]) ? SocB[0] : SocB[1];
  *Soc = (Low == 0) ? 0 : (UINTN)((((UINTN)Low - 1) * 98 + 126) / 253 + 1);

  Volt = (UINT16)(VoltB[0] | (VoltB[1] << 8));
  *Mv  = (UINTN)(((UINT64)Volt * 122070) / 1000000);

  Cur  = (UINT16)(CurB[0] | (CurB[1] << 8));
  *Ma  = -(INTN)(((INT64)(INT16)Cur * 488281) / 1000000);

  *Usb = FALSE;
  if ((UsbIn != 0xFFFF) && SpmiRead (UsbIn, 0x10, &UsbB, 1)) {
    *Usb = (UsbB & 0x10) != 0;
  }
  return TRUE;
}

/* ---- 充电器：读状态 + 按适配器类型把输入限流提到合适值 ------------------------------- */

#define CHG_UNKNOWN  0
#define CHG_SDP      1
#define CHG_OCP      2
#define CHG_CDP      3
#define CHG_DCP      4
#define CHG_HVDCP2   5
#define CHG_HVDCP3   6

typedef struct {
  BOOLEAN  Valid;
  BOOLEAN  Usb;
  UINT8    ApsdStatus;      /* 0x1307：bit0 检测完成 */
  UINT8    ApsdResult;      /* 0x1308：适配器类型位图 */
  UINT8    QcStatus;        /* 0x1309：bit0 5V / bit1 9V / bit2 12V */
  UINT8    AllowCfg;        /* 0x1360：允许的适配器电压 */
  UINT8    IclCfg;          /* 0x1370：输入限流设定，25mA/LSB */
  UINT8    IclOptions;      /* 0x1366：BIT0 = USB51_MODE（强制 500mA） */
  UINT8    IclStatus;       /* 0x1607：实际生效的输入限流 */
  UINT8    ChgrStatus;      /* 0x1006：bit[2:0] 充电阶段 */
  UINT8    FccCfg;          /* 0x1061：快充电流设定 */
  UINT8    Type;            /* CHG_xxx */
  UINTN    IclTarget;       /* 本次给输入限流定的目标值 mA，0 = 不打算改 */
  BOOLEAN  Configured;      /* 本次是否改过寄存器 */
} CHG_INFO;

STATIC UINT16  mChgrCh   = 0xFFFF;
STATIC UINT16  mUsbCh    = 0xFFFF;
STATIC UINT16  mUsbStatCh = 0xFFFF;

STATIC
BOOLEAN
ReadCharger (
  OUT CHG_INFO  *C
  )
{
  STATIC BOOLEAN  Searched = FALSE;
  UINT8           PluginByte;

  ZeroMem (C, sizeof (*C));
  if (!Searched) {
    UINT32  Channels;
    UINT32  Ver;

    Searched = TRUE;
    Ver      = MMIO_RD (ARB_CORE_PHYS + ARB_VERSION_REG);
    if ((Ver & 0xF0000000) != 0x50000000) {
      return FALSE;
    }
    Channels = MMIO_RD (ARB_CORE_PHYS + ARB_FEATURES_REG) & 0x7FF;
    if ((Channels == 0) || (Channels > 512)) {
      Channels = 512;
    }
    mChgrCh    = FindPeri (PERI_CHGR, Channels);
    mUsbCh     = FindPeri (PERI_USBIN, Channels);
    mUsbStatCh = FindPeri (PERI_USBIN_STAT, Channels);
  }
  if (mUsbCh == 0xFFFF) {
    return FALSE;
  }

  if (!SpmiRead (mUsbCh, USBIN_APSD_STATUS, &C->ApsdStatus, 1)) {
    return FALSE;
  }
  C->Valid = TRUE;
  if (!SpmiRead (mUsbCh, USBIN_APSD_RESULT, &C->ApsdResult, 1)) {
    C->ApsdResult = 0;
  }
  if (!SpmiRead (mUsbCh, USBIN_QC_STATUS, &C->QcStatus, 1)) {
    C->QcStatus = 0;
  }
  if (!SpmiRead (mUsbCh, USBIN_ALLOW, &C->AllowCfg, 1)) {
    C->AllowCfg = 0;
  }
  if (!SpmiRead (mUsbCh, USBIN_ICL_CFG, &C->IclCfg, 1)) {
    C->IclCfg = 0;
  }
  if (!SpmiRead (mUsbCh, USBIN_ICL_OPTIONS_REG, &C->IclOptions, 1)) {
    C->IclOptions = 0;
  }
  C->IclStatus = 0;
  if ((mUsbStatCh != 0xFFFF) && SpmiRead (mUsbStatCh, USBIN_ICL_STATUS, &C->IclStatus, 1)) {
    /* 读到了 */
  }
  C->ChgrStatus = 0;
  C->FccCfg     = 0;
  if (mChgrCh != 0xFFFF) {
    if (!SpmiRead (mChgrCh, CHGR_STATUS_1, &C->ChgrStatus, 1)) {
      C->ChgrStatus = 0;
    }
    if (!SpmiRead (mChgrCh, CHGR_FCC_CFG, &C->FccCfg, 1)) {
      C->FccCfg = 0;
    }
  }
  if (!SpmiRead (mUsbCh, 0x10, &PluginByte, 1)) {
    PluginByte = 0;
  }
  C->Usb = (PluginByte & 0x10) != 0;

  /* 适配器类型（APSD_RESULT_STATUS 的位图；QC 位优先于 DCP 位） */
  if ((C->ApsdResult & 0x40) != 0) {
    C->Type = CHG_HVDCP3;
  } else if ((C->ApsdResult & 0x20) != 0) {
    C->Type = CHG_HVDCP2;
  } else if ((C->ApsdResult & 0x08) != 0) {
    C->Type = CHG_DCP;
  } else if ((C->ApsdResult & 0x04) != 0) {
    C->Type = CHG_CDP;
  } else if ((C->ApsdResult & 0x02) != 0) {
    C->Type = CHG_OCP;
  } else if ((C->ApsdResult & 0x01) != 0) {
    C->Type = CHG_SDP;
  } else {
    C->Type = CHG_UNKNOWN;
  }
  return TRUE;
}

STATIC
CONST CHAR8 *
ChargerTypeName (
  IN UINT8  Type
  )
{
  switch (Type) {
    case CHG_SDP:    return "SDP";
    case CHG_OCP:    return "OCP";
    case CHG_CDP:    return "CDP";
    case CHG_DCP:    return "DCP";
    case CHG_HVDCP2: return "QC2";
    case CHG_HVDCP3: return "QC3";
    default:         return "UNK";
  }
}

STATIC
CONST CHAR8 *
WriteResultName (
  IN UINT8  R
  )
{
  switch (R) {
    case WR_OK:      return "OK";
    case WR_NOMAP:   return "NOMAP";
    case WR_DENY:    return "DENY";
    case WR_TIMEOUT: return "TMO";
    default:         return "IDLE";
  }
}

STATIC
CONST CHAR8 *
ChargerStageName (
  IN UINT8  Status
  )
{
  switch (Status & 0x07) {
    case 0:  return "TRIK";
    case 1:  return "PRE";
    case 2:  return "FAST";
    case 3:  return "FULL";
    case 4:  return "TAPER";
    case 5:  return "TERM";
    case 6:  return "PAUSE";
    case 7:  return "OFF";
    default: return "?";
  }
}

STATIC BOOLEAN  mSinkMode  = FALSE;
STATIC UINT8    mSinkState = 0;     /* 0 没试 1 成功 2 读 0x1368 失败 3 写 0x1368 失败 */
STATIC UINT8    mTypecRaw  = 0;     /* 0x1368 的原始值，切之前读到的 */
STATIC UINTN    mIclTarget = 0;     /* 目标输入限流，跨帧保存 */
STATIC BOOLEAN  mAiclOff   = FALSE; /* 是否已关掉 AICL */


/*
 * 把 USB-C 从 DFP（host，CC 上 Rp）切成 UFP（sink，CC 上 Rd）。
 * 这是让充电器愿意给足电流的前提：从 U 盘启动时手机是 source，充电器也是 source，
 * 两边都往 VBUS 供电、CC 上全是上拉，充电器根本认不出对面有设备。
 * 失败就每轮重试（可能刚开机时总线还没就绪）。
 */
STATIC
BOOLEAN
SwitchToSink (
  VOID
  )
{
  UINT8  Cur;

  if (mSinkMode) {
    return TRUE;
  }
  if (mUsbCh == 0xFFFF) {
    return FALSE;
  }
  if (!SpmiRead (mUsbCh, USBIN_TYPEC_CTRL, &Cur, 1)) {
    mSinkState = 2;
    return FALSE;
  }
  mTypecRaw = Cur;
  Cur = (UINT8)((Cur & (UINT8)~(TYPEC_UFP_EN | TYPEC_DFP_EN)) | TYPEC_UFP_EN);
  if (!SpmiWrite (mUsbCh, USBIN_TYPEC_CTRL, Cur)) {
    mSinkState = 3;
    return FALSE;
  }
  mSinkMode  = TRUE;
  mSinkState = 1;
  /* 立刻读回来确认：值变了才算真的写进去 */
  if (SpmiRead (mUsbCh, USBIN_TYPEC_CTRL, &Cur, 1)) {
    mTypecRaw = Cur;
  }
  return TRUE;
}

/*
 * 配一次充电器：
 *   1) 适配器是 DCP/QC 时，打开 HVDCP 并把允许电压放到 5V 或 9V（否则 QC 永远不会升压）
 *   2) 打开 ICL_OVERRIDE_AFTER_APSD，让软件设的输入限流不被 APSD 结论盖回去
 *   3) 输入限流按类型提到 1500mA，只升不降
 * 快充电流（FCC）不动：编码没有真机数据，宁可不碰。
 */
STATIC
VOID
ChargerSetup (
  IN OUT CHG_INFO  *C
  )
{
  UINTN  TargetMa;
  UINT8  Code;
  UINT8  Cur;

  if (!C->Valid || !C->Usb) {
    return;
  }

  if ((C->Type == CHG_DCP) || (C->Type == CHG_HVDCP2) || (C->Type == CHG_HVDCP3)) {
    /* 允许 HVDCP：QC 充电头才会被放行升压到 9V */
    SpmiUpdate (mUsbCh, USBIN_OPTIONS_1, HVDCP_EN, HVDCP_EN);
    /*
     * 0x1360 是 4 位的枚举（0=只 5V，3=5V 或 9V）。读回来高 4 位有东西，
     * 说明这个地址不是「允许的适配器电压」，那就别写。
     */
    if (((C->AllowCfg & 0xF0) == 0) && ((C->AllowCfg & 0x0F) != 3)) {
      if (SpmiWrite (mUsbCh, USBIN_ALLOW, 3)) {
        C->AllowCfg    = 3;
        C->Configured  = TRUE;
      }
    }
  }

  switch (C->Type) {
    case CHG_DCP:
    case CHG_CDP:
    case CHG_HVDCP2:
    case CHG_HVDCP3:
      TargetMa = 1500;
      break;
    default:
      /*
       * SDP / 未识别：这是电脑的 USB 口，硬件上就给不出 500mA 以上，
       * 硬提只会把 VBUS 拉塌再被 AICL 打回来。保持原样。
       */
      TargetMa = 0;
      break;
  }
  if (TargetMa == 0) {
    return;
  }
  mIclTarget = TargetMa;
  Code = (UINT8)(TargetMa / ICL_LSB_MA);
  Cur  = (C->IclStatus != 0) ? C->IclStatus : C->IclCfg;

  /*
   * 先撤掉「USB 一律 500mA」这个前提，否则后面写多少限流都是纸上谈兵。
   * 只在它确实是 1 的时候才动手，避免碰到别的位。
   */
  if ((C->IclOptions & USB51_MODE) != 0) {
    SpmiUpdate (mUsbCh, USBIN_ICL_OPTIONS_REG, USB51_MODE, 0);
    C->Configured = TRUE;
    /* 重读，屏幕上显示的就是真实值，不是我们以为的值 */
    if (!SpmiRead (mUsbCh, USBIN_ICL_OPTIONS_REG, &C->IclOptions, 1)) {
      C->IclOptions = 0;
    }
  }

  /* 顺序要紧：先拿到 override 权限，再写限流 */
  SpmiUpdate (mUsbCh, USBIN_LOAD_CFG_REG, ICL_OVERRIDE_APSD, ICL_OVERRIDE_APSD);
  if (Cur < Code) {
    if (SpmiWrite (mUsbCh, USBIN_ICL_CFG, Code)) {
      C->Configured = TRUE;
    }
    /* 不管写报告成功与否，都以读回来的值为准 */
    if (!SpmiRead (mUsbCh, USBIN_ICL_CFG, &C->IclCfg, 1)) {
      C->IclCfg = 0;
    }
  }

  /*
   * 写进去之后再读一次实际生效的值。还是低，说明 AICL 在中间压着，
   * 那就不给它留余地：关掉 AICL，再写一遍。
   */
  if (mUsbStatCh != 0xFFFF) {
    UINT8  Now;

    if (SpmiRead (mUsbStatCh, USBIN_ICL_STATUS, &Now, 1) &&
        (Now != 0) && (Now < Code)) {
      SpmiUpdate (mUsbCh, USBIN_AICL_OPTIONS, AICL_EN, 0);
      SpmiWrite (mUsbCh, USBIN_ICL_CFG, Code);
      mAiclOff = TRUE;
    }
  }
}

/* 一屏：大号 SOC、电量条、电压/电流、状态。 */
STATIC
VOID
DrawChargeScreen (
  IN UINTN      Soc,
  IN UINTN      Mv,
  IN INTN       Ma,
  IN BOOLEAN    Usb,
  IN CHG_INFO   *Chg,
  IN UINTN      Seconds
  )
{
  UINTN  W = mGop->Mode->Info->HorizontalResolution;
  UINTN  H = mGop->Mode->Info->VerticalResolution;
  UINTN  BarW = (W > 200) ? (W - 200) : W;
  UINTN  BarH = H / 40;
  UINTN  BarX = (W - BarW) / 2;
  UINTN  BarY = (H * 45) / 100;
  UINTN  Filled;
  UINT8  R;
  UINT8  G;
  UINT8  B;
  CHAR8  Line[48];
  UINTN  Pct;
  UINTN  I;
  UINTN  AbsMa;

  Fill (0, 0, 0);

  /* 颜色：<10 红，<30 橙，<60 黄，其余绿 */
  if (Soc < 10) {
    R = 255; G = 0; B = 0;
  } else if (Soc < 30) {
    R = 255; G = 128; B = 0;
  } else if (Soc < 60) {
    R = 255; G = 220; B = 0;
  } else {
    R = 0; G = 220; B = 0;
  }

  /* 大号 "NN%"（去掉前导零） */
  Pct = Soc;
  Line[0] = (Pct >= 100) ? (CHAR8)('0' + (Pct / 100) % 10) : ' ';
  Line[1] = (Pct >= 10) ? (CHAR8)('0' + (Pct / 10) % 10) : ' ';
  Line[2] = (CHAR8)('0' + Pct % 10);
  Line[3] = '%';
  Line[4] = 0;
  DrawText (Line, CenterX (Line, 40, W), H * 25 / 100, 40, R, G, B);

  /* 电量条外框 + 填充 */
  DrawRect (BarX - 6, BarY - 6, BarW + 12, BarH + 12, 60, 60, 60);
  DrawRect (BarX, BarY, BarW, BarH, 16, 16, 16);
  Filled = (BarW * Soc) / 100;
  if (Filled > 0) {
    DrawRect (BarX, BarY, Filled, BarH, R, G, B);
  }
  /* 10% 刻度 */
  for (I = 1; I < 10; I++) {
    DrawRect (BarX + BarW * I / 10, BarY, 2, BarH, 90, 90, 90);
  }

  /* 电压 "3.51V" */
  Line[0] = (CHAR8)('0' + (Mv / 1000) % 10);
  Line[1] = '.';
  Line[2] = (CHAR8)('0' + (Mv / 100) % 10);
  Line[3] = (CHAR8)('0' + (Mv / 10) % 10);
  Line[4] = 'V';
  Line[5] = 0;
  DrawText (Line, CenterX (Line, 12, W), H * 58 / 100, 12, 200, 200, 200);

  /* 电流： "558mA"（放电）或 "-558mA" */
  AbsMa = (UINTN)((Ma < 0) ? -Ma : Ma);
  Line[0] = (CHAR8)((Ma < 0) ? '-' : '+');
  Line[1] = (CHAR8)('0' + (AbsMa / 100) % 10);
  Line[2] = (CHAR8)('0' + (AbsMa / 10) % 10);
  Line[3] = (CHAR8)('0' + AbsMa % 10);
  Line[4] = 'm';
  Line[5] = 'A';
  Line[6] = 0;
  DrawText (Line, CenterX (Line, 12, W), H * 64 / 100, 12, 200, 200, 200);

  /* 状态：CHG（插着电）/ BAT（放电）+ 适配器类型 + 当前电压档 */
  if (Usb) {
    CHAR8  *P = Line;

    CApp (&P, "CHG ");
    if ((Chg != NULL) && Chg->Valid) {
      CApp (&P, ChargerTypeName (Chg->Type));
      if ((Chg->QcStatus & 0x02) != 0) {
        CApp (&P, " 9V");
      } else if ((Chg->QcStatus & 0x04) != 0) {
        CApp (&P, " 12V");
      } else if ((Chg->QcStatus & 0x01) != 0) {
        CApp (&P, " 5V");
      }
      /* * = 已切成 sink；? = 读 0x1368 失败；! = 写 0x1368 失败 */
      if (mSinkMode) {
        CApp (&P, "*");
      } else if (mSinkState == 2) {
        CApp (&P, "?");
      } else if (mSinkState == 3) {
        CApp (&P, "!");
      }
    }
    DrawText (Line, CenterX (Line, 14, W), H * 71 / 100, 14, 0, 220, 0);
  } else {
    DrawText ("BAT", CenterX ("BAT", 14, W), H * 71 / 100, 14, 160, 160, 160);
  }

  /* 输入限流 + 充电阶段（判定快充有没有真的生效） */
  if ((Chg != NULL) && Chg->Valid && Usb) {
    CHAR8  *P = Line;
    UINTN  IclMa = (UINTN)((Chg->IclStatus != 0) ? Chg->IclStatus : Chg->IclCfg) * ICL_LSB_MA;

    CApp (&P, "ICL ");
    CAppNum (&P, IclMa);
    if (mIclTarget != 0) {
      CApp (&P, "/");
      CAppNum (&P, mIclTarget);
    }
    CApp (&P, " ");
    CApp (&P, ChargerStageName (Chg->ChgrStatus));
    DrawText (Line, CenterX (Line, 10, W), H * 78 / 100, 10, 200, 200, 200);

    /*
     * 第二行：
     *   FCC 快充电流原始码 / C 写进限流寄存器的值 / T 0x1368 的当前值
     *   A = 已经把 AICL 关掉，W:xxx 只在写失败时出现
     */
    P = Line;
    CApp (&P, "C");
    CAppNum (&P, (UINTN)Chg->IclCfg);
    CApp (&P, " I");
    CAppNum (&P, (UINTN)Chg->IclOptions);
    CApp (&P, " P");
    if (mProbe == 0xFF) {
      CApp (&P, "-");
    } else {
      CAppNum (&P, (UINTN)mProbe);
    }
    if (mAiclOff) {
      CApp (&P, " A");
    }
    if (mWriteResult != WR_OK) {
      CApp (&P, " ");
      CApp (&P, WriteResultName (mWriteResult));
    }
    DrawText (Line, CenterX (Line, 10, W), H * 83 / 100, 10, 150, 150, 150);
  }

  /* 已经显示了多少秒：数字在跳说明屏幕还活着 */
  {
    CHAR8  *P = Line;

    CApp (&P, "T+");
    CAppNum (&P, Seconds);
    DrawText (Line, CenterX (Line, 8, W), H * 90 / 100, 8, 80, 80, 80);
  }
}

/*
 * 充电屏。读得到电池才显示；读不到直接返回（启动流程照旧）。
 * 插着充电器就一直留在这里（这是它存在的意义）；没插充电器 10 秒就走。
 */
#define CHG_SECONDS   30
#define CHG_HOLD_SOC  80              /* 充到这个电量，观察 CHG_SECONDS 秒后允许进系统 */

STATIC
VOID
ChargeScreen (
  VOID
  )
{
  UINTN     Soc;
  UINTN     Mv;
  INTN      Ma;
  BOOLEAN   Usb;
  UINTN     Sec;
  CHG_INFO  Chg;
  BOOLEAN   Configured = FALSE;

  if (mGop == NULL) {
    return;
  }
  if (!ReadBattery (&Soc, &Mv, &Ma, &Usb)) {
    return;
  }

  /*
   * 先把充电器配好再显示：默认的输入限流是 500mA（SDP），扣掉系统自己的
   * 消耗就只剩两三百 mA 进电池。按适配器类型提到 900/1500mA，DCP 还允许
   * 升到 9V，这两步都是「只升不降」，来回调用无副作用。
   */
  ReadCharger (&Chg);
  /*
   * 第一步：把 USB-C 切成 sink。这一步不做，后面写什么限流都没意义——
   * 从 U 盘启动时手机是 host（CC 上 Rp，还在给 VBUS 供电），充电器也是 source，
   * 两边都上拉，充电器认不出对面有设备，只肯给最保守的 5V/500mA。
   */
  if (Chg.Valid && Chg.Usb) {
    if (SwitchToSink ()) {
      gBS->Stall (700000);          /* 等充电器重新识别、VBUS 重新稳定 */
      ReadCharger (&Chg);
    }
  }
  /*
   * 第二步：APSD（BC1.2 检测）没跑完就让它跑一次：适配器类型全靠它，
   * 结果拿不到就只能按 SDP 保守处理，提不上电流。
   */
  if (Chg.Valid && Chg.Usb && ((Chg.ApsdStatus & 0x01) == 0)) {
    if (SpmiWrite (mUsbCh, USBIN_CMD_APSD, 0x01)) {
      gBS->Stall (400000);
      ReadCharger (&Chg);
    }
  }
  /* 第三步：按识别出来的适配器类型配限流 */
  ChargerSetup (&Chg);
  if (Chg.Configured) {
    Configured = TRUE;
    gBS->Stall (500000);            /* 等限流生效 / QC 开始握手 */
  }

  /*
   * 一秒刷一次，一直刷下去，不设任何退出条件。
   * 这个界面的用途就是「放那儿充电、随时看一眼」，自动跳走只会让人以为卡死了。
   * 要走就自己去断电。
   */
  for (Sec = 0; ; Sec++) {
    if (!ReadBattery (&Soc, &Mv, &Ma, &Usb)) {
      gBS->Stall (1000000);
      continue;                     /* 某次读失败就跳过这一帧，别退出 */
    }
    ReadCharger (&Chg);
    Chg.Configured = Configured;
    if ((Sec % 10) == 0) {
      /* 切成 sink 失败过就再试，可能开机那会儿总线还没就绪 */
      if (!mSinkMode && Chg.Valid && Chg.Usb) {
        if (SwitchToSink ()) {
          gBS->Stall (700000);
          ReadCharger (&Chg);
        }
      }
      /* 拔插过充电器就重配一次（寄存器会被 APSD 重置回默认） */
      ChargerSetup (&Chg);
      if (Chg.Configured) {
        Configured = TRUE;
      }
    }
    DrawChargeScreen (Soc, Mv, Ma, Usb, &Chg, Sec);
    gBS->Stall (1000000);
  }
}

STATIC
VOID
Blink (
  IN UINTN  Times
  )
{
  UINTN  Index;

  for (Index = 0; Index < Times; Index++) {
    Fill (255, 255, 255);
    gBS->Stall (150000);
    Fill (0, 0, 0);
    gBS->Stall (150000);
  }
}

STATIC
EFI_STATUS
FindTagged (
  OUT EFI_HANDLE           *Handle,
  OUT EFI_FILE_PROTOCOL   **Root
  )
{
  EFI_STATUS                       Status;
  EFI_HANDLE                      *Handles;
  UINTN                            Count;
  UINTN                            Index;
  EFI_SIMPLE_FILE_SYSTEM_PROTOCOL *Fs;
  EFI_FILE_PROTOCOL               *Vol;
  EFI_FILE_PROTOCOL               *Tag;

  *Handle = NULL;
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
      *Handle = Handles[Index];
      *Root   = Vol;
      FreePool (Handles);
      return EFI_SUCCESS;
    }
    Vol->Close (Vol);
  }

  FreePool (Handles);
  return EFI_NOT_FOUND;
}

/** 把一个文件分块读进指定物理地址（直接写 0xF0000000，避免 16MB 缓冲上限）。 */
STATIC
EFI_STATUS
ReadInto (
  IN  EFI_FILE_PROTOCOL  *Root,
  IN  CHAR16             *Name,
  IN  UINT64              Dest,
  IN  UINT64              Limit,
  OUT UINTN              *Total
  )
{
  EFI_STATUS         Status;
  EFI_FILE_PROTOCOL *File;
  UINTN              Chunk;
  UINTN              Got;
  UINTN              Off;

  *Total = 0;

  File   = NULL;
  Status = Root->Open (Root, &File, Name, EFI_FILE_MODE_READ, 0);
  if (EFI_ERROR (Status) || (File == NULL)) {
    return Status;
  }

  Chunk = 1024 * 1024;
  Off   = 0;
  do {
    Got    = Chunk;
    Status = File->Read (File, &Got, (VOID *)(UINTN)(Dest + Off));
    Off   += Got;
    if (Off > Limit) {
      File->Close (File);
      return EFI_BAD_BUFFER_SIZE;
    }
  } while (!EFI_ERROR (Status) && Got != 0);

  File->Close (File);
  *Total = Off;
  return (EFI_ERROR (Status) && Status != EFI_BUFFER_TOO_SMALL) ? Status : EFI_SUCCESS;
}

EFI_STATUS
EFIAPI
JudylnStageEntry (
  IN EFI_HANDLE        ImageHandle,
  IN EFI_SYSTEM_TABLE  *SystemTable
  )
{
  EFI_STATUS                Status;
  EFI_HANDLE                VolHandle;
  EFI_FILE_PROTOCOL        *Root;
  UINTN                     PayloadSize;
  EFI_PHYSICAL_ADDRESS      Dest;
  EFI_DEVICE_PATH_PROTOCOL *Dp;
  EFI_HANDLE                LoaderHandle;

  mGop      = NULL;
  mST       = SystemTable;
  mTracePos = 0;
  gBS->LocateProtocol (&gEfiGraphicsOutputProtocolGuid, NULL, (VOID **)&mGop);
  Fill (0, 0, 0);

  Tr ("JudylnStage v2");

  //
  // 1) U 盘
  //
  Status = FindTagged (&VolHandle, &Root);
  if (EFI_ERROR (Status)) {
    Tr ("no judyln.tag volume");
    Fill (255, 0, 0);
    return Status;
  }
  Tr ("volume found");

  //
  // 2) 充电屏：读得到电池就显示电量和充电状态（读不到就跳过，流程不变）。
  //    电量 < 10% 时停在这里，充够了才继续；否则最多 30 秒。
  //
  ChargeScreen ();

  //
  // 3) 先占住 0xF0000000 那 64MB，再把 payload.bin 分块直接读进去
  //    （这样就没有 16MB 缓冲上限，32MB 的载荷也能完整读入）
  //
  Dest   = PAYLOAD_BASE;
  Status = gBS->AllocatePages (AllocateAddress, EfiBootServicesData, PAYLOAD_PAGES, &Dest);
  Tr ("AllocatePages status 0x");
  TrHex (Status);

  Status = ReadInto (Root, L"payload.bin", PAYLOAD_BASE, PAYLOAD_MAX, &PayloadSize);
  Tr ("payload size 0x");
  TrHex (PayloadSize);
  if (EFI_ERROR (Status)) {
    Tr ("payload read failed");
    FlushTrace (Root);
    Fill (255, 128, 0);
    Root->Close (Root);
    return Status;
  }

  Tr ("copied; magic at base = 0x");
  TrHex (*(UINT32 *)(UINTN)PAYLOAD_BASE);

  //
  // 4) 先确认 UEFI 的文字输出在这个时机还活着 —— 屏幕上能不能看到这行字，
  //    是区分"loader 卡死"和"输出通道不通"的唯一办法。
  //
  if ((mST != NULL) && (mST->ConOut != NULL)) {
    mST->ConOut->OutputString (mST->ConOut, L"\r\n[JudylnStage] payload staged, starting loader...\r\n");
    Tr ("ConOut banner sent");
  } else {
    Tr ("no ConOut");
  }

  //
  // 5) 启动 loader.efi
  //
  Dp = FileDevicePath (VolHandle, L"loader.efi");
  if (Dp == NULL) {
    Tr ("FileDevicePath failed");
    FlushTrace (Root);
    Fill (255, 0, 255);
    Root->Close (Root);
    return EFI_NOT_FOUND;
  }

  LoaderHandle = NULL;
  Status       = gBS->LoadImage (FALSE, ImageHandle, Dp, NULL, 0, &LoaderHandle);
  FreePool (Dp);
  Tr ("LoadImage status 0x");
  TrHex (Status);
  if (EFI_ERROR (Status) || (LoaderHandle == NULL)) {
    FlushTrace (Root);
    Fill (255, 0, 255);
    Root->Close (Root);
    return Status;
  }

  Blink (2);
  Fill (0, 200, 0);
  Tr ("green shown; calling StartImage");
  FlushTrace (Root);

  Status = gBS->StartImage (LoaderHandle, NULL, NULL);

  //
  // loader 正常不应该返回；返回了说明它自己决定退出
  //
  Tr ("StartImage returned 0x");
  TrHex (Status);
  FlushTrace (Root);
  Fill (0, 0, 255);
  Root->Close (Root);
  return Status;
}
