#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
patch_perf_all.py -- chapter 128, P0..P4. One patch, two kernel files.

Every change has its own boot-arg and says what it did in the log, so a single boot answers all
five questions and any one of them can be turned off without rebuilding.

  P0  fb_fialways=1  frame info is sent even when teLast() has no TE pulse for this tick
      fb_filog=1     every 600 ticks: ticks / sent / which of the four gates refused
  P1  fb_latlog=1    every 600 swaps: how long the presenter waited for the GPU
      fb_gpums=N     cap that wait (0 = the built-in 500 ms); the queue-full path logs its losses
  P2  fb_stallfix=1  a tick with no swap for >2 s prints the presenter's state and wakes it
  P3  (cmdline only) fb_bind=2: the three scaling threads go to the big cluster
  P4  gpu_wire=2     a failed prepare() faults the user pages in with copyin() and retries

Each anchor is asserted exact. Writing with open(path,'wb') -- io.open(...,'w',newline=...)
truncates the file BEFORE it raises on an invalid newline argument (chapter 126).
"""
import io
import sys

SRC = '/root/dipper-xnu/work/hackios/xnu-src/xnu-8796.121.2/iokit/Kernel'

# Chapter 129 changed the same regions. Running this against a tree that already has it
# would report MISSING ANCHOR, which reads like a damaged source; say what it really is.
try:
    _have = 'fb_fialways' in io.open(SRC + '/MiniIOMobileFramebuffer.cpp', encoding='utf-8').read()
except OSError as why:
    sys.exit('cannot read the source tree: %s' % why)
if _have:
    sys.exit('this tree already has the chapter-128 changes (and probably chapter 129); '
             'nothing to do -- see patch_perf_fix.py')
F = SRC + '/MiniIOMobileFramebuffer.cpp'
G = SRC + '/JudylnGPU.cpp'
T = '\t'


def patch(path, pairs):
    s = io.open(path, encoding='utf-8').read()
    for tag, old, new in pairs:
        if old not in s:
            sys.exit('MISSING ANCHOR in %s: %s\n--- expected ---\n%s' % (path, tag, old[:400]))
        s = s.replace(old, new, 1)
    with open(path, 'wb') as f:
        f.write(s.encode('utf-8'))
    print('patched %s (%d bytes, %d hunks)' % (path, len(s.encode('utf-8')), len(pairs)))


# ---------------------------------------------------------------------------
# MiniIOMobileFramebuffer.cpp -- P0 / P1 / P2
# ---------------------------------------------------------------------------
TUN_OLD = 'static TUNABLE(uint32_t, gFrameInfo, "fb_frameinfo", 1);\n'
TUN_NEW = r'''static TUNABLE(uint32_t, gFrameInfo, "fb_frameinfo", 1);

/* ---- chapter 128: the frame cadence, the presenter's latency, and stopped swaps -------------
 *
 * P0. The window server DID ask for Presentation_time (keys 0 -> 0x1 in all three logs of
 * chapter 127), yet "1 frames reported" was the only line in each: with the print at
 * fFrameInfoSent==1 and every 600 after it, fewer than 600 notifications went out over 4690
 * frames. The gate that can refuse a whole tick is teLast(), which needs the DPU's line counter
 * inside 2248..4700 at the exact moment the tick fires. fb_fialways=1 keeps the notification and
 * uses the tick's own (evenly spaced) time when there is no pulse to quote: enough to phase a
 * timer, and strictly better than telling the client nothing. fb_fialways=0 is the old behaviour.
 *
 * P1. MiniIOSurfaceBeginDisplay() can hold the presenter for SWAP_GPU_MS (500 ms). fb_gpums
 * caps it; fb_latlog prints what it actually waited so the cap can be judged, not guessed.
 *
 * P2. present() has a path that drops a swap when its queue stayed full until SWAP_HELD_MS and
 * returns without a single line in the log. It now says so, and a tick that has seen no swap for
 * two seconds prints the presenter's state and wakes it. fb_stallfix=0 leaves the wake out.
 */
static TUNABLE(uint32_t, gFIAlways,  "fb_fialways", 1);
static TUNABLE(uint32_t, gFILog,     "fb_filog", 1);
static TUNABLE(uint32_t, gLatLog,    "fb_latlog", 1);
static TUNABLE(uint32_t, gGpuMs,     "fb_gpums", 0);
static TUNABLE(uint32_t, gStallFix,  "fb_stallfix", 1);

static uint32_t gFITicks, gFINoClient, gFINoShown, gFISame, gFINoTe, gFISent;
static uint32_t gLatWaits, gLatMaxUs, gStallSaid;
static uint64_t gLatTotalUs, gLastPresent;
'''

VS_OLD = (
    T+T+'if (fCallbacks[kFBNotifyFrameInfo] != 0 && fPorts[kFBNotifyFrameInfo] != NULL && (fFrameInfoMask & 1) != 0 &&\n'
    +T+T+'    fOwner->shownSwap(&shown) && shown != fFrameInfoShown && teLast(&pulse)) {\n'
    +T+T+T+'fFrameInfoShown = shown;\n'
    +T+T+T+'setAsyncReference64(infoRef, fPorts[kFBNotifyFrameInfo], fCallbacks[kFBNotifyFrameInfo],\n'
    +T+T+T+'    fRefcons[kFBNotifyFrameInfo], fTask);\n'
    +T+T+T+'info[0] = 0x80000001u;\n'
    +T+T+T+'info[1] = shown;\n'
    +T+T+T+'info[2] = (uint32_t) pulse;\n'
    +T+T+T+'info[3] = pulse >> 32;\n'
    +T+T+T+'sendInfo = true;\n'
    +T+T+T+'fFrameInfoSent++;\n'
    +T+T+'}\n'
    +T+T+'armVSync();\n'
)

VS_NEW = r'''		/* P0: one tick, one answer. Count the four gates separately so the next boot says which
		 * of them was responsible instead of leaving "fewer than 600" as the only evidence. */
		gFITicks++;
		bool haveClient = fCallbacks[kFBNotifyFrameInfo] != 0 && fPorts[kFBNotifyFrameInfo] != NULL &&
		    (fFrameInfoMask & 1) != 0;
		bool haveShown = haveClient && fOwner->shownSwap(&shown);

		if (!haveClient) {
			gFINoClient++;
		} else if (!haveShown) {
			gFINoShown++;
		} else if (shown == fFrameInfoShown) {
			gFISame++;
		} else {
			bool haveTe = teLast(&pulse);

			if (!haveTe) {
				gFINoTe++;
				if (gFIAlways != 0) {
					/* no hardware pulse to quote: the tick itself is an evenly spaced clock,
					 * which is what CADevice's timer needs to set its phase */
					pulse = now;
				}
			}
			if (haveTe || gFIAlways != 0) {
				fFrameInfoShown = shown;
				setAsyncReference64(infoRef, fPorts[kFBNotifyFrameInfo], fCallbacks[kFBNotifyFrameInfo],
				    fRefcons[kFBNotifyFrameInfo], fTask);
				info[0] = 0x80000001u;
				info[1] = shown;
				info[2] = (uint32_t) pulse;
				info[3] = pulse >> 32;
				sendInfo = true;
				fFrameInfoSent++;
				gFISent++;
			}
		}
		/* P2: a swap has not reached the presenter for two seconds while the vsync timer is
		 * still ticking. Say what the presenter is holding and give it a wakeup; a stopped
		 * queue otherwise looks exactly like a client that simply stopped asking for frames. */
		if (gStallFix != 0 && gLastPresent != 0 && now > gLastPresent && gStallSaid < 40) {
			uint64_t gap;

			absolutetime_to_nanoseconds(now - gLastPresent, &gap);
			if (gap > 2 * NSEC_PER_SEC) {
				gStallSaid++;
				redwood_tl("tl: stall %llu ms without a swap, queue %u, lost %u, given up %d, flush %#x\n",
				    gap / NSEC_PER_MSEC, fOwner->fSwapsWaiting, fOwner->fStatLost,
				    fOwner->fFlipGivenUp ? 1 : 0,
				    fOwner->fDpuCtl != NULL ? fOwner->fDpuCtl[0x18 / 4] : 0u);
				IOLockWakeup(fOwner->fSwapLock, fOwner->fSwap, true);
			}
		}
		if (gFILog != 0 && gFITicks % 600 == 0) {
			flipLog("MiniIOMobileFramebuffer: frame info: %u ticks, %u sent, no client %u, no shown %u, "
			    "same swap %u, no TE %u\n", gFITicks, gFISent, gFINoClient, gFINoShown, gFISame, gFINoTe);
		}
		armVSync();
'''

PRESENT_OLD = (
    T+'uint64_t now = mach_absolute_time(), period, pause;\n'
    +'\n'
    +T+'/* (a frame that is late on the panel was late here already, or it was not: for telling whose it is) */\n'
)
PRESENT_NEW = (
    T+'uint64_t now = mach_absolute_time(), period, pause;\n'
    +'\n'
    +T+'gLastPresent = now;                 /* P2: the vsync tick watches this */\n'
    +T+'/* (a frame that is late on the panel was late here already, or it was not: for telling whose it is) */\n'
)

LOST_OLD = (
    T+T+T+'fStatLost++;                    /* (the GPU has stopped answering: the frame before is waiting for it) */\n'
    +T+T+T+'fWasLost = true;\n'
    +T+T+T+'IOLockUnlock(fSwapLock);\n'
    +T+T+T+'return;\n'
)
LOST_NEW = (
    T+T+T+'fStatLost++;                    /* (the GPU has stopped answering: the frame before is waiting for it) */\n'
    +T+T+T+'fWasLost = true;\n'
    +T+T+T+'/* P2: this used to be a frame that vanished with no line in the log at all. A\n'
    +T+T+T+' * multi-second gap in which the client keeps submitting but no swap reaches\n'
    +T+T+T+' * the panel is indistinguishable from it unless this is said out loud. */\n'
    +T+T+T+'redwood_tl("tl: q swap %u dropped: queue %u full for %u ms, lost %u\\n",\n'
    +T+T+T+T+'swapWord(swap, SWAP_ID), swapQueue(), SWAP_HELD_MS, fStatLost);\n'
    +T+T+T+'IOLockUnlock(fSwapLock);\n'
    +T+T+T+'return;\n'
)

SHOW_OLD = (
    T+'bool held = complete && MiniIOSurfaceBeginDisplay(surfaces, SWAP_LAYERS, SWAP_GPU_MS);\n'
    +T+'complete &= held;\n'
    +T+'fStatWaiting += mach_absolute_time() - began;\n'
)
SHOW_NEW = r'''	uint64_t waitBegan = mach_absolute_time();
	bool held = complete && MiniIOSurfaceBeginDisplay(surfaces, SWAP_LAYERS,
	    gGpuMs != 0 ? gGpuMs : SWAP_GPU_MS);
	complete &= held;
	fStatWaiting += mach_absolute_time() - began;
	/* P1: the presenter can be held for up to SWAP_GPU_MS (500 ms) waiting for the GPU. The
	 * SpringBoard main thread measured a 272 ms p99 and a 1.08 s max between wake and commit;
	 * this is the only wait on that side of the path with a cap that large. */
	if (gLatLog != 0) {
		uint64_t us;
		uint64_t waited = mach_absolute_time() - waitBegan;

		absolutetime_to_nanoseconds(waited, &us);
		us /= 1000;
		gLatWaits++;
		gLatTotalUs += us;
		if (us > gLatMaxUs) {
			gLatMaxUs = (uint32_t) us;
		}
		if (gLatWaits % 600 == 0) {
			flipLog("MiniIOMobileFramebuffer: presenter: %u swaps, GPU wait %llu us in all, %llu us mean, "
			    "%u us at most (cap %u ms)\n", gLatWaits, gLatTotalUs, gLatTotalUs / gLatWaits,
			    gLatMaxUs, gGpuMs != 0 ? gGpuMs : SWAP_GPU_MS);
		}
	}
'''

patch(F, [
    ('tunables', TUN_OLD, TUN_NEW),
    ('vsync frame info', VS_OLD, VS_NEW),
    ('present timestamp', PRESENT_OLD, PRESENT_NEW),
    ('silent drop', LOST_OLD, LOST_NEW),
    ('presenter wait', SHOW_OLD, SHOW_NEW),
])


# ---------------------------------------------------------------------------
# JudylnGPU.cpp -- P4
# ---------------------------------------------------------------------------
G_TUN_OLD = (
    'IOReturn\n'
    +'JudylnGPUUserClient::userMemory(struct redwood_user_memory * request)\n'
    +'{\n'
)
G_TUN_NEW = r'''/* P4 (chapter 128): 412 of the 420 "tl: u" lines in the 4690-frame log were "cannot be wired",
 * at 366 distinct addresses, so this is not a duplicate-import problem. prepare() is the only
 * step here that can fail, and the original code threw its return code away. gpu_wire=2 (default)
 * also faults the user pages in with copyin() and retries on a fresh descriptor: an IOSurface
 * whose pages have never been touched is the usual reason a user range will not wire on this
 * kernel. gpu_wire=1 is the old behaviour with the code printed; gpu_wire=0 is silent. */
static TUNABLE(uint32_t, gWire, "gpu_wire", 2);

IOReturn
JudylnGPUUserClient::userMemory(struct redwood_user_memory * request)
{
'''

G_WIRE_OLD = (
    T+'/*\n'
    +T+' * Wire the pages first, and outside the lock: this is where a page that has never been touched\n'
    +T+' * is faulted in, and it must not happen with the GPU\'s lock held. After this the physical\n'
    +T+' * addresses newBuffer() reads cannot move until the descriptor is released.\n'
    +T+' */\n'
    +T+'if (memory->prepare(kIODirectionInOut) != kIOReturnSuccess) {\n'
    +T+T+'redwood_tl("tl: u %#llx/%llu cannot be wired\\n", request->address, request->size);\n'
    +T+T+'memory->release();\n'
    +T+T+'return kIOReturnVMError;\n'
    +T+'}\n'
)
G_WIRE_NEW = r'''	/*
	 * Wire the pages first, and outside the lock: this is where a page that has never been touched
	 * is faulted in, and it must not happen with the GPU's lock held. After this the physical
	 * addresses newBuffer() reads cannot move until the descriptor is released.
	 */
	IOReturn wired = memory->prepare(kIODirectionInOut);

	if (wired != kIOReturnSuccess && gWire >= 2) {
		char one;

		for (uint64_t at = 0; at < request->size; at += PAGE_SIZE) {
			if (copyin((user_addr_t) (request->address + at), &one, 1) != 0) {
				break;                  /* a genuinely bad address: the retry will fail too */
			}
		}
		memory->release();
		memory = IOMemoryDescriptor::withAddressRange(request->address, request->size,
		    kIODirectionInOut, fTask);
		if (memory == NULL) {
			return kIOReturnNoMemory;
		}
		wired = memory->prepare(kIODirectionInOut);
	}
	if (wired != kIOReturnSuccess) {
		if (gWire != 0) {
			redwood_tl("tl: u %#llx/%llu cannot be wired (%#x, gpu_wire=%u)\n", request->address,
			    request->size, wired, gWire);
		} else {
			redwood_tl("tl: u %#llx/%llu cannot be wired\n", request->address, request->size);
		}
		memory->release();
		return kIOReturnVMError;
	}
'''

patch(G, [
    ('gpu_wire tunable', G_TUN_OLD, G_TUN_NEW),
    ('prepare retry', G_WIRE_OLD, G_WIRE_NEW),
])

print('OK: P0/P1/P2/P4 kernel changes applied; P3 is the fb_bind=2 boot-arg')
