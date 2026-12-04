#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""fault 时 dump IB1 前 96 字：触发 fault 的指令（如 CP_SET_DRAW_STATE）在 IB 内容里。"""
import io

P = "/root/dipper-xnu/work/hackios/xnu-src/xnu-8796.121.2/bsd/dev/mi8_adreno.c"
s = io.open(P, encoding="utf-8").read()

# 1) serve_fault 前加 keep_peek 前置声明
old = """static void
mi8_gpu_serve_fault(void)
{
"""
new = """static uint32_t keep_peek(uint64_t va);

static void
mi8_gpu_serve_fault(void)
{
"""
assert old in s, "serve_fault 锚点不匹配"
s = s.replace(old, new, 1)

# 2) fault 报告里加 IB1 内容 dump（前 96 字）
old = """		if (said < 12) {
			said++;
			printf("mi8gpu: 3D context fault 0x%x at %#llx (FSYNR0 0x%x): ended so that the core goes on; it is in IB1 "
			    "%#llx with %u words to go, ring read up to %u\\n", fsr,
			    (uint64_t)rd(cb + CB_FAR_LO) | ((uint64_t)rd(cb + CB_FAR_HI) << 32), rd(cb + CB_FSYNR0),
			    ((uint64_t)rd(gpu3d + 4 * 0x0929) << 32) | rd(gpu3d + 4 * 0x0928), rd(gpu3d + 4 * 0x092A),
			    rd(gpu3d + 4 * 0x0806));
		} else if (said == 12) {
"""
new = """		if (said < 12) {
			uint64_t fib = ((uint64_t)rd(gpu3d + 4 * 0x0929) << 32) | rd(gpu3d + 4 * 0x0928);

			said++;
			printf("mi8gpu: 3D context fault 0x%x at %#llx (FSYNR0 0x%x): ended so that the core goes on; it is in IB1 "
			    "%#llx with %u words to go, ring read up to %u\\n", fsr,
			    (uint64_t)rd(cb + CB_FAR_LO) | ((uint64_t)rd(cb + CB_FAR_HI) << 32), rd(cb + CB_FSYNR0),
			    fib, rd(gpu3d + 4 * 0x092A), rd(gpu3d + 4 * 0x0806));
			if (said <= 8 && fib != 0) {
				printf("mi8gpu: fault IB1 content:");
				for (uint32_t w = 0; w < 48; w++) {
					printf(" %08x", keep_peek(fib + (uint64_t)w * 4));
				}
				printf("\\n");
			}
		} else if (said == 12) {
"""
assert old in s, "fault 报告锚点不匹配"
s = s.replace(old, new, 1)

io.open(P, "w", encoding="utf-8").write(s)
print("serve_fault: IB1 内容 dump 已加")
