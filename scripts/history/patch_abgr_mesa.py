#!/usr/bin/env python3
# ABGR 修复第一步：Mesa 的 osmesa_surface_resource 对 wrapped surface 也用 B8G8R8A8 导入
# （A8B8G8R8 被 resource_from_handle 拒，改回 freedreno 支持的 B8G8R8A8，靠 eagl.c swizzle 换通道）
import os

P = '/root/dipper-xnu/work/hackios/tools/mesa/freedreno-darwin.patch'
s = open(P, encoding='utf-8', errors='surrogateescape').read()

# 1. 注释块（说明 wrapped 也导入为 B8G8R8A8，靠 swizzle）
old_comment = '''+   /*
+    * No pixel format at all: CoreAnimation's own surfaces, the pictures it makes a surface
+    * around. Their pixels are opacity first, then blue, green and red (userland/src/eagl.c,
+    * attachImage()), so the first byte is the opacity -- where B8G8R8A8 would take it for
+    * blue and the last byte for the opacity, and every black picture would come out clear.
+    */'''
new_comment = '''+   /*
+    * No pixel format at all: CoreAnimation's own surfaces, the pictures it makes a surface
+    * around. Their pixels are opacity first, then blue, green and red (userland/src/eagl.c,
+    * attachImage()). They import as B8G8R8A8 like the BGRA ones do, and eagl.c undoes the
+    * byte-order difference with GL_TEXTURE_SWIZZLE_RGBA (see surface_shared() there).
+    */'''
assert s.count(old_comment) == 1, 'comment anchor %d' % s.count(old_comment)
s = s.replace(old_comment, new_comment, 1)

# 2. 判断逻辑：pixel_format==0 不再换 A8B8G8R8，和 BGRA 一样用 B8G8R8A8
old_if = '''+   if (s.pixel_format == 0)
+      templ.format = PIPE_FORMAT_A8B8G8R8_UNORM;
+   else if (s.pixel_format != 0x42475241 /* 'BGRA' */)
+      return NULL;'''
new_if = '''+   if (s.pixel_format != 0 && s.pixel_format != 0x42475241 /* 'BGRA' */)
+      return NULL;'''
assert s.count(old_if) == 1, 'if anchor %d' % s.count(old_if)
s = s.replace(old_if, new_if, 1)

# 3. hunk 头重算：+97 -> +95（判断少了 2 行）
assert s.count('@@ -26,6 +26,97 @@') == 1, 'hunk header'
s = s.replace('@@ -26,6 +26,97 @@', '@@ -26,6 +26,95 @@', 1)

open(P, 'w', encoding='utf-8', errors='surrogateescape').write(s)
print('freedreno-darwin.patch 已改：wrapped 用 B8G8R8A8 + swizzle 注释 + hunk 头 95')
