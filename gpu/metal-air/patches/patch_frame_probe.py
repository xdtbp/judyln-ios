# -*- coding: utf-8 -*-
"""
Round 22: find the texture that actually holds the finished picture.

Evidence from the 21:53 boot (payload 61cfbf8e, ramdisk ad0000, built 21:53:06):

  * version is right (stage.txt payload size 0x1d47a00 = 30,702,080 B)
  * CA variant: 451 labelled variants, 986 pipelines; dozens of "the variant ..."
  * commit 120: 2800 draws recorded, 0 dropped, status 4; 0 draw failures,
    0 refused pipelines, 0 crashes
  * metal scan: frame 1 census 0/2806272 nonzero, 0 differ, 1 distinct -> the
    WHOLE source texture is zero, not just nine samples
  * the scan surface reads back the same zeros, so the copy itself is faithful

So the shader/variant fix worked, but "colour attachment 0 of the last render
pass" is not the surface GPU wrote the finished frame into. Round 19 changed the
source from "last imported full-size drawable" to colour 0; BOTH read as zeros.
Rather than guess a third time, keep every candidate and probe them: one-row
texture_read on each, pick the one with the most non-zero pixels, and copy that.
If all candidates are empty the log says so explicitly, which points at the GPU
never storing into any IOSurface-backed texture (GMEM / tiled / compute merge).

Only redwoodmetal.m changes; rendering is untouched. All round-20/21 diagnostics
stay.
"""
import shutil

SRC = r"\\wsl.localhost\Hackios\root\dipper-xnu\work\hackios\userland\src\redwoodmetal.m"


def sub(text, old, new, label):
    n = text.count(old)
    assert n == 1, "%s: anchor appears %d times" % (label, n)
    print("  ok  %s" % label)
    return text.replace(old, new)


