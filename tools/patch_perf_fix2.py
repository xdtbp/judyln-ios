#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
patch_perf_fix2.py -- chapter 130: the 15 findings of the second review.

 1  one time base per callback: vsync notifications now carry real time too (they carried
    fVSyncTime, the planned tick, while frame info carried mach_absolute_time()).
 2  a stall with an empty queue is the client not submitting, not a stuck presenter: said
    once, never woken. Only a queued swap earns the wakeup.
 3  logPulse removed (set and never read).
 4  page size no longer hard-coded as 4 KB in the wire path.
 5  follows from 2: no 100 ms wakeups while the screen is off and nothing is queued.
 7  the per-client counters are zeroed in initWithTask(); the allocation path does not
    guarantee zeroed memory, and every one of them is read before it is written.
 8  fQueueDepth's two writes get a store barrier and the read a load barrier, since it is
    now used for a decision and not only printed.
 9  the wakeup limiter is one file-scope value: two frame-info clients must not each wake
    the same presenter.
11  P1's counters say why they may stay file-scope (one presenter thread).
12  the six per-client counters are declared one per line with what each one counts.
13  fSwap's double duty (queue cells and the presenter's sleep event) is written down.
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
    if s.count(start) != 1:
        sys.exit('[%s] start appears %d times: %r' % (tag, s.count(start), start[:100]))
    i = s.find(start)
    j = s.find(end, i)
    if j < 0:
        sys.exit('[%s] end not found: %r' % (tag, end[:100]))
    return i, j + len(end)


s = load(F)
if 'fIdleSaid' in s:
    print('already patched; nothing to do')
    sys.exit(0)

# --- 1 + 9: one time base, one wakeup limiter ---------------------------------------------
OLD = 'static uint64_t gLatTotalUs, gLastPresent;\n'
NEW = ('static uint64_t gLatTotalUs, gLastPresent;\n'
       '/* The stall wakeup is limited here, not per client: two processes can hold the\n'
       ' * frame-info key, and each of them seeing the same stopped presenter must not wake it\n'
       ' * twice as often as one would. */\n'
       'static uint64_t gLastStallWake;\n')
assert OLD in s, 'globals'
s = s.replace(OLD, NEW, 1)

OLD = '\tIOLockLock(fLock);\n\tnow = fVSyncTime;\n'
NEW = ('\tIOLockLock(fLock);\n'
       '\t/* chapter 130: one time base for both notifications. fVSyncTime is when the tick was\n'
       '\t * due, which is in the future when the timer runs late; what the client is told -- by\n'
       '\t * the vsync message and by frame info alike -- is when this tick actually ran. */\n'
       '\treal = mach_absolute_time();\n'
       '\tnow = real;\n')
assert OLD in s, 'time base'
s = s.replace(OLD, NEW, 1)

# --- 3: drop logPulse --------------------------------------------------------------------
OLD = '\tuint64_t real = 0, logGapMs = 0, logPulse = 0;\n'
NEW = '\tuint64_t real = 0, logGapMs = 0;\n'
assert OLD in s, 'logPulse decl'
s = s.replace(OLD, NEW, 1)

OLD = '\t\t\t\tfFISent++;\n\t\t\t\tlogPulse = pulse;\n'
NEW = '\t\t\t\tfFISent++;\n'
assert OLD in s, 'logPulse use'
s = s.replace(OLD, NEW, 1)

# --- 2 + 5 + 8: stall with an empty queue is not a stuck presenter -----------------------
i, j = span(s, T+T+'/* P2: a swap has not reached the presenter for two seconds',
            T+T+'armVSync();\n', 'p2')
