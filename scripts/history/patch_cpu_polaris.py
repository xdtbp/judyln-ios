#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
按 polaris (Mix 2S, 同样 SDM845 + iOS 16，多核是通的) 的做法修二级核启动。

参考：D:/DL/polaris_ref/ios16_on_polaris_mix2s-main/xnu/patches/0065-sweet-smp-psci.patch
三处关键差异（我们缺的）：

1. **专属入口 `sweet_secondary_entry`**，不是直接跳 LowResetVectorBase。
   它先处理 EL：CurrentEL==EL2 时把 VBAR_EL2 / HCR_EL2(RW) / VTTBR_EL2 / CPTR_EL2 /
   MDCR_EL2 / CNTHCTL_EL2 / CNTVOFF_EL2 全设好，**特别是 ICC_SRE_EL2 |= 1|8**
   （不开这个，核以后碰 GIC 系统寄存器就 fault），再 SCTLR_EL1=0x30d00800、eret 到 EL1；
   最后 SPSel=1、跳 LowResetVectorBase。
   我的版本只做了 HCR/CPTR/CNTHCTL，缺 VBAR_EL2 和 **ICC_SRE_EL2**，EL2 上一有异常就直接飞掉。

2. **PoC 缓存清理**（cpu.c）。注释原文：
   "The reset stub loads these through physical addresses with caches off. Use VA range
    cleans to PoC, including on coherent-I/O builds."
   二级核用物理地址、关着缓存读 CpuDataEntries / ResetHandlerData / BootArgs / cpu_ttep /
   bootstrap 页表；这些东西只写进了 cache 没落到内存，核读到的就是旧的 0 →
   找不到自己的 cpu data → 跳过 → 停在 reset handler 里等，正是"never reached"。

3. PSCI 用 **SMC**（smc #0）。loader 的 dipper 条目 psci_hvc 未设，DT 里就是 "smc"，
   和 polaris 一致。这里保持读 DT，但把结论打进日志。

改动清单：
A. start.s：新增 mi8_secondary_entry（照 sweet_secondary_entry）
B. psci_smp.c：入口改成 mi8_secondary_entry；把通道 + 入口 + 结果打进日志
C. cpu.c：CPU_ON 之前把二级核要读的那几样清到 PoC
"""

import io

XNU = "/root/dipper-xnu/work/hackios/xnu-src/xnu-8796.121.2"
START = XNU + "/osfmk/arm64/start.s"
PSCI = XNU + "/osfmk/arm64/psci_smp.c"
CPUC = XNU + "/osfmk/arm64/cpu.c"

# ---------------------------------------------------------------- A) start.s 专属入口
src = io.open(START, encoding="utf-8").read()
anchor = """.globl EXT(bootstrap_instructions)
LEXT(bootstrap_instructions)"""
assert anchor in src, "bootstrap_instructions 锚点不匹配"

entry = """.globl EXT(bootstrap_instructions)
LEXT(bootstrap_instructions)"""
assert entry in src

# 在 bootstrap_instructions 之前插入（它是 .align 2 的代码块）
ins = """/*
 * Where the firmware is told to start a core for us (PSCI CPU_ON, psci_smp.c): physical, with
 * the MMU and the caches off, x0 = the context it was given. The firmware may leave the core at
 * EL1 or at EL2; the EL2 half is set up here, before anything of the kernel's runs, because
 * (from polaris/Mix 2S, the same SoC and the same iOS, where this works):
 *   - VBAR_EL2 has to point somewhere sane, or the first exception goes to address 0;
 *   - ICC_SRE_EL2 must allow the GIC's system registers to EL1, or the core faults on the
 *     first interrupt-controller access it makes after joining;
 *   - the physical timer must be reachable from EL1 (CNTHCTL_EL2) with no offset
 *     (CNTVOFF_EL2), or the tick is wrong from the first tick.
 * Then SCTLR_EL1 with M/C/I off, and into LowResetVectorBase at EL1: that code picks the cpu
 * data out by MPIDR and does the rest.
 */
	.align 2
	.globl EXT(mi8_secondary_entry)
