# -*- coding: utf-8 -*-
"""
Render-pass correctness fix, following the two reference documents the user pointed at:

  https://hackios-web.vercel.app/zh/docs/metal-plan
  https://unixnu.com/zh/porting/gpu        ("8 位 BGRA 帧缓冲的渲染模式")

unixnu: "附件大小、行填充、格式和 load/store 操作参与模式选择" -- the load/store actions
are part of how a tiled/GMEM pass is chosen.  This driver only ever cleared when
attachment 0 asked for MTLLoadActionClear.  A DontCare pass was left with whatever
the tile memory held, which is exactly "many coloured blocks while the textures
themselves look right".  DontCare *allows* any initial value, so clearing it is
legal; Load keeps its meaning (CoreAnimation wants the previous contents).

Also prints, a bounded number of times, what CoreAnimation actually asks for, so the
next boot says whether Load / DontCare / Clear and which pixel formats are in play.

Only redwoodmetal.m is touched.  The blit encoder, the AIR compiler and the kernel
display path are left exactly as they are.
"""

import os
import shutil
import sys

SRC = "/root/dipper-xnu/work/hackios/userland/src/redwoodmetal.m"


def sub(text, old, new, label):
    n = text.count(old)
    assert n == 1, "%s: anchor appears %d times" % (label, n)
    print("  ok  %s" % label)
    return text.replace(old, new)


def main():
    src = open(SRC, encoding="utf-8").read()
    shutil.copy(SRC, SRC + ".before-renderpass")
    print("backup: redwoodmetal.m.before-renderpass")

    # ---- 1) bounded diagnostic: what the compositor's pass actually asks for ----
    old = """		_color[i] = texture;
		_colorCount = i + 1;
		/*
		 * A resolve is the one thing a multisample pass asks for that this driver
"""
    new = """		_color[i] = texture;
		_colorCount = i + 1;
		/*
		 * Bounded, once per boot rather than once per frame: what CoreAnimation's
		 * render passes actually ask for.  The two reference documents make the
		 * attachment format and the load/store actions part of the rendering-mode
		 * decision, so a boot log has to be able to say which ones are in play.
		 */
		{
			static unsigned logged;
			NSUInteger load = [attachment loadAction];
			NSUInteger st = [attachment storeAction];
			NSUInteger w = [texture respondsToSelector:@selector(width)] ?
			    (NSUInteger)[texture width] : 0;
			NSUInteger h = [texture respondsToSelector:@selector(height)] ?
			    (NSUInteger)[texture height] : 0;
			unsigned pf = [texture respondsToSelector:@selector(pixelFormat)] ?
			    (unsigned)[texture pixelFormat] : 0;

			if (logged < 24) {
				logged++;
				rw_print("render pass: colour %u load %lu store %lu format %u "
				         "texture %lux%lu (pass %u)\\n", i,
				         (unsigned long)load, (unsigned long)st, pf,
				         (unsigned long)w, (unsigned long)h, logged);
			}
		}
		/*
		 * A resolve is the one thing a multisample pass asks for that this driver
"""
    src = sub(src, old, new, "bounded pass diagnostic")

    # ---- 2) DontCare must be cleared as well (unixnu: load/store selects the mode) ----
    old2 = """		if (i == 0 && [attachment loadAction] == MTLLoadActionClear) {
			MTLClearColor c = [attachment clearColor];

			_clearColor[0] = (float)c.red;
			_clearColor[1] = (float)c.green;
			_clearColor[2] = (float)c.blue;
			_clearColor[3] = (float)c.alpha;
			_clears = YES;
		}
"""
    new2 = """		/*
		 * MTLLoadActionDontCare says the previous contents need not survive; it does
		 * NOT say the tile memory may be shown.  With a tiled (GMEM) pass an uncleared
		 * attachment starts out holding whatever the tile had last, which is what put
		 * solid colour blocks over an otherwise correct picture.  Clear it the same way
		 * as an explicit Clear pass -- the clearColor of a DontCare descriptor is
		 * Apple's zeroed default, i.e. transparent black, and that is a permitted
		 * DontCare value.  MTLLoadActionLoad is left alone: there the compositor really
		 * does want the previous contents.
		 */
		if (i == 0 && ([attachment loadAction] == MTLLoadActionClear ||
		               [attachment loadAction] == MTLLoadActionDontCare)) {
			MTLClearColor c = [attachment clearColor];

			_clearColor[0] = (float)c.red;
			_clearColor[1] = (float)c.green;
			_clearColor[2] = (float)c.blue;
			_clearColor[3] = (float)c.alpha;
			_clears = YES;
		}
"""
    src = sub(src, old2, new2, "DontCare clears the attachment")

    open(SRC, "w", encoding="utf-8").write(src)
    print("written:", SRC, len(src), "bytes")


if __name__ == "__main__":
    main()
