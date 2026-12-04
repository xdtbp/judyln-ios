# -*- coding: utf-8 -*-
"""
Round 23: the frame IS drawn, but it never reaches the panel.

Evidence from the 22:11 boot (payload 9cbd4d6c, built 22:11:34):

  * version right (ramdisk ad0000, single clean boot, 0 crashes)
  * frames 1-3: all three texture candidates read 0/1125 nonzero
  * frame 4:  candidate pass colour 0 row0 1125/1125 nonzero,
              first 0500ffff 0e00ffff 0d00ffff  -> REAL PIXELS.
    So the earlier "whole frame is zero" conclusion was an artefact of sampling
    only the first three frames of a cold boot. The GPU draws correctly from
    frame 4 on; the shader/variant fix works.

  * but the kernel NEVER takes the zero-copy path in this boot:
    no "fb_scanout: ... nothing copied", no "copying it instead";
    instead "fb_flip: flip 1/2/3" -> the swap took drawLayer()+flipPresent(),
    which means `scan == NULL` at MiniIOMobileFramebuffer.cpp:2578/2620.
    That requires gScan != NULL && gScanFresh && only && full-size src/dst.

MiniIOScan(op=1) (MiniIOMobileFramebuffer.cpp:428) can refuse for four reasons:
bad surface geometry, no contiguous physical run, a different scanOwner, or a
surface that is not one of the kernel's reserved scan pieces. metal_scan_call()
currently throws every return value away with (void), and re-registers op=1 on
EVERY frame -- op=1 sets gScanFresh = false, then op=2 sets it true, racing the
kernel's swap check.

This patch:
  1. logs every scan call (op, surface id, ok/REFUSED, returned width/height),
     limited to the first 24 calls and then every 300th;
  2. registers op=1 once at setup (retrying each frame only while the kernel
     has refused), and thereafter only marks the frame fresh with op=2;
  3. keeps everything else untouched: variants, candidate auto-selection,
     census, draw counters, kernel and cmdline.

Rendering behaviour is unchanged. This is both a diagnosis and a fix attempt
for the registration race.
"""
import shutil

SRC = r"\\wsl.localhost\Hackios\root\dipper-xnu\work\hackios\userland\src\redwoodmetal.m"


def sub(text, old, new, label):
    n = text.count(old)
    assert n == 1, "%s: anchor appears %d times" % (label, n)
    print("  ok  %s" % label)
    return text.replace(old, new)


def main():
    s = open(SRC, encoding="utf-8", newline="").read()
    shutil.copy(SRC, SRC + ".before-scanregister")
    print("backup: redwoodmetal.m.before-scanregister")

    old1 = """static int gMetalScanNoFrame;

static bool
metal_scan_call(uint32_t op, uint32_t surface, uint32_t * width, uint32_t * height)
{
	struct { uint32_t op, surface, width, height; } call = { op, surface, 0, 0 };
	size_t size = sizeof(call);
"""
    new1 = """static int gMetalScanNoFrame;
static int gMetalScanRegistered;      /* op 1 was accepted by the kernel at least once */

/* forward declaration: the body lives after <stdio.h> is included */
static void metal_scan_call_log(uint32_t op, uint32_t surface, bool ok, uint32_t w, uint32_t h);
#define SCAN_RET(v) do { \\
\tmetal_scan_call_log(op, surface, (v), call.width, call.height); \\
\treturn (v); \\
} while (0)

static bool
metal_scan_call(uint32_t op, uint32_t surface, uint32_t * width, uint32_t * height)
{
	struct { uint32_t op, surface, width, height; } call = { op, surface, 0, 0 };
	size_t size = sizeof(call);
"""
    s = sub(s, old1, new1, "declare scan-call logging")

    # every return in metal_scan_call goes through the logging macro
    old2 = """		if (service == 0) {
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

#include <stdarg.h>"""
    new2 = """		if (service == 0) {
			SCAN_RET(false);
		}
		if (IOServiceOpen(service, mach_task_self(), 0, &gMetalScanConn) != 0) {
			gMetalScanConn = 0;
		}
		IOObjectRelease(service);
	}
	if (gMetalScanConn == 0) {
		SCAN_RET(false);
	}
	if (IOConnectCallStructMethod(gMetalScanConn, 0x7b, &call, sizeof(call), &call, &size) != 0) {
		SCAN_RET(false);
	}
	if (width != NULL) {
		*width = call.width;
	}
	if (height != NULL) {
		*height = call.height;
	}
	SCAN_RET(true);
}
#undef SCAN_RET

#include <stdarg.h>"""
    s = sub(s, old2, new2, "log every scan call result")

    old3 = """#include <dispatch/dispatch.h>
"""
    new3 = """#include <dispatch/dispatch.h>

static void
metal_scan_call_log(uint32_t op, uint32_t surface, bool ok, uint32_t w, uint32_t h)
{
	static unsigned said;

	if (said < 24 || (said % 300) == 0) {
		printf("metal scan: call op %u surface %u -> %s (w %u h %u)\\n",
		    op, surface, ok ? "ok" : "REFUSED", w, h);
	}
	said++;
}
"""
    s = sub(s, old3, new3, "define the scan-call logger after stdio.h")

    old4 = """			(void) metal_scan_call(1, IOSurfaceGetID(gMetalScanSurface[i]), NULL, NULL);
		}"""
    new4 = """			if (metal_scan_call(1, IOSurfaceGetID(gMetalScanSurface[i]), NULL, NULL)) {
				gMetalScanRegistered = 1;
			} else {
				printf("metal scan: surface %d was REFUSED by the kernel (op 1)\\n", i);
			}
		}"""
    s = sub(s, old4, new4, "record whether setup registration succeeded")

    old5 = """	{
		uint32_t id = IOSurfaceGetID(gMetalScanSurface[gMetalScanWhich]);

		(void) metal_scan_call(1, id, NULL, NULL);
		(void) metal_scan_call(2, id, NULL, NULL);
	}"""
    new5 = """	{
		uint32_t id = IOSurfaceGetID(gMetalScanSurface[gMetalScanWhich]);

		/* Register ONCE. op 1 replaces gScan and clears gScanFresh; doing that on
		 * every frame races the kernel's swap check (scan == NULL there means the
		 * panel keeps the old framebuffer). Retry only while no surface was ever
		 * accepted; thereafter just mark the freshly written surface as ready. */
		if (!gMetalScanRegistered) {
			for (int i = 0; i < gMetalScanBuffers; i++) {
				if (gMetalScanSurface[i] != NULL &&
				    metal_scan_call(1, IOSurfaceGetID(gMetalScanSurface[i]), NULL, NULL)) {
					gMetalScanRegistered = 1;
				}
			}
		}
		(void) metal_scan_call(2, id, NULL, NULL);
	}"""
    s = sub(s, old5, new5, "register once, mark fresh every frame")

    open(SRC, "w", encoding="utf-8", newline="").write(s)
    print("written:", SRC, len(s), "bytes")


if __name__ == "__main__":
    main()
