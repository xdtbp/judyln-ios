#!/usr/bin/env python3
# 给 mi8_gpu_report 的最后一行加 FAR（fault 地址），避免被 IB dump 淹没。
import re, io

path = "/root/dipper-xnu/work/hackios/xnu-src/xnu-8796.121.2/bsd/dev/mi8_adreno.c"
s = open(path, encoding="utf-8").read()

old = '''	printf("mi8gpu: gpu: %s: submission %u is the last, the core has done %u; ring: read up to %u, written up to %u; RBBM_STATUS %#x INT_0 %#x; "
	    "CB1 FSR %#x FSYNR0 %#x\\n", why, keep_fence, *(volatile uint32_t *)(g3d_regions[2].memory + KEEP_FENCE_AT), rd(gpu3d + 4 * 0x0806),
	    keep_ring_at, rd(gpu3d + 4 * 0x0210), rd(gpu3d + 4 * 0x0201), rd(smmu_cb(G3D_CTX) + CB_FSR), rd(smmu_cb(G3D_CTX) + CB_FSYNR0));'''

new = '''	printf("mi8gpu: gpu: %s: submission %u is the last, the core has done %u; ring: read up to %u, written up to %u; RBBM_STATUS %#x INT_0 %#x; "
	    "CB1 FSR %#x FSYNR0 %#x FAR %#x%08x\\n", why, keep_fence, *(volatile uint32_t *)(g3d_regions[2].memory + KEEP_FENCE_AT), rd(gpu3d + 4 * 0x0806),
	    keep_ring_at, rd(gpu3d + 4 * 0x0210), rd(gpu3d + 4 * 0x0201), rd(smmu_cb(G3D_CTX) + CB_FSR), rd(smmu_cb(G3D_CTX) + CB_FSYNR0),
	    rd(smmu_cb(G3D_CTX) + CB_FAR_LO + 4), rd(smmu_cb(G3D_CTX) + CB_FAR_LO));'''

if old not in s:
    print("ERROR: old string not found")
    raise SystemExit(1)

s = s.replace(old, new)
open(path, "w", encoding="utf-8").write(s)
print("patched: FAR added to mi8_gpu_report")
