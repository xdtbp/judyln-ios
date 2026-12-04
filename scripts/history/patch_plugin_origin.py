#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Add the plugin's own origin (image path + build stamp) to the log.

Measured on 3 November: one boot printed `feature profile 1 (bootargs 334 bytes)` for
backboardd and two SpringBoards, then `feature profile 0,` -- the format of an older build --
for every SpringBoard after that. Two builds were in the same boot, so the next log has to
say which file each process loaded. dladdr answers that from the image the function itself
came from, which is true for a bundle and for the dylib alike.
"""

import hashlib
import shutil
import sys

P = '/root/dipper-xnu/work/hackios/userland/src/redwoodmetal.m'

src = open(P, 'r', encoding='utf-8').read()
before = hashlib.sha256(src.encode()).hexdigest()[:16]

ANCHOR_PRINT = """	va_start(ap, fmt);
	vprintf(fmt, ap);
	va_end(ap);
	fflush(stdout);
}
"""
assert src.count(ANCHOR_PRINT) == 1, 'rw_print body not found exactly once'

ORIGIN = """
/*
 * Which copy of this driver is speaking, and which build it is.
 *
 * One boot can carry two of them: on 3 November the same log held `feature profile 1
 * (bootargs 334 bytes)` from backboardd and two SpringBoards and `feature profile 0,` -- the
 * format of a build from before the zero guard -- from every SpringBoard after those. The
 * feature profile is what MPS decides to exist on, so which file a process loaded is not a
 * detail to be inferred from a log format: it is the first thing the log has to say.
 *
 * dladdr names the image this function itself came from, so the answer is true whether the
 * class came out of RedwoodMetal.bundle or out of libredwoodmetal.dylib. __DATE__/__TIME__
 * are this file's compile time and separate two builds of the same size.
 */
static void
rw_origin(void)
{
	static bool said;
	Dl_info info;

	if (said) {
		return;
	}
	said = true;
	if (dladdr((void *)&rw_origin, &info) != 0 && info.dli_fname != NULL) {
		rw_print("plugin image %s, built %s %s\\n", info.dli_fname, __DATE__, __TIME__);
	} else {
		rw_print("plugin image unknown to dladdr, built %s %s\\n", __DATE__, __TIME__);
	}
}
"""

src = src.replace(ANCHOR_PRINT, ANCHOR_PRINT + ORIGIN, 1)

ANCHOR_INIT = """- (instancetype)initWithAcceleratorPort:(io_service_t)port
{
	ensure_spi([self class]);
"""
assert src.count(ANCHOR_INIT) == 1, 'initWithAcceleratorPort not found exactly once'

NEW_INIT = ANCHOR_INIT.replace(
    "\tensure_spi([self class]);\n",
    "\trw_origin();\n\tensure_spi([self class]);\n")
src = src.replace(ANCHOR_INIT, NEW_INIT, 1)

open(P, 'w', encoding='utf-8').write(src)
after = hashlib.sha256(src.encode()).hexdigest()[:16]
print('patched', P, before, '->', after)
