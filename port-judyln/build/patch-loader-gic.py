#!/usr/bin/env python3
"""第 1 步（细节修复）：
1) gic 节点补上标准的 `interrupt-controller` 空属性和 `#interrupt-cells`，
   否则内核报 "failed to find the interrupt-controller"，只能走平台表兜底；
2) 顺手把 gic 的 redistributor 大小改成按核心数算（8 核 × 0x20000 = 0x100000 本来就对，保留）。
"""
import sys
from pathlib import Path

SRC = Path('/root/dipper-xnu/work/hackios/xnuloader/loader.c')

OLD = '''	dt_begin(&w, "gic");
	dt_prop_str(&w, "device_type", "interrupt-controller");
	dt_prop_str(&w, "compatible", "arm,gic-v3");'''

NEW = '''	dt_begin(&w, "gic");
	dt_prop_str(&w, "device_type", "interrupt-controller");
	/* 内核是按"有没有 interrupt-controller 这个空属性"来找中断控制器的（IEEE1275 的做法），
	 * 只写 device_type 它不认，会报 failed to find the interrupt-controller 然后退回平台表。 */
	dt_prop(&w, "interrupt-controller", NULL, 0);
	dt_prop_u32(&w, "#interrupt-cells", 3);
	dt_prop_str(&w, "compatible", "arm,gic-v3");'''


def main():
    text = SRC.read_text(encoding='utf-8', errors='surrogateescape')
    if 'dt_prop(&w, "interrupt-controller", NULL, 0);' in text:
        print('already patched')
        return 0
    assert OLD in text, 'gic anchor missing'
    text = text.replace(OLD, NEW, 1)
    SRC.write_text(text, encoding='utf-8', errors='surrogateescape')
    print('gic node patched')
    return 0


sys.exit(main())
