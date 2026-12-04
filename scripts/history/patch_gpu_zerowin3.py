#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""零窗只有第 0 页真的映射上了——自检抓到了。

真机自检：`read back: 0 -> 0, 0x1940 -> 0xdeadbeef, 0x3400 -> 0xdeadbeef`
说明 keep_map 32 次都返回真，但只有 va 0 那一页有 PTE。差别在分配方式：
上一版（16 个 IOVA 共用一页）是**一次** kmem_alloc —— 那些映射是有效的；
这一版每页一次 kmem_alloc —— 除了第一页，`kvtophys(page)` 拿不到物理地址，
PTE 就被写成 0（keep_map 对 pa==0 的处理是"清掉这一项"，但还是返回真）。

改成**一次** `kmem_alloc_contig` 拿 128 KB（这正是 g3d_regions 用的那条路，
它们的 kvtophys 一直是好的），再每 4 KB 映射一个 IOVA。并把前两页的物理地址打进日志。
"""
import io

P = "/root/dipper-xnu/work/hackios/xnu-src/xnu-8796.121.2/bsd/dev/mi8_adreno.c"
src = io.open(P, encoding="utf-8").read()

old = """		if (on && g3d_tables != 0) {
			unsigned mapped = 0;

			for (unsigned i = 0; i < G3D_ZERO_PAGES; i++) {
				vm_offset_t page = 0;

				if (kmem_alloc(kernel_map, &page, PAGE_SIZE, KMA_KOBJECT | KMA_ZERO | KMA_DATA,
				    VM_KERN_MEMORY_IOKIT) != KERN_SUCCESS) {
					break;
				}
				bzero((void *)page, PAGE_SIZE);
				to_memory(page, PAGE_SIZE);
				/* writable: what the core does to these addresses is a write (FSYNR0 bit 0 set),
				 * and a read-only page turns that into a permission fault, which stops it just the same */
				if (keep_map((uint64_t)i * PAGE_SIZE, kvtophys(page), 0)) {
					keep_zero_pages[i] = page;
					mapped++;
				}
			}
			keep_tlb();
			printf("mi8gpu: %u pages of scratch at 0..%#x in the 3D core's space: a stray low address lands here instead of "
			    "stopping the core (read back: 0 -> %#x, 0x1940 -> %#x, 0x3400 -> %#x)\\n", mapped, mapped * 0x1000,
			    keep_peek(0), keep_peek(0x1940), keep_peek(0x3400));
		} else if (!on) {"""
new = """		if (on && g3d_tables != 0) {
			unsigned mapped = 0;
			vm_offset_t scratch = 0;

			/*
			 * One allocation for the lot, the way g3d_regions does it: a page at a time,
			 * kvtophys() came back 0 for all but the first, and a PTE of 0 is an address
			 * that is not mapped -- which the read-back caught (0x1940 -> 0xdeadbeef).
			 */
			if (kmem_alloc_contig(kernel_map, &scratch, (vm_size_t)G3D_ZERO_PAGES * PAGE_SIZE, PAGE_MASK, 0, 0,
			    KMA_KOBJECT | KMA_ZERO | KMA_DATA, VM_KERN_MEMORY_IOKIT) == KERN_SUCCESS) {
				bzero((void *)scratch, (size_t)G3D_ZERO_PAGES * PAGE_SIZE);
				to_memory(scratch, (vm_size_t)G3D_ZERO_PAGES * PAGE_SIZE);
				for (unsigned i = 0; i < G3D_ZERO_PAGES; i++) {
					/* writable: what the core does to these addresses is a write (FSYNR0 bit 0 set) */
					if (keep_map((uint64_t)i * PAGE_SIZE, kvtophys(scratch + (vm_offset_t)i * PAGE_SIZE), 0)) {
						mapped++;
					}
				}
				keep_zero_pages[0] = scratch;
			}
			keep_tlb();
			printf("mi8gpu: %u pages of scratch at 0..%#x in the 3D core's space (%#llx + %#llx): a stray low address lands "
			    "here instead of stopping the core (read back: 0 -> %#x, 0x1940 -> %#x, 0x3400 -> %#x)\\n", mapped,
			    mapped * 0x1000, scratch ? kvtophys(scratch) : 0, scratch ? kvtophys(scratch + PAGE_SIZE) : 0,
			    keep_peek(0), keep_peek(0x1940), keep_peek(0x3400));
		} else if (!on) {"""
assert old in src, "零窗块不匹配"
src = src.replace(old, new, 1)

io.open(P, "w", encoding="utf-8").write(src)
print("mi8_adreno.c: 零窗改成一次 kmem_alloc_contig（32 页各自映射）+ 物理地址自检")
