#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
修 GPU 卡死链：不再依赖（已失效的）fence 字判断 GPU 是否还在用 buffer，
改成直接看控制器空闲位；同时把 ring 满时的 2 秒忙等改成 200ms + 一次报告。

改动三处：
  1) 新增 mi8_gpu_idle()  —— RBBM_STATUS 除 bit0 外为 0 即空闲
  2) mi8_gpu_unmap()      —— 先等空闲再解除映射；空闲但 fence 没动时报告一次
  3) mi8_gpu_submit_inner —— 20000×100us(2s) 忙等 -> 2000×100us(200ms)，
                             超时只报告一次，之后快速失败
"""

import io
import sys

PATH = "/root/dipper-xnu/work/hackios/xnu-src/xnu-8796.121.2/bsd/dev/mi8_adreno.c"

src = io.open(PATH, encoding="utf-8").read()
orig = src

# ---------------------------------------------------------------- 1) helper
old_done = """bool
mi8_gpu_done(uint32_t fence)
{
\tvolatile uint32_t *word = (volatile uint32_t *)(g3d_regions[2].memory + KEEP_FENCE_AT);

\tto_memory((vm_offset_t)word, 4);
\treturn (int32_t)(*word - fence) >= 0;
}
"""

new_done = old_done + """
/*
 * a6xx_idle：RBBM_STATUS 除 CP_AHB_BUSY_CX_MASTER(bit0) 之外应当为 0。
 * 真机上 fence 字从第 7 次提交起就不再更新（CP 的 EVENT_WRITE 没写进内存），
 * 所以"GPU 是否还在读这块 buffer"不能问 fence，只能问控制器本身。
 */
static bool
mi8_gpu_idle(uint32_t wait_ms)
{
\tfor (uint32_t i = 0; i < wait_ms * 10 + 1; i++) {
\t\tif ((rd(gpu3d + 4 * 0x0210) & ~0x1u) == 0) {
\t\t\treturn true;
\t\t}
\t\tsleep_us(100);
\t}
\treturn false;
}
"""

assert old_done in src, "mi8_gpu_done 原文不匹配"
src = src.replace(old_done, new_done, 1)

# ---------------------------------------------------------------- 2) unmap
old_unmap = """void
mi8_gpu_unmap(uint64_t address, uint64_t size)
{
\tif (!mi8_gpu_done(keep_fence)) {
\t\tkeep_unmap_busy++;                      /* U-063: taken away while the core still has work */
\t\tif (keep_unmap_busy <= 8) {
\t\t\tprintf("mi8gpu: unmap %#llx+%#llx while the core has done %u of %u\\n", address, size,
\t\t\t    *(volatile uint32_t *)(g3d_regions[2].memory + KEEP_FENCE_AT), keep_fence);
\t\t}
\t}
\tfor (uint64_t offset = 0; offset < size; offset += 0x1000) {
\t\tkeep_map(address + offset, 0, 0);
\t}
\tkeep_tlb();
}
"""

new_unmap = """void
mi8_gpu_unmap(uint64_t address, uint64_t size)
{
\tstatic bool fence_warned;

\t/*
\t * 解除映射之前必须确认核心真的不再读这块 buffer。原来问 fence 字，
\t * 但那个字在真机上从第 7 次提交起就停在 7 不动了（CP_EVENT_WRITE 的
\t * 完成写没有落到内存），于是 mi8_gpu_done() 永远返回假，代码照样把
\t * 还在用的页摘掉 —— 核心下一次读到它就是 translation fault，然后整个
\t * 命令环停摆。这里改成等控制器空闲；最多 50 ms，等不到也照旧放行，
\t * 但要留一条日志。
\t */
\tif (!mi8_gpu_idle(0)) {
\t\tif (!mi8_gpu_idle(50)) {
\t\t\tkeep_unmap_busy++;              /* U-063: taken away while the core still has work */
\t\t\tif (keep_unmap_busy <= 8) {
\t\t\t\tprintf("mi8gpu: unmap %#llx+%#llx while the core is still busy (RBBM_STATUS %#x); fence %u of %u\\n",
\t\t\t\t    address, size, rd(gpu3d + 4 * 0x0210),
\t\t\t\t    *(volatile uint32_t *)(g3d_regions[2].memory + KEEP_FENCE_AT), keep_fence);
\t\t\t}
\t\t} else if (!mi8_gpu_done(keep_fence) && !fence_warned) {
\t\t\tfence_warned = true;
\t\t\tprintf("mi8gpu: the core is idle, but the fence word still says %u while %u submissions were made: "
\t\t\t    "the completion write never reaches memory (that is why unmap used to race)\\n",
\t\t\t    *(volatile uint32_t *)(g3d_regions[2].memory + KEEP_FENCE_AT), keep_fence);
\t\t}
\t}
\tfor (uint64_t offset = 0; offset < size; offset += 0x1000) {
\t\tkeep_map(address + offset, 0, 0);
\t}
\tkeep_tlb();
}
"""

assert old_unmap in src, "mi8_gpu_unmap 原文不匹配"
src = src.replace(old_unmap, new_unmap, 1)

# ------------------------------------------------------- 2.5) 前向声明
old_fwd = """static uint32_t mi8_gpu_submit_inner(const uint64_t *addresses, const uint32_t *words, uint32_t count);
"""
new_fwd = """static uint32_t mi8_gpu_submit_inner(const uint64_t *addresses, const uint32_t *words, uint32_t count);
void mi8_gpu_report(const char *why);
"""
assert old_fwd in src, "submit_inner 前向声明不匹配"
src = src.replace(old_fwd, new_fwd, 1)

# ---------------------------------------------------------------- 3) submit wait
old_wait = """\tuint32_t wanted = 16 + 4 * count, room = 0;
\tuint64_t fence_iova = g3d_regions[2].address + KEEP_FENCE_AT;

