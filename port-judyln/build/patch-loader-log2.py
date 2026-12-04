#!/usr/bin/env python3
"""第二批检查点：run_kernel 内部（内核范围 / 内存窗口 / 跳转前）。"""
import sys
from pathlib import Path

SRC = Path('/root/dipper-xnu/work/hackios/xnuloader/loader.c')

PATCHES = [
    (
        '\tprint("kernel va %x..%x entry %x\\n", vm_lo, vm_hi, entry_va);',
        '\n\tlog_to_disk("kernel-extent");',
        'kernel-extent',
    ),
    (
        '\tif (!choose_window(&pi)) {\n\t\treturn 0;\n\t}',
        '\n\tlog_to_disk("window");',
        'window',
    ),
    (
        '\tprint("jumping to %x\\n", entry_va + slide);',
        '\n\tlog_to_disk("before-jump");',
        'before-jump',
    ),
]


def main():
    text = SRC.read_text(encoding='utf-8', errors='surrogateescape')
    changed = 0
    for anchor, add, tag in PATCHES:
        if 'log_to_disk("%s")' % tag in text:
            print('skip', tag)
            continue
        if anchor not in text:
            print('MISSING anchor for', tag)
            continue
        text = text.replace(anchor, anchor + add, 1)
        changed += 1
        print('patched', tag)

    if changed:
        SRC.write_text(text, encoding='utf-8', errors='surrogateescape')
    print('done, changed =', changed)
    return 0


sys.exit(main())
