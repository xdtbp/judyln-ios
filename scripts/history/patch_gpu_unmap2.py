#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""把 unmap 的等待策略收紧：只在"还没确认 GPU 会长期忙"时等；确认之后不再白等。"""

import io

PATH = "/root/dipper-xnu/work/hackios/xnu-src/xnu-8796.121.2/bsd/dev/mi8_adreno.c"
src = io.open(PATH, encoding="utf-8").read()

old = """\tstatic bool fence_warned;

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
"""

new = """\tstatic bool fence_warned, wait_for_idle = true;

\t/*
\t * 解除映射之前必须确认核心真的不再读这块 buffer。原来问 fence 字，
\t * 但那个字在真机上从第 7 次提交起就停在 7 不动了（CP_EVENT_WRITE 的
\t * 完成写没有落到内存），于是 mi8_gpu_done() 永远返回假，代码照样把
\t * 还在用的页摘掉 —— 核心下一次读到它就是 translation fault，然后整个
\t * 命令环停摆。这里改成问控制器本身：空闲才摘。
\t *
\t * 已经确认 GPU 会长期忙（连续 8 次等不到）之后就不再白等，
\t * 免得每摘一次映射都多花 100 ms。
\t */
\tif (wait_for_idle && !mi8_gpu_idle(100)) {
\t\tkeep_unmap_busy++;                      /* U-063: taken away while the core still has work */
\t\tif (keep_unmap_busy <= 8) {
\t\t\tprintf("mi8gpu: unmap %#llx+%#llx while the core is still busy (RBBM_STATUS %#x); fence %u of %u\\n",
\t\t\t    address, size, rd(gpu3d + 4 * 0x0210),
\t\t\t    *(volatile uint32_t *)(g3d_regions[2].memory + KEEP_FENCE_AT), keep_fence);
\t\t}
\t\tif (keep_unmap_busy > 8) {
\t\t\twait_for_idle = false;
\t\t\tprintf("mi8gpu: the core stays busy; not waiting for it before unmapping any more\\n");
\t\t}
\t} else if (!fence_warned) {
\t\tfence_warned = true;
\t\tif (!mi8_gpu_done(keep_fence)) {
\t\t\tprintf("mi8gpu: the core is idle, but the fence word still says %u while %u submissions were made: "
\t\t\t    "the completion write never reaches memory (that is why unmap used to race)\\n",
\t\t\t    *(volatile uint32_t *)(g3d_regions[2].memory + KEEP_FENCE_AT), keep_fence);
\t\t}
\t}
"""

assert old in src, "unmap 补丁块不匹配"
src = src.replace(old, new, 1)
io.open(PATH, "w", encoding="utf-8").write(src)
print("unmap tightened OK")
