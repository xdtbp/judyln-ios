#!/usr/bin/env python3
"""eagl.c: let the frame's target keep its seed (boot-arg glseed=0).

target_to_surface() locks the surface it drew into, so that whoever looks at its seed sees that it
changed. The kernel's GPU driver reads that seed as "the processor wrote this surface: push 11.7 MB
of its cache out" -- 9.2 ms a frame for the display's surface. The GPU is what wrote it, so there
is nothing in the processor's cache that the GPU would miss. The display does not look at the seed
either: it waits for the fence of the last submission that named the surface (MiniIOSurfaceDrawn).
"""
import sys

PATH = "/root/dipper-xnu/work/hackios/userland/src/eagl.c"

edits = []


def edit(old, new, count=1):
    edits.append((old, new, count))


edit("static int wrap_shared = 1;             /* boot-arg glwrap=0: a picture with no pixel format is copied (see surface_shared) */\n",
     "static int wrap_shared = 1;             /* boot-arg glwrap=0: a picture with no pixel format is copied (see surface_shared) */\n"
     "static int target_seed = 1;             /* boot-arg glseed=0: the frame's target is not locked, so its seed does not change (see target_to_surface) */\n")

edit("\tif (image->shared) {\n"
     "\t\t/* whoever looks at the surface's seed is to see that it has changed */\n"
     "\t\tif (IOSurfaceLock(surface, 0, NULL) == 0) {\n"
     "\t\t\tIOSurfaceUnlock(surface, 0, NULL);\n"
     "\t\t}\n"
     "\t\treturn;\n"
     "\t}\n",
     "\tif (image->shared) {\n"
     "\t\t/*\n"
     "\t\t * Whoever looks at the surface's seed is to see that it has changed -- and the kernel's GPU\n"
     "\t\t * driver takes a changed seed for \"the processor has written this surface, push its cache\n"
     "\t\t * out\": 11.7 MB, 9.2 ms, every frame, for the display's own. The GPU is what wrote it, so\n"
     "\t\t * the processor's cache holds nothing of it that the GPU would miss, and the display does\n"
     "\t\t * not look at the seed at all (it waits for the fence: MiniIOSurfaceDrawn). glseed=0 says\n"
     "\t\t * so; with it the kernel skips the push and the frame costs its drawing and nothing else.\n"
     "\t\t */\n"
     "\t\tif (target_seed && IOSurfaceLock(surface, 0, NULL) == 0) {\n"
     "\t\t\tIOSurfaceUnlock(surface, 0, NULL);\n"
     "\t\t}\n"
     "\t\treturn;\n"
     "\t}\n")

edit('\t\twrap_shared = strstr(arguments, "glwrap=0") == NULL;\n',
     '\t\twrap_shared = strstr(arguments, "glwrap=0") == NULL;\n'
     '\t\ttarget_seed = strstr(arguments, "glseed=0") == NULL;\n')

src = open(PATH, encoding="utf-8", errors="surrogateescape").read()
for old, new, count in edits:
    found = src.count(old)
    if found != count:
        sys.exit("expected %d of %r, found %d" % (count, old[:60], found))
    src = src.replace(old, new, count)
open(PATH, "w", encoding="utf-8", errors="surrogateescape").write(src)
print("eagl.c: %d edits applied" % len(edits))
