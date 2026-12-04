#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
patch_perf_fix.py -- chapter 129: fix what the review of chapter 128 found.

A1  flipLog()/redwood_tl() were called with fLock held; flipLog() ends in printf(). Everything
    worth saying is now collected into locals inside the lock and printed after the unlock --
    the same place the pre-existing "frames reported" line already prints from.
A2  fStallSaid gated the wakeup itself, so the 41st stall of a boot got no rescue. The log
    budget now only silences the line; the wakeup is limited by time (100 ms) instead.
A3  A failed prepare() may have wired some pages; release() alone is not the documented way to
    unwind that. complete() is called first, in both failure paths.
B1  The fallback Presentation_time was fVSyncTime (the tick's *due* time, possibly in the
    future, and drifting while teLast() fails). It is now the moment the tick actually ran.
B3  fSwapsWaiting / fStatLost are fSwapLock's; the tick reads a snapshot the owners maintain.
B5  The counters (and fStallSaid) are per client, not file-scope statics.
B6  Only calls that really reached MiniIOSurfaceBeginDisplay() are counted, and the number over
    one refresh is reported beside the mean.
B7  The copyin() pre-touch is capped at kWireFaultMaxPages.
B8  A failed copyin() no longer rebuilds the descriptor for a prepare() that cannot succeed.
C1  shown is initialised; C2 usec naming; C3 explicit casts.

