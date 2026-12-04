#!/usr/bin/env python3
"""eagl.c: time the copy of the picture into the surface (target_to_surface's two blits).

Why: the frame's `waiting` is 8,967 us and it holds that copy plus the glFlush that follows it. Which
of the two it is decides what can be done about it: a blit that Mesa takes through util_blitter is a
GPU operation of a millisecond or two; one it takes through a read-back is 11 MB of memory and 10 ms.
Measured now, said in the summary (every 200 frames).
"""
import sys

PATH = "/root/dipper-xnu/work/hackios/userland/src/eagl.c"

edits = []


def edit(old, new, count=1):
    edits.append((old, new, count))


edit("static int target_seed = 1;             /* boot-arg glseed=0: the frame's target is not locked, so its seed does not change (see target_to_surface) */\n",
     "static int target_seed = 1;             /* boot-arg glseed=0: the frame's target is not locked, so its seed does not change (see target_to_surface) */\n"
     "static uint64_t blit_us;                /* the picture copied into the surface (target_to_surface): how long, how many */\n"
     "static unsigned blit_count;\n")

edit("\t\tglBlitFramebuffer(0, 0, image->width, image->height, 0, image->invert ? image->height : 0, image->width,\n"
     "\t\t    image->invert ? 0 : image->height, GL_COLOR_BUFFER_BIT, GL_NEAREST);\n",
     "\t\t{\n"
     "\t\t\tuint64_t began = now_us();\n"
     "\n"
     "\t\t\tglBlitFramebuffer(0, 0, image->width, image->height, 0, image->invert ? image->height : 0, image->width,\n"
     "\t\t\t    image->invert ? 0 : image->height, GL_COLOR_BUFFER_BIT, GL_NEAREST);\n"
     "\t\t\tblit_us += now_us() - began;\n"
     "\t\t\tblit_count++;\n"
     "\t\t}\n")

edit('\tsay("redwood-gl:   surfaces not shared directly:',
     '\tif (blit_count != 0) {\n'
     '\t\tsay("redwood-gl:   the picture into the surface: %llu us each, %u of them (its glFlush is in \\"waiting\\")\\n",\n'
     '\t\t    blit_us / blit_count, blit_count);\n'
     '\t}\n'
     '\tblit_us = 0;\n'
     '\tblit_count = 0;\n'
     '\tsay("redwood-gl:   surfaces not shared directly:')

src = open(PATH, encoding="utf-8", errors="surrogateescape").read()
for old, new, count in edits:
    found = src.count(old)
    if found != count:
        sys.exit("expected %d of %r, found %d" % (count, old[:70], found))
    src = src.replace(old, new, count)
open(PATH, "w", encoding="utf-8", errors="surrogateescape").write(src)
print("eagl.c: %d edits applied" % len(edits))
