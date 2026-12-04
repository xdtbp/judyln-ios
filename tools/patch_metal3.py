#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
Metal 全链路第三步：让 CA 走 Metal、让 Metal 侧在 GPU 完成后供帧。

1) inject.c：camtl=1 时停用 EAGLServer / GLESContext 的 vtable hook
   （项目里 window_server_keeps_opengl_es() 本来就会在 camtl=1 时跳过"把 Metal 设备
   从 window server 移走"的 hook，这里把 GLES 侧的 hook 一并停掉）
2) redwoodmetal.m：按进程名门控设备（只放 backboardd 与 Metal 测试工具，
   metal_all=1 全放行），避免 SpringBoard 的 MPS 拿到半成品设备
3) redwoodmetal.m：scan 表面注册从 -commit 移到 GPU fence 之后；
   fence 后用现有 blit 路径（mesa.texture_read / texture_write，与 blit encoder 同源）
   把 CA 的 drawable texture 拷进 scan 表面，再 op=1/op=2 注册
   —— uniXNU porting/display: "the display driver flips only after the GPU wrote everything"

blit encoder 本体与 AIR 着色器编译器一行不动。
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


def backup(path):
    shutil.copy(path, path + '.before-metal3')


# ============================================================ redwoodmetal.m
m = open(METAL, encoding='utf-8').read()
backup(METAL)
print('=== redwoodmetal.m ===')

# --- 1) 前部：保留 include / metal_scan_call，去掉旧的 register，换成新的全局量 ---
start = m.index('/*\n * Metal -> the display.')
end = m.index('#include <stdarg.h>', start)
front = r'''/*
 * Metal -> the display.  MiniIOScan (selector 0x7b on RedwoodGPU) is the same contract eagl.c
 * uses: op 0 asks the size, op 1 hands over the surface the display is to read, op 2 marks it
 * fresh, op 3 says how many contiguous buffers the kernel reserved.
 *
 * A frame is handed over only after the GPU's fence (metal_scan_register below -commit).
 * uniXNU porting/display: the compositor submits a swap when its command buffer is scheduled,
 * NOT when the GPU finished it; a display that flips early scans a surface still being drawn.
 */
static io_connect_t gMetalScanConn;
static IOSurfaceRef gMetalScanSurface[2];
static id gMetalScanTexture[2];       /* the same surfaces wrapped as Metal textures */
static id gMetalFrameTexture;         /* the last drawable texture CoreAnimation asked for */
static uint32_t gMetalScanWidth, gMetalScanHeight;
static int gMetalScanWhich;
static int gMetalScanTried;
static int gMetalScanBuffers = 1;
static int gMetalScanBuilding;        /* do not mistake our own scan textures for CA's frame */
static int gMetalScanFrames;
static int gMetalScanBlits;

static bool
metal_scan_call(uint32_t op, uint32_t surface, uint32_t * width, uint32_t * height)
{
	struct { uint32_t op, surface, width, height; } call = { op, surface, 0, 0 };
	size_t size = sizeof(call);

	if (gMetalScanConn == 0) {
		io_service_t service = IOServiceGetMatchingService(0, IOServiceMatching("RedwoodGPU"));

		if (service == 0) {
			return false;
		}
		if (IOServiceOpen(service, mach_task_self(), 0, &gMetalScanConn) != 0) {
			gMetalScanConn = 0;
		}
		IOObjectRelease(service);
	}
	if (gMetalScanConn == 0) {
		return false;
	}
	if (IOConnectCallStructMethod(gMetalScanConn, 0x7b, &call, sizeof(call), &call, &size) != 0) {
		return false;
	}
	if (width != NULL) {
		*width = call.width;
	}
	if (height != NULL) {
		*height = call.height;
	}
	return true;
}

'''
m = m[:start] + front + m[end:]
print('  [ok] front block replaced (metal_scan_register moved below)')

