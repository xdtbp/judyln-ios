#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""零窗改成可写、并放大到 128 KB。

上一版（只读 0..0x10000）拿到的数据：0/0x380/0x400 那串**读**故障消失了（13 条，全是残留记录），
但故障换成了 0x3400 / 0x1940 / 0x3000，syndrome 0x80000402 **FSYNR0 0x3** —— 比之前的 0x2 多一位，
那是"写"（FSYNR0 的最低位是 WnR）。也就是核在这些低地址上做的是**写**，而我们把那一窗映射成了只读，
于是 permission fault。

所以：一窗页，每页各自一页零（不共用，写进去互不干扰），**可写**。
核往 0x3400 写的东西落进我们的垃圾桶页，不再停它。
"""
import io

P = "/root/dipper-xnu/work/hackios/xnu-src/xnu-8796.121.2/bsd/dev/mi8_adreno.c"
src = io.open(P, encoding="utf-8").read()

old = "#define G3D_ZERO_PAGES          16u             /* 64 KB of zeros at 0, see gpu_keep_begin() */\n"
new = "#define G3D_ZERO_PAGES          32u             /* 128 KB of scratch at 0, see gpu_keep_begin() */\n"
assert old in src, "G3D_ZERO_PAGES 定义不匹配"
src = src.replace(old, new, 1)

old = """	{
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
new = """	{
		uint32_t on = 1;

		PE_parse_boot_argn("mi8gpu_zerowin", &on, sizeof(on));
		if (on && g3d_tables != 0) {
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
			    "stopping the core\\n", mapped, mapped * 0x1000);
		} else if (!on) {
			printf("mi8gpu: mi8gpu_zerowin=0: the bottom of the 3D core's space is left unmapped\\n");
		}
	}
"""
assert old in src, "零窗块不匹配"
src = src.replace(old, new, 1)

# 页的登记表
old = "#define G3D_ZERO_PAGES          32u             /* 128 KB of scratch at 0, see gpu_keep_begin() */\n"
new = old + "static vm_offset_t keep_zero_pages[G3D_ZERO_PAGES];\n"
src = src.replace(old, new, 1)

io.open(P, "w", encoding="utf-8").write(src)
print("mi8_adreno.c: 零窗改可写、32 页（每页独立），boot-arg mi8gpu_zerowin=0 仍可关")
