#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
二级核真正起来：把从 EL2 进来的核降到 EL1，并留一个"到了没有"的信标。

真机证据（G:/klog.txt，本轮，kernel ebe0b0 + cpu_start 直连 PSCI）：
    psci: cpu 1 (MPIDR 0x101) was started 5 seconds ago and has not joined:
          no sign of it since the firmware took the request
    psci: cpu 4 (MPIDR 0x1) was not started: the firmware answers -4 (already on)
也就是：三个大核 CPU_ON 被固件接受（返回 0），但核从来没到过内核；三个小核早被
loader 启动过，固件说"已经开着"。

为什么到不了：start.s 整棵树里**没有任何 CurrentEL / el2 的处理**（grep 为空）。
苹果的 iBoot 永远把核交给 EL1，所以 XNU 的二级核入口是按 EL1 写的；而高通这边的
固件把核放在它能放的**最高非安全 EL**——SDM845 上是 EL2。核在 EL2 上执行
SCTLR_EL1/VBAR_EL1 这些不报错，但一旦进入 arm_init_cpu（用 EL1 的向量、GIC、
timer）就掉进没有人设过的 EL2 向量里，静默死掉。psci_smp.c 的异常记录只挂在 EL1
向量上，所以记录是空的——正是"no sign of it"。

改动：
1. start.s 的 GENERIC_PSCI_SMP 入口：CurrentEL==EL2 时先 HCR_EL2.RW=1、
   CPTR_EL2=0（别把 FP/SIMD 陷到 EL2）、CNTHCTL_EL2=3（EL1 可用物理定时器），
   然后 SPSR_EL2/ELR_EL2 + eret 降到 EL1h。已经是 EL1 就跳过，什么都不变。
2. 入口写一个信标 psci_smp_arrived[0]=MPIDR、[1]=CurrentEL，MMU/缓存都关着，
   直接落到内存；启动核在超时后 FlushPoC 读它，把结论写进日志：
   核没到 / 到了 EL1 但没继续 / 到了 EL2（降级没生效）。
