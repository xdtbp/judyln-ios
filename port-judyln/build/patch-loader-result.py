#!/usr/bin/env python3
"""第 2 步：内核返回后，把结论直接画到屏幕上。

之前只用颜色表示状态（深蓝/红），信息量为零。现在内核跑完会留下日志，
从里面把 panic 那一行抠出来显示 —— 不用接电脑就知道结果。
"""
import sys
from pathlib import Path

SRC = Path('/root/dipper-xnu/work/hackios/xnuloader/loader.c')

FUNC = r'''
/*
 * 内核返回后的结论屏。
 * 从内核日志里找出 "panic(" 那一行，连同固定抬头一起画到屏幕上。
 * 这里故意把 screen_quiet 打开（允许 ConOut），因为只有几行字，
 * 而且此刻已经不需要速度了 —— 需要的是"人眼能看见结论"。
 */
static void
show_result(void)
{
	const char *klog = (const char *)(uintptr_t)loader_ctx[CTX_LOG_PA];
	uint64_t klen = loader_ctx[CTX_LOG_LEN];
	uint64_t i;

	screen_quiet = 0;
	screen_fill(0);
	print("\n\n  XNU on LG G7 (judyln)\n");
	print("  ----------------------\n");

	if (klog != NULL && klen > 16) {
		for (i = 0; i + 6 < klen; i++) {
			if (klog[i] == 'p' && klog[i + 1] == 'a' && klog[i + 2] == 'n' &&
			    klog[i + 3] == 'i' && klog[i + 4] == 'c' && klog[i + 5] == '(') {
				uint64_t j = i;
				print("  ");
				while (j < klen && klog[j] != '\n' && j - i < 110) {
					put_char(klog[j]);
					j++;
				}
				print("\n");
				break;
			}
		}
		if (i + 6 >= klen) {
			print("  (kernel returned without a panic line)\n");
		}
	} else {
		print("  (no kernel log)\n");
	}

	print("\n  log file: loader-log.txt on the USB disk\n");
	print("  DONE - safe to power off\n\n");
}
'''

ANCHOR_DECL = 'static void\nscreen_fill(uint32_t rgb)'


def main():
    text = SRC.read_text(encoding='utf-8', errors='surrogateescape')
    n = 0

    if 'static void\nshow_result(void)' not in text:
        # 插在 screen_fill 之后（同一段；screen_fill 定义在 efi_main 之前）
        idx = text.index('efi_status EFIAPI\nefi_main(efi_handle image, efi_system_table *st)')
        text = text[:idx] + FUNC + '\n' + text[idx:]
        n += 1
        print('show_result added')

    if 'show_result();' not in text:
        a = '\t\tscreen_fill(0x00FF0000);\t/* 红：这轮结束了 */'
        assert a in text, 'red anchor missing'
        text = text.replace(a, a + '\n\t\tshow_result();', 1)
        n += 1
        print('call added')

    if n:
        SRC.write_text(text, encoding='utf-8', errors='surrogateescape')
    print('done, changed =', n)
    return 0


sys.exit(main())
