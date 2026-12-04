#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""报告修正：核到了却被判成"没到"——MPIDR 是原始值（0x81000101），phys_id 是 0x101。

start.s 的探针入口写的是 mrs x3, MPIDR_EL1（原样，带 bit31/bit24），而 psci_smp.c 里
`arrived_mpidr == phys_id` 拿它跟设备树里的 0x101 比 —— 永远不相等，于是每一版都报
"never reached the kernel's entry"，把"核到了但后面死了"和"核根本没到"混成了一句。

一并做的三件事：
  1. 比较时都取低 24 位（Aff0+Aff1），并且把原始值打进日志（不管等不等都看得见）
  2. 探针写一个心跳计数：证明它不只是写了三个字就死了，而是一直在跑
  3. CPU_ON 之前把信标那块清到 PoC：主核 cache 里若有脏行，事后 civac 会把旧零写回内存，
     把核写的东西盖掉
"""
import io

XS = "/root/dipper-xnu/work/hackios/xnu-src/xnu-8796.121.2/osfmk/arm64/start.s"
PC = "/root/dipper-xnu/work/hackios/xnu-src/xnu-8796.121.2/osfmk/arm64/psci_smp.c"

# ---------------------------------------------------------------- start.s
src = io.open(XS, encoding="utf-8").read()

old = """	mov		x3, #9
	str		x3, [x2, #16]
	dsb		sy
1:
	wfi
	b		1b
"""
new = """	mov		x3, #9
	str		x3, [x2, #16]
	dsb		sy
	/*
	 * Keep counting: a core that writes the three words and then dies looks exactly like a
	 * core that never arrived, unless something keeps changing after the first store.
	 */
2:
	ldr		x4, [x2, #24]
	add		x4, x4, #1
	str		x4, [x2, #24]
	mov		x5, #(1 << 18)
3:
	subs	x5, x5, #1
	b.ne		3b
	b		2b
"""
assert old in src, "probe 尾部不匹配"
src = src.replace(old, new, 1)
io.open(XS, "w", encoding="utf-8").write(src)
print("start.s: probe 现在会一直计数（[#24]）")

# ---------------------------------------------------------------- psci_smp.c
src = io.open(PC, encoding="utf-8").read()

# 1) 比较取低 24 位
old = """			} else if (arrived_mpidr == phys_id) {"""
new = """			} else if ((arrived_mpidr & 0xffffffu) == (phys_id & 0xffffffu)) {"""
assert old in src, "到达比较不匹配"
src = src.replace(old, new, 1)

# 2) 到了：把原始 MPIDR 和心跳一起打出来
old = """				snprintf(line, sizeof(line), "psci: cpu %d (MPIDR 0x%x) came to the kernel's entry at %s, stage %llu, and did not get past it "
				    "(this entry does start a core)\\n",
				    cpu, phys_id, els[arrived_el], (unsigned long long)psci_smp_arrived[2]);"""
new = """				snprintf(line, sizeof(line), "psci: cpu %d (MPIDR 0x%x) came to the kernel's entry at %s, stage %llu, and did not get past it "
				    "(this entry does start a core; it read 0x%llx there and its counter is %llu)\\n",
				    cpu, phys_id, els[arrived_el], (unsigned long long)psci_smp_arrived[2],
				    (unsigned long long)arrived_mpidr, (unsigned long long)psci_smp_arrived[3]);"""
assert old in src, "到达报告不匹配"
src = src.replace(old, new, 1)

# 3) 没到：也把四个字原样打出来（可能是别的核写的，也可能全零）
old = """			snprintf(line, sizeof(line), "psci: cpu %d (MPIDR 0x%x) was started %d seconds ago and has not joined: %s\\n",
			    cpu, phys_id, PSCI_SMP_START_SECONDS, where);"""
new = """			snprintf(line, sizeof(line), "psci: cpu %d (MPIDR 0x%x) was started %d seconds ago and has not joined: %s "
			    "(the entry holds 0x%llx 0x%llx %llu %llu)\\n",
			    cpu, phys_id, PSCI_SMP_START_SECONDS, where,
			    (unsigned long long)psci_smp_arrived[0], (unsigned long long)psci_smp_arrived[1],
			    (unsigned long long)psci_smp_arrived[2], (unsigned long long)psci_smp_arrived[3]);"""
assert old in src, "未到达报告不匹配"
src = src.replace(old, new, 1)

# 4) CPU_ON 之前把信标清到 PoC（别让主核 cache 里的脏零在事后盖掉核写的值）
old = """	status = psci_call(PSCI_CPU_ON, phys_id, entry, 0);
"""
new = """	/* memory, not this processor's copy of it: a dirty line here would be written back over
	 * what the core puts there (FlushPoC on the way out only invalidates a clean line). */
	CleanPoC_DcacheRegion((vm_offset_t)psci_smp_arrived, sizeof(psci_smp_arrived));
	CleanPoC_DcacheRegion((vm_offset_t)&psci_smp_start_fault, sizeof(psci_smp_start_fault));
	status = psci_call(PSCI_CPU_ON, phys_id, entry, 0);
"""
assert old in src, "CPU_ON 调用处不匹配"
src = src.replace(old, new, 1)

io.open(PC, "w", encoding="utf-8").write(src)
print("psci_smp.c: 比较取低 24 位 + 原始值落日志 + CPU_ON 前清 PoC")
