#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
mi8_adreno.c: 零窗口（低地址 scratch）按 4KB 映射，而不是按 CPU 的 16KB 页。

自检行实锤（真机 klog）：
    mi8gpu: 32 pages of scratch at 0..0x20000 in the 3D core's space
            (0xab74c000 + 0xab750000): ... (read back: 0 -> 0, 0x1940 -> 0xdeadbeef,
            0x3400 -> 0xdeadbeef)
  - 两个物理地址 0xab74c000 / 0xab750000 相差 0x4000 = 16384 = PAGE_SIZE：CPU 是 16KB 页
  - keep_map() 的表走 9 位一段、叶子用 va>>12（4KB），所以循环用 i*PAGE_SIZE 只映射了
    0 / 0x4000 / 0x8000 … 每第 4 个 4KB 页，0x1000/0x2000/0x3000 都是空的
  - keep_peek(0x1940)=0xdeadbeef、0x3400=0xdeadbeef 就是证据
  - 而 3D 核的故障地址 0x1940/0x3400/0x3000/0x9980 正好落在这些 4KB 空洞里 → 每次写都被
    SMMU 停住、被 CB_RESUME 终止 → 那几笔绘制的内容丢失（渲染错误）
"""
import io

P = "/root/dipper-xnu/work/hackios/xnu-src/xnu-8796.121.2/bsd/dev/mi8_adreno.c"
src = io.open(P, encoding="utf-8").read()

old = """			if (kmem_alloc_contig(kernel_map, &scratch, (vm_size_t)G3D_ZERO_PAGES * PAGE_SIZE, PAGE_MASK, 0, 0,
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
			}"""
new = """			if (kmem_alloc_contig(kernel_map, &scratch, (vm_size_t)G3D_ZERO_PAGES * 0x1000, PAGE_MASK, 0, 0,
			    KMA_KOBJECT | KMA_ZERO | KMA_DATA, VM_KERN_MEMORY_IOKIT) == KERN_SUCCESS) {
				bzero((void *)scratch, (size_t)G3D_ZERO_PAGES * 0x1000);
				to_memory(scratch, (vm_size_t)G3D_ZERO_PAGES * 0x1000);
				/*
				 * The 3D core's SMMU pages are 4 KB -- keep_map() walks 9 bits at a time and
				 * its leaf is va>>12 -- while PAGE_SIZE here is the processor's 16 KB. Striding
				 * by PAGE_SIZE mapped only every fourth 4-KB page and left 0x1000, 0x2000,
				 * 0x3000 ... unmapped, which is exactly where the core faults (0x1940, 0x3400,
				 * 0x3000, 0x9980): those writes were stalled and terminated, so their picture
				 * was lost. Map every 4-KB page.
				 */
				for (vm_offset_t va = 0; va < (vm_offset_t)G3D_ZERO_PAGES * 0x1000; va += 0x1000) {
					/* writable: what the core does to these addresses is a write (FSYNR0 bit 0 set) */
					if (keep_map(va, kvtophys(scratch + va), 0)) {
						mapped++;
					}
				}
				keep_zero_pages[0] = scratch;
			}"""
assert old in src, "零窗口映射段不匹配"
src = src.replace(old, new, 1)

io.open(P, "w", encoding="utf-8").write(src)
print("mi8_adreno.c patched: zero-window now maps at 4 KB")