LEXT(mi8_secondary_entry)
	msr		DAIFSet, #0xf
	mrs		x1, CurrentEL
	cmp		x1, #0x4					// EL1 already: nothing to undo
	b.eq	Lmi8_secondary_el1
	cmp		x1, #0x8					// EL2?
	b.ne	Lmi8_secondary_bad_el
	adrp	x1, EXT(LowExceptionVectorBase)@page
	add		x1, x1, EXT(LowExceptionVectorBase)@pageoff
	msr		VBAR_EL2, x1
	mov		x1, #(1 << 31)					// HCR_EL2.RW: EL1 is AArch64
	msr		HCR_EL2, x1
	msr		VTTBR_EL2, xzr					// no stage 2 translation
	msr		CPTR_EL2, xzr					// no FP/SIMD or debug traps to EL2
	msr		MDCR_EL2, xzr
	mov		x1, #3						// CNTHCTL_EL2: the physical timer is EL1's
	msr		CNTHCTL_EL2, x1
	msr		CNTVOFF_EL2, xzr				// ... and counts from zero
	mrs		x1, ICC_SRE_EL2					// let EL1 reach the GIC's system registers
	orr		x1, x1, #1
	orr		x1, x1, #8
	msr		ICC_SRE_EL2, x1
	MOV64	x1, 0x30d00800					// SCTLR_EL1: MMU, caches, alignment checks off
	msr		SCTLR_EL1, x1
	isb
	adrp	x1, Lmi8_secondary_el1@page
	add		x1, x1, Lmi8_secondary_el1@pageoff
	msr		ELR_EL2, x1
	mov		x1, #0x3c5					// SPSR_EL2: DAIF masked, AArch64, EL1h
	msr		SPSR_EL2, x1
	eret
Lmi8_secondary_bad_el:
	b		.
Lmi8_secondary_el1:
	msr		SPSel, #1
	b		EXT(LowResetVectorBase)

""" + anchor

src = src.replace(anchor, ins, 1)
io.open(START, "w", encoding="utf-8").write(src)

# ---------------------------------------------------------------- B) psci_smp.c
src = io.open(PSCI, encoding="utf-8").read()

old = """extern void loader_return(void);
extern void loader_log_putc(char c);"""
new = """extern void loader_return(void);
extern void loader_log_putc(char c);
extern void mi8_secondary_entry(void);   /* osfmk/arm64/start.s: the EL setup a started core needs */"""
assert old in src, "psci_smp.c extern 块不匹配"
src = src.replace(old, new, 1)

# 入口换成专属 stub，并把通道打进日志
old = """	uint64_t entry = ml_static_vtop((vm_offset_t)&LowResetVectorBase);"""
new = """	uint64_t entry = ml_static_vtop((vm_offset_t)&mi8_secondary_entry);
	{
		static bool said;
		char line[192];

		if (!said) {
			said = true;
			snprintf(line, sizeof(line), "psci: the firmware is called with %s (as /chosen says); a core is started at %#llx\\n",
			    psci_smp_hvc ? "hvc" : "smc", entry);
			printf("%s", line);
			loader_log_line(line);
		}
	}"""
assert old in src, "entry 计算行不匹配"
src = src.replace(old, new, 1)
io.open(PSCI, "w", encoding="utf-8").write(src)

# ---------------------------------------------------------------- C) cpu.c 清到 PoC
src = io.open(CPUC, encoding="utf-8").read()

old = """		flush_dcache((vm_offset_t)&CpuDataEntries[cpu], sizeof(cpu_data_entry_t), FALSE);
		flush_dcache((vm_offset_t)cpu_data_ptr, sizeof(cpu_data_t));"""
new = """		flush_dcache((vm_offset_t)&CpuDataEntries[cpu], sizeof(cpu_data_entry_t), FALSE);
		flush_dcache((vm_offset_t)cpu_data_ptr, sizeof(cpu_data_t));
#if defined(GENERIC_PSCI_SMP)
		/*
		 * The core that is about to be started reads these through their physical addresses
		 * with the caches off (start.s: mi8_secondary_entry -> LowResetVectorBase), so they have
		 * to be in memory, not only in this processor's cache -- and a VA clean to the point of
		 * coherency is what puts them there (the same note is in polaris's smp patch: "The reset
		 * stub loads these through physical addresses with caches off"). Without it the core
		 * finds a cpu data entry of zeros, skips itself and waits: "no sign of it".
		 */
		{
			extern uint8_t bootstrap_pagetables[];
			extern pmap_paddr_t cpu_ttep;

			CleanPoC_DcacheRegion_Force((vm_offset_t)CpuDataEntries, sizeof(CpuDataEntries));
			CleanPoC_DcacheRegion_Force((vm_offset_t)cpu_data_ptr, sizeof(cpu_data_t));
			CleanPoC_DcacheRegion_Force((vm_offset_t)&ResetHandlerData, sizeof(ResetHandlerData));
			CleanPoC_DcacheRegion_Force((vm_offset_t)BootArgs, sizeof(*BootArgs));
			CleanPoC_DcacheRegion_Force((vm_offset_t)&sysreg_restore, sizeof(sysreg_restore));
			CleanPoC_DcacheRegion_Force((vm_offset_t)&cpu_ttep, sizeof(cpu_ttep));
			CleanPoC_DcacheRegion_Force((vm_offset_t)bootstrap_pagetables, BOOTSTRAP_TABLE_SIZE);
			__builtin_arm_dsb(DSB_SY);
		}
#endif"""
assert old in src, "cpu.c flush 段不匹配"
src = src.replace(old, new, 1)
io.open(CPUC, "w", encoding="utf-8").write(src)

print("patched: dedicated secondary entry (EL2 setup + ICC_SRE_EL2), PoC cleans, entry logged")
