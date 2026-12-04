#!/usr/bin/env python3
# 给 IOVA 0 映射一个零页，避免「命令引用地址 0」导致的 SMMU translation fault（FAR=0）。
path = "/root/dipper-xnu/work/hackios/xnu-src/xnu-8796.121.2/bsd/dev/mi8_adreno.c"
s = open(path, encoding="utf-8").read()

old = """bool
mi8_gpu_map(uint64_t address, uint64_t phys, bool read_only)
{
\treturn keep_map(address, phys, read_only ? KEEP_PTE_READ_ONLY : 0);
}"""

new = """bool
mi8_gpu_map(uint64_t address, uint64_t phys, bool read_only)
{
\tstatic int zero_mapped;

\t/*
\t * 一条命令里的地址字段是 0（一个从没被赋过地址的 buffer，或者客户端把它清掉了）时，
\t * 核心会向 SMMU 要 IOVA 0，translation fault，然后永远停在 ring 上（看到的是
\t * \"the core has done 7 of N\"、FAR 0）。这里一次性给 IOVA 0 一个零页：
\t * 那次读就无害了，核心继续往下跑。
\t */
\tif (!zero_mapped) {
\t\tvm_offset_t dummy = 0;

\t\tzero_mapped = 1;
\t\tif (kmem_alloc(kernel_map, &dummy, PAGE_SIZE,
\t\t    KMA_KOBJECT | KMA_ZERO | KMA_DATA, VM_KERN_MEMORY_IOKIT) == KERN_SUCCESS) {
\t\t\tif (keep_map(0, kvtophys(dummy), 0)) {
\t\t\t\tprintf("mi8gpu: IOVA 0 is a page of zeros now: a stray read of address 0 no longer faults\\n");
\t\t\t}
\t\t}
\t}
\treturn keep_map(address, phys, read_only ? KEEP_PTE_READ_ONLY : 0);
}"""

if old not in s:
    print("ERROR: mi8_gpu_map not found")
    raise SystemExit(1)

s = s.replace(old, new, 1)
open(path, "w", encoding="utf-8").write(s)
print("patched: IOVA 0 dummy page")