# --- 2) 在 -commit 之前插入 frame blit + 注册实现 ---
impl = r'''/*
 * Copy CA's finished drawable into the scan surface.  texture_read / texture_write are the
 * very calls the existing blit encoder uses (this driver's resources are shared memory), so
 * no new encoder and no shader work is involved.  Called only after -waitUntilCompleted.
 */
static void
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

static void
metal_scan_register(id device)
{
	uint32_t width = 0, height = 0;

	if (!gMetalScanTried) {
		int32_t values[6];
		const CFStringRef names[6] = { kIOSurfaceWidth, kIOSurfaceHeight, kIOSurfaceBytesPerElement,
		    kIOSurfaceBytesPerRow, kIOSurfacePixelFormat, kIOSurfaceAllocSize };
		CFMutableDictionaryRef properties;

		gMetalScanTried = 1;
		if (!metal_scan_call(0, 0, &width, &height) || width == 0 || height == 0) {
			printf("metal scan: the kernel offered no scan surface (%u x %u)\n", width, height);
			return;
		}
		gMetalScanWidth = width;
		gMetalScanHeight = height;
		values[0] = (int32_t) width;
		values[1] = (int32_t) height;
		values[2] = 4;
		values[3] = (int32_t) ((width * 4 + 255) & ~255u);
		values[4] = 0x42475241;              /* 'BGRA' */
		values[5] = values[3] * (int32_t) height;
		properties = CFDictionaryCreateMutable(NULL, 6, &kCFTypeDictionaryKeyCallBacks, &kCFTypeDictionaryValueCallBacks);
		for (int i = 0; i < 6; i++) {
			CFNumberRef number = CFNumberCreate(NULL, kCFNumberSInt32Type, &values[i]);

			CFDictionarySetValue(properties, names[i], number);
			CFRelease(number);
		}
		{
			uint32_t n = 0, dummy = 0;

			if (metal_scan_call(3, 0, &n, &dummy) && n >= 1) {
				gMetalScanBuffers = n > 2 ? 2 : (int) n;
			}
		}
		gMetalScanBuilding = 1;
		for (int i = 0; i < gMetalScanBuffers; i++) {
			gMetalScanSurface[i] = IOSurfaceCreate(properties);
			if (gMetalScanSurface[i] == NULL) {
				printf("metal scan: no IOSurface %u x %u (%d of %d)\n", width, height, i, gMetalScanBuffers);
				break;
			}
			if (device != nil) {
				MTLTextureDescriptor *d = [MTLTextureDescriptor
				    texture2DDescriptorWithPixelFormat:MTLPixelFormatBGRA8Unorm
				    width:width height:height mipmapped:NO];
				gMetalScanTexture[i] = (id)[device newTextureWithDescriptor:d
				    iosurface:(void *)gMetalScanSurface[i] plane:0];
				if (gMetalScanTexture[i] == nil) {
					printf("metal scan: surface %d would not wrap as a Metal texture\n", i);
				}
			}
			(void) metal_scan_call(1, IOSurfaceGetID(gMetalScanSurface[i]), NULL, NULL);
		}
		gMetalScanBuilding = 0;
		CFRelease(properties);
		printf("metal scan: %d surface(s) of %u x %u, %d wrapped for blits\n",
		    gMetalScanBuffers, width, height,
		    (gMetalScanTexture[0] != nil) + (gMetalScanTexture[1] != nil));
	}
	if (gMetalScanSurface[0] == NULL) {
		return;
	}
	metal_scan_frame();
	{
		uint32_t id = IOSurfaceGetID(gMetalScanSurface[gMetalScanWhich]);

		(void) metal_scan_call(1, id, NULL, NULL);
		(void) metal_scan_call(2, id, NULL, NULL);
	}
	if (gMetalScanBuffers > 1) {
		gMetalScanWhich = (gMetalScanWhich + 1) % gMetalScanBuffers;
	}
	if (++gMetalScanFrames % 300 == 0) {
		printf("metal scan: %d frames handed over, %d of them blitted from a drawable\n",
		    gMetalScanFrames, gMetalScanBlits);
	}
}

'''
m = sub(m, '- (void)commit\n{\n', impl + '- (void)commit\n{\n', 'insert frame blit + register before -commit')

