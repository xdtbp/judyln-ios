#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""给 3D 核的地址空间底部放一窗零页。

真机（resume 版）拿到的第一手数据：结束停顿之后，故障地址不是 0x3400，而是一路走
    0 -> 0x380 -> 0x400 -> ...（FSYNR0 0x2）
步长 0x80 —— 那是 a6xx 描述符的大小。也就是说核在按 128 字节的步长读一串**基址为 0**
的描述符（顶点/纹理的 BO 地址是 0），每读一个就 fault 一次；我们终止一笔它就再走一个，
最后停在 0x3400（第 104 个描述符），命令环也就停在那儿。

所以：把 0..0x10000 这一窗映射到一页零（**只读**：读返回 0，写仍然 fault，免得它往
哪个寄存器里乱写）。描述符是零 = 空描述符，那几笔绘制什么也不画，但核心不会卡住。
boot-arg mi8gpu_zerowin=0 可以关掉。

注：这不是根因修复。根因是某个 BO 的 IOVA 是 0（Mesa 拿不到地址就按 0 写进描述符），
零窗只是让"地址是 0"这件事不再致命，先让画面出来，再回头找那个 BO。
"""
import io

P = "/root/dipper-xnu/work/hackios/xnu-src/xnu-8796.121.2/bsd/dev/mi8_adreno.c"
src = io.open(P, encoding="utf-8").read()

old = """#define KEEP_PTE_READ_ONLY      (1ull << 7)
"""
new = """#define KEEP_PTE_READ_ONLY      (1ull << 7)
#define G3D_ZERO_PAGES          16u             /* 64 KB of zeros at 0, see gpu_keep_begin() */
"""
assert old in src, "KEEP_PTE_READ_ONLY 定义处不匹配"
src = src.replace(old, new, 1)

anchor = """	keep_free[0].start = KEEP_VA_START;
	keep_free[0].size = KEEP_VA_SIZE;
	keep_free_count = 1;
"""
assert anchor in src, "keep_free 初始化不匹配"

add = anchor + """	/*
	 * A window of zeros at the bottom of the 3D core's address space. The core, once its stalled
	 * translations are ended (mi8_gpu_serve_fault), is seen walking down a list of 128-byte
	 * descriptors whose base is zero -- 0, 0x380, 0x400, ... up to 0x3400, where the ring stops.
	 * A descriptor at a base of zero is a descriptor of zeros: give the core zeros to read and
	 * those draws draw nothing instead of stopping it for good. Read-only, so that a write to a
	 * stray low address still faults rather than landing somewhere.
	 */
	{
		uint32_t on = 1;

		PE_parse_boot_argn("mi8gpu_zerowin", &on, sizeof(on));
		if (on && g3d_tables != 0) {
			vm_offset_t page = 0;

			if (kmem_alloc(kernel_map, &page, PAGE_SIZE, KMA_KOBJECT | KMA_ZERO | KMA_DATA,
			    VM_KERN_MEMORY_IOKIT) == KERN_SUCCESS) {
				uint64_t phys = kvtophys(page);
				unsigned mapped = 0;

				bzero((void *)page, PAGE_SIZE);
				to_memory(page, PAGE_SIZE);
				for (unsigned i = 0; i < G3D_ZERO_PAGES; i++) {
					if (keep_map((uint64_t)i * PAGE_SIZE, phys, KEEP_PTE_READ_ONLY)) {
						mapped++;
					}
				}
				keep_tlb();
				printf("mi8gpu: %u pages of zeros at 0..%#x in the 3D core's space (%#llx): a stray low address reads as "
				    "nothing instead of stopping the core\\n", mapped, G3D_ZERO_PAGES * 0x1000, phys);
			}
		} else if (!on) {
			printf("mi8gpu: mi8gpu_zerowin=0: the bottom of the 3D core's space is left unmapped\\n");
		}
	}
"""
src = src.replace(anchor, add, 1)

io.open(P, "w", encoding="utf-8").write(src)
print("mi8_adreno.c: 0..0x10000 映射一窗只读零页（mi8gpu_zerowin=0 可关）")