3. 等待时间 5 秒 -> 2 秒（三个核都失败时少等 9 秒）。
"""

import io

XNU = "/root/dipper-xnu/work/hackios/xnu-src/xnu-8796.121.2"
START = XNU + "/osfmk/arm64/start.s"
PSCI = XNU + "/osfmk/arm64/psci_smp.c"

# ---------------------------------------------------------------- start.s
src = io.open(START, encoding="utf-8").read()

old = """\tmsr\t\tDAIFSet, #(DAIFSC_ALL)\t\t\t\t// Disable all interrupts
\tadrp\tx0, EXT(LowSecondaryExceptionVectorBase)@page"""
new = """\t/*
\t * The firmware starts a core at the highest non-secure exception level it has left
\t * alone; on this SoC that is EL2, while everything above this file -- and Apple's
\t * iBoot, which is what it was written against -- runs at EL1. A core that arrives at
\t * EL2 is brought down to EL1 here, with the traps that would otherwise be taken to an
\t * EL2 vector nobody has set up (FP/SIMD, the physical timer) turned off first.
\t */
\tmrs\t\tx2, CurrentEL
\tcmp\t\tx2, #0x8\t\t\t\t// EL2?
\tb.ne\t\t1f
\tMOV64\t\tx2, 0x80000000\t\t\t\t// HCR_EL2.RW: EL1 is AArch64
\tmsr\t\thcr_el2, x2
\tmsr\t\tcptr_el2, xzr\t\t\t\t// no FP/SIMD traps from EL1
\tmov\t\tx2, #3\t\t\t\t\t// CNTHCTL_EL2: EL1 may use the physical timer
\tmsr\t\tcnthctl_el2, x2
\tmov\t\tx2, #0x3c5\t\t\t\t// SPSR_EL2: EL1h, DAIF masked
\tmsr\t\tspsr_el2, x2
\tadr\t\tx2, 1f
\tmsr\t\telr_el2, x2
\teret
1:
\t/* Which core this is and at which EL it arrived, for psci_smp.c to read on a timeout. */
\tadrp\tx2, EXT(psci_smp_arrived)@page
\tadd\tx2, x2, EXT(psci_smp_arrived)@pageoff
\tmrs\t\tx3, MPIDR_EL1
\tstr\t\tx3, [x2]
\tmrs\t\tx3, CurrentEL
\tstr\t\tx3, [x2, #8]
\tdsb\tsy
\tmsr\t\tDAIFSet, #(DAIFSC_ALL)\t\t\t\t// Disable all interrupts
\tadrp\tx0, EXT(LowSecondaryExceptionVectorBase)@page"""
assert old in src, "start.s 二级核入口不匹配"
src = src.replace(old, new, 1)
io.open(START, "w", encoding="utf-8").write(src)

# ---------------------------------------------------------------- psci_smp.c
src = io.open(PSCI, encoding="utf-8").read()

old = """#define PSCI_SMP_START_SECONDS  5       /* how long a started core is waited for */"""
new = """#define PSCI_SMP_START_SECONDS  2       /* how long a started core is waited for */"""
assert old in src, "等待秒数不匹配"
src = src.replace(old, new, 1)

old = """static uint32_t psci_smp_cpu_stage[MAX_CPUS];   /* PSCI_SMP_CPU_*, by cpu number */"""
new = """/*
 * What a core that the firmware has started writes about itself before it is anywhere near
 * the kernel: its MPIDR and the exception level it arrived at (start.s, reset_vector). The
 * boot processor reads it when the core does not join, which is the difference between "it
 * never ran our entry" and "it ran it at EL2 and died later".
 */
volatile uint64_t psci_smp_arrived[8] __attribute__((aligned(64)));

static uint32_t psci_smp_cpu_stage[MAX_CPUS];   /* PSCI_SMP_CPU_*, by cpu number */"""
assert old in src, "stage 数组不匹配"
src = src.replace(old, new, 1)

old = """		{
			char line[220];

			snprintf(line, sizeof(line), "psci: cpu %d (MPIDR 0x%x) was started %d seconds ago and has not joined: %s\\n",
			    cpu, phys_id, PSCI_SMP_START_SECONDS,
			    stage >= PSCI_SMP_CPU_IN_KERNEL ? "it got as far as arm_init_cpu()" : "no sign of it since the firmware took the request");
			printf("%s", line);
			loader_log_line(line);
		}"""
new = """		{
			char line[320];
			uint64_t arrived_mpidr, arrived_el;
			const char *where;

			FlushPoC_DcacheRegion((vm_offset_t)psci_smp_arrived, sizeof(psci_smp_arrived));
			arrived_mpidr = psci_smp_arrived[0];
			arrived_el = (psci_smp_arrived[1] >> 2) & 3;
			if (stage >= PSCI_SMP_CPU_IN_KERNEL) {
				where = "it got as far as arm_init_cpu()";
			} else if (arrived_mpidr == phys_id) {
				static const char *const els[] = { "EL0", "EL1", "EL2", "EL3" };

				snprintf(line, sizeof(line), "psci: cpu %d (MPIDR 0x%x) came to the kernel's entry at %s and did not get past it\\n",
				    cpu, phys_id, els[arrived_el]);
				printf("%s", line);
				loader_log_line(line);
				return KERN_FAILURE;
			} else {
				where = "no sign of it since the firmware took the request (it never reached the kernel's entry)";
			}
			snprintf(line, sizeof(line), "psci: cpu %d (MPIDR 0x%x) was started %d seconds ago and has not joined: %s\\n",
			    cpu, phys_id, PSCI_SMP_START_SECONDS, where);
			printf("%s", line);
			loader_log_line(line);
		}"""
assert old in src, "未加入分支不匹配"
src = src.replace(old, new, 1)

io.open(PSCI, "w", encoding="utf-8").write(src)
print("patched: EL2 -> EL1 for secondary cores, arrival beacon, 2 s wait")
