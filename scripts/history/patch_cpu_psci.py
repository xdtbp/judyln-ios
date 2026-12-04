#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
让二级核真正起来：cpu_start() 直接走 PSCI，而不是 PE_cpu_start()。

依据（都在本树里，可复核）：
1. klog：`hw.ncpu 7, hw.activecpu 1`，7 个 processor 登记了（"cpu 4 (phys id 0x1) is a
   slower core ..." 三条日志就是登记时打的），但只有 1 个在跑。
2. klog 里**一条 `psci:` 都没有** —— 而 psci_smp.c 的每条失败路径都会 printf
   （"was not started: the firmware answers ..." / "took an exception on its way in" /
   "has not joined"）。所以 psci_smp_start_cpu() 从来没被调用过。
3. 调用链本该是 cpu.c:951 → PE_cpu_start() → IOCPU::startCPU() → GenericARMCPU::startCPU()
   → psci_smp_start_cpu()。但 PE_cpu_start() 在树里有两个实现：IOCPU.cpp 和
   iokit/Kernel/arm/AppleARMSMP.cpp。后者走 gPMGR->enableCPUCore(cpu_id, 0)，
   而 SDM845 没有 PMGR；更要紧的是它对 cpu_id 的理解是"核号"，而 generic PE 这条路
   传进去的 cpu_data_ptr->cpu_id 是 IOCPU 对象指针（GenericARMCPU::start 里
   `info.cpu_id = (cpu_id_t)this`）。指针当核号用 → 既不会崩、也不会启动任何核、
   更不会走到 psci。三种症状全对上。

改法：GENERIC_PSCI_SMP 已经在这套配置里打开（pexpert/pexpert/arm64/BCM2837.h），
cpu_start(int cpu) 手里本来就有正确的核号，直接交给 psci_smp_start_cpu()。
并把结果用 loader_log_line() 落进 loader 日志（内核 msgbuf 只留尾巴，开机的行会被
launchd 的洪水冲掉 —— 这就是上一轮看不到 psci 输出的另一个原因）。
"""

import io

XNU = "/root/dipper-xnu/work/hackios/xnu-src/xnu-8796.121.2"
CPU = XNU + "/osfmk/arm64/cpu.c"
PSCI = XNU + "/osfmk/arm64/psci_smp.c"

# ---------------------------------------------------------------- cpu.c
src = io.open(CPU, encoding="utf-8").read()

old = """#include <pexpert/arm64/board_config.h>
#include <kern/kalloc.h>"""
new = """#include <pexpert/arm64/board_config.h>
#if defined(GENERIC_PSCI_SMP)
#include <arm64/psci_smp.h>
extern void loader_log_line(const char *line);  /* osfmk/arm64/loader_return.c: a line the loader keeps */
#endif
#include <kern/kalloc.h>"""
assert old in src, "cpu.c 头部不匹配"
src = src.replace(old, new, 1)

old = """		(void) PE_cpu_start(cpu_data_ptr->cpu_id, (vm_offset_t)NULL, (vm_offset_t)NULL);"""
new = """#if defined(GENERIC_PSCI_SMP)
		/*
		 * PSCI is this phone's platform half of cpu_start(), and the cpu number is right
		 * here. PE_cpu_start() is Apple's (AppleARMSMP.cpp: gPMGR->enableCPUCore(), a block
		 * SDM845 does not have) and it reads its argument as a cpu number, while the generic
		 * platform's cpu_id is an IOCPU pointer -- which is why no core was ever started and
		 * not one line of psci's was in the log. See psci_smp.c.
		 */
		{
			kern_return_t started = psci_smp_start_cpu(cpu);
			char line[192];

			snprintf(line, sizeof(line), "cpu_start: cpu %d (phys id 0x%x): %s\\n", cpu, cpu_data_ptr->cpu_phys_id,
			    started == KERN_SUCCESS ? "the firmware started it and it joined" : "IT DID NOT JOIN (see the psci line above)");
			loader_log_line(line);
			if (started != KERN_SUCCESS) {
				printf("%s", line);
			}
		}
#else
		(void) PE_cpu_start(cpu_data_ptr->cpu_id, (vm_offset_t)NULL, (vm_offset_t)NULL);
#endif"""
assert old in src, "cpu.c PE_cpu_start 调用点不匹配"
src = src.replace(old, new, 1)