# --- 3) -commit：fence 之后才注册 ---
m = sub(m,
'''\t_status = RW_CB_SCHEDULED;   /* submitted; the fence below is what makes it completed */
\tmetal_scan_register();       /* (the Metal path feeds the display too) */
''',
'''\t_status = RW_CB_SCHEDULED;   /* submitted; the fence below is what makes it completed */
\t[self waitUntilCompleted];   /* the display must not read a surface the GPU is still writing */
\tmetal_scan_register((id)[_queue device]);
''', 'register only after the GPU fence')

# --- 4) waitUntilCompleted 幂等（commit 已付过 fence） ---
m = sub(m,
'''- (void)waitUntilCompleted
{
\tchar why[512] = { 0 };

\tif (_status == RW_CB_ERROR) {
\t\treturn;
\t}
''',
'''- (void)waitUntilCompleted
{
\tchar why[512] = { 0 };

\tif (_status == RW_CB_ERROR || _status == RW_CB_COMPLETED) {
\t\treturn;                 /* (the fence was already paid in -commit for the display hand-off) */
\t}
''', 'make waitUntilCompleted idempotent')

# --- 5) 记录 CA 的 drawable texture ---
m = sub(m,
'''\tif (texture == NULL) {
\t\tRW_AGAIN("no drawable: %s\\n", why);
\t\treturn nil;
\t}
\treturn [[RedwoodMetalTexture alloc] initWithRedwoodDevice:self
\t\t\t\t\t\t\t texture:texture
\t\t\t\t\t\t\t   shape:&shape];
''',
'''\tif (texture == NULL) {
\t\tRW_AGAIN("no drawable: %s\\n", why);
\t\treturn nil;
\t}
\t{
\t\tRedwoodMetalTexture *made = [[RedwoodMetalTexture alloc] initWithRedwoodDevice:self
\t\t\t\t\t\t\t texture:texture shape:&shape];

\t\t/* The compositor's destination is the last full-size drawable it asked for.  Our own
\t\t * scan surfaces are wrapped while gMetalScanBuilding is set and must not count. */
\t\tif (!gMetalScanBuilding && shape.width == gMetalScanWidth && shape.height == gMetalScanHeight) {
\t\t\tid previous = gMetalFrameTexture;

\t\t\tgMetalFrameTexture = [made retain];
\t\t\t[previous release];
\t\t}
\t\treturn made;
\t}
''', 'remember CA drawable texture for the blit')

# --- 6) 按进程名门控设备 ---
m = sub(m,
'''- (instancetype)initWithAcceleratorPort:(io_service_t)port
{
\trw_origin();
''',
'''- (instancetype)initWithAcceleratorPort:(io_service_t)port
{
\trw_origin();
\t{
\t\t/* The registry property is global: the kernel gate can stop who SETS it, not who
\t\t * READS it.  Only the render server and the Metal test tools may have a device;
\t\t * SpringBoard's MPS would take a half-made one and abort (see metal-migration-plan). */
\t\tchar arguments[1024] = "";
\t\tsize_t size = sizeof(arguments) - 1;
\t\tconst char *who = getprogname() != NULL ? getprogname() : "?";
\t\tint all = sysctlbyname("kern.bootargs", arguments, &size, NULL, 0) == 0 &&
\t\t          strstr(arguments, "metal_all=1") != NULL;
\t\tint allowed = all || strcmp(who, "backboardd") == 0 ||
\t\t              strcmp(who, "metal_test") == 0 || strcmp(who, "metal_drv_test") == 0 ||
\t\t              strcmp(who, "metal_props") == 0 || strcmp(who, "metal_caps") == 0 ||
\t\t              strcmp(who, "metal_dev") == 0;

\t\tif (!allowed) {
\t\t\trw_print("metal: %s is not on the client list: no device (metal_all=1 lets everyone in)\\n", who);
\t\t\treturn nil;
\t\t}
\t}
''', 'userland per-process gate')

open(METAL, 'w', encoding='utf-8').write(m)
print('redwoodmetal.m: %d -> %d bytes' % (os.path.getsize(METAL + '.before-metal3'), os.path.getsize(METAL)))

