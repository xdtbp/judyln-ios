#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
RedwoodGPU.cpp: 提交前的整表面 cache 清洗按"种子 + 时间窗"节流，窗口可由 boot-arg 调。

日志给的开销（4 大核那轮）：
    mi8gpu: cost: 3648 submissions: 3232050 us in the ring code,
                   13215244 us flushing 16928576 KB in 5315 calls
  即 5315 次 flush、16.9 GB、13.2 秒；每帧 1440 帧 → 9.2 ms/帧，占 40 ms 帧时的 23%，
  而且是单核串行做（submit 持锁）。每帧 11.7 MB ≈ 一整块 1125x2436 的 surface。

为什么每帧要洗一整块：现在的门控是
    if (seed == b->seed && !b->seen && began - b->pushed < again) continue;
其中 `!b->seen` 让"被程序映射过的 surface"**每个 submission 都整块洗一遍**，不看时间窗、
也不看 seed 有没有变。而 surface 的 seed 恰恰就是"有人锁过它、写过它"的信号
（eauserland/src/eagl.c 的做法），所以 seed 没变意味着这块的 CPU 内容没动过。

改动：
1. 去掉 `!b->seen` —— 映射过的 surface 也走"seed 没变 + 时间窗内"就跳过
2. 时间窗从写死 4 ms 改成 boot-arg `gpu_push_ms`（默认 20；`0` = 每次都洗，退回旧行为）
3. 统计次数：按 seed 变的、按时间窗到期的、被跳过的，各一个计数
4. 这行统计原来用 IOLog —— 这个移植里 IOLog 根本没进日志（`RedwoodGPU:` /
   `GenericARMPE:` 全 0 条），改成 printf，让它在 klog 里看得见
"""
import io

P = "/root/dipper-xnu/work/hackios/xnu-src/xnu-8796.121.2/iokit/Kernel/RedwoodGPU.cpp"
src = io.open(P, encoding="utf-8").read()

# ---- 1. 时间窗变成可调 ----
old = "#define GPU_PUSH_AGAIN_MS       4               /* a surface is pushed out of the cache again for a submission this long after the last */\n"
new = ("#define GPU_PUSH_AGAIN_MS       20              /* a surface is pushed out of the cache again for a submission this long after the last */\n"
       "static uint32_t gGPUPushMS = GPU_PUSH_AGAIN_MS;        /* boot-arg gpu_push_ms=N; 0: push it every time */\n")
assert old in src, "GPU_PUSH_AGAIN_MS 定义不匹配"
src = src.replace(old, new, 1)

# ---- 2. 统计字段 ----
old = """	uint32_t made, given_again;             /* buffers of their own made for programs, and of those kept ones given again */
	uint64_t making;                        /* ... and the time it took to make the others */
} gGPUStat;"""
new = """	uint32_t made, given_again;             /* buffers of their own made for programs, and of those kept ones given again */
	uint64_t making;                        /* ... and the time it took to make the others */
	uint32_t pushes_seed, pushes_again, pushes_skipped;     /* a surface pushed out because its seed changed, because the window ran out, and neither */
} gGPUStat;"""
assert old in src, "gGPUStat 不匹配"
src = src.replace(old, new, 1)

# ---- 3. 解析 boot-arg ----
old = """	gGPUCached = PE_parse_boot_argn("gpu_cached", &cached, sizeof(cached)) && cached != 0;"""
new = """	uint32_t push = 0;

	gGPUCached = PE_parse_boot_argn("gpu_cached", &cached, sizeof(cached)) && cached != 0;
	if (PE_parse_boot_argn("gpu_push_ms", &push, sizeof(push))) {
		gGPUPushMS = push;
	}
	printf("RedwoodGPU: a surface goes out of the cache again %u ms after the last time, or when its seed changes"
	    " (boot-arg gpu_push_ms)\\n", gGPUPushMS);"""
assert old in src, "RedwoodGPUStart 参数解析不匹配"
src = src.replace(old, new, 1)

# ---- 4. 门控：去掉 !b->seen，按 gGPUPushMS 计时，并计数 ----
old = """	nanoseconds_to_absolutetime(GPU_PUSH_AGAIN_MS * NSEC_PER_MSEC, &again);"""
new = """	nanoseconds_to_absolutetime((uint64_t)gGPUPushMS * NSEC_PER_MSEC, &again);"""
assert old in src, "again 计算不匹配"
src = src.replace(old, new, 1)

old = """			if (seed == b->seed && !b->seen && began - b->pushed < again) {
				continue;
			}
			b->seed = seed;
			b->pushed = began;"""
new = """			/*
			 * Mapped or not, a surface whose seed has not changed holds what it held: nothing
			 * this processor wrote is in its cache that the core would miss. (The window is the
			 * fallback for whoever writes one without saying so; gpu_push_ms sets it, 0 = never
			 * skip.) The display's own surface is written by the core, so it is skipped now
			 * instead of being pushed out whole on every submission -- 11.7 MB a frame, 9.2 ms.)
			 */
			if (seed == b->seed && began - b->pushed < again) {
				gGPUStat.pushes_skipped++;
				continue;
			}
			if (seed != b->seed) {
				gGPUStat.pushes_seed++;
			} else {
				gGPUStat.pushes_again++;
			}
			b->seed = seed;
			b->pushed = began;"""
assert old in src, "flush 门控不匹配"
src = src.replace(old, new, 1)

# ---- 5. 那行 5 秒统计：IOLog -> printf（IOLog 在本移植里不进日志），并带上 flush 计数 ----
old = """		IOLog("RedwoodGPU: %u submissions in %llu ms: %u command buffers and %u buffers named, %llu KB out of the cache "
		    "in %llu us a submission; the GPU worked %llu us on each of %u (%u under 0.1 ms, %u under 0.25, %u under 0.5, "
		    "%u under 1, %u under 2, %u under 4, %u longer; %llu ms in all); %u waits of %llu us, %u over before they "
		    "began; %u IOSurfaces taken as buffers in %llu us each; %u buffers, %llu MB\\n","""
new = """		printf("RedwoodGPU: %u submissions in %llu ms: %u command buffers and %u buffers named, %llu KB out of the cache "
		    "in %llu us a submission (%u because the seed changed, %u because the window ran out, %u skipped);"
		    " the GPU worked %llu us on each of %u (%u under 0.1 ms, %u under 0.25, %u under 0.5, "
		    "%u under 1, %u under 2, %u under 4, %u longer; %llu ms in all); %u waits of %llu us, %u over before they "
		    "began; %u IOSurfaces taken as buffers in %llu us each; %u buffers, %llu MB\\n","""
assert old in src, "5 秒统计行不匹配"
src = src.replace(old, new, 1)

old = """		    (gGPUStat.flushed >> 10) / gGPUStat.submissions, flushing / NSEC_PER_USEC / gGPUStat.submissions,"""
new = """		    (gGPUStat.flushed >> 10) / gGPUStat.submissions, flushing / NSEC_PER_USEC / gGPUStat.submissions,
		    gGPUStat.pushes_seed, gGPUStat.pushes_again, gGPUStat.pushes_skipped,"""
assert old in src, "5 秒统计参数不匹配"
src = src.replace(old, new, 1)

io.open(P, "w", encoding="utf-8").write(src)
print("RedwoodGPU.cpp patched")
