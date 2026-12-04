#!/usr/bin/env python3
"""eagl.c: give a texture back the surface CoreAnimation's own glTexImage2D took it from.

Why (evidence):
- tools/mesa/freedreno-darwin.patch binds an IOSurface's memory to a texture with
  glEGLImageTargetTexture2DOES (redwood_gl_surface_texture, src/gl_osmesa.c). With glblit=0 the
  frame is drawn into that texture, which IS the display's surface.
- The log counts "textures: empty 0x1908/0x1908/0x1401: 12 times, up to 1125 x 2436": the window
  server calls glTexImage2D with no pixels on full-screen RGBA textures. A glTexImage2D gives the
  bound texture storage of its own, which ends the EGL image: from then on the frame is drawn into
  a private texture and the surface is never written -- the panel shows what the surface had.
- With glblit=1 this cannot be seen: the frame is copied from that private texture into the
  surface at the frame's end, so the copy still lands. It is only drawing straight into the surface
  (glblit=0) that loses the frame.

The fix: after such a glTexImage2D, if the texture is one of ours and is the memory of a surface of
the same size, bind the surface to it again -- and say so, a few times.
"""
import sys

PATH = "/root/dipper-xnu/work/hackios/userland/src/eagl.c"

edits = []


def edit(old, new, count=1):
    edits.append((old, new, count))


edit("\tstruct eagl *e = context;\n"
     "\n"
     "\tEAGL_ENTER(e, 0x970);\n"
     "\tif (level == 0) {\n"
     "\t\tnote_format(pixels ? \"filled\" : \"empty\", (GLenum)internal, format, type, width, height);\n"
     "\t}\n",
     "\tstruct eagl *e = context;\n"
     "\tstruct image *image;\n"
     "\tstatic unsigned given_back;             /* (how many times a surface was bound to a texture again) */\n"
     "\n"
     "\tEAGL_ENTER(e, 0x970);\n"
     "\tif (level == 0) {\n"
     "\t\tnote_format(pixels ? \"filled\" : \"empty\", (GLenum)internal, format, type, width, height);\n"
     "\t}\n")

edit("\tclear_now(e);\n"
     "\tif (target == GL_TEXTURE_2D && e->unit < 8) {\n"
     "\t\tgroup_forget(e, e->bound[e->unit]);\n",
     "\tclear_now(e);\n"
     "\t/*\n"
     "\t * Storage of its own ends the surface this texture was the memory of (glEGLImageTargetTexture2DOES):\n"
     "\t * a frame drawn into the texture after this goes nowhere, and one drawn into the surface itself\n"
     "\t * (glblit=0, no copy at the frame's end) is what the panel would not see. The window server does\n"
     "\t * this to full-screen textures of its own size -- \"textures: empty ... 1125 x 2436\" in the log --\n"
     "\t * so the surface goes back on, which is what the frame is to be drawn into.\n"
     "\t */\n"
     "\timage = target == GL_TEXTURE_2D && e->unit < 8 ? image_of(e, e->bound[e->unit]) : NULL;\n"
     "\tif (image != NULL && image->shared && width == (GLsizei)IOSurfaceGetWidth(image->surface) &&\n"
     "\t    height == (GLsizei)IOSurfaceGetHeight(image->surface)) {\n"
     "\t\tGLint bound = (GLint)e->bound[e->unit];\n"
     "\t\tbool back = redwood_gl_surface_texture(e->gl, IOSurfaceGetID(image->surface)) != 0;\n"
     "\n"
     "\t\tif (given_back < 12) {\n"
     "\t\t\tgiven_back++;\n"
     "\t\t\tsay(\"redwood-gl: texture %d of surface %u: given storage of its own, %s\\n\", bound,\n"
     "\t\t\t    IOSurfaceGetID(image->surface), back ? \"the surface's memory again\" : \"AND COULD NOT BE GIVEN IT BACK\");\n"
     "\t\t}\n"
     "\t}\n"
     "\tif (target == GL_TEXTURE_2D && e->unit < 8) {\n"
     "\t\tgroup_forget(e, e->bound[e->unit]);\n")

src = open(PATH, encoding="utf-8", errors="surrogateescape").read()
for old, new, count in edits:
    found = src.count(old)
    if found != count:
        sys.exit("expected %d of %r, found %d" % (count, old[:70], found))
    src = src.replace(old, new, count)
open(PATH, "w", encoding="utf-8", errors="surrogateescape").write(src)
print("eagl.c: %d edits applied" % len(edits))