# ============================================================ inject.c
c = open(INJECT, encoding='utf-8').read()
backup(INJECT)
print('=== inject.c ===')

old_wsf = c[c.index('static void\nwindow_server_fixes(void)\n{'):]
old_wsf = old_wsf[:old_wsf.index('\n}\n') + 3]
new_wsf = r'''static int
ca_uses_metal(void)
{
	char arguments[1024] = "";
	size_t size = sizeof(arguments) - 1;

	return sysctlbyname("kern.bootargs", arguments, &size, NULL, 0) == 0 &&
	       strstr(arguments, "camtl=1") != NULL;
}

static void
window_server_fixes(void)
{
	int metal = ca_uses_metal();

	/* camtl=1 already leaves the Metal device in CA's list (see
	 * window_server_keeps_opengl_es).  With that set, the EAGLServer / GLESContext
	 * hooks are of no use and are left out entirely: no GLES renderer is patched. */
	window_server_keeps_opengl_es();
	orig_is_ready = replace_virtual("is_ready", VSLOT(VT_APPLE_CLCD_DISPLAY, 0xb0), 0x1882f0908UL, my_is_ready);
	orig_ignore_update_p = replace_virtual("ignore_update_p", VSLOT(VT_APPLE_CLCD_DISPLAY, 0x138), 0x1882e0c90UL,
	    my_ignore_update_p);
	orig_begin_update = replace_virtual("begin_update", VSLOT(VT_APPLE_CLCD_DISPLAY, 0x170), 0x1882ddda4UL,
	    my_begin_update);
	orig_finish_update = replace_virtual("finish_update", VSLOT(VT_APPLE_CLCD_DISPLAY, 0x178), 0x1882c8568UL,
	    my_finish_update);
	if (!metal) {
		orig_renderer = replace_virtual("renderer", VSLOT(VT_EAGL_SERVER, 0x1a0), 0x1882e2548UL, my_renderer);
		orig_render_update = replace_virtual("render_update", VSLOT(VT_EAGL_SERVER, 0x178), 0x18835770cUL,
		    my_render_update);
		if (gl_loaded) {
			orig_function_supported = replace_virtual("function_supported", VSLOT(VT_GLES_CONTEXT, 0x378), 0x1884a9308UL,
			    my_function_supported);
			if (gl_function_values != NULL) {
				orig_function_uniform = replace_virtual("function_uniform", VSLOT(VT_GLES_CONTEXT, 0x388), 0x1884a9350UL,
				    my_function_uniform);
			}
			/* always, because the boot-args are read in another place than this and the order of the
			   two is not ours to rely on; the hook writes nothing unless glcompile=1 */
			orig_compile_shader = (uintptr_t (*)(void *, const char *))replace_virtual("compile_shader",
			    VSLOT(VT_GLES_CONTEXT, 0x060), 0x1883fc808UL, my_compile_shader);
			say("redwood: the shader compiler of CoreAnimation is %s\n", orig_compile_shader ? "watched" : "NOT watched");
			watch_for_faults();
			{
				char arguments[1024] = "";
				size_t size = sizeof(arguments) - 1;

				if (sysctlbyname("kern.bootargs", arguments, &size, NULL, 0) == 0 &&
				    strstr(arguments, "glsb3=1") != NULL) {
					give_the_renderer_a_shader(40, shadow_blur_source);
				}
			}
		}
	} else {
		say("redwood: camtl=1: EAGLServer / GLESContext hooks are NOT installed; CoreAnimation may take Metal\n");
	}
	say("redwood: window server display hooks %s\n", orig_is_ready && orig_ignore_update_p && orig_begin_update &&
	    orig_finish_update ? "installed" : "INCOMPLETE");
}
'''
c = c.replace(old_wsf, new_wsf, 1)
print('  [ok] window_server_fixes rewritten with camtl gate')
open(INJECT, 'w', encoding='utf-8').write(c)
print('inject.c: %d -> %d bytes' % (os.path.getsize(INJECT + '.before-metal3'), os.path.getsize(INJECT)))
print('完成；原文件均留 .before-metal3 备份')
