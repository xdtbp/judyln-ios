#!/usr/bin/env python3
"""状态灯：直接用帧缓冲刷整屏，绕过 ConOut（每字符重画的慢路径）。

约定：
  深蓝   loader 已把内核准备好，马上跳进去（之后屏幕归内核）
  红     内核回来了 / 卡死了，loader 已经拿到控制权，这一轮结束
"""
import sys
from pathlib import Path

SRC = Path('/root/dipper-xnu/work/hackios/xnuloader/loader.c')

FUNC = r'''
/*
 * 整屏刷一个颜色。直接写帧缓冲，不走 ConOut —— 后者一个字符一次重画，
 * 慢到没法当信号用。4.5M 像素、32 位写，几十毫秒量级。
 * 颜色按 BGRX 内存布局，所以 0x00RRGGBB 直接可用。
 */
static void
screen_fill(uint32_t rgb)
{
	volatile uint32_t *p;
	uint64_t n, i;

	if (SCREEN.base == 0 || SCREEN.width == 0 || SCREEN.height == 0 || SCREEN.stride == 0)
		return;
	p = (volatile uint32_t *)(uintptr_t)SCREEN.base;
	n = (SCREEN.stride / 4) * SCREEN.height;
	for (i = 0; i < n; i++)
		p[i] = rgb;
}
'''


def main():
    text = SRC.read_text(encoding='utf-8', errors='surrogateescape')
    n = 0

    if 'static void\nscreen_fill(' not in text:
        anchor = 'efi_status EFIAPI\nefi_main(efi_handle image, efi_system_table *st)'
        assert anchor in text, 'efi_main anchor missing'
        text = text.replace(anchor, FUNC + '\n' + anchor, 1)
        n += 1
        print('screen_fill added')

    a1 = '\t\trun_kernel(0, 0);'
    if 'screen_fill(0x00000080)' not in text:
        assert a1 in text, 'run_kernel anchor missing'
        text = text.replace(a1, '\t\tscreen_fill(0x00000080);\t/* 深蓝：马上跳内核 */\n' + a1, 1)
        n += 1
        print('navy before jump')

    a2 = '\t\tlog_to_disk("after-kernel");'
    if 'screen_fill(0x00FF0000)' not in text:
        assert a2 in text, 'after-kernel anchor missing'
        text = text.replace(a2, a2 + '\n\t\tscreen_fill(0x00FF0000);\t/* 红：这轮结束了 */', 1)
        n += 1
        print('red after kernel')

    if n:
        SRC.write_text(text, encoding='utf-8', errors='surrogateescape')
    print('done, changed =', n)
    return 0


sys.exit(main())
