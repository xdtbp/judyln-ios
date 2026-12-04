#!/usr/bin/env python3
"""Let Mesa import an IOSurface that has no pixel format (CoreAnimation's own surfaces).

Their pixels are opacity first, then blue, green, red (userland/src/eagl.c, attachImage), so the
texture is PIPE_FORMAT_A8B8G8R8_UNORM and not B8G8R8A8. The hunk that adds osmesa_surface_resource()
is rewritten, and its header's line counts are recounted so `patch' takes it.
"""
import re
import sys

PATH = "/root/dipper-xnu/work/hackios/tools/mesa/freedreno-darwin.patch"

OLD = [
    "+   if (s.pixel_format != 0x42475241 /* 'BGRA' */ || s.planes != 0)\n",
    "+      return NULL;\n",
]

NEW = [
    "+   if (s.planes != 0)\n",
    "+      return NULL;\n",
    "+   /*\n",
    "+    * No pixel format at all: CoreAnimation's own surfaces, the pictures it makes a surface\n",
    "+    * around. Their pixels are opacity first, then blue, green and red (userland/src/eagl.c,\n",
    "+    * attachImage()), so the first byte is the opacity -- where B8G8R8A8 would take it for\n",
    "+    * blue and the last byte for the opacity, and every black picture would come out clear.\n",
    "+    */\n",
    "+   if (s.pixel_format == 0)\n",
    "+      templ.format = PIPE_FORMAT_A8B8G8R8_UNORM;\n",
    "+   else if (s.pixel_format != 0x42475241 /* 'BGRA' */)\n",
    "+      return NULL;\n",
]

src = open(PATH, encoding="utf-8", errors="surrogateescape").read()
lines = src.splitlines(keepends=True)

# locate the hunk that adds the function
start = None
for i, line in enumerate(lines):
    if line.startswith("@@ ") and i + 1 < len(lines) and "frontend/winsys_handle.h" in "".join(lines[i:i + 12]):
        start = i
        break
if start is None:
    sys.exit("the hunk of osmesa_surface_resource was not found")

# its extent: up to the next hunk header, the next file, or the end
end = start + 1
while end < len(lines):
    line = lines[end]
    if line.startswith("@@ ") or line.startswith("diff --git") or line.startswith("--- ") or line.startswith("index "):
        break
    end += 1

body = lines[start + 1:end]
text = "".join(body)
old = "".join(OLD)
if text.count(old) != 1:
    sys.exit("the format check appears %d times, not 1" % text.count(old))
text = text.replace(old, "".join(NEW), 1)

header = lines[start]
m = re.match(r"@@ -(\d+),(\d+) \+(\d+),(\d+) @@(.*)", header.rstrip("\n"))
if not m:
    sys.exit("hunk header is not of the counted form: %r" % header)
old_start, old_count, new_start, new_count = (int(m.group(1)), int(m.group(2)), int(m.group(3)), int(m.group(4)))

new_body = text.splitlines(keepends=True)
context = sum(1 for l in new_body if l.startswith(" "))
removed = sum(1 for l in new_body if l.startswith("-"))
added = sum(1 for l in new_body if l.startswith("+"))
if context + removed != old_count:
    sys.exit("old lines %d in the hunk, header says %d" % (context + removed, old_count))
header = "@@ -%d,%d +%d,%d @@%s\n" % (old_start, context + removed, new_start, context + added, m.group(5))

lines[start:end] = [header] + new_body
open(PATH, "w", encoding="utf-8", errors="surrogateescape").write("".join(lines))
print("freedreno-darwin.patch: hunk %d,%d -> %d,%d" % (old_count, new_count, context + removed, context + added))
