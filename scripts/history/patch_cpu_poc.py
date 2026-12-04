#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""cpu.c：CPU_ON 之前把二级核要读的那几样清到 PoC（polaris 的做法）。"""
import io
P = "/root/dipper-xnu/work/hackios/xnu-src/xnu-8796.121.2/osfmk/arm64/cpu.c"
src = io.open(P, encoding="utf-8").read()

old = """		flush_dcache((vm_offset_t)&CpuDataEntries[cpu], sizeof(cpu_data_entry_t), FALSE);
		flush_dcache((vm_offset_t)cpu_data_ptr, sizeof(cpu_data_t), FALSE);"""
new = """		flush_dcache((vm_offset_t)&CpuDataEntries[cpu], sizeof(cpu_data_entry_t), FALSE);
		flush_dcache((vm_offset_t)cpu_data_ptr, sizeof(cpu_data_t), FALSE);
#if defined(GENERIC_PSCI_SMP)
		/*
		 * The core that is about to be started reads these through their physical addresses
		 * with the caches off (start.s: mi8_secondary_entry -> LowResetVectorBase), so they have
		 * to be in memory, not only in this processor's cache -- a VA clean to the point of
		 * coherency is what puts them there. polaris\'s smp patch says the same: "The reset stub
		 * loads these through physical addresses with caches off." Without it the core finds a
		 * cpu data entry of zeros, skips itself and waits: "no sign of it".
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
io.open(P, "w", encoding="utf-8").write(src)
print("cpu.c patched: PoC cleans before CPU_ON")
