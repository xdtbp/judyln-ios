#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Gate `metal_props on` behind a boot argument, so a boot that did not ask for Metal
keeps every daemon off it.

Why this and not a smarter device: Metal's checks on a device object are asserts. A daemon
handed one that cannot serve it does not fall back to another renderer, it aborts, and
launchd restarts an aborting daemon -- the measured 3 November log is 23 such aborts of
SpringBoard in two minutes, every one of them `MPSImageGaussianBlur initWithDevice: Failed
to get MPSDevice` after a device that answered `feature profile 0`.

The plan in docs/metal-plan.md, step 7, is the same shape: a boot argument decides who is
shown the device, and the window server is not among them until the driver can draw. Here
the switch is the property pair, so the argument guards the switch:

  metal=1          the kernel's IOAcceleratorES accepts the two properties (unchanged)
  metal_clients=1  this program may set them at boot; without it `on` says why and exits 0

`on` still works by hand in a boot that has metal=1, which is how a test session asks for
the device without promising it to SpringBoard at the same time.
"""

import hashlib

P = '/root/dipper-xnu/work/hackios/userland/src/metal_props.c'

src = open(P, 'r', encoding='utf-8').read()
before = hashlib.sha256(src.encode()).hexdigest()[:16]

A_INC = """#include <stdio.h>
#include <string.h>
#include <unistd.h>
"""
assert src.count(A_INC) == 1, 'includes not found exactly once'

src = src.replace(A_INC, """#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <sys/sysctl.h>
#include <unistd.h>
""", 1)

A_DEF = """#define kPluginNameKey  "MetalPluginName"
#define kPluginClassKey "MetalPluginClassName"
"""
assert src.count(A_DEF) == 1, 'key defines not found exactly once'

GATE = A_DEF + """
/*
 * Whether this boot asked for Metal to be handed to the system. Absent means no: the
 * measured cost of being wrong is a daemon that aborts on an assert and is restarted in a
 * loop, and the desktop is the thing that pays for it (docs/metal-plan.md, step 7).
 */
static int
clients_allowed(void)
{
	char args[1024];
	size_t size = sizeof(args);
	const char *at;

	if (sysctlbyname("kern.bootargs", args, &size, NULL, 0) != 0 || size == 0) {
		return 0;
	}
	if (size >= sizeof(args)) {
		size = sizeof(args) - 1;
	}
	args[size] = '\\0';
	at = strstr(args, "metal_clients=");
	if (at == NULL || (at != args && at[-1] != ' ')) {
		return 0;
	}
	return atoi(at + strlen("metal_clients=")) > 0;
}
"""
src = src.replace(A_DEF, GATE, 1)

A_ON = """	if (strcmp(what, "on") == 0) {
		bad = set_both(service, argc > 3 ? argv[2] : "RedwoodMetal",
		    argc > 3 ? argv[3] : "RedwoodMetalDevice");
	} else if (strcmp(what, "off") == 0) {"""
assert src.count(A_ON) == 1, 'on branch not found exactly once'

NEW_ON = """	if (strcmp(what, "on") == 0) {
		if (!clients_allowed()) {
			printf("metal_props: metal_clients= was not given at boot, so the device "
			       "stays closed: a process handed one that cannot serve it aborts, and "
			       "launchd restarts it in a loop (boot with metal_clients=1 to try it)\\n");
		} else {
			bad = set_both(service, argc > 3 ? argv[2] : "RedwoodMetal",
			    argc > 3 ? argv[3] : "RedwoodMetalDevice");
		}
	} else if (strcmp(what, "off") == 0) {"""
src = src.replace(A_ON, NEW_ON, 1)

open(P, 'w', encoding='utf-8').write(src)
print('patched', P, before, '->', hashlib.sha256(src.encode()).hexdigest()[:16])