io.open(CPU, "w", encoding="utf-8").write(src)

# ---------------------------------------------------------------- psci_smp.c
src = io.open(PSCI, encoding="utf-8").read()

old = """extern void loader_return(void);
extern void loader_log_putc(char c);"""
new = """extern void loader_return(void);
extern void loader_log_putc(char c);
extern void loader_log_line(const char *line);  /* a line the loader keeps, past the msgbuf's tail */"""
assert old in src, "psci_smp.c extern 块不匹配"
src = src.replace(old, new, 1)

# 成功加入
old = """		stage = os_atomic_load(&psci_smp_cpu_stage[cpu], acquire);
		if (stage >= PSCI_SMP_CPU_RUNNING) {
			return KERN_SUCCESS;
		}"""
new = """		stage = os_atomic_load(&psci_smp_cpu_stage[cpu], acquire);
		if (stage >= PSCI_SMP_CPU_RUNNING) {
			char line[160];

			snprintf(line, sizeof(line), "psci: cpu %d (MPIDR 0x%x) has joined the scheduler\\n", cpu, phys_id);
			printf("%s", line);
			loader_log_line(line);
			return KERN_SUCCESS;
		}"""
assert old in src, "psci 等待循环不匹配"
src = src.replace(old, new, 1)

# 固件拒绝
old = """		printf("psci: cpu %d (MPIDR 0x%x) was not started: the firmware answers %lld (%s)\\n",
		    cpu, phys_id, status, psci_error(status));
		return KERN_FAILURE;"""
new = """		{
			char line[192];

			snprintf(line, sizeof(line), "psci: cpu %d (MPIDR 0x%x) was not started: the firmware answers %lld (%s)\\n",
			    cpu, phys_id, status, psci_error(status));
			printf("%s", line);
			loader_log_line(line);
		}
		return KERN_FAILURE;"""
assert old in src, "psci 固件拒绝分支不匹配"
src = src.replace(old, new, 1)

# 进来就异常
old = """		printf("psci: cpu %d (MPIDR 0x%llx) took an exception on its way in and has switched itself off: "
		    "ESR 0x%llx ELR 0x%llx FAR 0x%llx LR 0x%llx SP 0x%llx (ELR and LR as kernel addresses: 0x%llx 0x%llx)\\n",
		    cpu, f->mpidr, f->esr, f->elr, f->far, f->lr, f->sp, f->elr + to_virtual, f->lr + to_virtual);"""
new = """		{
			char line[320];

			snprintf(line, sizeof(line), "psci: cpu %d (MPIDR 0x%llx) took an exception on its way in and has switched itself off: "
			    "ESR 0x%llx ELR 0x%llx FAR 0x%llx LR 0x%llx SP 0x%llx (ELR and LR as kernel addresses: 0x%llx 0x%llx)\\n",
			    cpu, f->mpidr, f->esr, f->elr, f->far, f->lr, f->sp, f->elr + to_virtual, f->lr + to_virtual);
			printf("%s", line);
			loader_log_line(line);
		}"""
assert old in src, "psci 异常分支不匹配"
src = src.replace(old, new, 1)

# 起来了但没加入
old = """		printf("psci: cpu %d (MPIDR 0x%x) was started %d seconds ago and has not joined: %s\\n",
		    cpu, phys_id, PSCI_SMP_START_SECONDS,
		    stage >= PSCI_SMP_CPU_IN_KERNEL ? "it got as far as arm_init_cpu()" : "no sign of it since the firmware took the request");"""
new = """		{
			char line[220];

			snprintf(line, sizeof(line), "psci: cpu %d (MPIDR 0x%x) was started %d seconds ago and has not joined: %s\\n",
			    cpu, phys_id, PSCI_SMP_START_SECONDS,
			    stage >= PSCI_SMP_CPU_IN_KERNEL ? "it got as far as arm_init_cpu()" : "no sign of it since the firmware took the request");
			printf("%s", line);
			loader_log_line(line);
		}"""
assert old in src, "psci 未加入分支不匹配"
src = src.replace(old, new, 1)

io.open(PSCI, "w", encoding="utf-8").write(src)
print("patched: cpu_start() -> psci_smp_start_cpu(), and every psci outcome goes into the loader log")
