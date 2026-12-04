#!/usr/bin/env python3
# 改 kdump：从"dump 尾部"改成"dump 头部"。
# sw49410 init 在内核 bsd_init（日志前部），尾部是 launchd/SpringBoard 用户态日志看不到它。
import sys

P = "/root/dipper-xnu/work/hackios/xnuloader/loader.c"

with open(P, encoding="utf-8", errors="surrogateescape") as f:
    t = f.read()

anchor = (
    "\t\t\t\tprint(\"\\n== KERNEL LOG DUMP (still running, %d bytes) ==\\n\", klen);\n"
    "\t\t\t\tif (klen > 20000) {\n"
    "\t\t\t\t\tkstart = klen - 20000;\n"
    "\t\t\t\t} else {\n"
    "\t\t\t\t\tkstart = 0;\n"
    "\t\t\t\t}\n"
)

inject = (
    "\t\t\t\tprint(\"\\n== KERNEL LOG DUMP (head, still running, %d bytes) ==\\n\", klen);\n"
    "\t\t\t\tkstart = 0;\n"
    "\t\t\t\tif (klen > 26000) {\n"
    "\t\t\t\t\tklen = 26000;\n"
    "\t\t\t\t}\n"
)

if anchor not in t:
    print("ANCHOR NOT FOUND", file=sys.stderr)
    sys.exit(1)

t = t.replace(anchor, inject, 1)
with open(P, "w", encoding="utf-8", errors="surrogateescape") as f:
    f.write(t)
print("patched: kdump now dumps the head of the kernel log")
