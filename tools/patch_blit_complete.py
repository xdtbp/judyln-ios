#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
一次补齐 MTLBlitCommandEncoder 的调用面（按 iOS 16.5 SDK 头文件清单）。

真机迭代记录：
  19:0x 第一次 Metal 主路径 -> 崩在 copyFromTexture:...toTexture:... (34 次)
  19:28 补上该 selector 后 -> 崩在 generateMipmapsForTexture: (28 次)
为避免每开一次机只解决一个 unrecognized selector，这里把 SDK 里剩下的 blit 方法
全部补齐：数据搬运的变体转发到已实现的版本，其余（mipmap/fence/optimize/indirect/
synchronizeTexture）按"共享内存、单 mip 层"的语义做空实现。

不引入新 encoder、不动 shader、不动内核。
"""
import os
import shutil

P = '/root/dipper-xnu/work/hackios/userland/src/redwoodmetal.m'
src = open(P, encoding='utf-8').read()
shutil.copy(P, P + '.before-blitcomplete')

anchor = r'''/* Everything this driver holds is shared memory, so there is no resource to wait on. */
- (void)synchronizeResource:(id)resource
'''

block = r'''/*
 * The rest of MTLBlitCommandEncoder's surface (iOS 16.5 SDK).  CoreAnimation's Metal
 * compositor walks more of this protocol than a simple app does: the first two boots died
 * on copyFromTexture:...toTexture: and then generateMipmapsForTexture:, both plain
 * unrecognized selectors.  Rather than fixing one per boot, fill the whole surface.
 *
 * Two kinds:
 *   - copies with extra arguments are forwarded to the real copies above (options are
 *     irrelevant here; this driver's resources are shared memory with one queue);
 *   - everything that only describes an optimisation, a fence or a mip chain is a no-op:
 *     the compiler library keeps one mip level and the CPU/GPU see the same bytes.
 */
- (void)generateMipmapsForTexture:(id<MTLTexture>)texture
{
	(void)texture;              /* one mip level; there is no chain to generate */
}

- (void)synchronizeTexture:(id<MTLTexture>)texture slice:(NSUInteger)slice level:(NSUInteger)level
{
	(void)texture; (void)slice; (void)level;
}

- (void)copyFromBuffer:(id)sourceBuffer
	  sourceOffset:(NSUInteger)sourceOffset
     sourceBytesPerRow:(NSUInteger)sourceBytesPerRow
   sourceBytesPerImage:(NSUInteger)sourceBytesPerImage
	    sourceSize:(MTLSize)sourceSize
	     toTexture:(id)destinationTexture
      destinationSlice:(NSUInteger)destinationSlice
      destinationLevel:(NSUInteger)destinationLevel
     destinationOrigin:(MTLOrigin)destinationOrigin
	       options:(NSUInteger)options
{
	(void)options;
	[self copyFromBuffer:sourceBuffer sourceOffset:sourceOffset
	    sourceBytesPerRow:sourceBytesPerRow sourceBytesPerImage:sourceBytesPerImage
	    sourceSize:sourceSize toTexture:destinationTexture
	    destinationSlice:destinationSlice destinationLevel:destinationLevel
	    destinationOrigin:destinationOrigin];
}

- (void)copyFromTexture:(id)sourceTexture
	    sourceSlice:(NSUInteger)sourceSlice
	    sourceLevel:(NSUInteger)sourceLevel
	   sourceOrigin:(MTLOrigin)sourceOrigin
	     sourceSize:(MTLSize)sourceSize
	       toBuffer:(id)destinationBuffer
      destinationOffset:(NSUInteger)destinationOffset
 destinationBytesPerRow:(NSUInteger)destinationBytesPerRow
destinationBytesPerImage:(NSUInteger)destinationBytesPerImage
	       options:(NSUInteger)options
{
	(void)options;
	[self copyFromTexture:sourceTexture sourceSlice:sourceSlice sourceLevel:sourceLevel
	    sourceOrigin:sourceOrigin sourceSize:sourceSize toBuffer:destinationBuffer
	    destinationOffset:destinationOffset destinationBytesPerRow:destinationBytesPerRow
	    destinationBytesPerImage:destinationBytesPerImage];
}

/* iOS 13 convenience: copy every whole surface. */
- (void)copyFromTexture:(id<MTLTexture>)sourceTexture toTexture:(id<MTLTexture>)destinationTexture
{
	MTLOrigin zero = MTLOriginMake(0, 0, 0);
	MTLSize whole = MTLSizeMake([sourceTexture width], [sourceTexture height], 1);

	[self copyFromTexture:sourceTexture sourceSlice:0 sourceLevel:0 sourceOrigin:zero
	    sourceSize:whole toTexture:destinationTexture destinationSlice:0
	    destinationLevel:0 destinationOrigin:zero];
}

/* iOS 13 slices/levels variant: forward each level, shrinking the box with the level. */
- (void)copyFromTexture:(id<MTLTexture>)sourceTexture
	    sourceSlice:(NSUInteger)sourceSlice
	    sourceLevel:(NSUInteger)sourceLevel
	      toTexture:(id<MTLTexture>)destinationTexture
       destinationSlice:(NSUInteger)destinationSlice
       destinationLevel:(NSUInteger)destinationLevel
	     sliceCount:(NSUInteger)sliceCount
	     levelCount:(NSUInteger)levelCount
{
	MTLOrigin zero = MTLOriginMake(0, 0, 0);

	for (NSUInteger s = 0; s < sliceCount; s++) {
		for (NSUInteger l = 0; l < levelCount; l++) {
			NSUInteger w = [sourceTexture width] >> l, h = [sourceTexture height] >> l;

			if (w == 0 || h == 0) {
				continue;
			}
			[self copyFromTexture:sourceTexture sourceSlice:sourceSlice + s
			    sourceLevel:sourceLevel + l sourceOrigin:zero
			    sourceSize:MTLSizeMake(w, h, 1) toTexture:destinationTexture
			    destinationSlice:destinationSlice + s
			    destinationLevel:destinationLevel + l destinationOrigin:zero];
		}
	}
}

- (void)updateFence:(id)fence                                    { (void)fence; }
- (void)waitForFence:(id)fence                                   { (void)fence; }
- (void)optimizeContentsForGPUAccess:(id<MTLTexture>)texture     { (void)texture; }
- (void)optimizeContentsForGPUAccess:(id<MTLTexture>)texture slice:(NSUInteger)slice level:(NSUInteger)level
{ (void)texture; (void)slice; (void)level; }
- (void)optimizeContentsForCPUAccess:(id<MTLTexture>)texture     { (void)texture; }
- (void)optimizeContentsForCPUAccess:(id<MTLTexture>)texture slice:(NSUInteger)slice level:(NSUInteger)level
{ (void)texture; (void)slice; (void)level; }
- (void)resetCommandsInBuffer:(id)buffer withRange:(NSRange)range { (void)buffer; (void)range; }
- (void)copyIndirectCommandBuffer:(id)source sourceRange:(NSRange)sourceRange
		      destination:(id)destination destinationIndex:(NSUInteger)destinationIndex
{ (void)source; (void)sourceRange; (void)destination; (void)destinationIndex; }
- (void)optimizeIndirectCommandBuffer:(id)buffer withRange:(NSRange)range { (void)buffer; (void)range; }

'''
assert src.count(anchor) == 1, 'anchor %d' % src.count(anchor)
src = src.replace(anchor, block + anchor)
open(P, 'w', encoding='utf-8').write(src)
print('已补齐 blit encoder 调用面 (%d -> %d bytes)' %
      (os.path.getsize(P + '.before-blitcomplete'), os.path.getsize(P)))