NEW = r'''		/* P2: no swap has reached the presenter for two seconds while the tick is still
		 * running. Two very different things look like that, and only one of them is ours:
		 *   - a swap is queued and nobody takes it  -> the presenter is stuck; wake it
		 *   - the queue is empty                    -> the client stopped submitting (screen
		 *                                             off, suspended); say it once, wake nothing
		 * The queue depth is the snapshot its two owners keep, read with a load barrier: it is
		 * used for a decision here, not only printed. */
		if (gStallFix != 0 && gLastPresent != 0 && real > gLastPresent) {
			uint64_t gap;

			absolutetime_to_nanoseconds(real - gLastPresent, &gap);
			__asm__ volatile ("dmb ishld" ::: "memory");
			if (gap <= 2 * NSEC_PER_SEC) {
				fIdleSaid = 0;              /* a swap came back: the next silence is news again */
			} else if (fOwner->fQueueDepth > 0) {
				if (gLastStallWake == 0 || real - gLastStallWake > 100 * NSEC_PER_MSEC) {
					gLastStallWake = real;
					logStall = true;
					logGapMs = gap / NSEC_PER_MSEC;
					logQueue = fOwner->fQueueDepth;
					logLost = fOwner->fStatLost;
					logGivenUp = fOwner->fFlipGivenUp;
					logFlush = fOwner->fDpuCtl != NULL ? fOwner->fDpuCtl[0x18 / 4] : 0u;
				}
			} else if (fIdleSaid == 0) {
				fIdleSaid = 1;
				logIdle = true;
				logGapMs = gap / NSEC_PER_MSEC;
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

# the "logStall" body is now the only one that may print, and the idle line joins it
OLD = ('\t\t\tredwood_tl("tl: stall %llu ms without a swap, queue %u, lost %u, given up %d, flush %#x\\n",\n'
       '\t\t\t    logGapMs, logQueue, logLost, logGivenUp ? 1 : 0, logFlush);\n'
       '\t\t}\n'
       '\t\tIOLockWakeup(fOwner->fSwapLock, fOwner->fSwap, true);\n'
       '\t}\n')
NEW = ('\t\t\tredwood_tl("tl: stall %llu ms without a swap, queue %u, lost %u, given up %d, flush %#x\\n",\n'
       '\t\t\t    logGapMs, logQueue, logLost, logGivenUp ? 1 : 0, logFlush);\n'
       '\t\t}\n'
       '\t\tIOLockWakeup(fOwner->fSwapLock, fOwner->fSwap, true);\n'
       '\t}\n'
       '\tif (logIdle) {\n'
       '\t\tredwood_tl("tl: idle %llu ms without a swap, queue empty: the client is not submitting\\n",\n'
       '\t\t    logGapMs);\n'
       '\t}\n')
assert OLD in s, 'stall print'
s = s.replace(OLD, NEW, 1)

# --- 12: one counter per line -----------------------------------------------------------------
OLD = ('\tuint32_t                fFITicks, fFINoClient, fFINoShown, fFISame, fFINoTe, fFISent;\n'
       '\tuint32_t                fStallSaid;      /* only silences the line; never the wakeup */\n'
       '\tuint64_t                fLastStallWake;\n')
NEW = ('\tuint32_t                fFITicks;        /* vsync ticks counted for this client */\n'
       '\tuint32_t                fFINoClient;     /* ... of which: no frame-info client registered */\n'
       '\tuint32_t                fFINoShown;      /* ... of which: shownSwap() had nothing to report */\n'
       '\tuint32_t                fFISame;         /* ... of which: the same swap as the last report */\n'
       '\tuint32_t                fFINoTe;         /* ... of which: teLast() had no pulse to quote */\n'
       '\tuint32_t                fFISent;         /* ... of which: a notification went out */\n'
       '\tuint32_t                fStallSaid;      /* how many stall lines have been printed (max 40) */\n'
       '\tuint32_t                fIdleSaid;       /* the "queue empty" line was said for this silence */\n')
assert OLD in s, 'member block'
s = s.replace(OLD, NEW, 1)

# --- 7: initWithTask zeroes what is read before it is written -------------------------------
OLD = ('\tif (!IOUserClient::initWithTask(owningTask, securityID, type, properties)) {\n'
       '\t\treturn false;\n'
       '\t}\n'
       '\tfTask = owningTask;\n'
       '\treturn true;\n')
NEW = r'''	if (!IOUserClient::initWithTask(owningTask, securityID, type, properties)) {
		return false;
	}
	fTask = owningTask;
	/* chapter 130: the allocation path does not promise zeroed memory, and each of these is
	 * read before it is written. A garbage fStallSaid would drop every stall line; a garbage
	 * fFITicks would print the 600-tick summary at once or never; a garbage fLastStallWake
	 * (in the future) would stop the wakeup limiter from ever passing; a garbage
	 * fFrameInfoShown would swallow the first frame-info report. */
	fFrameInfoMask = 0;
	fFrameInfoShown = 0;
	fFrameInfoSent = 0;
	fFITicks = 0;
	fFINoClient = 0;
	fFINoShown = 0;
	fFISame = 0;
	fFINoTe = 0;
	fFISent = 0;
	fStallSaid = 0;
	fIdleSaid = 0;
	return true;
