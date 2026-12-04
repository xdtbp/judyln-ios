#!/bin/bash
set -e
F=/root/dipper-xnu/work/hackios/xnu-src/xnu-8796.121.2/iokit/Kernel/MiniIOMobileFramebuffer.cpp
cp "$F" "$F.before-pulse"
python3 - "$F" <<'PYEOF'
import sys
p = sys.argv[1]
s = open(p, encoding='utf-8', errors='surrogateescape').read()

# --- 1) 类里声明 pulseMark ---
old = "\tvoid drawRows(const struct RowJob * job, int32_t y0, int32_t y1, uint32_t * blendRow);"
new = ("\tvoid drawRows(const struct RowJob * job, int32_t y0, int32_t y1, uint32_t * blendRow);\n"
       "\tvoid pulseMark(void);            /* fb_pulse: a bar across the top that moves every frame */")
assert old in s, "类声明锚点没找到"
s = s.replace(old, new, 1)

# --- 2) 实现 pulseMark + 调参，插在 drawRows 实现之前 ---
old2 = "IOMobileFramebuffer::drawRows(const RowJob * job, int32_t y0, int32_t y1, uint32_t * blendRow)\n{"
new2 = '''/*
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

void
IOMobileFramebuffer::pulseMark(void)
{
	uint8_t * base = fBase;
	uint32_t strid = fRowBytes;
	uint32_t w = fPanelWidth, h = fPanelHeight;
	uint32_t color, span, x, y;
	uint32_t band = 40;                 /* 条有多高：40 像素，够显眼又不遮住状态栏文字 */

	if (gPulse == 0 || base == NULL || w == 0 || h == 0 || strid < (size_t) w * 4 || h < band) {
		return;
	}
	/* 颜色：每 16 帧换一次。10fps 时约 1.6 秒一跳，60fps 时约 0.26 秒一跳 */
	switch ((fSwapsShown >> 4) & 3) {
	case 0:  color = 0x0000C000u; break;    /* 绿 */
	case 1:  color = 0x00C000C0u; break;    /* 品红 */
	case 2:  color = 0x0000C0C0u; break;    /* 青 */
	default: color = 0x00C0C000u; break;    /* 蓝绿 */
	}
	/* 长度：0 走到满再走回来，一个来回 400 帧 */
	{
		uint32_t phase = fSwapsShown % 400;

		if (phase >= 200) {
			phase = 400 - phase;
		}
		span = (uint32_t) (((uint64_t) phase * w) / 200);
	}
	for (y = 0; y < band; y++) {
		uint32_t * row = (uint32_t *) (base + (size_t) y * strid);

		for (x = 0; x < span; x++) {
			row[x] = color;
		}
	}
}

IOMobileFramebuffer::drawRows(const RowJob * job, int32_t y0, int32_t y1, uint32_t * blendRow)
{'''
assert old2 in s, "drawRows 实现锚点没找到"
s = s.replace(old2, new2, 1)

# --- 3) 在 show() 的 fSwapsShown++ 之前调用 ---
old3 = """	MiniIOSurfaceEndDisplay(surfaces, SWAP_LAYERS);
	fSwapsShown++;"""
new3 = """	MiniIOSurfaceEndDisplay(surfaces, SWAP_LAYERS);
	pulseMark();                            /* fb_pulse: 活着就在动的进度条 */
	fSwapsShown++;"""
assert old3 in s, "show 结尾锚点没找到"
s = s.replace(old3, new3, 1)

open(p, 'w', encoding='utf-8', errors='surrogateescape').write(s)
print("MiniIOMobileFramebuffer.cpp patched: pulseMark added")
PYEOF
