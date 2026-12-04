#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""给 eagl.c 加"表面为何不能被零拷贝"的原因计数，summary 里打印。

背景：画面卡顿(~7fps)的元凶是 frame_end 里对"非共享"表面做 glReadPixels(GPU->CPU 回读)，
日志显示 26/30 个 IOSurface "had to be copied"。零拷贝判定在 surface_shared()/surface_mirrored()
里被多个条件拒绝，但没有记录是哪一个，导致无法定位。这里把每个拒绝原因分别计数。
"""

import shutil

S = '/root/dipper-xnu/work/hackios/userland/src/eagl.c'
with open(S, encoding='utf-8', errors='surrogateescape') as f:
    src = f.read()

# 1) 声明原因计数器（放在 share_surfaces 定义附近）
anchor = 'static int share_surfaces = 1;          /* boot-arg glcopy=1: 0 */'
assert src.count(anchor) == 1
src = src.replace(anchor, anchor + '''
static unsigned refused_invert, refused_alpha, refused_format, refused_type;
static unsigned refused_plane, refused_size, refused_import, refused_target;''', 1)

# 2) surface_mirrored 里逐条计数（需要 !image->target 单列）
old_m = '''	if (!blit_targets || !share_surfaces || !image->target || image->alpha_first ||
	    image->format != GL_BGRA || image->type != GL_UNSIGNED_BYTE || image->plane != 0 ||
	    (size_t)image->width != IOSurfaceGetWidth(surface) || (size_t)image->height != IOSurfaceGetHeight(surface)) {
		return false;
	}'''
new_m = '''	if (!blit_targets || !share_surfaces) {
		return false;
	}
	if (!image->target) {
		refused_target++;
		return false;
	}
	if (image->alpha_first) {
		refused_alpha++;
		return false;
	}
	if (image->format != GL_BGRA) {
		refused_format++;
		return false;
	}
	if (image->type != GL_UNSIGNED_BYTE) {
		refused_type++;
		return false;
	}
	if (image->plane != 0) {
		refused_plane++;
		return false;
	}
	if ((size_t)image->width != IOSurfaceGetWidth(surface) ||
	    (size_t)image->height != IOSurfaceGetHeight(surface)) {
		refused_size++;
		return false;
	}'''
assert src.count(old_m) == 1, 'surface_mirrored anchor'
src = src.replace(old_m, new_m, 1)

# 3) surface_mirrored 里 import 失败也计数
old_mi = '''	if (!redwood_gl_surface_texture(e->gl, IOSurfaceGetID(surface))) {
		glBindTexture(GL_TEXTURE_2D, (GLuint)bound);
		glDeleteTextures(1, &image->mirror);
		image->mirror = 0;
		return false;
	}'''
new_mi = '''	if (!redwood_gl_surface_texture(e->gl, IOSurfaceGetID(surface))) {
		refused_import++;
		glBindTexture(GL_TEXTURE_2D, (GLuint)bound);
		glDeleteTextures(1, &image->mirror);
		image->mirror = 0;
		return false;
	}'''
assert src.count(old_mi) == 1, 'surface_mirrored import anchor'
src = src.replace(old_mi, new_mi, 1)

# 4) surface_shared 里逐条计数
old_s = '''	if (!share_surfaces || image->invert || image->alpha_first || image->format != GL_BGRA || image->type != GL_UNSIGNED_BYTE ||
	    image->plane != 0 || (size_t)image->width != IOSurfaceGetWidth(surface) ||
	    (size_t)image->height != IOSurfaceGetHeight(surface) ||
	    !redwood_gl_surface_texture(e->gl, IOSurfaceGetID(surface))) {
		e->refused++;
		return false;
	}'''
new_s = '''	if (!share_surfaces) {
		return false;
	}
	if (image->invert) {
		refused_invert++;
		return false;
	}
	if (image->alpha_first) {
		refused_alpha++;
		return false;
	}
	if (image->format != GL_BGRA) {
		refused_format++;
		return false;
	}
	if (image->type != GL_UNSIGNED_BYTE) {
		refused_type++;
		return false;
	}
	if (image->plane != 0) {
		refused_plane++;
		return false;
	}
	if ((size_t)image->width != IOSurfaceGetWidth(surface) ||
	    (size_t)image->height != IOSurfaceGetHeight(surface)) {
		refused_size++;
		return false;
	}
	if (!redwood_gl_surface_texture(e->gl, IOSurfaceGetID(surface))) {
		refused_import++;
		return false;
	}'''
assert src.count(old_s) == 1, 'surface_shared anchor'
src = src.replace(old_s, new_s, 1)

# 5) summary 里打印拒绝原因（在 after N frames 那行之后）
old_sum = '''	    e->attach_us / frames, e->shared, e->refused, e->shaders, e->programs, widest_texture, tallest_texture, e->errors);'''
new_sum = old_sum + '''\n	say("redwood-gl:   surfaces not shared directly: %u inverted, %u alpha-first, %u not BGRA, %u not 8-bit, %u not plane 0, %u wrong size, %u import failed, %u not a target\\n",
	    refused_invert, refused_alpha, refused_format, refused_type, refused_plane, refused_size, refused_import, refused_target);'''
assert src.count(old_sum) == 1, 'summary anchor'
src = src.replace(old_sum, new_sum, 1)

shutil.copy2(S, S + '.before-refuse-log')
with open(S, 'w', encoding='utf-8', errors='surrogateescape') as f:
    f.write(src)
print('patched', S)
