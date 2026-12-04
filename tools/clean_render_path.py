#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
清理显示链路的迭代石山：移除已被真机证伪的废弃分支与一次性诊断噪声。

保留（与前端 API 无关，Metal 路径继续用）：
  - splitPipe / scaleSet / splitSetup：DPU QSEED3 缩放（1125x2436 -> 1440x3120）
  - fb_scanout / fb_split：零拷贝双管道显示
  - MiniIOSurfaceBeginDisplay 的 GPU fence 等待、gScanPiece[2] 连续片预留
  - gScanExpect 精确尺寸匹配（防 UI 表面偷片）、主人锁、散页拒绝
  - gFlushAll=0xfff / gFlushWait=1、每 300 帧的 "nothing copied" 心跳
  - 错误路径的限次日志（失败时唯一线索）
  - blit encoder（redwoodmetal.m）与 AIR 着色器编译器：一行不动

删除：
  - fb_single(v19)：单管道实验，真机蓝屏，且 TUNABLE 默认 1 仍留在活动源码里
  - v15/v16/v17/v20 的 CTL LAYER dump、管道寄存器 dump、地址 readback
  - v14 的 waited-for-panel 日志（实测 0us / 0 polls）、v20 的注册刷屏日志
  - MiniIOSurface 的 gScanNote / gScanReserveNote 两个过程 note 及其导出
