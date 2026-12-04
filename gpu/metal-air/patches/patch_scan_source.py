# -*- coding: utf-8 -*-
"""
Fix the source of the drawable -> scan copy.

Evidence from the 20:56 boot (single clean start, ramdisk 9a2000):

  metal scan: frame 1 pixels first 00000000 ... mid 00000000 ... last 00000000
  render pass: colour 0 load 2 store 1 format 80 texture 1125x2436
  render pass: colour 1 load 0 store 1 format 80 texture 1125x2436
  blend: attachment 1 ... writeMask 0x0        (often)

The sampled pixels are the scratch buffer filled by mesa.texture_read from
gMetalFrameTexture, i.e. they describe the SOURCE.  It is all zero while the
panel still shows a picture -> we are reading the wrong texture.

gMetalFrameTexture was recorded as "the last full-size drawable the compositor
asked for" in -newTextureWithDescriptor:iosurface:plane:.  CoreAnimation creates
TWO full-size colour attachments for a pass, so the last one is commonly the
auxiliary attachment (often writeMask 0), not the picture.  The site's own
reference/metal says "a second, non-linear attachment is in the pass".

Fix: after a render pass has been set up, colour attachment 0 is by definition
the picture.  Record that one last (render pass construction happens AFTER the
textures were imported), with type/size checks, so -commit always copies the
right surface.  The old import-time recording stays as a fallback.

Also add a read-back of the scan surface itself for the first frames: it says
whether the write landed, instead of only describing the source.
"""

import shutil

SRC = "/root/dipper-xnu/work/hackios/userland/src/redwoodmetal.m"


def sub(text, old, new, label):
    n = text.count(old)
    assert n == 1, "%s: anchor appears %d times" % (label, n)
    print("  ok  %s" % label)
    return text.replace(old, new)


def main():
    s = open(SRC, encoding="utf-8").read()
    shutil.copy(SRC, SRC + ".before-scansource")
    print("backup: redwoodmetal.m.before-scansource")

    # ---- 1) a marker so the log can say where the source came from ----
    old = "static id gMetalFrameTexture;         /* the last drawable texture CoreAnimation asked for */\n"
    new = ("static id gMetalFrameTexture;         /* the last drawable texture CoreAnimation asked for */\n"
           "static int gMetalFrameFromPass;       /* ... and whether colour attachment 0 of a pass set it */\n")
    s = sub(s, old, new, "source marker declaration")

    # ---- 2) colour attachment 0 of each pass is the picture ----
    old2 = """	/*
	 * The depth/stencil attachment, which is two descriptors over one texture: for
"""
    new2 = """	/*
	 * Which texture the frame is copied FROM.  Both colour attachments of a
	 * CoreAnimation pass are full-size (1125x2436), so "the last texture that was
	 * imported" is usually attachment 1 -- the auxiliary one, often with writeMask 0.
	 * The pass descriptor is built after those imports, so setting the source here
	 * wins, and colour attachment 0 is by definition the picture.  Only a texture
	 * this driver made can answer -mesaTexture; anything else is left to the
	 * import-time fallback rather than risking an unrecognised selector.
	 */
	if (_colorCount > 0 && _color[0] != nil &&
	    [_color[0] respondsToSelector:@selector(mesaTexture)] &&
	    [_color[0] respondsToSelector:@selector(width)] &&
	    [_color[0] respondsToSelector:@selector(height)] &&
	    (NSUInteger)[_color[0] width] == gMetalScanWidth &&
	    (NSUInteger)[_color[0] height] == gMetalScanHeight) {
		id previous = gMetalFrameTexture;

		gMetalFrameTexture = [_color[0] retain];
		[previous release];
		gMetalFrameFromPass = 1;
	}
	/*
	 * The depth/stencil attachment, which is two descriptors over one texture: for
"""
    s = sub(s, old2, new2, "record colour attachment 0 as the source")

    # ---- 3) sample the first three frames, and read the scan surface back ----
    old3 = """	gMetalScanBlits++;
	if ((gMetalScanBlits % 300) == 1) {
		const uint32_t *first = (const uint32_t *)scratch;
		const uint32_t *mid = (const uint32_t *)((char *)scratch +
		    row * (gMetalScanHeight / 2));
		const uint32_t *last = (const uint32_t *)((char *)scratch +
		    row * (gMetalScanHeight - 1));

		printf("metal scan: frame %u pixels first %08x %08x %08x, mid %08x %08x %08x, "
		       "last %08x %08x %08x (row %lu, %ux%u)\\n",
		    (unsigned)gMetalScanBlits,
		    first[0], first[1], first[2], mid[0], mid[1], mid[2],
		    last[0], last[1], last[2],
		    (unsigned long)row, gMetalScanWidth, gMetalScanHeight);
	}
	return 1;
"""
    new3 = """	gMetalScanBlits++;
	if (gMetalScanBlits <= 3 || (gMetalScanBlits % 300) == 1) {
		const uint32_t *first = (const uint32_t *)scratch;
		const uint32_t *mid = (const uint32_t *)((char *)scratch +
		    row * (gMetalScanHeight / 2));
		const uint32_t *last = (const uint32_t *)((char *)scratch +
		    row * (gMetalScanHeight - 1));

		printf("metal scan: frame %u pixels first %08x %08x %08x, mid %08x %08x %08x, "
		       "last %08x %08x %08x (row %lu, %ux%u, source %s)\\n",
		    (unsigned)gMetalScanBlits,
		    first[0], first[1], first[2], mid[0], mid[1], mid[2],
		    last[0], last[1], last[2],
		    (unsigned long)row, gMetalScanWidth, gMetalScanHeight,
		    gMetalFrameFromPass ? "pass colour 0" : "last imported drawable");
		/* And what actually landed in the scan surface the DPU reads. */
		{
			unsigned one[3] = { gMetalScanWidth, 1, 1 };
			void *back = malloc(row);

			if (back != NULL) {
				if (mesa.texture_read([(RedwoodMetalTexture *)dst mesaTexture],
				    0, 0, origin, one, back, row, why, sizeof(why)) == 0) {
					const uint32_t *p = (const uint32_t *)back;

					printf("metal scan: frame %u scan surface reads back "
					       "%08x %08x %08x\\n", (unsigned)gMetalScanBlits,
					       p[0], p[1], p[2]);
				} else {
					printf("metal scan: frame %u scan surface could not be "
					       "read back: %s\\n", (unsigned)gMetalScanBlits, why);
				}
				free(back);
			}
		}
	}
	return 1;
"""
    s = sub(s, old3, new3, "first-frame sampling + scan surface read-back")

    open(SRC, "w", encoding="utf-8").write(s)
    print("written:", SRC, len(s), "bytes")


if __name__ == "__main__":
    main()
