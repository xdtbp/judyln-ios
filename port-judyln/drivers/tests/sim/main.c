/*
 * SDHCI 寄存器模拟器回归（x86_64 宿主机运行）
 *
 * 目的：在没有 AArch64 工具链、没有真机的情况下，把
 *   SdhciInit / SdhciSendCommand / SdhciPioTransfer / SdhciMmcSelfTest
 * 这条链真正执行一遍。
 *
 * 它不验证"真硬件行为"，只验证代码逻辑自洽。
 */

#include <stdio.h>
#include <stdlib.h>
#include <string.h>

#include "sim_env.h"

/* ---- 测试主体 ---- */
static int gFail;

#define CHECK(cond, msg) do {                                   \
    if (cond) { printf ("[ok]   %s\n", msg); }                  \
    else      { printf ("[FAIL] %s\n", msg); gFail++; }         \
  } while (0)

int
main (void)
{
  SDHCI_HOST Host;
  EFI_STATUS Status;

  sim_reset ();

  printf ("=== SDHCI 模拟器回归 ===\n");

  memset (&Host, 0, sizeof (Host));
  Host.Base     = (UINTN)JUDYLN_SDCC2_BASE;
  Host.GccBase  = (UINTN)JUDYLN_GCC_BASE;
  Host.TlmmBase = (UINTN)JUDYLN_TLMM_BASE;

  Status = SdhciInit (&Host);
  CHECK (Status == EFI_SUCCESS, "SdhciInit 返回成功");
  CHECK (Host.Version == 0x0500, "读到 SDHCI 版本 0x0500");
  CHECK (Host.BaseClockHz == 200000000u, "CAP 解析出 base clock 200 MHz");
  CHECK (Host.CurrentClockHz == 400000u, "初始化时钟落在 400 kHz");

  /* 分频值应为 250：200MHz / (2*250) = 400kHz */
  {
    UINT16 Cc = MmioRead16 ((UINTN)JUDYLN_SDCC2_BASE + SDHCI_CLOCK_CONTROL);
    UINT32 Div = (((Cc >> 8) & 0xFF) << 2) | ((Cc >> 6) & 0x03);
    CHECK (Div == 250, "CLOCK_CONTROL 分频 = 250");
    CHECK (((Cc >> 8) & 0xFF) == (250 >> 2), "分频高位写在 bits[15:8]（不是整体塞进去）");
    CHECK (((Cc >> 6) & 0x03) == (250 & 0x03), "分频低 2 位写在 bits[7:6]");
    CHECK ((Cc & SDHCI_CLOCK_SD_EN) != 0, "SD 时钟已使能");
  }

  Status = SdhciSendCommand (&Host, 0, 0, SDHCI_CMD_RESP_NONE, 0, FALSE, NULL, NULL);
  CHECK (Status == EFI_SUCCESS, "CMD0 成功");

  {
    UINT32 Resp[4] = { 0 };
    Status = SdhciSendCommand (&Host, 8, 0x1AA, SDHCI_CMD_RESP_SHORT, 0, FALSE, NULL, Resp);
    CHECK (Status == EFI_SUCCESS, "CMD8 成功");
    CHECK ((Resp[0] & 0xFFF) == 0x1AA, "CMD8 短响应落在 Response[0] 且回显正确");
  }

  {
    UINT32 Resp[4] = { 0 };
    Status = SdhciSendCommand (&Host, 41, 0x40FF8000, SDHCI_CMD_RESP_SHORT, 0, FALSE, NULL, Resp);
    CHECK (Status == EFI_SUCCESS, "ACMD41 成功");
    CHECK ((Resp[0] & 0x80000000u) != 0, "OCR busy 位已清除");
  }

  {
    UINT32 Cid[4] = { 0 };
    Status = SdhciSendCommand (&Host, 2, 0, SDHCI_CMD_RESP_LONG, 0, FALSE, NULL, Cid);
    CHECK (Status == EFI_SUCCESS, "CMD2 成功");
    /*
     * 期望值按驱动注释里的排列公式从原始 4 字推出：
     *   Resp[0]=(r2>>24)|(r3<<8)  Resp[1]=(r1>>24)|(r2<<8)
     *   Resp[2]=(r0>>24)|(r1<<8)  Resp[3]=r0<<8
     * 这里独立算一遍，能抓出寄存器偏移写错/移位方向写反。
     */
    {
      UINT32 r0 = 0x11223344, r1 = 0x55667788, r2 = 0x99AABBCC, r3 = 0xDDEEFF00;
      CHECK (Cid[0] == ((r2 >> 24) | (r3 << 8)), "R2 -> Response[0]");
      CHECK (Cid[1] == ((r1 >> 24) | (r2 << 8)), "R2 -> Response[1]");
      CHECK (Cid[2] == ((r0 >> 24) | (r1 << 8)), "R2 -> Response[2]");
      CHECK (Cid[3] == (r0 << 8),              "R2 -> Response[3]");
    }
  }

  {
    UINT8 *Buf = calloc (1, 512);
    UINT32 Resp[4] = { 0 };
    Status = SdhciSendCommand (&Host, 17, 0, SDHCI_CMD_RESP_SHORT, 512, TRUE, Buf, Resp);
    CHECK (Status == EFI_SUCCESS, "CMD17 读取 512 字节成功");
    CHECK (Buf[510] == 0x55 && Buf[511] == 0xAA, "MBR 签名 55AA 落在 510/511");
    CHECK (Buf[0] == 0xEB, "块首字节正确");
    free (Buf);
  }

  {
    UINT8 *Buf = calloc (1, 2048);
    UINT32 Resp[4] = { 0 };
    Status = SdhciSendCommand (&Host, 18, 0, SDHCI_CMD_RESP_SHORT, 2048, TRUE, Buf, Resp);
    CHECK (Status == EFI_SUCCESS, "CMD18 多块读 4 块成功");
    CHECK (Buf[512] == 1, "第二块首字节来自第 1 块内容");
    free (Buf);
  }

  {
    /*
     * 多块传输必须开 Auto CMD12，否则卡停在 data 状态回不到 TRAN，
     * MmcDxe 传输后的 CMD13 轮询会空转上万次。
     */
    UINT16 Tm = MmioRead16 ((UINTN)JUDYLN_SDCC2_BASE + SDHCI_TRANSFER_MODE);
    UINT16 Want = SDHCI_TRNS_BLK_CNT_EN | SDHCI_TRNS_MULTI |
                  SDHCI_TRNS_AUTO_CMD12 | SDHCI_TRNS_READ;
    CHECK ((Tm & Want) == Want, "多块读的 TRANSFER_MODE 含 Auto CMD12 + MULTI + 计数 + 读");
  }

  {
    /*
     * MmcDxe 识别 eMMC 时会发 SetIos(0, 1, ...) 表示"只改位宽、别动时钟"。
     * 真把 SD 时钟关掉的话，后面每条命令都会超时。
     */
    UINT16 Cc;

    SdhciSetBusClock (&Host, 0);
    Cc = MmioRead16 ((UINTN)JUDYLN_SDCC2_BASE + SDHCI_CLOCK_CONTROL);
    CHECK ((Cc & SDHCI_CLOCK_SD_EN) != 0, "SetIos(0) 不会关掉 SD 时钟");

    SdhciSetBusWidth (&Host, 1);
    CHECK ((MmioRead8 ((UINTN)JUDYLN_SDCC2_BASE + SDHCI_HOST_CONTROL) & SDHCI_CTRL_4BITBUS) == 0,
           "位宽 1 -> HOST_CONTROL 的 4-bit 位清零");
  }

  {
    /*
     * 50 MHz（SD_HIGH_SPEED）必须同时置 HISPD，否则时序余量不足。
     * 基频 200 MHz 时分频应为 2。
     */
    UINT16 Cc;
    UINT32 Div;

    SdhciSetBusWidth (&Host, 4);
    SdhciSetHighSpeed (&Host, TRUE);
    SdhciSetBusClock (&Host, 50000000);

    Cc  = MmioRead16 ((UINTN)JUDYLN_SDCC2_BASE + SDHCI_CLOCK_CONTROL);
    Div = (((Cc >> 8) & 0xFF) << 2) | ((Cc >> 6) & 0x03);
    CHECK (Div == 2, "50 MHz -> 分频 2");
    CHECK (Host.CurrentClockHz == 50000000u, "50 MHz 生效");
    CHECK ((MmioRead8 ((UINTN)JUDYLN_SDCC2_BASE + SDHCI_HOST_CONTROL) & SDHCI_CTRL_HISPD) != 0,
           "50 MHz 时 HISPD 已置位");
    CHECK ((MmioRead8 ((UINTN)JUDYLN_SDCC2_BASE + SDHCI_HOST_CONTROL) & SDHCI_CTRL_4BITBUS) != 0,
           "4-bit 总线已置位");

    /* 回到 400 kHz 单线，后面 CMD 测试按初始状态跑 */
    SdhciSetHighSpeed (&Host, FALSE);
    SdhciSetBusClock (&Host, 400000);
    CHECK (Host.CurrentClockHz == 400000u, "能退回 400 kHz");
  }

  {
    UINT8 Scr[8] = { 0 };
    UINT32 Resp[4] = { 0 };
    Status = SdhciSendCommand (&Host, 51, 0, SDHCI_CMD_RESP_SHORT, 8, TRUE, Scr, Resp);
    CHECK (Status == EFI_SUCCESS, "ACMD51 子块读（8 字节）成功");
    CHECK (Scr[0] == 0x08, "子块内容正确落到缓冲区");
  }

  /* 完整自检流程（会打印一大段，正好看看输出格式） */
  Status = SdhciMmcSelfTest (&Host);
  CHECK (Status == EFI_SUCCESS, "SdhciMmcSelfTest 全流程通过");

  printf ("\n=== %s（失败 %d 项）===\n", gFail == 0 ? "全部通过" : "有失败", gFail);
  return gFail == 0 ? 0 : 1;
}
