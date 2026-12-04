#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
一趟开机问完"该怎么拉起二级核"：三个能用的核，三种问法。

上一轮 beacon 版的真机结论（G:/klog.txt）：
    psci: cpu 1 (MPIDR 0x101): CPU_ON at entry 0xa545a000 (physical)
    psci: cpu 1 (MPIDR 0x101) was started 2 seconds ago and has not joined:
          no sign of it since the firmware took the request (it never reached the kernel's entry)
三个大核全是这个结果：入口地址 0xa545a000 本身是对的（内核加载在 0xa5004000，
loader 自己跳的是 a545a4a8，就在同一页），固件也回了 SUCCESS，但核连入口第一行
（信标 store）都没执行 —— 说明核没有按我们给的地址跑起来。

一个核只能被拉一次：起来了又死掉，之后固件一律回 -4 already on。所以这一版把三个
还关着的大核分别用三种问法，互不干扰，一次开机就能定：

    cpu 1: HVC + 物理地址   （当前做法）
    cpu 2: HVC + 虚拟地址   （Mi8 的 id_probe_entry 就是这么传的：传 &函数 而不是 vtop）
    cpu 3: SMC + 物理地址   （loader 的 psci_hvc=1 走 HVC，但内核读 /chosen/psci-method
                             可能没读到，于是退化成 SMC —— TZ 那套 PSCI 会回 0 却不启动核）

哪种问法让信标出现（MPIDR 匹配），就记住它，后面的核都用它。boot-arg
psci_way=0..3 可以钉死一种（0 hvc+pa / 1 hvc+va / 2 smc+pa / 3 smc+va）。
"""

import io

PSCI = "/root/dipper-xnu/work/hackios/xnu-src/xnu-8796.121.2/osfmk/arm64/psci_smp.c"
src = io.open(PSCI, encoding="utf-8").read()

old = """	os_atomic_store(&psci_smp_cpu_stage[cpu], PSCI_SMP_CPU_ASKED, release);
	{
		char line[160];

		snprintf(line, sizeof(line), "psci: cpu %d (MPIDR 0x%x): CPU_ON at entry %#llx (physical)\\n", cpu, phys_id, entry);
		printf("%s", line);
		loader_log_line(line);
	}
	status = psci_call(PSCI_CPU_ON, phys_id, entry, 0);
	if (status != 0) {
		os_atomic_store(&psci_smp_cpu_stage[cpu], 0, release);
		{
			char line[192];

			snprintf(line, sizeof(line), "psci: cpu %d (MPIDR 0x%x) was not started: the firmware answers %lld (%s)\\n",
			    cpu, phys_id, status, psci_error(status));
			printf("%s", line);
			loader_log_line(line);
		}
		return KERN_FAILURE;
	}
	os_atomic_or(&psci_smp_started, 1u << cpu, relaxed);"""

new = """	os_atomic_store(&psci_smp_cpu_stage[cpu], PSCI_SMP_CPU_ASKED, release);
	/*
	 * How to ask: HVC or SMC, and the entry as the kernel's physical address or as the one it
	 * is linked at. Only one answer can be had from a core (one that has been started and died
	 * answers "already on" from then on), so the cores that are still off each try one of the
	 * ways: cpu 1 HVC+physical, cpu 2 HVC+virtual, cpu 3 SMC+physical. The first way a core
	 * arrives at the kernel's entry with is kept for the rest. psci_way=N pins one.
	 */
	static int way_that_worked = -1;
	int way;
	uint64_t entry_to_use;
	const char *way_name;
	{
		static int pinned = -1;
		char line[192];

		if (pinned < 0) {
			uint32_t v = ~0u;

			pinned = (PE_parse_boot_argn("psci_way", &v, sizeof(v)) && v <= 3) ? (int)v : -2;
		}
		if (way_that_worked >= 0) {
			way = way_that_worked;
		} else if (pinned >= 0) {
			way = pinned;
		} else if (cpu == 1) {
			way = 0;
		} else if (cpu == 2) {
			way = 1;
		} else {
			way = 2;
		}
		entry_to_use = (way & 1) ? (uint64_t)(uintptr_t)&LowResetVectorBase : entry;
		way_name = (way & 2) ? "SMC" : "HVC";
		snprintf(line, sizeof(line), "psci: cpu %d (MPIDR 0x%x): CPU_ON by %s at %#llx (%s)\\n", cpu, phys_id, way_name,
		    entry_to_use, (way & 1) ? "the address it is linked at" : "physical");
		printf("%s", line);
		loader_log_line(line);
	}
	{
		int saved_hvc = psci_smp_hvc;

		psci_smp_hvc = (way & 2) ? 0 : 1;
		status = psci_call(PSCI_CPU_ON, phys_id, entry_to_use, 0);
		psci_smp_hvc = saved_hvc;
	}
	if (status != 0) {
		os_atomic_store(&psci_smp_cpu_stage[cpu], 0, release);
		{
			char line[192];

			snprintf(line, sizeof(line), "psci: cpu %d (MPIDR 0x%x) was not started: the firmware answers %lld (%s)\\n",
			    cpu, phys_id, status, psci_error(status));
			printf("%s", line);
			loader_log_line(line);
		}
		return KERN_FAILURE;
	}
	os_atomic_or(&psci_smp_started, 1u << cpu, relaxed);
	(void)way_name;"""

assert old in src, "CPU_ON 段不匹配"
src = src.replace(old, new, 1)

# 超时分支：记住哪种问法让核到了入口
old = """			} else if (arrived_mpidr == phys_id) {
				static const char *const els[] = { "EL0", "EL1", "EL2", "EL3" };

				snprintf(line, sizeof(line), "psci: cpu %d (MPIDR 0x%x) came to the kernel's entry at %s, stage %llu, and did not get past it\\n",
				    cpu, phys_id, els[arrived_el], (unsigned long long)psci_smp_arrived[2]);
				printf("%s", line);
				loader_log_line(line);
				return KERN_FAILURE;
			} else {"""
new = """			} else if (arrived_mpidr == phys_id) {
				static const char *const els[] = { "EL0", "EL1", "EL2", "EL3" };

				snprintf(line, sizeof(line), "psci: cpu %d (MPIDR 0x%x) came to the kernel's entry at %s, stage %llu, and did not get past it\\n",
				    cpu, phys_id, els[arrived_el], (unsigned long long)psci_smp_arrived[2]);
				printf("%s", line);
				loader_log_line(line);
				return KERN_FAILURE;
			} else {"""
assert old in src, "到达分支不匹配"
src = src.replace(old, new, 1)

# 到达入口就记下这种问法（后面的核都用它），并把结论写清楚
old = """				snprintf(line, sizeof(line), "psci: cpu %d (MPIDR 0x%x) came to the kernel's entry at %s, stage %llu, and did not get past it\\n",
				    cpu, phys_id, els[arrived_el], (unsigned long long)psci_smp_arrived[2]);
				printf("%s", line);
				loader_log_line(line);
				return KERN_FAILURE;"""
new = """				way_that_worked = way;
				snprintf(line, sizeof(line), "psci: cpu %d (MPIDR 0x%x) came to the kernel's entry at %s, stage %llu, and did not get past it "
				    "(so this way of asking -- %s -- does start a core)\\n",
				    cpu, phys_id, els[arrived_el], (unsigned long long)psci_smp_arrived[2], (way & 2) ? "SMC" : "HVC");
				printf("%s", line);
				loader_log_line(line);
				return KERN_FAILURE;"""
assert old in src, "到达分支正文不匹配"
src = src.replace(old, new, 1)

# 成功加入调度器：也记下这种问法
old = """		if (stage >= PSCI_SMP_CPU_RUNNING) {
			char line[160];

			snprintf(line, sizeof(line), "psci: cpu %d (MPIDR 0x%x) has joined the scheduler\\n", cpu, phys_id);"""
new = """		if (stage >= PSCI_SMP_CPU_RUNNING) {
			char line[192];

			way_that_worked = way;
			snprintf(line, sizeof(line), "psci: cpu %d (MPIDR 0x%x) has joined the scheduler (asked by %s at %#llx)\\n", cpu, phys_id,
			    (way & 2) ? "SMC" : "HVC", entry_to_use);"""
assert old in src, "成功分支不匹配"
src = src.replace(old, new, 1)

io.open(PSCI, "w", encoding="utf-8").write(src)
print("patched: three ways to start a secondary core, one per free core")
