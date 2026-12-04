#!/usr/bin/env python3
"""第三批：内核返回后也落盘（现在只是无限循环，什么也不写）。"""
import sys
from pathlib import Path

SRC = Path('/root/dipper-xnu/work/hackios/xnuloader/loader.c')


def main():
    text = SRC.read_text(encoding='utf-8', errors='surrogateescape')
    if 'log_to_disk("after-kernel")' in text:
        print('already patched')
        return 0

    anchor = '\t\trun_kernel(0, 0);'
    assert anchor in text, 'anchor missing'
    text = text.replace(anchor, anchor + '\n\t\t/* 内核回来了（panic / checkpoint / 早期异常）：先把日志落盘 */\n\t\tlog_to_disk("after-kernel");', 1)
    SRC.write_text(text, encoding='utf-8', errors='surrogateescape')
    print('patched after-kernel')
    return 0


sys.exit(main())