def main():
    s = open(SRC, encoding="utf-8", newline="").read()
    shutil.copy(SRC, SRC + ".before-frameprobe")
    print("backup: redwoodmetal.m.before-frameprobe")

    # ---- 1) keep all three candidates ---------------------------------------
    old1 = """static id gMetalFrameTexture;         /* the last drawable texture CoreAnimation asked for */
static int gMetalFrameFromPass;       /* ... and whether colour attachment 0 of a pass set it */"""
    new1 = """static id gMetalFrameTexture;         /* the last drawable texture CoreAnimation asked for */
static int gMetalFrameFromPass;       /* ... and whether colour attachment 0 of a pass set it */
static id gMetalFrameImported;        /* the last full-size IOSurface drawable imported */
static id gMetalFrameColor1;          /* colour attachment 1 of the last render pass */
static const char *gMetalFrameSourceName = "pass colour 0";  /* which one was copied */"""
    s = sub(s, old1, new1, "declare all source candidates")

    old2 = """		if (!gMetalScanBuilding && shape.width == gMetalScanWidth && shape.height == gMetalScanHeight) {
			id previous = gMetalFrameTexture;

			gMetalFrameTexture = [made retain];
			[previous release];
		}"""
    new2 = """		if (!gMetalScanBuilding && shape.width == gMetalScanWidth && shape.height == gMetalScanHeight) {
			id previous = gMetalFrameTexture;
			id previousImported = gMetalFrameImported;

			gMetalFrameTexture = [made retain];
			gMetalFrameImported = [made retain];
			[previous release];
			[previousImported release];
		}"""
    s = sub(s, old2, new2, "record the imported drawable separately")

    old3 = """		gMetalFrameTexture = [_color[0] retain];
		[previous release];
		gMetalFrameFromPass = 1;
	}"""
    new3 = """		gMetalFrameTexture = [_color[0] retain];
		[previous release];
		gMetalFrameFromPass = 1;
	}
	/* Both colour attachments are full size. Keep attachment 1 as a candidate too:
	 * with the specialised variants working, colour 0 still reads as all zeros. */
	if (_colorCount > 1 && _color[1] != nil &&
	    [_color[1] respondsToSelector:@selector(mesaTexture)] &&
	    [_color[1] respondsToSelector:@selector(width)] &&
	    [_color[1] respondsToSelector:@selector(height)] &&
	    (NSUInteger)[_color[1] width] == gMetalScanWidth &&
	    (NSUInteger)[_color[1] height] == gMetalScanHeight) {
		id previous = gMetalFrameColor1;

		gMetalFrameColor1 = [_color[1] retain];
		[previous release];
	}"""
    s = sub(s, old3, new3, "record colour attachment 1 as a candidate")

    # ---- 2) probe every candidate before the full-frame copy ---------------
    old4 = """	char why[256] = { 0 };
	id src = gMetalFrameTexture;
	id dst = gMetalScanTexture[gMetalScanWhich];

	if (src == nil || dst == nil || mesa.texture_read == NULL || mesa.texture_write == NULL) {
		return 0;
	}
	if (need > scratchSize) {
		free(scratch);
		scratch = malloc(need);
		scratchSize = scratch != NULL ? need : 0;
	}
	if (scratch == NULL) {
		return 0;
	}
	if (mesa.texture_read([(RedwoodMetalTexture *)src mesaTexture], 0, 0, origin, size,
			      scratch, row, why, sizeof(why)) != 0) {"""
    new4 = """	char why[256] = { 0 };
	id src = gMetalFrameTexture;
	id dst = gMetalScanTexture[gMetalScanWhich];

	if (src == nil || dst == nil || mesa.texture_read == NULL || mesa.texture_write == NULL) {
		return 0;
	}
	if (need > scratchSize) {
		free(scratch);
		scratch = malloc(need);
		scratchSize = scratch != NULL ? need : 0;
	}
	if (scratch == NULL) {
		return 0;
	}

	/* Which texture really holds the finished picture? Round 19 picked colour 0
	 * and round 21 fixed the shaders, yet the whole frame still reads as zero.
	 * Instead of guessing again, read one row of every candidate and copy the one
	 * with the most non-zero pixels. A candidate whose mesaTexture is missing or
	 * whose read fails is scored and logged, not silently skipped. */
	{
		id candidates[3];
		const char *names[3];
		unsigned n = 0, best = 0, bestScore = 0;
		unsigned one[3] = { gMetalScanWidth, 1, 1 };
		void *probe = malloc(row);
		char pwhy[256] = { 0 };

		if (gMetalFrameTexture != nil) {
			candidates[n] = gMetalFrameTexture;
			names[n++] = "pass colour 0";
		}
		if (gMetalFrameImported != nil && gMetalFrameImported != gMetalFrameTexture) {
			candidates[n] = gMetalFrameImported;
			names[n++] = "last imported drawable";
		}
		if (gMetalFrameColor1 != nil && gMetalFrameColor1 != gMetalFrameTexture &&
		    gMetalFrameColor1 != gMetalFrameImported) {
			candidates[n] = gMetalFrameColor1;
			names[n++] = "pass colour 1";
		}
		if (probe != NULL) {
			for (unsigned i = 0; i < n; i++) {
				struct rwa_texture *t = [(RedwoodMetalTexture *)candidates[i] mesaTexture];
				unsigned nonzero = 0;

				if (t == NULL) {
					printf("metal scan: candidate %s has no mesa texture\\n", names[i]);
					continue;
				}
				pwhy[0] = '\\0';
				if (mesa.texture_read(t, 0, 0, origin, one, probe, row,
						      pwhy, sizeof(pwhy)) != 0) {
					printf("metal scan: candidate %s could not be read: %s\\n",
					       names[i], pwhy);
					continue;
				}
				{
					const uint32_t *p = (const uint32_t *)probe;

					for (unsigned x = 0; x < gMetalScanWidth; x++) {
						if (p[x] != 0) nonzero++;
					}
					if (gMetalScanBlits <= 3 || (gMetalScanBlits % 300) == 1) {
						printf("metal scan: candidate %s row0 %u/%u nonzero, "
						       "first %08x %08x %08x\\n", names[i], nonzero,
						       gMetalScanWidth, p[0], p[1], p[2]);
					}
					if (nonzero > bestScore) {
						bestScore = nonzero;
						best = i;
					}
				}
			}
			free(probe);
		}
		if (n > 0) {
			src = candidates[best];
			gMetalFrameSourceName = names[best];
		}
		if (bestScore == 0 && (gMetalScanBlits <= 3 || (gMetalScanBlits % 300) == 1)) {
			printf("metal scan: ALL %u candidates are empty -- the GPU result is not in "
			       "any of these IOSurface-backed textures\\n", n);
		}
	}
	if (mesa.texture_read([(RedwoodMetalTexture *)src mesaTexture], 0, 0, origin, size,
			      scratch, row, why, sizeof(why)) != 0) {"""
    s = sub(s, old4, new4, "probe candidates and pick the non-empty source")

    old5 = """		    gMetalFrameFromPass ? "pass colour 0" : "last imported drawable");"""
    new5 = """		    gMetalFrameSourceName);"""
    s = sub(s, old5, new5, "log the actually chosen source")

    open(SRC, "w", encoding="utf-8", newline="").write(s)
    print("written:", SRC, len(s), "bytes")


if __name__ == "__main__":
    main()