\tfor (int i = 0; i < 20000; i++) {
\t\troom = (rd(gpu3d + 4 * 0x0806) + KEEP_RING_WORDS - keep_ring_at - 1) % KEEP_RING_WORDS;
\t\tif (room >= wanted) {
\t\t\tbreak;
\t\t}
\t\tsleep_us(100);
\t}
\tif (room < wanted) {
\t\treturn 0;
\t}
"""

new_wait = """\tstatic bool stalled;
\tuint32_t wanted = 16 + 4 * count, room = 0;
\tuint64_t fence_iova = g3d_regions[2].address + KEEP_FENCE_AT;

\troom = (rd(gpu3d + 4 * 0x0806) + KEEP_RING_WORDS - keep_ring_at - 1) % KEEP_RING_WORDS;
\tif (room < wanted) {
\t\tif (stalled) {
\t\t\t/*
\t\t\t * 环已经不动了：上一轮已经等过 200 ms 并报告过，这里立刻失败。
\t\t\t * 继续忙等只会把唯一一颗核占死，让整个系统（含触摸）跟着停摆。
\t\t\t */
\t\t\treturn 0;
\t\t}
\t\t/*
\t\t * 2 秒忙等太贵了：单核机器上它会把所有线程饿死（实测输入延迟 20 秒）。
\t\t * 200 ms 足够覆盖正常的环回绕；等不到就认定核心停了。
\t\t */
\t\tfor (int i = 0; i < 2000; i++) {
\t\t\troom = (rd(gpu3d + 4 * 0x0806) + KEEP_RING_WORDS - keep_ring_at - 1) % KEEP_RING_WORDS;
\t\t\tif (room >= wanted) {
\t\t\t\tbreak;
\t\t\t}
\t\t\tsleep_us(100);
\t\t}
\t\tif (room < wanted) {
\t\t\tstalled = true;
\t\t\tprintf("mi8gpu: the ring is full and the core stopped reading it: RPTR %u, our WPTR %u, "
\t\t\t    "RBBM_STATUS %#x; later submissions fail at once\\n",
\t\t\t    rd(gpu3d + 4 * 0x0806), keep_ring_at, rd(gpu3d + 4 * 0x0210));
\t\t\tmi8_gpu_report("the ring is full");
\t\t\treturn 0;
\t\t}
\t}
\tstalled = false;
"""

assert old_wait in src, "submit 等待循环原文不匹配"
src = src.replace(old_wait, new_wait, 1)

# ---------------------------------------------------------------- 写回
if src == orig:
    print("没有任何改动")
    sys.exit(1)

io.open(PATH, "w", encoding="utf-8").write(src)
print("patched OK")
