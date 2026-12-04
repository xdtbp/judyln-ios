#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""给 redwoodmetal.m 补 MTLBlitCommandEncoder（copy/fill/同步），并让命令缓冲真正返回它。

背景：docs/metal-plan.md 说 CA 的 Metal 合成器上传/拷贝纹理必用 blit；而 redwoodmetal.m 里
blitCommandEncoder 直接 return nil（3805 行），Blit 全文件 0 处。
本驱动单队列、commit 后即等，复制在录制时执行即可（源字节已就位、目标在 commit 后才被读）。
"""

import shutil

S = '/root/dipper-xnu/work/hackios/userland/src/redwoodmetal.m'

BLIT = r'''
@interface RedwoodMetalBlitEncoder : _MTLCommandEncoder
- (instancetype)initWithRedwoodCommandBuffer:(RedwoodMetalCommandBuffer *)commandBuffer;
@end

/*
 * MTLBlitCommandEncoder. This was the one encoder CoreAnimation's Metal compositor needs that
 * was missing: it uploads textures (copyFromBuffer:...toTexture:) and moves bytes between
 * buffers. The driver runs on one queue and a command buffer is committed and waited before
 * the next one reads its results, so a copy is done as it is recorded -- the source's bytes
 * are already there and the destination is not read until after -commit. That is also why the
 * buffer-to-texture copy is a straight rwa_texture_write rather than a GPU blit command.
 */
@implementation RedwoodMetalBlitEncoder {
	BOOL _ended;
}

- (instancetype)initWithRedwoodCommandBuffer:(RedwoodMetalCommandBuffer *)commandBuffer
{
	self = [super initWithCommandBuffer:commandBuffer];
	if (self == nil) {
		return nil;
	}
	(void)commandBuffer;
	return self;
}

/* The CPU bytes of a MTLBuffer, and how many there are. NULL for anything that is not one of
 * this driver's buffers (or a buffer the compiler library did not make and so did not map). */
static void *
rw_blit_buffer_bytes(id buffer, NSUInteger *outLen)
{
	if (buffer == nil || ![buffer isKindOfClass:[RedwoodMetalBuffer class]]) {
		return NULL;
	}
	struct rwa_buffer *b = [(RedwoodMetalBuffer *)buffer mesaBuffer];

	if (b == NULL) {
		return NULL;
	}
	if (outLen != NULL) {
		*outLen = mesa.buffer_size(b);
	}
	return mesa.buffer_map(b);
}

- (void)copyFromBuffer:(id)sourceBuffer
	  sourceOffset:(NSUInteger)sourceOffset
	     toBuffer:(id)destinationBuffer
   destinationOffset:(NSUInteger)destinationOffset
		size:(NSUInteger)size
{
	if (_ended) {
		return;
	}
	NSUInteger srcLen = 0, dstLen = 0;
	void *src = rw_blit_buffer_bytes(sourceBuffer, &srcLen);
	void *dst = rw_blit_buffer_bytes(destinationBuffer, &dstLen);

	if (src == NULL || dst == NULL) {
		return;
	}
	if (sourceOffset > srcLen || size > srcLen - sourceOffset ||
	    destinationOffset > dstLen || size > dstLen - destinationOffset) {
		rw_print("blit: copy buffer range out of bounds\n");
		return;
	}
	memcpy((char *)dst + destinationOffset, (char *)src + sourceOffset, size);
}

- (void)fillBuffer:(id)buffer range:(NSRange)range value:(uint8_t)value
{
	if (_ended) {
		return;
	}
	NSUInteger len = 0;
	void *p = rw_blit_buffer_bytes(buffer, &len);

	if (p == NULL || range.location > len || range.length > len - range.location) {
		return;
	}
	memset((char *)p + range.location, value, range.length);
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
{
	if (_ended) {
		return;
	}
	void *src = rw_blit_buffer_bytes(sourceBuffer, NULL);

	if (src == NULL || destinationTexture == nil ||
	    ![destinationTexture isKindOfClass:[RedwoodMetalTexture class]]) {
		return;
	}
	char why[256] = { 0 };
	unsigned origin[3] = { (unsigned)destinationOrigin.x, (unsigned)destinationOrigin.y,
			       (unsigned)destinationOrigin.z };
	unsigned size[3] = { (unsigned)sourceSize.width, (unsigned)sourceSize.height,
			     (unsigned)sourceSize.depth };

	(void)sourceBytesPerImage;
	if (mesa.texture_write([(RedwoodMetalTexture *)destinationTexture mesaTexture],
			       (unsigned)destinationLevel, (unsigned)destinationSlice,
			       origin, size, (char *)src + sourceOffset, sourceBytesPerRow,
			       why, sizeof(why)) != 0) {
		rw_print("blit: copy to texture: %s\n", why);
	}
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
{
	if (_ended) {
		return;
	}
	void *dst = rw_blit_buffer_bytes(destinationBuffer, NULL);

	if (dst == NULL || sourceTexture == nil ||
	    ![sourceTexture isKindOfClass:[RedwoodMetalTexture class]]) {
		return;
	}
	char why[256] = { 0 };
	unsigned origin[3] = { (unsigned)sourceOrigin.x, (unsigned)sourceOrigin.y,
			       (unsigned)sourceOrigin.z };
	unsigned size[3] = { (unsigned)sourceSize.width, (unsigned)sourceSize.height,
			     (unsigned)sourceSize.depth };

	(void)destinationBytesPerImage;
	if (mesa.texture_read([(RedwoodMetalTexture *)sourceTexture mesaTexture],
			      (unsigned)sourceLevel, (unsigned)sourceSlice,
			      origin, size, (char *)dst + destinationOffset,
			      destinationBytesPerRow, why, sizeof(why)) != 0) {
		rw_print("blit: copy from texture: %s\n", why);
	}
}

/* Everything this driver holds is shared memory, so there is no resource to wait on. */
- (void)synchronizeResource:(id)resource
{
	(void)resource;
}

- (void)endEncoding
{
	if (_ended) {
		return;
	}
	_ended = YES;
	[super endEncoding];
}
@end

'''

with open(S, 'r', encoding='utf-8', errors='surrogateescape') as f:
    src = f.read()

if 'RedwoodMetalBlitEncoder' in src:
    print('already patched')
    raise SystemExit(0)

# 1) insert the class before @implementation RedwoodMetalDevice
anchor1 = '@implementation RedwoodMetalDevice\n'
assert src.count(anchor1) == 1, src.count(anchor1)
src = src.replace(anchor1, BLIT + '\n' + anchor1, 1)

# 2) make blitCommandEncoder return the new encoder
old = '- (id)blitCommandEncoder          { return nil; }'
new = ('- (id)blitCommandEncoder\n'
       '{\n'
       '\treturn [[[RedwoodMetalBlitEncoder alloc] initWithRedwoodCommandBuffer:self] autorelease];\n'
       '}')
assert src.count(old) == 1, src.count(old)
src = src.replace(old, new, 1)

shutil.copy2(S, S + '.before-blit')
with open(S, 'w', encoding='utf-8', errors='surrogateescape') as f:
    f.write(src)

print('patched', S)
print('  blitCommandEncoder 现在返回 RedwoodMetalBlitEncoder')
