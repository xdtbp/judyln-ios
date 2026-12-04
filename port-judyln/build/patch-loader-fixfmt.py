#!/usr/bin/env python3
"""修正 loader 里 system_a 探测的 print 格式（print 只支持 %s/%x/%d，不支持 %02x/%c）。"""
from pathlib import Path

p = Path("/root/dipper-xnu/work/hackios/xnuloader/loader.c")
t = p.read_text(encoding="utf-8", errors="surrogateescape")

old = 'print("ufs: system_a block0 read %s: off0=%02x%02x%02x%02x off32=%02x%02x%02x%02x (%c%c%c%c)\\n",\n\t\t\t    EFI_ERROR(s) ? "FAILED" : "ok",\n\t\t\t    probe[0], probe[1], probe[2], probe[3],\n\t\t\t    probe[32], probe[33], probe[34], probe[35],\n\t\t\t    probe[32], probe[33], probe[34], probe[35]);'

new = 'print("ufs: system_a block0 read %s: off0=%x %x %x %x off32=%x %x %x %x\\n",\n\t\t\t    EFI_ERROR(s) ? "FAILED" : "ok",\n\t\t\t    (uint64_t)probe[0], (uint64_t)probe[1], (uint64_t)probe[2], (uint64_t)probe[3],\n\t\t\t    (uint64_t)probe[32], (uint64_t)probe[33], (uint64_t)probe[34], (uint64_t)probe[35]);'

assert old in t, "anchor missing"
t = t.replace(old, new, 1)
p.write_text(t, encoding="utf-8", errors="surrogateescape")
print("fixed print format")
