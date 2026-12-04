#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""用一条精确替换把 ways 段换成 polaris 的纯净做法（DT 的通道 + 专属入口 + smp_stop）。"""
import io
P = "/root/dipper-xnu/work/hackios/xnu-src/xnu-8796.121.2/osfmk/arm64/psci_smp.c"
src = io.open(P, encoding="utf-8").read()

old = """	/*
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
"""
new = """	/* One way to ask: the one /chosen names (smc on this phone, as in polaris), and the entry
	 * is the stub in start.s -- physical, as the firmware is told to start a core there. */
	{
		static bool said;
		char line[200];

		if (!said) {
			said = true;
			snprintf(line, sizeof(line), "psci: the firmware is called with %s (as /chosen says); a core is started at %#llx\\n",
			    psci_smp_hvc ? "hvc" : "smc", entry);
			printf("%s", line);
			loader_log_line(line);
		}
		snprintf(line, sizeof(line), "psci: cpu %d (MPIDR 0x%x): CPU_ON at %#llx (physical), waiting %d s\\n",
		    cpu, phys_id, entry, PSCI_SMP_START_SECONDS);
		printf("%s", line);
		loader_log_line(line);
	}
	status = psci_call(PSCI_CPU_ON, phys_id, entry, 0);
"""
assert old in src, "ways 主体不匹配"
src = src.replace(old, new, 1)

src = src.replace("\tos_atomic_or(&psci_smp_started, 1u << cpu, relaxed);\n\t(void)way_name;\n",
                  "\tos_atomic_or(&psci_smp_started, 1u << cpu, relaxed);\n", 1)

# 后面两处 way/way_that_worked 的引用去掉
src = src.replace("\t\t\t\tway_that_worked = way;\n", "", 1)
src = src.replace("\t\t\t\tway_that_worked = way;\n", "", 1)
src = src.replace("""(so this way of asking -- %s -- does start a core)\\n",
				    cpu, phys_id, els[arrived_el], (unsigned long long)psci_smp_arrived[2], (way & 2) ? "SMC" : "HVC");""",
                  """(this entry does start a core)\\n",
				    cpu, phys_id, els[arrived_el], (unsigned long long)psci_smp_arrived[2]);""", 1)
src = src.replace("""			way_that_worked = way;
			snprintf(line, sizeof(line), "psci: cpu %d (MPIDR 0x%x) has joined the scheduler (asked by %s at %#llx)\\n", cpu, phys_id,
			    (way & 2) ? "SMC" : "HVC", entry_to_use);""",
                  """			snprintf(line, sizeof(line), "psci: cpu %d (MPIDR 0x%x) has joined the scheduler (started at %#llx)\\n", cpu, phys_id,
			    entry);""", 1)

# smp_stop
old = "\tuint64_t entry = ml_static_vtop((vm_offset_t)&mi8_secondary_entry);\n"
new = """	uint64_t entry = ml_static_vtop((vm_offset_t)&mi8_secondary_entry);
	{
		uint32_t stop = 0;

		/* smp_stop=1: the core is only to say which EL it arrived at, then wait (start.s) */
		if (PE_parse_boot_argn("smp_stop", &stop, sizeof(stop)) && stop) {
			entry = ml_static_vtop((vm_offset_t)&mi8_secondary_probe);
		}
	}
"""
assert old in src, "entry 行不匹配"
src = src.replace(old, new, 1)

old = "extern void mi8_secondary_entry(void);   /* osfmk/arm64/start.s: the EL setup a started core needs */\n"
new = old + "extern void mi8_secondary_probe(void);   /* ... and the one that only says which EL it arrived at */\n"
assert old in src, "extern 块不匹配"
src = src.replace(old, new, 1)

io.open(P, "w", encoding="utf-8").write(src)
print("psci_smp.c rewritten cleanly")
