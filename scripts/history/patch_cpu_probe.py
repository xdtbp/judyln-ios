#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
回到 polaris 的纯净做法（smc + 专属入口），并加一个"只报到不往下走"的安全入口。

上一轮真机（kernel ebe1c0 = polaris 版）：
    psci: the firmware is called with smc (as /chosen says); a core is started at 0xa545d000
    psci: cpu 1 (MPIDR 0x101): CPU_ON by HVC at 0xa545d000 (physical)
    ← 日志到这里就断了（klog.txt 第 231 行之后是上一轮的残留），整机停住

两个信息：
1. 我的 ways 逻辑把 DT 的 smc 覆盖成了 HVC（cpu 1 的 way=0 → "HVC"），等于没按 polaris 做。
2. 但新入口 0xa545d000 这次**确实被执行了**——之前传 LowResetVectorBase 时核毫无反应，
   这次一次 CPU_ON 就把整机带走，说明核到了我们的代码里、然后出了致命的事。

所以这次：
A. 去掉 ways 覆盖，老老实实用 DT 说的 smc（= polaris），入口 = mi8_secondary_entry。
B. 新增 `smp_stop=1`：改成调用 mi8_secondary_probe —— 只把 MPIDR/CurrentEL/阶段写进信标，
   然后 WFI 死等。核不会进内核，系统照常开机，而启动核超时后会把"核到了哪个 EL"写进日志。
   这样先用一趟把 EL 问清楚，手机也不会被拖死。
"""

import io

XNU = "/root/dipper-xnu/work/hackios/xnu-src/xnu-8796.121.2"
PSCI = XNU + "/osfmk/arm64/psci_smp.c"
START = XNU + "/osfmk/arm64/start.s"

# ---------------------------------------------------------------- psci_smp.c
src = io.open(PSCI, encoding="utf-8").read()

old = """	os_atomic_store(&psci_smp_cpu_stage[cpu], PSCI_SMP_CPU_ASKED, release);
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
	const char *way_name;"""
new = """	os_atomic_store(&psci_smp_cpu_stage[cpu], PSCI_SMP_CPU_ASKED, release);
	/* (there is one way to ask: the one /chosen names -- smc on this phone, as in polaris) */
	static int way_that_worked = 1;
	int way = 0;
	uint64_t entry_to_use = entry;
	const char *way_name __unused = "the firmware";"""
assert old in src, "ways 头部不匹配"
src = src.replace(old, new, 1)

# 去掉后面那段覆盖通道、算 entry_to_use 的块
start = src.find('\t{\n\t\tstatic int pinned = -1;\n\t\tchar line[192];')
end = src.find('\tstatus = psci_call(PSCI_CPU_ON, phys_id, entry_to_use, 0);', start)
assert start > 0 and end > start, "ways 主体定位失败"
body = """	{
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
	{
		int saved_hvc = psci_smp_hvc;

		status = psci_call(PSCI_CPU_ON, phys_id, entry_to_use, 0);
		psci_smp_hvc = saved_hvc;
	}
"""
# 保留原调用行之前的收尾，替换 [start, end) 这段
src = src[:start] + body + src[end + len('\tstatus = psci_call(PSCI_CPU_ON, phys_id, entry_to_use, 0);\n'):]
assert "psci_call(PSCI_CPU_ON, phys_id, entry_to_use, 0);" in src, "调用行丢了"

# smp_stop：换成"只报到"的入口
old = """	uint64_t entry = ml_static_vtop((vm_offset_t)&mi8_secondary_entry);"""
new = """	uint64_t entry = ml_static_vtop((vm_offset_t)&mi8_secondary_entry);
	{
		uint32_t stop = 0;

		/* smp_stop=1: the core is only to say which EL it arrived at, then wait (start.s) */
		if (PE_parse_boot_argn("smp_stop", &stop, sizeof(stop)) && stop) {
			entry = ml_static_vtop((vm_offset_t)&mi8_secondary_probe);
		}
	}"""
assert old in src, "entry 行不匹配"
src = src.replace(old, new, 1)

old = """extern void mi8_secondary_entry(void);   /* osfmk/arm64/start.s: the EL setup a started core needs */"""
new = """extern void mi8_secondary_entry(void);   /* osfmk/arm64/start.s: the EL setup a started core needs */
extern void mi8_secondary_probe(void);   /* ... and the one that only says which EL it arrived at */"""
assert old in src, "extern 块不匹配"
src = src.replace(old, new, 1)
io.open(PSCI, "w", encoding="utf-8").write(src)

# ---------------------------------------------------------------- start.s：加 probe 入口
src = io.open(START, encoding="utf-8").read()
anchor = """Lmi8_secondary_el1:
	msr		SPSel, #1
	b		EXT(LowResetVectorBase)
"""
assert anchor in src, "入口尾部不匹配"
probe = anchor + """
/*
 * smp_stop=1: the same start, but the core stops here. It says which core it is and at which EL
 * it arrived, then waits -- nothing of the kernel's runs, so a run in which the core would
 * otherwise take the machine down still says what the firmware does with EL.
 */
	.align 2
	.globl EXT(mi8_secondary_probe)
LEXT(mi8_secondary_probe)
	msr		DAIFSet, #0xf
	adrp	x2, EXT(psci_smp_arrived)@page
	add		x2, x2, EXT(psci_smp_arrived)@pageoff
	mrs		x3, MPIDR_EL1
	str		x3, [x2]
	mrs		x3, CurrentEL
	str		x3, [x2, #8]
	mov		x3, #9
	str		x3, [x2, #16]
	dsb		sy
1:
	wfi
	b		1b
"""
src = src.replace(anchor, probe, 1)
io.open(START, "w", encoding="utf-8").write(src)
print("patched: smc as /chosen says, plus a probe entry for smp_stop=1")
