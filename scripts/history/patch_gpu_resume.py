#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""把 SMMU 的"停顿"结束掉：这才是 CP 一直在等的原因。

SCTLR_ON 里有 bit2 = CFCFG：地址翻译失败时 SMMU **不返回错误、也不放弃**，它把那一笔
transaction 挂住，记下 FSR/FAR，等软件处理（写 CB_RESUME 结束它）。Linux 的 arm-smmu
在中断里做这件事；我们这套驱动从来没做过 —— 于是第一次 translation fault 之后，核心等
的那笔读永远不回来，命令环停摆、fence 停在 7、RBBM_STATUS 一直 busy。日志里所有症状
（core has done 7 / ring is full / FAR 0x3400 一直不变）都是这一个机制的表现。

这里每次提交前问一次 FSR：有就把 FAR/FSYNR 记下来、写 1 清掉，然后写 CB_RESUME=1
（terminate：这笔访问以失败告终），核心就能继续往下跑。CFCFG 模式下 FAR 是精确的，
所以这一次也能顺带拿到真正的坏地址。
"""
import io

P = "/root/dipper-xnu/work/hackios/xnu-src/xnu-8796.121.2/bsd/dev/mi8_adreno.c"
src = io.open(P, encoding="utf-8").read()

# ------------------------------------------------------------------ 寄存器
old = """#define CB_FAR_LO               0x60
"""
new = """#define CB_FAR_LO               0x60
#define CB_FAR_HI               0x64
"""
assert old in src, "CB_FAR_LO 定义处不匹配"
src = src.replace(old, new, 1)

old = """#define CB_SCTLR                0x00
"""
new = """#define CB_SCTLR                0x00
#define CB_RESUME               0x08            /* 0: retry the stalled access, 1: end it (ARM SMMU-500) */
"""
assert old in src, "CB_SCTLR 定义处不匹配"
src = src.replace(old, new, 1)

# ------------------------------------------------------------------ 处理函数
anchor = """uint32_t
mi8_gpu_last(void)
{
	return keep_fence;
}
"""
assert anchor in src, "mi8_gpu_last 不匹配"

serve = """/*
 * One stalled translation, ended. Called before every submission: with CFCFG set in the 3D
 * context's SCTLR, a fault does not fail the access, it holds it until software writes
 * CB_RESUME -- and a core that is waiting for that read waits for ever. Nothing else in this
 * tree ever writes CB_RESUME, which is why the ring stops dead at the eighth submission.
 */
static uint32_t keep_faults;            /* stalled translations ended, see below */

static void
mi8_gpu_serve_fault(void)
{
	vm_offset_t cb = smmu_cb(G3D_CTX);
	uint32_t fsr = rd(cb + CB_FSR);

	if (fsr == 0) {
		return;
	}
	{
		static uint32_t said;

		if (said < 12) {
			said++;
			printf("mi8gpu: 3D context fault 0x%x at %#llx (FSYNR0 0x%x): the stalled access is ended so that the core goes on\\n",
			    fsr, (uint64_t)rd(cb + CB_FAR_LO) | ((uint64_t)rd(cb + CB_FAR_HI) << 32), rd(cb + CB_FSYNR0));
		} else if (said == 12) {
			said++;
			printf("mi8gpu: more 3D context faults: no longer said one by one\\n");
		}
	}
	wr(cb + CB_FSR, fsr);           /* write one to clear */
	wr(cb + CB_RESUME, 1);          /* terminate: the access fails, the core is not left waiting */
	keep_faults++;
}

uint32_t
mi8_gpu_last(void)
{
	return keep_fence;
}
"""
src = src.replace(anchor, serve, 1)

# ------------------------------------------------------------------ 每次提交前处理
old = """	uint32_t wanted = 16 + 4 * count, room = 0;
	uint64_t fence_iova = g3d_regions[2].address + KEEP_FENCE_AT;
"""
new = """	uint32_t wanted = 16 + 4 * count, room = 0;
	uint64_t fence_iova = g3d_regions[2].address + KEEP_FENCE_AT;

	/* a fault that is being held open stops the ring exactly like a full one */
	mi8_gpu_serve_fault();
"""
assert old in src, "submit 开头不匹配"
src = src.replace(old, new, 1)

# ------------------------------------------------------------------ 等待环时也处理，并把次数打出来
old = """		if (room < wanted) {
			keep_stalled = true;
			printf("mi8gpu: the ring is full and the core stopped reading it: RPTR %u, our WPTR %u, "
			    "RBBM_STATUS %#x; later submissions fail at once\\n",
			    rd(gpu3d + 4 * 0x0806), keep_ring_at, rd(gpu3d + 4 * 0x0210));
			mi8_gpu_report("the ring is full");
			return 0;
		}
"""
new = """		if (room < wanted) {
			/* one more look: a fault that was just ended may have let the core go on */
			mi8_gpu_serve_fault();
			for (int i = 0; i < 200; i++) {
				room = (rd(gpu3d + 4 * 0x0806) + KEEP_RING_WORDS - keep_ring_at - 1) % KEEP_RING_WORDS;
				if (room >= wanted) {
					break;
				}
				sleep_us(100);
			}
			if (room >= wanted) {
				keep_stalled = false;
			}
		}
		if (room < wanted) {
			keep_stalled = true;
			printf("mi8gpu: the ring is full and the core stopped reading it: RPTR %u, our WPTR %u, "
			    "RBBM_STATUS %#x, %u stalled translations ended; later submissions fail at once\\n",
			    rd(gpu3d + 4 * 0x0806), keep_ring_at, rd(gpu3d + 4 * 0x0210), keep_faults);
			mi8_gpu_report("the ring is full");
			return 0;
		}
"""
assert old in src, "环满分支不匹配"
src = src.replace(old, new, 1)

io.open(P, "w", encoding="utf-8").write(src)
print("mi8_adreno.c: 每次提交前清 SMMU 停顿（CB_FSR + CB_RESUME=terminate），环满时再试一次")
