#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
两个改动（都对照 redwood_adreno.c 的参考实现）：

1) 撤销 IOVA-0 零页 workaround。
   真机证据：加上它之前 fault 地址是 0，加上之后变成 0x3400 —— CP 读到一页全零，
   把 0x00000000 当成包继续取指，一路走到 0x3400 才 fault。它把一次干净的失败
   变成一次"游走后失败"，还可能让 CP 执行垃圾包。撤掉。

2) mi8_gpu_recover() 从 return false 补成真恢复。
   参考：redwood_adreno.c 的 redwood_gpu_recover()（3766 起，注释里写明依据
   Linux a6xx_recover "Halt SQE first" 与 msm_gpu.c recover_worker
   "advance the fence by one more to clear the faulting submit"）。
   这里换成 A630 的寄存器字：RBBM_SW_RESET_CMD=0x43、RBBM_INT_CLEAR_CMD=0x37
   （redwood 用 GPU_WORD(0x0043)/(0x0037)，同样的字）。
   只重跑 step 20（gpu_cp_start），不碰 step 19 的 SECVID set-once 寄存器。
"""

import io

PATH = "/root/dipper-xnu/work/hackios/xnu-src/xnu-8796.121.2/bsd/dev/mi8_adreno.c"
src = io.open(PATH, encoding="utf-8").read()

# ---------------------------------------------------------------- 1) 撤销零页
old_map = """bool
mi8_gpu_map(uint64_t address, uint64_t phys, bool read_only)
{
	static int zero_mapped;

	/*
	 * 一条命令里的地址字段是 0（一个从没被赋过地址的 buffer，或者客户端把它清掉了）时，
	 * 核心会向 SMMU 要 IOVA 0，translation fault，然后永远停在 ring 上（看到的是
	 * "the core has done 7 of N"、FAR 0）。这里一次性给 IOVA 0 一个零页：
	 * 那次读就无害了，核心继续往下跑。
	 */
	if (!zero_mapped) {
		vm_offset_t dummy = 0;

		zero_mapped = 1;
		if (kmem_alloc(kernel_map, &dummy, PAGE_SIZE,
		    KMA_KOBJECT | KMA_ZERO | KMA_DATA, VM_KERN_MEMORY_IOKIT) == KERN_SUCCESS) {
			if (keep_map(0, kvtophys(dummy), 0)) {
				printf("mi8gpu: IOVA 0 is a page of zeros now: a stray read of address 0 no longer faults\\n");
			}
		}
	}
	return keep_map(address, phys, read_only ? KEEP_PTE_READ_ONLY : 0);
}
"""

new_map = """bool
mi8_gpu_map(uint64_t address, uint64_t phys, bool read_only)
{
	/*
	 * 试过给 IOVA 0 一个零页来兜住"命令里地址字段是 0"的读：撤掉了。真机上
	 * fault 地址从 0 变成了 0x3400 —— 核心把全零那页当成包流继续取指，走到
	 * 下一页才 fault。一次干净的失败比一次游走后的失败好定位，也不用担心它
	 * 顺着零页执行垃圾包。真正的兜底是 mi8_gpu_recover()：fault 之后重置重来。
	 */
	return keep_map(address, phys, read_only ? KEEP_PTE_READ_ONLY : 0);
}
"""

assert old_map in src, "mi8_gpu_map 零页块不匹配"
src = src.replace(old_map, new_map, 1)

# ---------------------------------------------------------------- 2) keep_stalled 提到文件作用域
old_stall = """static uint32_t
mi8_gpu_submit_inner(const uint64_t *addresses, const uint32_t *words, uint32_t count)
{
	static bool stalled;
	uint32_t wanted = 16 + 4 * count, room = 0;"""
new_stall = """static uint32_t
mi8_gpu_submit_inner(const uint64_t *addresses, const uint32_t *words, uint32_t count)
{
	uint32_t wanted = 16 + 4 * count, room = 0;"""
assert old_stall in src, "submit_inner 头不匹配"
src = src.replace(old_stall, new_stall, 1)

old_fwd = "static uint32_t mi8_gpu_submit_inner(const uint64_t *addresses, const uint32_t *words, uint32_t count);\nvoid mi8_gpu_report(const char *why);\n"
new_fwd = ("static uint32_t mi8_gpu_submit_inner(const uint64_t *addresses, const uint32_t *words, uint32_t count);\n"
           "void mi8_gpu_report(const char *why);\n"
           "static bool keep_stalled;       /* the ring is full and the core stopped reading it */\n")
assert old_fwd in src, "前向声明块不匹配"
src = src.replace(old_fwd, new_fwd, 1)

src = src.replace("\t\tif (stalled) {", "\t\tif (keep_stalled) {", 1)
src = src.replace("\t\t\tstalled = true;", "\t\t\tkeep_stalled = true;", 1)
src = src.replace("\tstalled = false;\n", "\tkeep_stalled = false;\n", 1)

# ---------------------------------------------------------------- 3) mi8_gpu_recover
old_rec = """bool
mi8_gpu_recover(void)
{
	return false;
}
"""

new_rec = """/*
 * Boot-arg gpu_recover=1 (default on; gpu_recover=0 to leave it out): a submission the core
 * never finishes does not cost the rest of the run. The 3D core's own half is reset and
 * started again, and what was outstanding is given up as done.
 *
 * This is redwood_adreno.c's redwood_gpu_recover() with this phone's registers -- that one is
 * the reference implementation and its comments say what each step is for: a6xx_recover
 * "Halt SQE first" (CP_SQE_CNTL = 3), then RBBM_SW_RESET_CMD 1 -> 0 for the GX half, then
 * the ring's two positions are made equal to what the core says (a position left over from
 * before would have it fetch words it has run already), and step 20 is run again.
 *
 * Everything the core had been given is then called done: the word by which it says how far
 * it has got is set to the last submission's number, so that every wait outstanding ends.
 * msm_gpu.c's recover_worker says the same: "advance the fence by one more to clear the
 * faulting submit".
 *
 * Only step 20 (gpu_cp_start) is run again, not step 19: gpu_init() writes the SECVID
 * registers when it finds them unset, and the device tree says qcom,gpu-quirk-secvid-set-once
 * -- a second write of those resets the phone (EXP-0110 -> EXP-0111, U-060).
 */
static uint32_t keep_recoveries;

bool
mi8_gpu_recover(void)
{
	static int recover_on = -1;
	uint32_t rptr;

	if (recover_on < 0) {
		uint32_t v = 1;

		PE_parse_boot_argn("gpu_recover", &v, sizeof(v));
		recover_on = v != 0;
	}
	if (!gpu_kept || !recover_on) {
		return false;
	}
	if (keep_recoveries >= 3) {
		printf("mi8gpu: the 3D core has been recovered %u times in this run already: no more\\n", keep_recoveries);
		return false;
	}
	keep_recoveries++;

	/* Halt the SQE first, then hold the 3D core's own half (GX) in reset for a while. */
	gpu_put(0x0808, 3, "REG_A6XX_CP_SQE_CNTL (halt, for the recovery)");
	__asm__ volatile ("dsb sy" ::: "memory");
	sleep_us(100);
	wr(gpu3d + 4 * 0x43, 1);                /* RBBM_SW_RESET_CMD */
	rd(gpu3d + 4 * 0x43);                   /* (Linux reads it back and waits, to be sure of the order) */
	sleep_us(101);
	wr(gpu3d + 4 * 0x43, 0);
	rd(gpu3d + 4 * 0x43);
	sleep_us(1);

	/*
	 * Where the ring stands is the core's word for it: the two positions are made equal,
	 * whatever it says, so that there is nothing to fetch until something is submitted.
	 */
	rptr = rd(gpu3d + 4 * 0x0806) % KEEP_RING_WORDS;
	keep_ring_at = keep_ring_sent = rptr;
	wr(gpu3d + 4 * 0x0807, rptr);
	wr(gpu3d + 4 * 0x37, rd(gpu3d + 4 * 0x0201));    /* RBBM_INT_CLEAR_CMD: what is reported next is this core's */
	printf("mi8gpu: the 3D core's half has been reset: RBBM_STATUS %#x, INT_0 %#x, ring at %u, SECVID %#x\\n",
	    rd(gpu3d + 4 * 0x0210), rd(gpu3d + 4 * 0x0201), rptr, rd(gpu3d + 4 * 0xf400));

	cp_ok = false;
	gpu_cp_start();                         /* step 20 again: SQE base, ring, CP_ME_INIT */
	if (!cp_ok) {
		printf("mi8gpu: THE 3D CORE DOES NOT TAKE COMMANDS AGAIN after the reset: it is given up for this run\\n");
		return false;
	}

	/*
	 * Everything the core had been given is given up: the word by which it says how far it
	 * has got is set to the last submission's number, so that every wait outstanding ends,
	 * and the submission that hung is never waited for again.
	 */
	*(volatile uint32_t *)(g3d_regions[2].memory + KEEP_FENCE_AT) = keep_fence;
	to_memory(g3d_regions[2].memory, 4096);
	keep_stalled = false;
	keep_unmap_busy = 0;
	printf("mi8gpu: THE 3D CORE IS RECOVERED (%u time%s in this run); submissions up to %u are given up as done\\n",
	    keep_recoveries, keep_recoveries == 1 ? "" : "s", keep_fence);
	return true;
}
"""

assert old_rec in src, "mi8_gpu_recover 空实现不匹配"
src = src.replace(old_rec, new_rec, 1)

io.open(PATH, "w", encoding="utf-8").write(src)
print("patched: zero page removed, mi8_gpu_recover implemented")
