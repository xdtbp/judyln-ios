#!/usr/bin/env python3
# 改 write_logs 的 echo 路径：dump 内核日志的尾部而非头部。
# 内核日志可能远超 log_buf(32KB)，panic 信息在尾部，从头 dump 会把它截掉。
import sys

P = "/root/dipper-xnu/work/hackios/xnuloader/loader.c"

with open(P, encoding="utf-8", errors="surrogateescape") as f:
    t = f.read()

anchor = (
    "\t\t\t\tuint64_t i = 0, left_out = 0;\n"
    "\n"
    "\t\t\t\twhile (i < klog_len) {\n"
)

inject = (
    "\t\t\t\tuint64_t i = 0, left_out = 0;\n"
    "\t\t\t\t/* 内核日志可能远超 log_buf，panic 在尾部：从头 dump 会把它截掉。*/\n"
    "\t\t\t\tif (klog_len > 26000) {\n"
    "\t\t\t\t\ti = klog_len - 26000;\n"
    "\t\t\t\t\twhile (i < klog_len && klog[i] != '\\n') {\n"
    "\t\t\t\t\t\ti++;\n"
    "\t\t\t\t\t}\n"
    "\t\t\t\t\tif (i < klog_len) {\n"
    "\t\t\t\t\t\ti++;\n"
    "\t\t\t\t\t}\n"
    "\t\t\t\t}\n"
    "\n"
    "\t\t\t\twhile (i < klog_len) {\n"
)

if anchor not in t:
    print("ANCHOR NOT FOUND", file=sys.stderr)
    sys.exit(1)

t = t.replace(anchor, inject, 1)
with open(P, "w", encoding="utf-8", errors="surrogateescape") as f:
    f.write(t)
print("patched: write_logs now dumps the tail of the kernel log")
