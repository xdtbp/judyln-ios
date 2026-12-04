/*
 * 协议适配层测试（新版 MMC 接口）
 *
 * 做法：把 SdhciMmcDxe.c 直接编进本编译单元，这样 static 的协议回调也能直接调用。
 * 目的：这段"命令与数据分离"的逻辑只靠读代码很容易看漏 —— 比如
 * IsMultiBlock 如果返回 FALSE，MmcDxe 的块循环会在第二轮把 BlockCount 算成 0，
 * 于是拿 CMD18 去读 0 个块并死循环。这类问题必须用测试锁住。
 */

#define STUB_MMC_NEW_API 1

#include "sim_env.h"
#include "SdhciMmcDxe.c"

static int gFail;

#define CHECK(cond, msg) do {                                    \
    if (cond) { printf ("[ok]   %s\n", msg); }                   \
    else      { printf ("[FAIL] %s\n", msg); gFail++; }          \
  } while (0)

static void
HostPrepare (void)
{
  sim_reset ();
  ZeroMem (&mHost, sizeof (mHost));
  mHost.Base     = (UINTN)JUDYLN_SDCC2_BASE;
  mHost.GccBase  = (UINTN)JUDYLN_GCC_BASE;
  mHost.TlmmBase = (UINTN)JUDYLN_TLMM_BASE;
  if (EFI_ERROR (SdhciInit (&mHost))) {
    printf ("[FAIL] SdhciInit 失败，后续测试无意义\n");
    exit (1);
  }
}

