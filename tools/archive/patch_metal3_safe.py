#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
按 UniXNU GpuScanoutClient 的做法给 metal3 加兜底：
  - GPU hand-off 默认关闭（metalscan=1 才开），与 sheng-fb-gpu=1 同构
  - 只有 drawable -> scan 拷贝成功才 op=1 注册；失败不抢 gScan，
    让 eagl.c 的 GLES 路径继续供帧（"the display driver then falls back to its own path"）
  - -commit 不再无条件同步等 fence
  - inject.c 恢复原版：camtl=1 原本只跳过"把 Metal 设备移走"，GLES hook 必须留着做兜底
"""
import os
import shutil

BASE = '/root/dipper-xnu/work/hackios/userland/src'
METAL = os.path.join(BASE, 'redwoodmetal.m')
INJECT = os.path.join(BASE, 'inject.c')


def sub(src, old, new, label):
    n = src.count(old)
    assert n == 1, '%s: %d matches (want 1)' % (label, n)
    print('  [ok] %s' % label)
    return src.replace(old, new)


# ---------- inject.c：恢复原版（camtl=1 的语义本来就够） ----------
shutil.copy(INJECT, INJECT + '.before-safe')
shutil.copy(INJECT + '.before-metal3', INJECT)
print('=== inject.c ===')
print('  [ok] restored to .before-metal3 (GLES hooks kept as the display fallback)')

# ---------- redwoodmetal.m ----------
m = open(METAL, encoding='utf-8').read()
shutil.copy(METAL, METAL + '.before-safe')
print('=== redwoodmetal.m ===')

m = sub(m, 'static int gMetalScanBlits;\n',
        'static int gMetalScanBlits;\nstatic int gMetalScanNoFrame;\n',
        'add no-frame counter')

# 门控函数 + 返回 verdict 的拷贝
old_frame = r'''static void
metal_scan_frame(void)
{
	unsigned origin[3] = { 0, 0, 0 };
	unsigned size[3] = { gMetalScanWidth, gMetalScanHeight, 1 };
	size_t row = ((size_t) gMetalScanWidth * 4 + 255) & ~255u;
	size_t need = row * gMetalScanHeight;
	static void *scratch;
	static size_t scratchSize;
	char why[256] = { 0 };
	id src = gMetalFrameTexture;
	id dst = gMetalScanTexture[gMetalScanWhich];

	if (src == nil || dst == nil || mesa.texture_read == NULL || mesa.texture_write == NULL) {
		return;
	}
	if (need > scratchSize) {
		free(scratch);
		scratch = malloc(need);
		scratchSize = scratch != NULL ? need : 0;
	}
	if (scratch == NULL) {
		return;
	}
	if (mesa.texture_read([(RedwoodMetalTexture *)src mesaTexture], 0, 0, origin, size,
			      scratch, row, why, sizeof(why)) != 0) {
		printf("metal scan: the frame could not be read: %s\n", why);
		return;
	}
	if (mesa.texture_write([(RedwoodMetalTexture *)dst mesaTexture], 0, 0, origin, size,
			       scratch, row, why, sizeof(why)) != 0) {
		printf("metal scan: the scan surface could not be written: %s\n", why);
		return;
	}
	gMetalScanBlits++;
}
'''
new_frame = r'''/*
 * GPU hand-off is opt-in, exactly like UniXNU's sheng-fb-gpu=1.  With the switch off the
 * Metal side never touches gScan and CoreAnimation's GLES path keeps feeding the display --
 * that is the "at least show a picture" guarantee.  Even when enabled, a frame that was not
 * copied is never offered: the display driver must fall back to its own path on a failed copy.
 */
static int
metal_scan_enabled(void)
{
	char arguments[1024] = "";
	size_t size = sizeof(arguments) - 1;

	return sysctlbyname("kern.bootargs", arguments, &size, NULL, 0) == 0 &&
	       strstr(arguments, "metalscan=1") != NULL;
}

/* Returns 1 only when a complete frame landed in the scan surface. */
static int
metal_scan_frame(void)
{
	unsigned origin[3] = { 0, 0, 0 };
	unsigned size[3] = { gMetalScanWidth, gMetalScanHeight, 1 };
	size_t row = ((size_t) gMetalScanWidth * 4 + 255) & ~255u;
	size_t need = row * gMetalScanHeight;
	static void *scratch;
	static size_t scratchSize;
	char why[256] = { 0 };
	id src = gMetalFrameTexture;
	id dst = gMetalScanTexture[gMetalScanWhich];

	if (src == nil || dst == nil || mesa.texture_read == NULL || mesa.texture_write == NULL) {
		return 0;
	}
	if (need > scratchSize) {
		free(scratch);
		scratch = malloc(need);
		scratchSize = scratch != NULL ? need : 0;
	}
	if (scratch == NULL) {
		return 0;
	}
	if (mesa.texture_read([(RedwoodMetalTexture *)src mesaTexture], 0, 0, origin, size,
			      scratch, row, why, sizeof(why)) != 0) {
		printf("metal scan: the frame could not be read: %s\n", why);
		return 0;
	}
	if (mesa.texture_write([(RedwoodMetalTexture *)dst mesaTexture], 0, 0, origin, size,
			       scratch, row, why, sizeof(why)) != 0) {
		printf("metal scan: the scan surface could not be written: %s\n", why);
		return 0;
	}
	gMetalScanBlits++;
	return 1;
}
'''
m = sub(m, old_frame, new_frame, 'frame copy returns a verdict + opt-in gate')

m = sub(m,
'''static void
metal_scan_register(id device)
{
	uint32_t width = 0, height = 0;

	if (!gMetalScanTried) {''',
'''static void
metal_scan_register(id device)
{
	uint32_t width = 0, height = 0;

	if (!metal_scan_enabled()) {
		return;
	}
	if (!gMetalScanTried) {''', 'gate the whole registration')

m = sub(m,
'''	metal_scan_frame();
	{
		uint32_t id = IOSurfaceGetID(gMetalScanSurface[gMetalScanWhich]);
''',
'''	if (!metal_scan_frame()) {
		/* No picture: never offer an empty surface.  The GLES swap keeps gScan. */
		if (++gMetalScanNoFrame == 1 || (gMetalScanNoFrame % 300) == 0) {
			printf("metal scan: %d frames without a drawable; the GLES path keeps the display\\n",
			    gMetalScanNoFrame);
		}
		return;
	}
	{
		uint32_t id = IOSurfaceGetID(gMetalScanSurface[gMetalScanWhich]);
''', 'only register after a successful copy')

m = sub(m,
'''	[self waitUntilCompleted];   /* the display must not read a surface the GPU is still writing */
	metal_scan_register((id)[_queue device]);
''',
'''	if (metal_scan_enabled()) {
		[self waitUntilCompleted];   /* no display hand-off is allowed before the GPU finished */
		metal_scan_register((id)[_queue device]);
	}
''', 'do not block every command buffer by default')

open(METAL, 'w', encoding='utf-8').write(m)
print('redwoodmetal.m: %d -> %d bytes' % (os.path.getsize(METAL + '.before-safe'), os.path.getsize(METAL)))
print('完成；原文件留 .before-safe 备份')
