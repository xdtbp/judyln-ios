#!/usr/bin/env python3
# ABGR 修复第二步：eagl.c 对 wrapped(alpha_first) surface 设置 swizzle 换通道
import os

P = '/root/dipper-xnu/work/hackios/userland/src/eagl.c'
s = open(P, encoding='utf-8', errors='surrogateescape').read()

# 1. 加 GL 常量（在 GL_BGRA 之后）
anchor1 = '#define GL_BGRA                         0x80e1\n'
add1 = anchor1 + '#define GL_RED                          0x1903\n' \
       '#define GL_GREEN                        0x1904\n' \
       '#define GL_BLUE                         0x1905\n' \
       '#define GL_ALPHA                        0x1906\n' \
       '#define GL_TEXTURE_SWIZZLE_RGBA         0x8e42\n'
if '#define GL_TEXTURE_SWIZZLE_RGBA' not in s:
    assert s.count(anchor1) == 1, 'GL_BGRA anchor'
    s = s.replace(anchor1, add1, 1)
    print('加 GL swizzle 常量')
else:
    print('[skip] 常量已存在')

# 2. surface_shared() 里加 swizzle
old2 = '''	if (!redwood_gl_surface_texture(e->gl, IOSurfaceGetID(surface))) {
		refused_import++;
		return false;
	}
	image->shared = true;
	e->shared++;
	return true;
}'''
new2 = '''	if (!redwood_gl_surface_texture(e->gl, IOSurfaceGetID(surface))) {
		refused_import++;
		return false;
	}
	if (image->alpha_first) {
		static const int abgr[4] = { GL_ALPHA, GL_RED, GL_GREEN, GL_BLUE };

		glTexParameteriv(GL_TEXTURE_2D, GL_TEXTURE_SWIZZLE_RGBA, abgr);
	}
	image->shared = true;
	e->shared++;
	return true;
}'''
assert s.count(old2) == 1, 'surface_shared anchor %d' % s.count(old2)
s = s.replace(old2, new2, 1)

open(P, 'w', encoding='utf-8', errors='surrogateescape').write(s)
print('eagl.c 已改：surface_shared 对 alpha_first 设 swizzle {ALPHA,RED,GREEN,BLUE}')
