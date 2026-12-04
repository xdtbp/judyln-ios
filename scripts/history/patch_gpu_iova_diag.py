#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""诊断 IOVA=0 渲染错误的根源：把"看不到的失败"变成"看得到的行"。

三个改动，都是观测，不改行为：
1. mi8_adreno.c 提交前：打印 addresses[] 里所有 < 0x40000000 的 IB 地址（哪个提交、哪个 buffer、地址、dword 数）
   —— 直接回答"是哪个 buffer 的 IOVA 是 0/小地址"。
2. RedwoodGPU.cpp buffer()：handle 无效的 "not there" 从 IOLog 改成 printf
   （IOLog 在这个移植里根本不进日志，所以之前从未见过它）。
3. RedwoodGPU.cpp newBuffer()："no addresses left"（地址耗尽）同样 IOLog -> printf。
"""
import io

# ---- 1. mi8_adreno.c：打印提交里的小地址 --------------------------------------
P1 = "/root/dipper-xnu/work/hackios/xnu-src/xnu-8796.121.2/bsd/dev/mi8_adreno.c"
s = io.open(P1, encoding="utf-8").read()

old = """		if (keep_submissions < 64) {
			unsigned bad = keep_bad_stream(addresses[i], words[i], keep_submissions + 1, i, true);
"""
new = """		if (keep_submissions < 64) {
			/*
			 * The stray low addresses the 3D core faults on (0x21400, 0x20d80, ...) are a
			 * buffer's IOVA of 0 read/written at a small offset. The address is given to the
			 * core here, so this is where the guilty buffer can be seen by number and size.
			 */
			if (addresses[i] < 0x40000000ull) {
				printf("mi8gpu: submission %u buffer %u: address %#llx (words %u) is below the buffer window\\n",
				    keep_submissions + 1, i, addresses[i], words[i]);
			}
			unsigned bad = keep_bad_stream(addresses[i], words[i], keep_submissions + 1, i, true);
"""
assert old in s, "mi8 for 循环锚点不匹配"
s = s.replace(old, new, 1)
io.open(P1, "w", encoding="utf-8").write(s)
print("mi8_adreno.c: 提交小地址诊断已加")

# ---- 2 & 3. RedwoodGPU.cpp：IOLog -> printf -----------------------------------
P2 = "/root/dipper-xnu/work/hackios/xnu-src/xnu-8796.121.2/iokit/Kernel/RedwoodGPU.cpp"
s = io.open(P2, encoding="utf-8").read()

old = """			IOLog("RedwoodGPU: buffer %u is asked for and is not there\\n", handle);"""
new = """			printf("RedwoodGPU: buffer %u is asked for and is not there\\n", handle);"""
assert old in s, "buffer IOLog 锚点不匹配"
s = s.replace(old, new, 1)

old = """		IOLog("RedwoodGPU: no %s left for a buffer of %llu bytes\\n", b ? "addresses" : "handles", size);"""
new = """		printf("RedwoodGPU: no %s left for a buffer of %llu bytes\\n", b ? "addresses" : "handles", size);"""
assert old in s, "no addresses left IOLog 锚点不匹配"
s = s.replace(old, new, 1)

io.open(P2, "w", encoding="utf-8").write(s)
print("RedwoodGPU.cpp: buffer/地址耗尽 IOLog 已改 printf")
