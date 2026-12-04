#!/bin/bash
set -e
F=/root/dipper-xnu/work/hackios/xnu-src/xnu-8796.121.2/iokit/Kernel/MiniIOMobileFramebuffer.cpp
python3 - "$F" <<'PYEOF'
import sys
p = sys.argv[1]
s = open(p, encoding='utf-8', errors='surrogateescape').read()

# 1) 去掉被拆散的孤儿 void，并把 TUNABLE 换成普通变量
old = """void
/*
 * fb_pulse (default 1): 每显示一帧，就在屏幕最顶上盖一条粗横条，长度按帧号来回走，
 * 颜色每 16 帧换一次。别的作用没有，就是让人能一眼看出「系统还在出帧」还是「已经卡死」——
 * 画面本身静止的时候，这两件事从外面看是一样的。
 *
 * 位置在 show() 的最后、fSwapsShown++ 之前：那一刻帧已经写进面板内存，标记不会被这一帧盖掉，
 * 而下一帧本来就是整屏重画，所以也不会累积成花屏。
 *
 * fb_pulse=0 关掉。
 */
static TUNABLE(uint32_t, gPulse, "fb_pulse", 1);
"""
new = """/*
 * fb_pulse (default 1): 每显示一帧，就在屏幕最顶上盖一条粗横条，长度按帧号来回走，
 * 颜色每 16 帧换一次。别的作用没有，就是让人能一眼看出「系统还在出帧」还是「已经卡死」——
 * 画面本身静止的时候，这两件事从外面看是一样的。
 *
 * 位置在 show() 的最后、fSwapsShown++ 之前：那一刻帧已经写进面板内存，标记不会被这一帧盖掉，
 * 而下一帧本来就是整屏重画，所以也不会累积成花屏。
 *
 * fb_pulse=0 关掉。2 = 还没读过 boot-arg。
 */
static uint32_t gPulse = 2;
"""
assert old in s, "孤儿 void + TUNABLE 段没找到"
s = s.replace(old, new, 1)

# 2) pulseMark 开头读 boot-arg
old2 = """	uint32_t band = 40;                 /* 条有多高：40 像素，够显眼又不遮住状态栏文字 */

	if (gPulse == 0"""
new2 = """	uint32_t band = 40;                 /* 条有多高：40 像素，够显眼又不遮住状态栏文字 */

	if (gPulse == 2) {
		uint32_t v = 1;

		PE_parse_boot_argn("fb_pulse", &v, sizeof (v));
		gPulse = v;
	}
	if (gPulse == 0"""
assert old2 in s, "pulseMark 头部锚点没找到"
s = s.replace(old2, new2, 1)

# 3) 给 drawRows 补回返回类型
old3 = """
IOMobileFramebuffer::drawRows(const RowJob * job, int32_t y0, int32_t y1, uint32_t * blendRow)
{"""
new3 = """
void
IOMobileFramebuffer::drawRows(const RowJob * job, int32_t y0, int32_t y1, uint32_t * blendRow)
{"""
assert old3 in s, "drawRows 返回值锚点没找到"
s = s.replace(old3, new3, 1)

open(p, 'w', encoding='utf-8', errors='surrogateescape').write(s)
print("fixed: orphan void removed, TUNABLE replaced, drawRows return type restored")
PYEOF
