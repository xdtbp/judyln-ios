#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
把「SMMU 故障后继续服务」这一位加上，并让下一次日志能说清 CP 到底为什么停。

依据（都是本仓库里已有的东西，不是猜）：
1. redwood_adreno.c:2456 的注释原文：
   「Linux (qcom_adreno_smmu_write_sctlr): after a fault the core's other requests are
     served, or it hangs.」
   它给 3D 核的上下文设了 SCTLR bit8（SMMU_SCTLR_SERVE_AFTER_FAULT），驱动在真机上能用。
   mi8_adreno.c 的 SCTLR_ON 只有 bit0/1/2/5/12 —— 没有这一位。
2. 22:12 那版内核的 klog：submission 8 的 IB1 里，CP 在 word 816 停住，
   CB1 FSR 0x402 / FSYNR0 0x3（translation fault）/ FAR 0x3400，之后 RBBM_STATUS 恒 0xe714e5，
   fence 永远停在 7。也就是「一次取数失败 → 整个上下文不再服务 → CP 饿死」。
3. 同一份日志里 recovery 的 printf 一条都没有 —— mi8_gpu_recover 在
   `if (!gpu_kept || !recover_on) return false;` 上静默退出了。这里加上说明。

四处改动：
A. 定义 SCTLR bit8，并用 boot-arg smmu_serve=0 可以关掉（一趟刷机两种实验）
B. 3D 核上下文写 SCTLR 时带上这一位（GMU 的上下文不动）
C. 报告里增加 CP_HW_FAULT / CP_INTERRUPT_STATUS / CP_PROTECT_STATUS，并回答「FAR 在不在我们的页表里」
D. recovery 入口/退出都发声；复位后清 FSR + 刷 TLB
"""

import io

PATH = "/root/dipper-xnu/work/hackios/xnu-src/xnu-8796.121.2/bsd/dev/mi8_adreno.c"
src = io.open(PATH, encoding="utf-8").read()

# ---------------------------------------------------------------- A) SCTLR bit 8
old = '#define SCTLR_ON                (1u << 0 | 1u << 1 | 1u << 2 | 1u << 5 | 1u << 12)      /* on; faults recorded, no interrupt */\n'
new = old + '''/*
 * SCTLR bit 8. redwood_adreno.c gives it to the 3D core's context and says what for, quoting
 * Linux's qcom_adreno_smmu_write_sctlr: "after a fault the core's other requests are served, or
 * it hangs". Without it the first translation fault stops the whole context bank, and a command
 * processor that is waiting for any read of its own then waits for ever -- which is what this
 * phone does at the eighth submission (CB1 FSR 0x402, FSYNR0 3, FAR 0x3400).
 *
 * boot-arg smmu_serve=0 leaves it out, so that one run can say whether it is what makes the
 * difference.
 */
#define SCTLR_SERVE_AFTER_FAULT (1u << 8)

static uint32_t
smmu_serve_after_fault(void)
{
	static int on = -1;

	if (on < 0) {
		uint32_t v = 1;

		PE_parse_boot_argn("smmu_serve", &v, sizeof(v));
		on = v != 0;
		if (!on) {
			printf("mi8gpu: smmu_serve=0: the 3D core's context is left as it was (a fault stops it)\\n");
		}
	}
	return on ? SCTLR_SERVE_AFTER_FAULT : 0;
}
'''
assert old in src, "SCTLR_ON 定义不匹配"
src = src.replace(old, new, 1)

# ---------------------------------------------------------------- B) 3D 核上下文
old = """	wr(cb + CB_SCTLR, SCTLR_ON);
	wr(smmu + SMMU_S2CR(G3D_SMR_ENTRY), G3D_CTX);"""
new = """	wr(cb + CB_SCTLR, SCTLR_ON | smmu_serve_after_fault());
	wr(smmu + SMMU_S2CR(G3D_SMR_ENTRY), G3D_CTX);"""
assert old in src, "3D 核 SCTLR 写入点不匹配"
src = src.replace(old, new, 1)

# ---------------------------------------------------------------- C) 报告加 CP 侧证据
old = """void
mi8_gpu_report(const char *why)
{
	printf("mi8gpu: gpu: FAR %#x%08x, unmapped while busy %u times\\n", rd(smmu_cb(G3D_CTX) + CB_FAR_LO + 4), rd(smmu_cb(G3D_CTX) + CB_FAR_LO),
	    keep_unmap_busy);"""
new = """void
mi8_gpu_report(const char *why)
{
	uint64_t far = ((uint64_t)rd(smmu_cb(G3D_CTX) + CB_FAR_LO + 4) << 32) | rd(smmu_cb(G3D_CTX) + CB_FAR_LO);

	printf("mi8gpu: gpu: FAR %#llx, unmapped while busy %u times\\n", far, keep_unmap_busy);"""
assert old in src, "report 开头不匹配"
src = src.replace(old, new, 1)

old = """	    rd(smmu_cb(G3D_CTX) + CB_FAR_LO + 4), rd(smmu_cb(G3D_CTX) + CB_FAR_LO));
}
"""
new = """	    rd(smmu_cb(G3D_CTX) + CB_FAR_LO + 4), rd(smmu_cb(G3D_CTX) + CB_FAR_LO));
	/*
	 * What the command processor itself says: CP_HW_FAULT is set when its own hardware faulted
	 * (rather than the memory system), CP_PROTECT_STATUS when it reached outside the ranges it is
	 * allowed to touch -- redwood_adreno.c reads the same three words when its core stops.
	 */
	printf("mi8gpu: gpu: CP_HW_FAULT %#x, CP_INTERRUPT_STATUS %#x, CP_PROTECT_STATUS %#x; FAR %#llx is %s\\n",
	    rd(gpu3d + 4 * 0x0821), rd(gpu3d + 4 * 0x0823), rd(gpu3d + 4 * 0x0824), far,
	    keep_peek(far) == 0xdeadbeef ? "NOT in our page tables (nothing of ours is there)" : "in our page tables");
}
"""
assert old in src, "report 结尾不匹配"
src = src.replace(old, new, 1)

# ---------------------------------------------------------------- D) recovery 发声
old = """	if (!gpu_kept || !recover_on) {
		return false;
	}
	if (keep_recoveries >= 3) {"""
new = """	if (!gpu_kept || !recover_on) {
		printf("mi8gpu: recovery left out (the core is %s, gpu_recover is %s) -- so nothing is tried again in this run\\n",
		    gpu_kept ? "kept" : "not kept", recover_on ? "on" : "off");
		return false;
	}
	if (keep_recoveries >= 3) {"""
assert old in src, "recover 入口校验不匹配"
src = src.replace(old, new, 1)

old = """	printf("mi8gpu: the 3D core's half has been reset: RBBM_STATUS %#x, INT_0 %#x, ring at %u, SECVID %#x\\n",
	    rd(gpu3d + 4 * 0x0210), rd(gpu3d + 4 * 0x0201), rptr, rd(gpu3d + 4 * 0xf400));
"""
new = """	printf("mi8gpu: the 3D core's half has been reset: RBBM_STATUS %#x, INT_0 %#x, ring at %u, SECVID %#x\\n",
	    rd(gpu3d + 4 * 0x0210), rd(gpu3d + 4 * 0x0201), rptr, rd(gpu3d + 4 * 0xf400));

	/*
	 * The fault the context bank recorded is cleared and its TLB emptied, so that (with the
	 * serve-after-fault control set) nothing of the submission that hung is left standing in the
	 * way of the ones that follow, and the next fault read from it is a new one.
	 */
	wr(smmu_cb(G3D_CTX) + CB_FSR, FSR_ALL);
	wr(smmu_cb(G3D_CTX) + CB_TLBIASID, G3D_CTX);
	wr(smmu_cb(G3D_CTX) + CB_TLBSYNC, 1);
	for (int i = 0; i < 100 && (rd(smmu_cb(G3D_CTX) + CB_TLBSTATUS) & 1); i++) {
		sleep_us(10);
	}
"""
assert old in src, "reset 后的打印不匹配"
src = src.replace(old, new, 1)

io.open(PATH, "w", encoding="utf-8").write(src)
print("patched: SCTLR bit8 (boot-arg smmu_serve=0), CP registers in the report, recovery speaks")
