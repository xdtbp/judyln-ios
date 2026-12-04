#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""mi8_gpu_idle 定义在 unmap 之后，先补一个前向声明。"""

import io

PATH = "/root/dipper-xnu/work/hackios/xnu-src/xnu-8796.121.2/bsd/dev/mi8_adreno.c"
src = io.open(PATH, encoding="utf-8").read()

old = "static uint32_t keep_unmap_busy;\n"
new = "static uint32_t keep_unmap_busy;\nstatic bool mi8_gpu_idle(uint32_t wait_ms);\n"

assert old in src, "keep_unmap_busy 声明不匹配"
assert "static bool mi8_gpu_idle(uint32_t wait_ms);" not in src, "已经加过了"
src = src.replace(old, new, 1)
io.open(PATH, "w", encoding="utf-8").write(src)
print("forward declaration added")