"""
import os
import shutil

BASE = '/root/dipper-xnu/work/hackios/xnu-src/xnu-8796.121.2/iokit/Kernel'
FB = os.path.join(BASE, 'MiniIOMobileFramebuffer.cpp')
SF = os.path.join(BASE, 'MiniIOSurface.cpp')
SH = os.path.join(BASE, 'MiniIOSurface.h')


def apply(path, rules):
    src = open(path, encoding='utf-8').read()
    shutil.copy(path, path + '.before-clean')
    for label, old, new in rules:
        n = src.count(old)
        assert n == 1, '%s: %s -> %d matches (want 1)' % (os.path.basename(path), label, n)
        src = src.replace(old, new)
        print('  [ok] %s' % label)
    open(path, 'w', encoding='utf-8').write(src)
    print('%s: %d -> %d bytes' % (os.path.basename(path),
                                  os.path.getsize(path + '.before-clean'), os.path.getsize(path)))


# ---------------------------------------------------------------- Framebuffer
fb_rules = []

# 1) 删掉废弃的 fb_single 开关；把 v15/v18 叠加的两段注释合并成一段
fb_rules.append(('remove fb_single tunable + merge flush comments',
'''static TUNABLE(uint32_t, gSplit, "fb_split", 0);
static TUNABLE(uint32_t, gSingle, "fb_single", 1);     /* one pipe across the panel; 0: the two-pipe split */
static bool gSingleOn;                  /* (the second layer has left the mixer) */
static uint32_t gSingleLayer1;          /* ... what it held before, for the log */

/*
 * The flush mask of a frame: every layer stage either pipe could be sitting in.  The second
 * pipe is SSPP3 (mdss+0x7000) and need not be in stage0 or stage1, which is all a mask of 3
 * covers -- its new address then lands a frame behind the left half's, and the halves part
 * company (fb_split 左右错位).  Bit0 is always one of them and the hardware clears it when
 * the frame is taken, so the wait for the panel watches only that bit.
 */
/*
 * Every stage of both layer mixers: LM0 is bits 0..5, LM1 is bits 6..11.  0x7f stopped at
 * LM1's stage0 and left stage1 (bit7) out, which is where the second pipe can sit -- its
 * address then waits a frame behind the left half's (fb_split 左右错位).
 */
static uint32_t gFlushAll = 0xfff;
static uint32_t gFlushWait = 1;
''',
'''static TUNABLE(uint32_t, gSplit, "fb_split", 0);

/*
 * The flush mask covers every layer stage of both mixers (LM0 = bits 0..5, LM1 = bits 6..11):
 * the second pipe is SSPP3 (mdss+0x7000) and need not be in stage0 or stage1, which is all
 * a mask of 3 covered.  The hardware clears bit0 when it takes a frame, so the short wait
 * before a flip watches only that bit.
 */
static uint32_t gFlushAll = 0xfff;
static uint32_t gFlushWait = 1;
'''))

# 2) flipSetup 的 CTL0 LAYER dump（v17）——保留 v16 的硬件安全约束注释
fb_rules.append(('remove CTL0 LAYER dump from flipSetup',
'''\t/*
\t * CTL0 only: reading another CTL's registers when its clock is off hangs the
\t * interconnect (v16 did and the machine stopped booting).
\t */
\tflipLog("fb_flip: CTL0 layer 0..5 %#x %#x %#x %#x %#x %#x, flush %#x, mask %#x, SSPP0 size %#x stride %#x; pipes at +%#x and +%#x\\n",
\t    fDpuCtl[0x00 / 4], fDpuCtl[0x04 / 4], fDpuCtl[0x08 / 4], fDpuCtl[0x0c / 4],
\t    fDpuCtl[0x10 / 4], fDpuCtl[0x14 / 4], fDpuCtl[0x18 / 4], gFlushAll,
\t    fDpuPipe[0x00 / 4], fDpuPipe[0x24 / 4],
\t    (uint32_t) ((vm_offset_t) fDpuPipe - mdss),
\t    gFlipPipe1 != NULL ? (uint32_t) ((vm_offset_t) gFlipPipe1 - mdss) : 0u);
\tgFlipPipe = fDpuPipe;
''',
'''\t/*
\t * CTL0 only: reading another CTL's registers when its clock is off hangs the
\t * interconnect (v16 did and the machine stopped booting).
\t */
\tgFlipPipe = fDpuPipe;
'''))

# 3) splitSetup 末尾的两管道寄存器 dump（v20 的 4 份花屏诊断已完成使命）
fb_rules.append(('remove splitSetup register dump',
'''\tflipLog("fb_split: the two pipes as programmed -- p0 src %#x xy %#x out %#x outxy %#x addr %#x stride %#x | "
\t    "p1 src %#x xy %#x out %#x outxy %#x addr %#x stride %#x | step %#x/%#x phase %#x/%#x, panel %ux%u\\n",
\t    fDpuPipe[0x00 / 4], fDpuPipe[0x08 / 4], fDpuPipe[0x0c / 4], fDpuPipe[0x10 / 4],
\t    fDpuPipe[0x14 / 4], fDpuPipe[0x24 / 4],
\t    gFlipPipe1 != NULL ? gFlipPipe1[0x00 / 4] : 0u, gFlipPipe1 != NULL ? gFlipPipe1[0x08 / 4] : 0u,
\t    gFlipPipe1 != NULL ? gFlipPipe1[0x0c / 4] : 0u, gFlipPipe1 != NULL ? gFlipPipe1[0x10 / 4] : 0u,
\t    gFlipPipe1 != NULL ? gFlipPipe1[0x14 / 4] : 0u, gFlipPipe1 != NULL ? gFlipPipe1[0x24 / 4] : 0u,
\t    fDpuPipe[(0xa00 + 0x10) / 4], fDpuPipe[(0xa00 + 0x14) / 4],
\t    fDpuPipe[(0xa00 + 0x90) / 4], fDpuPipe[(0xa00 + 0x94) / 4], fPanelWidth, fPanelHeight);
''', ''))

# 4) 整个 fb_single 分支：真机蓝屏（LM0 mixer 只有 720 宽），且默认开启
fb_rules.append(('remove failed single-pipe branch (v19 blue screen)',
'''\tif (gSingle) {
\t\t/*
\t\t * One pipe for the whole panel.  The second pipe's address is not latched by CTL0's
\t\t * flush together with the first one's (v18: mask 0xfff accepted, both addresses read
\t\t * back equal, the halves still a frame apart), so it leaves the mixer and SSPP0's own
\t\t * QSEED3 scales the picture across the panel -- EXP-0166's scaler, same picture, same
\t\t * stride.  One pipe cannot disagree with itself.
\t\t */
\t\tif (!gSingleOn) {
\t\t\tgSingleLayer1 = fDpuCtl[0x04 / 4];
\t\t\tfDpuCtl[0x04 / 4] = 0;          /* (stages 2..5 already held 0: only this layer leaves) */
\t\t\tgSingleOn = true;
\t\t\t__asm__ volatile ("dsb sy" ::: "memory");
\t\t\tflipLog("fb_single: CTL0 layer 1 was %#x, now 0; one pipe scales the picture to the %ux%u panel\\n",
\t\t\t    gSingleLayer1, fPanelWidth, fPanelHeight);
\t\t}
\t\tphys = s->scanoutPhysical(&stride, &height);
\t\tif (phys == 0 || stride < fWidth * 4) {
\t\t\tif (gScanoutLog < 3) {
\t\t\t\tgScanoutLog++;
\t\t\t\tflipLog("fb_single: the picture cannot be read straight (%s, %u bytes a row): copying it instead\\n",
\t\t\t\t    MiniIOSurfaceScanoutFailNote(), stride);
\t\t\t}
\t\t\treturn false;
\t\t}
\t\t{
\t\t\tuint64_t t0 = mach_absolute_time(), ns = 0;

\t\t\twhile ((fDpuCtl[0x18 / 4] & gFlushWait) != 0) {
\t\t\t\tabsolutetime_to_nanoseconds(mach_absolute_time() - t0, &ns);
\t\t\t\tif (ns >= 20ull * NSEC_PER_MSEC) {
\t\t\t\t\tbreak;
\t\t\t\t}
\t\t\t}
\t\t}
\t\tscaleSet(fDpuPipe, phys, fPanelWidth, 0, fPanelHeight);
\t\tfDpuPipe[0x24 / 4] = stride;            /* (the surface's own row length, not the test picture's) */
\t\t__asm__ volatile ("dsb sy" ::: "memory");
\t\tfDpuCtl[0x18 / 4] = gFlushAll;
\t\t__asm__ volatile ("dsb sy" ::: "memory");
\t\tif (fFlips < 3 || (fFlips % 300) == 0) {
\t\t\tflipLog("fb_scanout: %u: one pipe reads %#x itself (%ux%u, %u bytes a row), reads back %#x, flush %#x, layer 1 %#x\\n",
\t\t\t    fFlips + 1, phys, s->info.width, s->info.height, stride, fDpuPipe[0x14 / 4],
\t\t\t    fDpuCtl[0x18 / 4], fDpuCtl[0x04 / 4]);
\t\t}
\t\tif (fScanout != s) {
\t\t\tMiniIOSurface * old = fScanout;

\t\t\tfScanout = s;
\t\t\ts->retain();
\t\t\tif (old != NULL) {
\t\t\t\told->release();
\t\t\t}
\t\t}
\t\tfFlips++;
\t\treturn true;
\t}
''', ''))

# 5) v14 的 waited-for-panel 日志（实测 waited 0us / 0 polls，循环保留）
fb_rules.append(('remove v14 panel-wait log, keep the wait loop',
'''\t\tuint64_t t0 = mach_absolute_time(), ns = 0;
\t\tuint32_t polls = 0;

\t\twhile ((fDpuCtl[0x18 / 4] & gFlushWait) != 0) {
\t\t\tabsolutetime_to_nanoseconds(mach_absolute_time() - t0, &ns);
\t\t\tif (ns >= 20ull * NSEC_PER_MSEC) {
\t\t\t\tbreak;
\t\t\t}
\t\t\tpolls++;
\t\t}
\t\tif (fFlips < 3 || (fFlips % 300) == 0) {
\t\t\tflipLog("fb_scanout: %u: waited %llu us for the panel to take the last picture (%u polls)\\n", fFlips + 1,
\t\t\t    ns / 1000, polls);
\t\t}
''',
'''\t\tuint64_t t0 = mach_absolute_time(), ns = 0;

\t\twhile ((fDpuCtl[0x18 / 4] & gFlushWait) != 0) {
\t\t\tabsolutetime_to_nanoseconds(mach_absolute_time() - t0, &ns);
\t\t\tif (ns >= 20ull * NSEC_PER_MSEC) {
\t\t\t\tbreak;
\t\t\t}
\t\t}
'''))

# 6) v15/v16 的地址 readback dump
fb_rules.append(('remove v15/v16 readback dump',
'''\tif (fFlips < 3) {
\t\tflipLog("fb_scanout: %u: wrote %#x, the pipes read %#x / %#x, what is left in the flush %#x (mask %#x)\\n",
\t\t    fFlips + 1, phys, fDpuPipe[0x14 / 4],
\t\t    gFlipPipe1 != NULL ? gFlipPipe1[0x14 / 4] : 0u, fDpuCtl[0x18 / 4], mask);
\t}
''', ''))

# 7) op=0 的预留刷屏日志
fb_rules.append(('remove op=0 reservation log',
'''\t\t\tMiniIOSurfaceArmScanPiece();
\t\t\tflipLog("fb_split: reservation before the scan surface: %s (armed)\\n", MiniIOSurfaceScanNotes());
''',
'''\t\t\tMiniIOSurfaceArmScanPiece();
'''))

# 8) op=1 的注册刷屏日志（双缓冲每帧注册，几百行噪音）
fb_rules.append(('remove op=1 registration log',
'''\t\ts->gpuOnly = true;
\t\t{
\t\t\tuint32_t stride = 0, height = 0;

\t\t\tflipLog("fb_split: scan surface %u registered: %ux%u '%c%c%c%c' %u bytes a row, %u bytes alloc; scanout %s; %s\\n",
\t\t\t    surface, s->info.width, s->info.height,
\t\t\t    (int) (s->info.pixelFormat >> 24 & 0xff), (int) (s->info.pixelFormat >> 16 & 0xff),
\t\t\t    (int) (s->info.pixelFormat >> 8 & 0xff), (int) (s->info.pixelFormat & 0xff),
\t\t\t    s->info.bytesPerRow, s->info.allocSize,
\t\t\t    s->scanoutPhysical(&stride, &height) != 0 ? "yes" : MiniIOSurfaceScanoutFailNote(),
\t\t\t    MiniIOSurfaceScanNote());
\t\t}
''',
'''\t\ts->gpuOnly = true;
'''))

# 9) flipSetup 的预留日志
fb_rules.append(('remove flipSetup reservation log',
'''\t\tMiniIOSurfaceReserveContiguous((vm_size_t) PAGE_SIZE + 0x20000 +
\t\t    (vm_size_t) ((fWidth * 4 + 255) & ~255u) * fHeight);
\t\tflipLog("fb_split: scan memory reservation: %s\\n", MiniIOSurfaceScanNotes());
''',
'''\t\tMiniIOSurfaceReserveContiguous((vm_size_t) PAGE_SIZE + 0x20000 +
\t\t    (vm_size_t) ((fWidth * 4 + 255) & ~255u) * fHeight);
'''))

# 10) flipPresent 的 flush 等待统计
fb_rules.append(('remove flipPresent wait statistics log',
'''\tif (++fFlips % 300 == 0) {
\t\tflipLog("MiniIOMobileFramebuffer: fb_flip: %u flips, waited for the last flush %llu us in all, %llu us at most\\n", fFlips,
\t\t    fFlipWaited, fFlipWaitedMax);
\t}
''',
'''\tfFlips++;
'''))

# ---------------------------------------------------------------- Surface
sf_rules = []

sf_rules.append(('remove process-noise note buffers',
'''static char gScanReserveNote[112];      /* fb_split: what the scan-memory reservation did (loader's log) */
static char gScanoutFailNote[112];      /* ... and why the last scanoutPhysical refused */
static char gScanNote[192];             /* fb_split: arm and surfaceMemory decisions, for the log */
static vm_size_t gScanExpect;           /* fb_split: the exact request a scan surface makes */
''',
'''static char gScanoutFailNote[112];      /* why the last scanoutPhysical refused (failure-path log) */
static vm_size_t gScanExpect;           /* the exact request a scan surface makes */
'''))

sf_rules.append(('remove gScanNote writes in surfaceMemory',
'''\t\tsnprintf(gScanNote, sizeof(gScanNote), "wanted %lu B: armed %u, caps %lu / %lu",
\t\t    (unsigned long) bytes, gScanPieceArmed ? 1u : 0u,
\t\t    gScanPiece[0] != NULL ? (unsigned long) gScanPiece[0]->getCapacity() : 0UL,
\t\t    gScanPiece[1] != NULL ? (unsigned long) gScanPiece[1]->getCapacity() : 0UL);
''', ''))

sf_rules.append(('remove TOOK note write',
'''\t\t\tsnprintf(gScanNote, sizeof(gScanNote), "TOOK cap %lu for %lu B at %#x (%d left)",
\t\t\t    (unsigned long) memory->getCapacity(), (unsigned long) bytes,
\t\t\t    (uint32_t) memory->getPhysicalAddress(),
\t\t\t    (gScanPiece[0] != NULL) + (gScanPiece[1] != NULL));
''', ''))

sf_rules.append(('remove MiniIOSurfaceScanNotes export',
'''const char *
MiniIOSurfaceScanNotes(void)
{
\treturn gScanReserveNote[0] ? gScanReserveNote : "(not attempted)";
}

''', ''))

sf_rules.append(('remove MiniIOSurfaceScanNote export',
'''const char *
MiniIOSurfaceScanNote(void)
{
\treturn gScanNote[0] ? gScanNote : "(no scan note)";
}

''', ''))

sf_rules.append(('remove arm note write',
'''\tgScanPieceArmed = gScanPiece[0] != NULL || gScanPiece[1] != NULL;
\tsnprintf(gScanNote, sizeof(gScanNote), "armed: %d piece(s): %lu / %lu bytes",
\t    (gScanPiece[0] != NULL) + (gScanPiece[1] != NULL),
\t    gScanPiece[0] != NULL ? (unsigned long) gScanPiece[0]->getCapacity() : 0UL,
\t    gScanPiece[1] != NULL ? (unsigned long) gScanPiece[1]->getCapacity() : 0UL);
''',
'''\tgScanPieceArmed = gScanPiece[0] != NULL || gScanPiece[1] != NULL;
'''))

sf_rules.append(('remove reserve note write',
'''\tsnprintf(gScanReserveNote, sizeof(gScanReserveNote), "held %d piece(s) of %lu B (%#x / %#x), expect %lu B",
\t    (gScanPiece[0] != NULL) + (gScanPiece[1] != NULL), (unsigned long) bytes,
\t    gScanPiece[0] != NULL ? (uint32_t) gScanPiece[0]->getPhysicalAddress() : 0,
\t    gScanPiece[1] != NULL ? (uint32_t) gScanPiece[1]->getPhysicalAddress() : 0,
\t    (unsigned long) gScanExpect);
''', ''))

# ---------------------------------------------------------------- Header
sh_rules = [('remove note exports from header',
'''const char *    MiniIOSurfaceScanNotes(void);
''', ''),
('remove scan-note export from header',
'''const char *    MiniIOSurfaceScanNote(void);
''', '')]

print('=== MiniIOMobileFramebuffer.cpp ===')
apply(FB, fb_rules)
print('=== MiniIOSurface.cpp ===')
apply(SF, sf_rules)
print('=== MiniIOSurface.h ===')
apply(SH, sh_rules)
print('清理完成；原文件均留 .before-clean 备份')