int
main (void)
{
  EFI_STATUS Status;
  UINT32     Resp[4];
  int        Before;

  printf ("=== MMC 协议适配层测试（新接口）===\n");
  HostPrepare ();

  CHECK (mMmcHost.IsMultiBlock (&mMmcHost) == TRUE,
         "IsMultiBlock 返回 TRUE（FALSE 会让 MmcDxe 死循环）");
  CHECK (mMmcHost.Revision == MMC_HOST_PROTOCOL_REVISION, "Revision 声明正确");
  CHECK (mMmcHost.SendCommand != NULL && mMmcHost.ReadBlockData != NULL, "回调已挂上");

  /* --- 无数据命令：必须立刻发到控制器 --- */
  Before = sim_cmd_count ();
  Status = mMmcHost.SendCommand (&mMmcHost, MMC_CMD13, 0x1234u << 16);
  CHECK (!EFI_ERROR (Status), "CMD13 无数据命令成功");
  CHECK (sim_cmd_count () == Before + 1, "CMD13 立刻发出");
  CHECK (sim_last_cmd () == 13, "控制器收到的最后一条是 13");

  /* --- 单块读：SendCommand 发命令，ReadBlockData 只搬数据 --- */
  {
    UINT8 *Buf = calloc (1, 512);

    Status = mMmcHost.SendCommand (&mMmcHost, MMC_CMD17, 0);
    CHECK (!EFI_ERROR (Status), "CMD17 SendCommand 成功");
    CHECK (sim_last_cmd () == 17, "CMD17 立刻发出");

    Status = mMmcHost.ReadBlockData (&mMmcHost, 0, 512, (UINT32 *)Buf);
    CHECK (!EFI_ERROR (Status), "CMD17 ReadBlockData 成功");
    CHECK (Buf[510] == 0x55 && Buf[511] == 0xAA, "单块数据落位正确");
    free (Buf);
  }

  /* --- 多块读：SendCommand 只记账，ReadBlockData 才发 CMD18 --- */
  {
    UINT8 *Buf = calloc (1, 34 * 512);

    Before = sim_cmd_count ();
    Status = mMmcHost.SendCommand (&mMmcHost, MMC_CMD18, 0);
    CHECK (!EFI_ERROR (Status), "CMD18 SendCommand 返回成功（延迟发命令）");
    CHECK (sim_cmd_count () == Before, "CMD18 此刻尚未发给控制器");

    Status = mMmcHost.ReadBlockData (&mMmcHost, 0, 34 * 512, (UINT32 *)Buf);
    CHECK (!EFI_ERROR (Status), "CMD18 ReadBlockData 搬完 34 块");
    CHECK (sim_last_cmd () == 18, "CMD18 在 ReadBlockData 时才发出");
    CHECK (Buf[0] == 0xEB, "首块首字节正确");
    CHECK (Buf[1024] == 2, "第 3 块首字节 = 2（跨块没串数据）");
    CHECK (Buf[33 * 512] == 33, "最后一块首字节 = 33（一直读到尾）");
    free (Buf);
  }

  /* --- 陈旧状态：发了多块命令却不取数据，下一条命令必须把它清掉 --- */
  {
    UINT8 Buf[512];

    Status = mMmcHost.SendCommand (&mMmcHost, MMC_CMD18, 0);
    CHECK (!EFI_ERROR (Status), "CMD18 再次记账");
    Status = mMmcHost.SendCommand (&mMmcHost, MMC_CMD13, 0);
    CHECK (!EFI_ERROR (Status), "随后的 CMD13 正常");
    Status = mMmcHost.ReadBlockData (&mMmcHost, 0, 512, (UINT32 *)Buf);
    CHECK (Status == EFI_NOT_READY, "未取数据的旧多块命令不会污染下一次读");
  }

  /* --- 长度不一致必须报错，而不是傻等 --- */
  {
    UINT8 Buf[512];

    Status = mMmcHost.SendCommand (&mMmcHost, MMC_CMD17, 0);
    CHECK (!EFI_ERROR (Status), "CMD17 按 512 字节发命令");
    Status = mMmcHost.ReadBlockData (&mMmcHost, 0, 1024, (UINT32 *)Buf);
    CHECK (Status == EFI_INVALID_PARAMETER, "长度不符时明确报错");
  }

  /* --- 子块：ACMD51 只有 8 字节 --- */
  {
    UINT8 Scr[8] = { 0 };

    Status = mMmcHost.SendCommand (&mMmcHost, MMC_CMD55, 0);
    CHECK (!EFI_ERROR (Status), "CMD55 成功");
    Status = mMmcHost.SendCommand (&mMmcHost, MMC_ACMD51, 0);
    CHECK (!EFI_ERROR (Status), "ACMD51 SendCommand 成功");
    Status = mMmcHost.ReadBlockData (&mMmcHost, 0, 8, (UINT32 *)Scr);
    CHECK (!EFI_ERROR (Status), "ACMD51 ReadBlockData 8 字节成功");
    CHECK (Scr[0] == 0x08, "SCR 内容落位正确");
  }

  /* --- 多块写：同样走延迟 --- */
  {
    UINT8 *Buf = calloc (1, 1024);

    Before = sim_cmd_count ();
    Status = mMmcHost.SendCommand (&mMmcHost, MMC_CMD25, 0);
    CHECK (!EFI_ERROR (Status) && sim_cmd_count () == Before, "CMD25 延迟发命令");
    Status = mMmcHost.WriteBlockData (&mMmcHost, 0, 1024, (UINT32 *)Buf);
    CHECK (!EFI_ERROR (Status), "CMD25 WriteBlockData 2 块成功");
    CHECK (sim_last_cmd () == 25, "CMD25 在 WriteBlockData 时才发出");
    free (Buf);
  }

  /* --- 响应通道 --- */
  {
    ZeroMem (Resp, sizeof (Resp));
    Status = mMmcHost.SendCommand (&mMmcHost, MMC_CMD8, 0x1AA);
    CHECK (!EFI_ERROR (Status), "CMD8 成功");
    Status = mMmcHost.ReceiveResponse (&mMmcHost, MMC_RESPONSE_TYPE_R7, Resp);
    CHECK (!EFI_ERROR (Status) && ((Resp[0] & 0xFFF) == 0x1AA), "CMD8 响应可读且回显正确");
  }

  /* --- SetIos：0 Hz 不得关时钟；50 MHz 要开高速 --- */
  {
    Status = mMmcHost.SetIos (&mMmcHost, 0, 1, 0);
    CHECK (!EFI_ERROR (Status), "SetIos(0,1) 成功");
    CHECK ((MmioRead16 ((UINTN)JUDYLN_SDCC2_BASE + SDHCI_CLOCK_CONTROL) & SDHCI_CLOCK_SD_EN) != 0,
           "SetIos(0) 之后 SD 时钟仍在跑");

    Status = mMmcHost.SetIos (&mMmcHost, 50000000, 4, 0);
    CHECK (!EFI_ERROR (Status), "SetIos(50MHz,4bit) 成功");
    CHECK ((MmioRead8 ((UINTN)JUDYLN_SDCC2_BASE + SDHCI_HOST_CONTROL) & SDHCI_CTRL_HISPD) != 0,
           "50 MHz 打开 HISPD");
    CHECK ((MmioRead8 ((UINTN)JUDYLN_SDCC2_BASE + SDHCI_HOST_CONTROL) & SDHCI_CTRL_4BITBUS) != 0,
           "4-bit 总线打开");
  }

  printf ("\n=== %s（失败 %d 项）===\n", gFail == 0 ? "全部通过" : "有失败", gFail);
  return gFail == 0 ? 0 : 1;
}
