#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""下一轮的读数：故障时核心在命令流的哪一格，以及停住前后的 96 个字。

现在的 dump 到 word 827 就断了 —— 而 827 正是那个 CP_INDIRECT_BUFFER 的头，它的目标地址在
828/829/830。看不见它，就只能猜核心跳去了哪里。这轮把窗口从 36 个字放大到 96 个，
并让每次"结束停顿"都带上 CP 自己的位置（IB1 基址、还剩多少字、环读到哪），
这样故障和命令流的位置就能对上。
"""
import io

P = "/root/dipper-xnu/work/hackios/xnu-src/xnu-8796.121.2/bsd/dev/mi8_adreno.c"
src = io.open(P, encoding="utf-8").read()

old = """			printf("mi8gpu: 3D context fault 0x%x at %#llx (FSYNR0 0x%x): the stalled access is ended so that the core goes on\\n",
			    fsr, (uint64_t)rd(cb + CB_FAR_LO) | ((uint64_t)rd(cb + CB_FAR_HI) << 32), rd(cb + CB_FSYNR0));"""
new = """			printf("mi8gpu: 3D context fault 0x%x at %#llx (FSYNR0 0x%x): ended so that the core goes on; it is in IB1 "
			    "%#llx with %u words to go, ring read up to %u\\n", fsr,
			    (uint64_t)rd(cb + CB_FAR_LO) | ((uint64_t)rd(cb + CB_FAR_HI) << 32), rd(cb + CB_FSYNR0),
			    ((uint64_t)rd(gpu3d + 4 * 0x0929) << 32) | rd(gpu3d + 4 * 0x0928), rd(gpu3d + 4 * 0x092A),
			    rd(gpu3d + 4 * 0x0806));"""
assert old in src, "故障报告不匹配"
src = src.replace(old, new, 1)

old = """				for (uint32_t w = from; w < keep_history[at].words && w < from + 36; w += 6) {"""
new = """				for (uint32_t w = from; w < keep_history[at].words && w < from + 96; w += 6) {"""
assert old in src, "IB1 dump 不匹配"
src = src.replace(old, new, 1)

io.open(P, "w", encoding="utf-8").write(src)
print("mi8_adreno.c: 故障行带 CP 位置；IB1 dump 36→96 字")
