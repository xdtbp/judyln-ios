# -*- coding: utf-8 -*-
"""
Two changes for the "many colour blocks, textures look fine" boot:

1. Make FD_MESA_DEBUG=sysmem certain for the Metal side.  The GLES path sets it from
   eagl.c (glenv=...), but libredwoodair.dylib is a SEPARATE Mesa/freedreno instance
   loaded with dlopen.  Project docs record the exact failure this fixes:
   "BGRA framebuffer + GMEM(tiled) rendering -> colour byte order scrambled ->
   flower screen / translucent turns black / elements missing".  Setting it right
   before dlopen removes the load-order dependency on eagl.c.

2. Sample the pixels that metal_scan_frame() actually hands to the display, once every
   300 frames.  This tells the next boot whether the colour blocks are already in the
   copied frame (uninitialised garbage / channel swap) or introduced further downstream.
"""
import shutil

P = '/root/dipper-xnu/work/hackios/userland/src/redwoodmetal.m'
s = open(P, encoding='utf-8').read()
shutil.copy(P, P + '.before-colordiag')

# ---- 1) sysmem before the compiler library is opened ----
old1 = '''\ttried = true;
\tmesa.handle = dlopen("/redwood/lib/libredwoodair.dylib", RTLD_NOW);
'''
new1 = '''\ttried = true;
\t/*
\t * CoreAnimation composites into BGRA drawables.  freedreno's GMEM (tiled) path
\t * reads those bytes in the wrong order, which is the colour-block/black-box
\t * failure the GLES side fixes with glenv=FD_MESA_DEBUG=sysmem.  This library is a
\t * different Mesa instance, loaded here with dlopen, and eagl.c may not have set
\t * the variable yet -- so make it certain before the freedreno screen exists.
\t */
\t{
\t\tconst char *fdm = getenv("FD_MESA_DEBUG");

\t\tif (fdm == NULL || strstr(fdm, "sysmem") == NULL) {
\t\t\tsetenv("FD_MESA_DEBUG", "sysmem", 1);
\t\t}
\t\trw_print("compiler library: FD_MESA_DEBUG=%s when the freedreno screen is made\\n",
\t\t    getenv("FD_MESA_DEBUG"));
\t}
\tmesa.handle = dlopen("/redwood/lib/libredwoodair.dylib", RTLD_NOW);
'''
assert s.count(old1) == 1, 'mesa anchor %d' % s.count(old1)
s = s.replace(old1, new1)

# ---- 2) sample the copied frame ----
old2 = '''\tgMetalScanBlits++;
\treturn 1;
}
'''
new2 = '''\tgMetalScanBlits++;
\tif ((gMetalScanBlits % 300) == 1) {
\t\tconst uint32_t *first = (const uint32_t *)scratch;
\t\tconst uint32_t *mid = (const uint32_t *)((char *)scratch +
\t\t    row * (gMetalScanHeight / 2));
\t\tconst uint32_t *last = (const uint32_t *)((char *)scratch +
\t\t    row * (gMetalScanHeight - 1));

\t\tprintf("metal scan: frame %u pixels first %08x %08x %08x, mid %08x %08x %08x, "
\t\t       "last %08x %08x %08x (row %lu, %ux%u)\\n",
\t\t    (unsigned)gMetalScanBlits,
\t\t    first[0], first[1], first[2], mid[0], mid[1], mid[2],
\t\t    last[0], last[1], last[2],
\t\t    (unsigned long)row, gMetalScanWidth, gMetalScanHeight);
\t}
\treturn 1;
}
'''
assert s.count(old2) == 1, 'scan anchor %d' % s.count(old2)
s = s.replace(old2, new2)

open(P, 'w', encoding='utf-8').write(s)
print('colordiag patch applied (2 replacements)')
