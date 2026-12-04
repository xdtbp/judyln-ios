#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
loader.c: 让 "cpus=4" 拿到 4 个大核（Kryo 385 Gold, MPIDR 0x400..0x700）。

两处：
1. platform_dipper 的 cores_per_cluster = 4 去掉 —— 那个假设（Aff0 = 簇内编号）在这台机器上
   是错的，它枚举出 0x1..0x3 / 0x100..0x103 这些不存在的 MPIDR，固件收下请求却不起核。
   本机自己的 DTB 就是 cpu@0/100/200/300/400/500/600/700（core << 8）。
2. core << 8 那条分支改成"先大核后小核"，这样 cpus=4 拿到的是 4 个 A75，而不是两元各二。
"""
import io

P = "/root/dipper-xnu/work/hackios/xnuloader/loader.c"
src = io.open(P, encoding="utf-8").read()

# ---- 1. 关掉 cores_per_cluster ----
old = "\t.cores = 8, .core_shift = 8, .cores_per_cluster = 4,\n"
new = ("\t.cores = 8, .core_shift = 8,\n"
       "\t/*\n"
       "\t * No cores_per_cluster: this phone numbers its cores in the second affinity field\n"
       "\t * (cpu@0, cpu@100 ... cpu@700 in its own device tree), and a made-up MPIDR is answered\n"
       "\t * with \"started\" by the firmware without a core ever running -- that is what the\n"
       "\t * enumeration below produced for months: 0x1..0x3 and 0x100..0x103.\n"
       "\t */\n")
assert old in src, "platform_dipper 行不匹配"
src = src.replace(old, new, 1)

# ---- 2. 枚举顺序：大核在前 ----
old = """	} else if (more_cores) {
		for (int distance = 1; distance < plat->cores; distance++) {
			for (int side = 0; side < 2; side++) {
				int core = side == 0 ? boot_core + distance : boot_core - distance;
				uint64_t mpidr = (uint64_t)core << plat->core_shift;
				int64_t state;

				if (core < 0 || core >= plat->cores || mpidr == this_mpidr) {
					continue;
				}
				state = psci_call(PSCI_AFFINITY_INFO, mpidr, 0, 0);
				if (state == 1 || state == PSCI_NOT_SUPPORTED) {
					cpu_mpidr[cpu_count++] = mpidr;
				} else if (state >= 0) {
					print("core %x is not off (the firmware says %d): not the kernel's to take\\n", mpidr, (uint64_t)state);
				}
			}
		}
"""
new = """	} else if (more_cores) {
		/*
		 * The fast cores first, then the slow ones: with "cpus=4" the kernel is to have four
		 * Kryo 385 Golds, not two of each cluster. plat->small_cores says which numbers are the
		 * slow ones, so one pass takes the rest and the second pass the small ones.
		 */
		for (int round = 0; (round < 2) && (cpu_count < 8); round++) {
			for (int core = 0; (core < plat->cores) && (cpu_count < 8); core++) {
				uint64_t mpidr = (uint64_t)core << plat->core_shift;
				int slow = (plat->small_cores & (1u << core)) != 0;
				int64_t state;

				if (slow != (round == 1) || core == boot_core || mpidr == this_mpidr) {
					continue;
				}
				state = psci_call(PSCI_AFFINITY_INFO, mpidr, 0, 0);
				if (state == 1 || state == PSCI_NOT_SUPPORTED) {
					cpu_mpidr[cpu_count++] = mpidr;
					print("core %x: off, so it is the kernel's to start\\n", mpidr);
				} else if (state >= 0) {
					print("core %x is not off (the firmware says %d): not the kernel's to take\\n", mpidr, (uint64_t)state);
				}
			}
		}
"""
assert old in src, "core<<8 枚举分支不匹配"
src = src.replace(old, new, 1)

io.open(P, "w", encoding="utf-8").write(src)
print("loader.c patched")
