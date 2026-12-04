#!/usr/bin/env python3
"""eagl.c: let a surface without a pixel format be the texture's memory, and time frame_end's wait.

1. surface_shared()/surface_mirrored() refused every ``alpha_first'' surface (pixelFormat 0, what
   CoreAnimation makes a picture on). Mesa now imports those as A8B8G8R8 (tools/mesa/
   freedreno-darwin.patch), so the refusal goes -- boot-arg glwrap=0 puts it back.
2. frame_end()'s wait is broken down: the pictures' copies, the fence, and everything else, so the
   next log says where the 12-15 ms a frame go.
"""
import sys

PATH = "/root/dipper-xnu/work/hackios/userland/src/eagl.c"

edits = []


def edit(old, new, count=1):
    edits.append((old, new, count))


# ---- 1a. the flag -------------------------------------------------------------------------
edit("static int share_surfaces = 1;          /* boot-arg glcopy=1: 0 */\n",
     "static int share_surfaces = 1;          /* boot-arg glcopy=1: 0 */\n"
     "static int wrap_shared = 1;             /* boot-arg glwrap=0: a picture with no pixel format is copied (see surface_shared) */\n")

# ---- 1b. the refusal, in surface_shared() and surface_mirrored() ---------------------------
edit("\tif (image->alpha_first) {\n\t\trefused_alpha++;\n\t\treturn false;\n\t}\n",
     "\tif (image->alpha_first && !wrap_shared) {\n\t\trefused_alpha++;\n\t\treturn false;\n\t}\n", 2)

# ---- 1c. the boot-arg ---------------------------------------------------------------------
edit('\t\tshare_surfaces = strstr(arguments, "glcopy=1") == NULL;\n',
     '\t\tshare_surfaces = strstr(arguments, "glcopy=1") == NULL;\n'
     '\t\twrap_shared = strstr(arguments, "glwrap=0") == NULL;\n')

# ---- 2. frame_end(): where the waiting goes ------------------------------------------------
edit("\tuint64_t before, waited, after;\n\tunsigned copied = 0, in_place = 0;\n",
     "\tuint64_t before, waited, after;\n"
     "\tuint64_t looped, flushed;                    /* (before the pictures were copied, and before the fence) */\n"
     "\tunsigned copied = 0, in_place = 0;\n")

edit("\t}\n\tif (in_place != 0 && !finished && wait_for_frames) {",
     "\t}\n\tlooped = now_us();\n\tif (in_place != 0 && !finished && wait_for_frames) {")

edit("\tif (scan_pending) {\n\t\tscan_pending = false;",
     "\tflushed = now_us();\n\tif (scan_pending) {\n\t\tscan_pending = false;")

edit('\t\t    "(%llu KB); %u picture%s copied out, %u drawn in place; %llu us (%llu handing on, %llu waiting, %llu copying "\n'
     '\t\t    "out), %llu before it for the IOSurfaces, %llu us inside GL calls\\n", e->frames, e->calls, e->draws, e->triangles, e->clears, e->uploads,\n'
     '\t\t    e->upload_bytes >> 10, copied, copied == 1 ? "" : "s", in_place, after - e->began, e->flushing, waited - before,\n'
     '\t\t    after - waited, e->attaching, gl_in_calls_us);',
     '\t\t    "(%llu KB); %u picture%s copied out, %u drawn in place; %llu us (%llu handing on, %llu waiting: %llu the "\n'
     '\t\t    "pictures, %llu the fence, %llu the rest; %llu copying out), %llu before it for the IOSurfaces, %llu us "\n'
     '\t\t    "inside GL calls\\n", e->frames, e->calls, e->draws, e->triangles, e->clears, e->uploads,\n'
     '\t\t    e->upload_bytes >> 10, copied, copied == 1 ? "" : "s", in_place, after - e->began, e->flushing, waited - before,\n'
     '\t\t    looped - before, flushed - looped, waited - flushed, after - waited, e->attaching, gl_in_calls_us);')

# ---- 3. summary(): what the images are -------------------------------------------------
edit('\tfor (unsigned i = 0; i < sizeof(formats) / sizeof(formats[0]) && formats[i].count; i++) {',
     '\t{\n'
     '\t\tunsigned targets = 0, mirrored = 0, in_memory = 0, wrapped = 0;\n'
     '\n'
     '\t\tfor (unsigned i = 0; i < e->image_count; i++) {\n'
     '\t\t\ttargets += e->images[i].target != 0;\n'
     '\t\t\tmirrored += e->images[i].mirror != 0;\n'
     '\t\t\tin_memory += e->images[i].shared != 0;\n'
     '\t\t\twrapped += e->images[i].wrapped != 0;\n'
     '\t\t}\n'
     '\t\tsay("redwood-gl:   %u images: %u targets, %u mirrored, %u are the surfaces\' memory, %u have no pixel format\\n",\n'
     '\t\t    e->image_count, targets, mirrored, in_memory, wrapped);\n'
     '\t}\n'
     '\tfor (unsigned i = 0; i < sizeof(formats) / sizeof(formats[0]) && formats[i].count; i++) {')

src = open(PATH, encoding="utf-8", errors="surrogateescape").read()
for old, new, count in edits:
    found = src.count(old)
    if found != count:
        sys.exit("expected %d of %r, found %d" % (count, old[:70], found))
    src = src.replace(old, new, count)
open(PATH, "w", encoding="utf-8", errors="surrogateescape").write(src)
print("eagl.c: %d edits applied" % len(edits))
