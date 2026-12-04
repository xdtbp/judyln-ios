#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
把二级核的到达信标提到**第一行**，并记阶段数 + 记下 PSCI 拿到的入口地址。

上一轮结论（kernel ebe118，G:/klog.txt）：
    psci: cpu 3 (MPIDR 0x103) was started 2 seconds ago and has not joined:
          no sign of it since the firmware took the request (it never reached the kernel's entry)
但信标是写在 EL2 降级**之后**的，所以"没记录"有两种可能：核根本没执行我们的入口，
或者核到了 EL2、在降级那三步（hcr_el2/cptr_el2/cnthctl_el2/eret）里就死了。

这一版：
1. 信标挪到 reset_vector 的最前面（在 DAIFSet、VBAR、EL2 判断之前）：
   [0]=MPIDR [1]=CurrentEL [2]=阶段（0 刚进来 / 1 过了 EL 设置 / 2 VBAR 设好 / 3 SCTLR 设好）
2. psci_smp_start_cpu 把 entry（物理地址）也打出来，并在超时时把信标的阶段数带出来
   —— 一眼分清：没执行入口 / 到了 EL2 / 到了 EL1 / 走过了 SCTLR
"""

import io

XNU = "/root/dipper-xnu/work/hackios/xnu-src/xnu-8796.121.2"
START = XNU + "/osfmk/arm64/start.s"
PSCI = XNU + "/osfmk/arm64/psci_smp.c"

src = io.open(START, encoding="utf-8").read()

# ---- 1) 信标提前到最前面，并给每个阶段打点
old = """	/*
	 * The firmware starts a core at the highest non-secure exception level it has left
	 * alone; on this SoC that is EL2, while everything above this file -- and Apple's
	 * iBoot, which is what it was written against -- runs at EL1. A core that arrives at
	 * EL2 is brought down to EL1 here, with the traps that would otherwise be taken to an
	 * EL2 vector nobody has set up (FP/SIMD, the physical timer) turned off first.
	 */
	mrs		x2, CurrentEL"""
new = """	/*
	 * Before anything: which core this is and at which exception level it arrived, so that
	 * the boot processor can tell "it never ran this" from "it ran this and died in here"
	 * when the core does not join (psci_smp.c reads it on a timeout). The MMU and the
	 * caches are off, so this lands in memory as it is written.
	 */
	adrp	x2, EXT(psci_smp_arrived)@page
	add	x2, x2, EXT(psci_smp_arrived)@pageoff
	mrs		x3, MPIDR_EL1
	str		x3, [x2]
	mrs		x3, CurrentEL
	str		x3, [x2, #8]
	str		xzr, [x2, #16]				// stage 0: just here
	dsb	sy
	/*
	 * The firmware starts a core at the highest non-secure exception level it has left
	 * alone; on this SoC that is EL2, while everything above this file -- and Apple's
	 * iBoot, which is what it was written against -- runs at EL1. A core that arrives at
	 * EL2 is brought down to EL1 here, with the traps that would otherwise be taken to an
	 * EL2 vector nobody has set up (FP/SIMD, the physical timer) turned off first.
	 */
	mrs		x2, CurrentEL"""
assert old in src, "EL2 段落不匹配"
src = src.replace(old, new, 1)

# ---- 2) 原来那个"过了降级"的信标改成阶段 1
old = """1:
	/* Which core this is and at which EL it arrived, for psci_smp.c to read on a timeout. */
	adrp	x2, EXT(psci_smp_arrived)@page
	add	x2, x2, EXT(psci_smp_arrived)@pageoff
	mrs		x3, MPIDR_EL1
	str		x3, [x2]
	mrs		x3, CurrentEL
	str		x3, [x2, #8]
	dsb	sy
	msr		DAIFSet, #(DAIFSC_ALL)				// Disable all interrupts"""
new = """1:
	adrp	x2, EXT(psci_smp_arrived)@page
	add	x2, x2, EXT(psci_smp_arrived)@pageoff
	mov		x3, #1					// stage 1: past the exception level
	str		x3, [x2, #16]
	msr		DAIFSet, #(DAIFSC_ALL)				// Disable all interrupts"""
assert old in src, "阶段 1 不匹配"
src = src.replace(old, new, 1)

# ---- 3) VBAR 之后 stage 2
old = """	msr		VBAR_EL1, x0
	isb
	// The MMU and the caches are off, says PSCI; of the rest of SCTLR it
	// says nothing. Only the bits that must be set, until common_start.
	MOV64	x0, 0x30D00800
	msr		SCTLR_EL1, x0
	isb"""
new = """	msr		VBAR_EL1, x0
	isb
	mov		x3, #2					// stage 2: vectors of its own
	str		x3, [x2, #16]
	// The MMU and the caches are off, says PSCI; of the rest of SCTLR it
	// says nothing. Only the bits that must be set, until common_start.
	MOV64	x0, 0x30D00800
	msr		SCTLR_EL1, x0
	isb
	mov		x3, #3					// stage 3: SCTLR written
	str		x3, [x2, #16]"""
assert old in src, "stage 2/3 不匹配"
src = src.replace(old, new, 1)

io.open(START, "w", encoding="utf-8").write(src)

# ---------------------------------------------------------------- psci_smp.c
src = io.open(PSCI, encoding="utf-8").read()

# 入口地址打进日志（无论成败都看得见）
old = """	os_atomic_store(&psci_smp_cpu_stage[cpu], PSCI_SMP_CPU_ASKED, release);
	status = psci_call(PSCI_CPU_ON, phys_id, entry, 0);"""
new = """	os_atomic_store(&psci_smp_cpu_stage[cpu], PSCI_SMP_CPU_ASKED, release);
	{
		char line[160];

		snprintf(line, sizeof(line), "psci: cpu %d (MPIDR 0x%x): CPU_ON at entry %#llx (physical)\\n", cpu, phys_id, entry);
		printf("%s", line);
		loader_log_line(line);
	}
	status = psci_call(PSCI_CPU_ON, phys_id, entry, 0);"""
assert old in src, "CPU_ON 调用点不匹配"
src = src.replace(old, new, 1)

# 超时：把阶段数带出来
old = """				snprintf(line, sizeof(line), "psci: cpu %d (MPIDR 0x%x) came to the kernel's entry at %s and did not get past it\\n",
				    cpu, phys_id, els[arrived_el]);"""
new = """				snprintf(line, sizeof(line), "psci: cpu %d (MPIDR 0x%x) came to the kernel's entry at %s, stage %llu, and did not get past it\\n",
				    cpu, phys_id, els[arrived_el], (unsigned long long)psci_smp_arrived[2]);"""
assert old in src, "超时分支不匹配"
src = src.replace(old, new, 1)

io.open(PSCI, "w", encoding="utf-8").write(src)
print("patched: beacon first, stage ladder, entry address logged")