'''
assert OLD in s, 'initWithTask'
s = s.replace(OLD, NEW, 1)

# --- 11: why P1's counters may stay file scope ---------------------------------------------
OLD = 'static uint32_t gLatWaits, gLatMaxUs, gLatOver;   /* the presenter: one thread, so not atomic */\n'
NEW = ('/* P1\'s counters stay at file scope because only the presenter thread touches them: there is\n'
       ' * one presenter for the panel, whatever the number of clients. The frame-info counters are\n'
       ' * per client (see the user client) because each client has its own tick. */\n'
       'static uint32_t gLatWaits, gLatMaxUs, gLatOver;\n')
assert OLD in s, 'p1 comment'
s = s.replace(OLD, NEW, 1)

# --- 8: barrier after each queue-depth write -------------------------------------------------
OLD = '\tfSwapsWaiting++;\n\tfQueueDepth = fSwapsWaiting;\n'
NEW = '\tfSwapsWaiting++;\n\tfQueueDepth = fSwapsWaiting;\n\t__asm__ volatile ("dmb ishst" ::: "memory");\n'
assert OLD in s, 'depth store 1'
s = s.replace(OLD, NEW, 1)

OLD = '\tfSwapsWaiting--;\n\tfQueueDepth = fSwapsWaiting;\n'
NEW = '\tfSwapsWaiting--;\n\tfQueueDepth = fSwapsWaiting;\n\t__asm__ volatile ("dmb ishst" ::: "memory");\n'
assert OLD in s, 'depth store 2'
s = s.replace(OLD, NEW, 1)

# --- 13: fSwap's double duty written down ----------------------------------------------------
OLD = '\tuint8_t         fSwap[SWAP_QUEUE][SWAP_SIZE];   /* the swaps on their way to the panel (fb_queue), from fSwapFirst on */\n'
NEW = ('\tuint8_t         fSwap[SWAP_QUEUE][SWAP_SIZE];   /* the swaps on their way to the panel (fb_queue), from fSwapFirst on;\n'
       '\t                                                 * its ADDRESS is also the presenter\'s sleep event -- IOLockSleep()\n'
       '\t                                                 * in presenter() and IOLockWakeup() in present() and the vsync tick\n'
       '\t                                                 * all pass fSwap itself. Changing the array (to a pointer, or its\n'
       '\t                                                 * dimensions) silently breaks that wakeup. */\n')
assert OLD in s, 'fSwap comment'
s = s.replace(OLD, NEW, 1)

# --- 2: the idle flag has to be declared with the other locals ------------------------------
OLD = '\tbool logFI = false, logStall = false, logGivenUp = false;\n'
NEW = '\tbool logFI = false, logStall = false, logIdle = false, logGivenUp = false;\n'
assert OLD in s, 'locals'
s = s.replace(OLD, NEW, 1)

save(F, s)

# ---------------------------------------------------------------------------
# JudylnGPU.cpp -- 4: page size not hard-coded
# ---------------------------------------------------------------------------
g = load(G)
OLD = ('/* How much of a range gpu_wire=2 will fault in before giving up: 16 MB, 4096 pages. The\n'
       ' * addresses that fail today are 48-192 KB, so this never binds in practice; it bounds the\n'
       ' * worst case, which is GPU_BUFFER_MAX (256 MB, 65536 copyin calls) on the caller\'s thread. */\n'
       '#define kWireFaultMaxPages      4096u\n')
NEW = ('/* How much of a range gpu_wire=2 will fault in before giving up: 16 MB. Written in bytes and\n'
       ' * divided by PAGE_SIZE so it means the same thing if the page size ever changes. The\n'
       ' * addresses that fail today are 48-192 KB, so this never binds in practice; it bounds the\n'
       ' * worst case, which is GPU_BUFFER_MAX (256 MB) on the caller\'s thread. */\n'
       '#define kWireFaultMaxPages      ((16u << 20) / PAGE_SIZE)\n')
assert OLD in g, 'page cap'
g = g.replace(OLD, NEW, 1)

OLD = '\t\tunsigned pages = (unsigned) (request->size >> 12);\n'
NEW = '\t\tunsigned pages = (unsigned) (request->size / PAGE_SIZE);\n'
assert OLD in g, 'pages'
g = g.replace(OLD, NEW, 1)

save(G, g)
print('OK: chapter 130 fixes applied (1 2 3 4 5 7 8 9 11 12 13)')
