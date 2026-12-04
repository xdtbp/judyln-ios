# -*- coding: utf-8 -*-
"""
Round 25: THE root cause of the RGB colour blocks.

`recordDraw` copies the render pass's `_clears` / `clearColor` into EVERY draw
work. Mesa's `rwa_render_draw` (air_metal.c:6914-6933) executes
`pipe->clear()` on the WHOLE framebuffer on every call, before its single
`draw_vbo`. So a render pass with N draws clears N times: all but the last
draw's pixels are wiped, and the frame is left as the clear colour.

That is exactly what the 23:04 boot shows:

  frame 2 pixels first/mid/last 00ffff00 (one flat colour)
  frame 2 channels alpha0 2806272/2806272 alphaff 0 B0 2806272/2806272 Bff 0
  frame 2 census 2740500/2806272 nonzero, 65772 differ, 2 distinct:
               00ffff00 (clear colour) and 00000000
  commit 3: 8 draws recorded, 0 dropped, 2 work items

Only the LAST draw of the last pass survives (2.3% of the pixels); everything
else is the pass's clear colour. Different passes clear to different colours ->
the "RGB 三色色块" the user has been seeing since the very first Metal boot,
which is why shader variants, source selection, scan registration and zero-copy
hand-off all looked like "no improvement".

Metal's rule: a load action belongs to the RENDER PASS, not to each draw in it.
One MTLRenderCommandEncoder == one render pass, so consume the clear flags on
the first recorded draw and leave them off for the rest of that encoder.

Also log the first few clears so the boot log can prove it happens once per pass.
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
    shutil.copy(SRC, SRC + ".before-clearonce")
    print("backup: redwoodmetal.m.before-clearonce")

    old1 = """	work->clearsDepth = _clearsDepth;
	work->clearsStencil = _clearsStencil;
	work->stencilReference[0] = _stencilReference[0];"""
    new1 = """	work->clearsDepth = _clearsDepth;
	work->clearsStencil = _clearsStencil;
	/* A load action belongs to the RENDER PASS, not to each of its draws.
	 * rwa_render_draw clears the whole framebuffer on every call, so carrying
	 * these flags on every work wipes all but the last draw of a pass and leaves
	 * the panel showing the pass's clear colour (the RGB blocks). One encoder is
	 * one render pass: consume the clear on its first draw. */
	if (work->clears) {
		static unsigned clearLogs;

		if (clearLogs++ < 20) {
			rw_print("clear once: pass clear on its first draw, colour %.3f %.3f %.3f %.3f\\n",
			    _clearColor[0], _clearColor[1], _clearColor[2], _clearColor[3]);
		}
	}
	_clears = NO;
	_clearsDepth = NO;
	_clearsStencil = NO;
	work->stencilReference[0] = _stencilReference[0];"""
    s = sub(s, old1, new1, "clear only on the first draw of a render pass")

    open(SRC, "w", encoding="utf-8", newline="").write(s)
    print("written:", SRC, len(s), "bytes")


if __name__ == "__main__":
    main()
