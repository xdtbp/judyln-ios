# -*- coding: utf-8 -*-
"""
Round 24: the frame reaches the panel now; fix WHICH texture is shown.

Evidence from the 22:27 boot (payload 60c8ee5b, built 22:27:03):

  * display hand-off is FIXED: op 0/3/1/2 all "ok", two scan pieces,
    "fb_scanout: 300: the display reads the picture itself at 0xae478000 ...,
    nothing copied", "300 frames handed over, 300 of them blitted".
    Every earlier boot never reached the zero-copy path; that is why all the
    shader/source edits looked like "no difference".

  * frame 301 census: 2,725,943/2,806,272 nonzero, 2,366,114 differ,
    8 distinct values -> there IS a real picture, with gradients.
    But the colours are saturated primaries (0000ff00, 00ffff00, ffffff00)
    with a lot of alpha == 0.

  * frame 302 candidates:
        pass colour 0            row0 1125/1125 nonzero, first ffe1e100 (yellow)
        last imported drawable   row0 1125/1125 nonzero, first 000909ff (dark blue)
        pass colour 1            row0 0/1125
    Two DIFFERENT full-size pictures. The auto-selection picks the first one
    on a tie (colour 0). Round 19 replaced "last imported drawable" with
    colour 0 based on the first three (empty) frames of a cold boot -- that
    evidence is now known to be invalid.

This patch:
  1. puts the imported IOSurface drawable FIRST, so a tie picks the surface
     CoreAnimation actually presents instead of an intermediate colour
     attachment; colour 0 and colour 1 remain fallbacks;
  2. adds a channel census (alpha==0 / alpha==0xff / B==0 / B==0xff) and
     prints src/dst mesa texture pointers, to tell a swizzle/tiling problem
     from a wrong-source problem.

Rendering and the whole hand-off path are untouched.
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
    shutil.copy(SRC, SRC + ".before-drawablefirst")
    print("backup: redwoodmetal.m.before-drawablefirst")

    old1 = """		if (gMetalFrameTexture != nil) {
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
		}"""
    new1 = """		/* The surface CoreAnimation actually presents is the imported drawable.
		 * Round 19 switched to colour 0 using only the first three (empty) frames
		 * of a cold boot as evidence; frame 302 of the 22:27 boot shows the two
		 * hold DIFFERENT pictures, and the tie-break was picking colour 0. */
		if (gMetalFrameImported != nil) {
			candidates[n] = gMetalFrameImported;
			names[n++] = "last imported drawable";
		}
		if (gMetalFrameTexture != nil && gMetalFrameTexture != gMetalFrameImported) {
			candidates[n] = gMetalFrameTexture;
			names[n++] = "pass colour 0";
		}
		if (gMetalFrameColor1 != nil && gMetalFrameColor1 != gMetalFrameTexture &&
		    gMetalFrameColor1 != gMetalFrameImported) {
			candidates[n] = gMetalFrameColor1;
			names[n++] = "pass colour 1";
		}"""
    s = sub(s, old1, new1, "prefer the presented drawable over the intermediate attachment")

    old2 = """			size_t nonzero = 0, differing = 0;
			size_t distinct_scan = total < 8192 ? total : 8192;
			uint32_t base = all[0];
			uint32_t seen[8];
			unsigned seen_n = 0;

			for (size_t i = 0; i < total; i++) {
				uint32_t v = all[i];

				if (v != 0) nonzero++;
				if (v != base) differing++;
				if (i < distinct_scan && seen_n < 8) {
					unsigned k;

					for (k = 0; k < seen_n; k++) {
						if (seen[k] == v) break;
					}
					if (k == seen_n) seen[seen_n++] = v;
				}
			}
			printf("metal scan: frame %u census %zu/%zu nonzero, %zu differ from %08x, "
			       "%u distinct in first %zu px:", (unsigned)gMetalScanBlits,
			       nonzero, total, differing, base, seen_n, distinct_scan);"""
    new2 = """			size_t nonzero = 0, differing = 0;
			size_t alpha0 = 0, alphaff = 0, blue0 = 0, blueff = 0;
			size_t distinct_scan = total < 8192 ? total : 8192;
			uint32_t base = all[0];
			uint32_t seen[8];
			unsigned seen_n = 0;

			for (size_t i = 0; i < total; i++) {
				uint32_t v = all[i];

				if (v != 0) nonzero++;
				if (v != base) differing++;
				if ((v & 0xff000000u) == 0) alpha0++;
				if ((v & 0xff000000u) == 0xff000000u) alphaff++;
				if ((v & 0xffu) == 0) blue0++;
				if ((v & 0xffu) == 0xffu) blueff++;
				if (i < distinct_scan && seen_n < 8) {
					unsigned k;
					for (k = 0; k < seen_n; k++) {
						if (seen[k] == v) break;
					}
					if (k == seen_n) seen[seen_n++] = v;
				}
			}
			printf("metal scan: frame %u channels alpha0 %zu/%zu alphaff %zu/%zu "
			       "B0 %zu/%zu Bff %zu/%zu, src %p dst %p\\n",
			       (unsigned)gMetalScanBlits, alpha0, total, alphaff, total,
			       blue0, total, blueff, total,
			       [(RedwoodMetalTexture *)src mesaTexture],
			       [(RedwoodMetalTexture *)dst mesaTexture]);
			printf("metal scan: frame %u census %zu/%zu nonzero, %zu differ from %08x, "
			       "%u distinct in first %zu px:", (unsigned)gMetalScanBlits,
			       nonzero, total, differing, base, seen_n, distinct_scan);"""
    s = sub(s, old2, new2, "channel census and src/dst pointers")

    open(SRC, "w", encoding="utf-8", newline="").write(s)
    print("written:", SRC, len(s), "bytes")


if __name__ == "__main__":
    main()
