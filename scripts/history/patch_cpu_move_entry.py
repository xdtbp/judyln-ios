#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""把 mi8_secondary_entry 从 KERNEL_INTEGRITY 条件块里挪出来（那段没编译）。"""
import io, re
P = "/root/dipper-xnu/work/hackios/xnu-src/xnu-8796.121.2/osfmk/arm64/start.s"
src = io.open(P, encoding="utf-8").read()

start = src.find("/*\n * Where the firmware is told to start a core for us")
assert start > 0, "找不到插入的块"
end_marker = "\tb\t\tEXT(LowResetVectorBase)\n\n"
end = src.find(end_marker, start)
assert end > 0, "找不到块尾"
end += len(end_marker)
block = src[start:end]
src = src[:start] + src[end:]

anchor = "#if defined(KERNEL_INTEGRITY_KTRR) || defined(KERNEL_INTEGRITY_CTRR)\n/*\n * Provide a global symbol so that we can narrow the V=P mapping to cover"
assert anchor in src, "KERNEL_INTEGRITY 锚点不匹配"
src = src.replace(anchor, block + anchor, 1)
io.open(P, "w", encoding="utf-8").write(src)
print("moved mi8_secondary_entry out of the KERNEL_INTEGRITY block")
