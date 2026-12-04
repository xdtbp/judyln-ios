#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
补 CoreAnimation 的 Metal 合成器必需的 blit selector：
  copyFromTexture:sourceSlice:sourceLevel:sourceOrigin:sourceSize:
      toTexture:destinationSlice:destinationLevel:destinationOrigin:

真机日志（metal3 主路径，2026-11-05 19:0x）：
  -[RedwoodMetalBlitEncoder copyFromTexture:...toTexture:...]: unrecognized selector
  -> NSInvalidArgumentException -> signal 6 -> backboardd 连续崩溃 34 次

现有 encoder 只有 copyFromTexture:...toBuffer:，纹理到纹理这一条没实现。
用已有的 mesa.texture_read / texture_write（与 metal_scan_frame 同源）做整块拷贝，
不引入新 encoder、不动 shader。
"""
import os
import shutil

P = '/root/dipper-xnu/work/hackios/userland/src/redwoodmetal.m'
src = open(P, encoding='utf-8').read()
shutil.copy(P, P + '.before-tex2tex')

anchor = r'''/* Everything this driver holds is shared memory, so there is no resource to wait on. */
- (void)synchronizeResource:(id)resource
'''
method = r'''/*
 * Texture -> texture.  CoreAnimation's Metal compositor composites layers with this call
 * (its first unimplemented selector on the Metal path was an unrecognized-selector abort in
 * backboardd, 34 restarts in a row).  The driver's textures are shared memory, so the copy is
 * a read into a scratch buffer followed by a write, exactly as the existing
 * copyFromTexture:...toBuffer: and copyFromBuffer:...toTexture: do.
 *
 * destinationOrigin may differ from sourceOrigin; both are passed through to the compiler
 * library, which applies the origin to each side independently.
 */
- (void)copyFromTexture:(id)sourceTexture
            sourceSlice:(NSUInteger)sourceSlice
            sourceLevel:(NSUInteger)sourceLevel
           sourceOrigin:(MTLOrigin)sourceOrigin
             sourceSize:(MTLSize)sourceSize
              toTexture:(id)destinationTexture
       destinationSlice:(NSUInteger)destinationSlice
       destinationLevel:(NSUInteger)destinationLevel
      destinationOrigin:(MTLOrigin)destinationOrigin
{
	char why[256] = { 0 };
	unsigned from[3] = { (unsigned)sourceOrigin.x, (unsigned)sourceOrigin.y,
			     (unsigned)sourceOrigin.z };
	unsigned to[3] = { (unsigned)destinationOrigin.x, (unsigned)destinationOrigin.y,
			   (unsigned)destinationOrigin.z };
	unsigned size[3] = { (unsigned)sourceSize.width, (unsigned)sourceSize.height,
			     (unsigned)sourceSize.depth ? (unsigned)sourceSize.depth : 1u };
	size_t row = (size_t)size[0] * 4;      /* the compositor's BGRA8 layers */
	void *bytes;

	if (_ended || size[0] == 0 || size[1] == 0 || row == 0) {
		return;
	}
	if (sourceTexture == nil || destinationTexture == nil ||
	    ![sourceTexture isKindOfClass:[RedwoodMetalTexture class]] ||
	    ![destinationTexture isKindOfClass:[RedwoodMetalTexture class]] ||
	    mesa.texture_read == NULL || mesa.texture_write == NULL) {
		return;
	}
	bytes = malloc(row * size[1]);
	if (bytes == NULL) {
		return;
	}
	if (mesa.texture_read([(RedwoodMetalTexture *)sourceTexture mesaTexture],
			      (unsigned)sourceLevel, (unsigned)sourceSlice,
			      from, size, bytes, row, why, sizeof(why)) != 0) {
		rw_print("blit: texture-to-texture read: %s\n", why);
		free(bytes);
		return;
	}
	if (mesa.texture_write([(RedwoodMetalTexture *)destinationTexture mesaTexture],
			       (unsigned)destinationLevel, (unsigned)destinationSlice,
			       to, size, bytes, row, why, sizeof(why)) != 0) {
		rw_print("blit: texture-to-texture write: %s\n", why);
	}
	free(bytes);
}

'''
assert src.count(anchor) == 1, 'anchor %d' % src.count(anchor)
src = src.replace(anchor, method + anchor)
open(P, 'w', encoding='utf-8').write(src)
print('已插入 copyFromTexture:...toTexture:  (%d -> %d bytes)' %
      (os.path.getsize(P + '.before-tex2tex'), os.path.getsize(P)))