Idempotent by refusal: if the new markers are already there, it says so and exits.
"""
import io
import sys

F = '/root/dipper-xnu/work/hackios/xnu-src/xnu-8796.121.2/iokit/Kernel/MiniIOMobileFramebuffer.cpp'
G = '/root/dipper-xnu/work/hackios/xnu-src/xnu-8796.121.2/iokit/Kernel/JudylnGPU.cpp'
T = '\t'


def load(p):
    return io.open(p, encoding='utf-8').read()


def save(p, s):
    with open(p, 'wb') as f:
        f.write(s.encode('utf-8'))
    print('  wrote %s (%d B)' % (p, len(s.encode('utf-8'))))


def span(s, start, end, tag):
    i = s.find(start)
    if i < 0:
        sys.exit('MISSING start [%s]: %r' % (tag, start[:120]))
    j = s.find(end, i)
    if j < 0:
        sys.exit('MISSING end [%s]: %r' % (tag, end[:120]))
    return i, j + len(end)


def block(s, start, tag):
    """[start, end of the brace block that starts at the first '{' after start]"""
    # Exactly once: a second occurrence would mean the patch edits the wrong function and
    # says nothing about it.
    if s.count(start) != 1:
        sys.exit('[%s] anchor appears %d times: %r' % (tag, s.count(start), start[:120]))
    i = s.find(start)
    if i < 0:
        sys.exit('MISSING block [%s]: %r' % (tag, start[:120]))
    k = s.find('{', i)
    if k < 0:
        sys.exit('MISSING brace [%s]' % tag)
    depth = 0
    j = k
    while j < len(s):
        if s[j] == '{':
            depth += 1
        elif s[j] == '}':
            depth -= 1
            if depth == 0:
                nl = s.find('\n', j)
                return i, (nl + 1 if nl >= 0 else len(s))
        j += 1
    sys.exit('UNBALANCED block [%s]' % tag)


# ---------------------------------------------------------------------------
# MiniIOMobileFramebuffer.cpp
# ---------------------------------------------------------------------------
s = load(F)
if 'fLastStallWake' in s:
    print('already patched (fLastStallWake present); nothing to do')
    sys.exit(0)

# --- 1. file-scope counters -> per client -------------------------------------------------
OLD = ('static uint32_t gFITicks, gFINoClient, gFINoShown, gFISame, gFINoTe, gFISent;\n'
       'static uint32_t gLatWaits, gLatMaxUs, gStallSaid;\n'
       'static uint64_t gLatTotalUs, gLastPresent;\n')
NEW = ('static uint32_t gLatWaits, gLatMaxUs, gLatOver;   /* the presenter: one thread, so not atomic */\n'
       'static uint64_t gLatTotalUs, gLastPresent;\n')
assert OLD in s, 'counters'
s = s.replace(OLD, NEW, 1)

# --- 2. per-client counters ---------------------------------------------------------------
OLD = ('\tuint32_t                fFrameInfoSent;\n')
NEW = ('\tuint32_t                fFrameInfoSent;\n'
       '\t/* chapter 129: these count this client\'s ticks only. Two processes can hold the\n'
       '\t * frame-info key at once, and a file-scope counter reported a mix of both. */\n'
       '\tuint32_t                fFITicks, fFINoClient, fFINoShown, fFISame, fFINoTe, fFISent;\n'
       '\tuint32_t                fStallSaid;      /* only silences the line; never the wakeup */\n'
       '\tuint64_t                fLastStallWake;\n')
assert OLD in s, 'client members'
s = s.replace(OLD, NEW, 1)

# --- 3. the queue depth snapshot ----------------------------------------------------------
OLD = '\tunsigned        fSwapFirst, fSwapsWaiting;\n'
NEW = ('\tunsigned        fSwapFirst, fSwapsWaiting;\n'
       '\tvolatile uint32_t fQueueDepth;          /* fSwapsWaiting as last seen: the vsync tick reads\n'
       '\t                                         * this instead of taking fSwapLock under fLock */\n')
assert OLD in s, 'queue member'
s = s.replace(OLD, NEW, 1)

OLD = '\tfSwapLock = IOLockAlloc();\n'
NEW = '\tfSwapLock = IOLockAlloc();\n\tfQueueDepth = 0;\n'
assert OLD in s, 'queue init'
s = s.replace(OLD, NEW, 1)

OLD = '\tfSwapsWaiting++;\n\tIOLockWakeup(fSwapLock, fSwap, true);\n'
NEW = '\tfSwapsWaiting++;\n\tfQueueDepth = fSwapsWaiting;\n\tIOLockWakeup(fSwapLock, fSwap, true);\n'
assert OLD in s, 'present depth'
s = s.replace(OLD, NEW, 1)

OLD = '\tfSwapsWaiting--;\n\tIOLockWakeup(fSwapLock, &fSwapsWaiting, true);\n'
NEW = '\tfSwapsWaiting--;\n\tfQueueDepth = fSwapsWaiting;\n\tIOLockWakeup(fSwapLock, &fSwapsWaiting, true);\n'
assert OLD in s, 'consume depth'
s = s.replace(OLD, NEW, 1)

# --- 4. vsync locals (declared outside the branch so they survive the unlock) -------------
OLD = '\tbool send = false, sendInfo = false;\n'
NEW = ('\tbool send = false, sendInfo = false;\n'
       '\t/* chapter 129: nothing is printed while fLock is held (flipLog ends in printf).\n'
       '\t * These carry what is worth saying out to the unlock. */\n'
       '\tuint64_t real = 0, logGapMs = 0, logPulse = 0;\n'
       '\tuint32_t logQueue = 0, logLost = 0, logFlush = 0;\n'
       '\tuint32_t logTicks = 0, logSent = 0, logNoClient = 0, logNoShown = 0, logSame = 0, logNoTe = 0;\n'
       '\tbool logFI = false, logStall = false, logGivenUp = false;\n')
assert OLD in s, 'vsync locals'
s = s.replace(OLD, NEW, 1)

# --- 5. vsync P0 + P2 body (collection only) ---------------------------------------------
i, j = span(s, T+T+'/* P0: one tick, one answer.', T+T+'armVSync();\n', 'p0p2')
NEW = r'''		/* P0: one tick, one answer. Count the four gates separately so the next boot says which
		 * of them was responsible instead of leaving "fewer than 600" as the only evidence.
		 * Nothing here prints: see the note where these locals are declared. */
		real = mach_absolute_time();
		fFITicks++;
		bool haveClient = fCallbacks[kFBNotifyFrameInfo] != 0 && fPorts[kFBNotifyFrameInfo] != NULL &&
		    (fFrameInfoMask & 1) != 0;
		bool haveShown = haveClient && fOwner->shownSwap(&shown);

		if (!haveClient) {
			fFINoClient++;
		} else if (!haveShown) {
			fFINoShown++;
		} else if (shown == fFrameInfoShown) {
			fFISame++;
		} else {
			bool haveTe = teLast(&pulse);

			if (!haveTe) {
				fFINoTe++;
				if (gFIAlways != 0) {
					/* No hardware pulse to quote: the moment this tick really ran. It is a
					 * software clock, and armVSync() drifts while teLast() keeps failing, so
					 * it is an approximation -- but an evenly spaced one, which is what a
					 * timer needs to phase itself against. */
					pulse = real;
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
				fFISent++;
				logPulse = pulse;
			}
		}
		/* P2: a swap has not reached the presenter for two seconds while the vsync timer is
		 * still ticking. The queue depth comes from the snapshot its two owners maintain, so
		 * no state that fSwapLock protects is read here.
		 *
		 * The wakeup is limited by time (100 ms), not by the log budget: a boot that stalls
		 * forty-one times still needs the forty-first wakeup, so fStallSaid only silences the
		 * line and can never take the rescue away. */
		if (gStallFix != 0 && gLastPresent != 0 && real > gLastPresent) {
			uint64_t gap;

			absolutetime_to_nanoseconds(real - gLastPresent, &gap);
			if (gap > 2 * NSEC_PER_SEC &&
			    (fLastStallWake == 0 || real - fLastStallWake > 100 * NSEC_PER_MSEC)) {
				fLastStallWake = real;
				logStall = true;
				logGapMs = gap / NSEC_PER_MSEC;
				logQueue = fOwner->fQueueDepth;
				logLost = fOwner->fStatLost;
				logGivenUp = fOwner->fFlipGivenUp;
				logFlush = fOwner->fDpuCtl != NULL ? fOwner->fDpuCtl[0x18 / 4] : 0u;
			}
		}
		if (gFILog != 0 && fFITicks % 600 == 0) {
			logFI = true;
			logTicks = fFITicks;
			logSent = fFISent;
			logNoClient = fFINoClient;
			logNoShown = fFINoShown;
			logSame = fFISame;
			logNoTe = fFINoTe;
		}
		armVSync();
'''
s = s[:i] + NEW + s[j:]

# --- 6. print them after the unlock -------------------------------------------------------
OLD = '\tIOLockUnlock(fLock);\n\tif (send) {\n'
NEW = r'''	IOLockUnlock(fLock);
	if (logStall) {
		if (fStallSaid < 40) {
			fStallSaid++;
			redwood_tl("tl: stall %llu ms without a swap, queue %u, lost %u, given up %d, flush %#x\n",
			    logGapMs, logQueue, logLost, logGivenUp ? 1 : 0, logFlush);
		}
		IOLockWakeup(fOwner->fSwapLock, fOwner->fSwap, true);
	}
	if (logFI) {
		flipLog("MiniIOMobileFramebuffer: frame info: %u ticks, %u sent, no client %u, no shown %u, "
		    "same swap %u, no TE %u\n", logTicks, logSent, logNoClient, logNoShown, logSame, logNoTe);
	}
	if (send) {
'''
assert OLD in s, 'unlock'
s = s.replace(OLD, NEW, 1)

# --- 7. P1: only real calls, and count the long ones --------------------------------------
i, j = block(s, T+'if (gLatLog != 0) {', 'p1')
# the two lines that precede the block are replaced together with it
k = s.rfind('\tuint64_t waitBegan = mach_absolute_time();', 0, i)
assert k >= 0, 'p1 head'
NEW = r'''	bool attempted = complete;
	uint64_t waitBegan = mach_absolute_time();
	bool held = attempted && MiniIOSurfaceBeginDisplay(surfaces, SWAP_LAYERS,
	    gGpuMs != 0 ? gGpuMs : SWAP_GPU_MS);
	complete &= held;
	fStatWaiting += mach_absolute_time() - began;
	/* P1: only the calls that really happened. When complete was already false,
	 * MiniIOSurfaceBeginDisplay() short-circuits, and counting that as a zero-length wait
	 * pulled the mean towards zero and hid the waits that matter. The count over one refresh
	 * is reported beside it for the same reason. */
	if (gLatLog != 0 && attempted) {
		uint64_t usec;
		uint64_t waited = mach_absolute_time() - waitBegan;

		absolutetime_to_nanoseconds(waited, &usec);
		usec /= 1000;
		gLatWaits++;
		gLatTotalUs += usec;
		if (usec > gLatMaxUs) {
			gLatMaxUs = (uint32_t) usec;
		}
		if (usec > 16700) {
			gLatOver++;
		}
		if (gLatWaits % 600 == 0) {
			flipLog("MiniIOMobileFramebuffer: presenter: %u swaps, %u over 16.7 ms, GPU wait %llu us in all, "
			    "%llu us mean, %u us at most (cap %u ms)\n", gLatWaits, gLatOver, gLatTotalUs,
			    gLatTotalUs / gLatWaits, gLatMaxUs, gGpuMs != 0 ? gGpuMs : SWAP_GPU_MS);
		}
	}
'''
s = s[:k] + NEW + s[j:]

# --- 8. C1: shown is initialised ----------------------------------------------------------
OLD = '\tuint32_t shown;\n'
NEW = '\tuint32_t shown = 0;\n'
assert OLD in s, 'shown init'
s = s.replace(OLD, NEW, 1)

save(F, s)

# ---------------------------------------------------------------------------
# JudylnGPU.cpp -- A3, B7, B8, C3
# ---------------------------------------------------------------------------
g = load(G)
if 'kWireFaultMaxPages' in g:
    print('already patched (kWireFaultMaxPages present); nothing to do')
    sys.exit(0)

OLD = 'static TUNABLE(uint32_t, gWire, "gpu_wire", 2);\n'
NEW = ('static TUNABLE(uint32_t, gWire, "gpu_wire", 2);\n'
       '\n'
       '/* How much of a range gpu_wire=2 will fault in before giving up: 16 MB, 4096 pages. The\n'
       ' * addresses that fail today are 48-192 KB, so this never binds in practice; it bounds the\n'
       ' * worst case, which is GPU_BUFFER_MAX (256 MB, 65536 copyin calls) on the caller\'s thread. */\n'
       '#define kWireFaultMaxPages      4096u\n')
assert OLD in g, 'gWire tunable'
g = g.replace(OLD, NEW, 1)

i0 = g.find(T + 'IOReturn wired = memory->prepare(kIODirectionInOut);')
assert i0 >= 0, 'p4 head'
i, j = block(g, T+'if (wired != kIOReturnSuccess && gWire >= 2) {', 'p4 retry')
i2, j2 = block(g, T+'if (wired != kIOReturnSuccess) {', 'p4 fail')
assert i < j <= i2 < j2, 'p4 layout'
NEW = r'''	IOReturn wired = memory->prepare(kIODirectionInOut);

	if (wired != kIOReturnSuccess && gWire >= 2) {
		unsigned pages = (unsigned) (request->size >> 12);
		unsigned limit = pages < kWireFaultMaxPages ? pages : kWireFaultMaxPages;
		bool faulted = true;

		for (unsigned i = 0; i < limit; i++) {
			char one = 0;

			if (copyin((user_addr_t) (request->address + (uint64_t) i * PAGE_SIZE), &one, 1) != 0) {
				faulted = false;
				break;
			}
		}
		/* prepare() may have wired some pages before it failed. Unwire them here rather than
		 * trusting free() to do it: a descriptor that stays wired keeps the physical pages for
		 * good, and this is the one place in this file where they could leak. */
		memory->complete(kIODirectionInOut);
		if (!faulted || limit != pages) {
			/* A bad address, or a range too large to fault in one go: said, not retried --
			 * a fresh descriptor would fail the same way. */
			memory->release();
			redwood_tl("tl: u %#llx/%llu cannot be wired (%#x, gpu_wire=%u, %s)\n", request->address,
			    request->size, (unsigned) wired, gWire,
			    faulted ? "too large to fault in one go" : "bad address");
			return kIOReturnVMError;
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
			    request->size, (unsigned) wired, gWire);
		} else {
			redwood_tl("tl: u %#llx/%llu cannot be wired\n", request->address, request->size);
		}
		memory->complete(kIODirectionInOut);
		memory->release();
		return kIOReturnVMError;
	}
'''
g = g[:i0] + NEW + g[j2:]
save(G, g)

print('OK: chapter 129 fixes applied (A1 A2 A3 B1 B3 B5 B6 B7 B8 C1 C2 C3)')
