#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
给内核加“早启动面包屑”，并修掉 loader 日志环里上一轮残留的旧文本。

背景（来自 2026-11-03 的一次挂死）：
  * loader 报 “THE KERNEL HUNG on core 100: no sign of life for 50 seconds”，
    而它随后打印的 “== KERNEL LOG ==" 里是上一次启动留下的 psci 文本
    （那段文本的格式串在当前内核里根本不存在）。
  * 原因：loader_log 是内核 .bss 里的缓冲，跨启动不清零，
    loader_log_len / ring_at 也是旧值 —— loader 把上一轮的文字当成本轮的读了出来。
  * 于是本次挂死在内核第一次写日志之前，真实位置完全不可见。

改动：
  1. loader_return.c：新增 loader_log_reset()（清空日志环）和 loader_stage(n)（写入里程碑），
     并让 loader_checkpoint(n) 顺带记录里程碑 —— 20 个里程碑一处覆盖。
  2. arm_init.c：arm_init() 入口先清空日志环，再写第一条里程碑。
  3. pe_init.c：GIC 中断初始化前后各一个里程碑。
  4. GenericARMPE.cpp：CPU 注册与启动前后各一个里程碑。
  5. loader.c：挂死时说明那段日志是内核走过的里程碑。
"""

import os
import shutil
import sys

SRC = '/root/dipper-xnu/work/hackios/xnu-src/xnu-8796.121.2'
LOADER = '/root/dipper-xnu/work/hackios/xnuloader/loader.c'

changed = []


def patch(path, edits, backup_suffix='.before-stages'):
    """edits: list of (old, new, count)"""
    with open(path, 'r', encoding='utf-8', errors='surrogateescape') as f:
        src = f.read()
    if backup_suffix and not os.path.exists(path + backup_suffix):
        shutil.copy2(path, path + backup_suffix)
    for old, new, cnt in edits:
        n = src.count(old)
        assert n == cnt, 'anchor count %d != %d in %s:\n%s' % (n, cnt, path, old[:120])
        src = src.replace(old, new)
    with open(path, 'w', encoding='utf-8', errors='surrogateescape') as f:
        f.write(src)
    changed.append(path)


# ---------------------------------------------------------------- loader_return.c
NEW_FUNCS = r'''/*
 * The log ring is in .bss, so what is in it when the kernel starts is the text of the last run:
 * the loader would print that as if it were this run's. The kernel empties it as its first act.
 */
void loader_log_reset(void);

void
loader_log_reset(void)
{
	uint64_t daif;
	bool locked = false;

	daif = __builtin_arm_rsr64("DAIF");
	__builtin_arm_wsr("DAIFSet", DAIFSC_IRQF | DAIFSC_FIQF);
	for (uint32_t tries = 0; !locked && tries < 10000000; tries++) {
		locked = os_atomic_cmpxchg(&loader_log_lock, 0, 1, acquire);
	}
	loader_log_len = 0;
	loader_log_ring_at = 0;
	loader_log_wrapped = false;
	loader_log_linear = false;
	if (locked) {
		os_atomic_store(&loader_log_lock, 0, release);
	}
	__builtin_arm_wsr64("DAIF", daif);
}

/*
 * Where the kernel got to. A kernel that hangs before it has printed anything leaves the loader
 * nothing but this: the milestones of the boot, in the order it passed them.
 */
void loader_stage(uint64_t n);

void
loader_stage(uint64_t n)
{
	char line[64];

	snprintf(line, sizeof(line), "stage: %llu\n", (unsigned long long)n);
	loader_log_line(line);
}

'''

patch(
    os.path.join(SRC, 'osfmk/arm64/loader_return.c'),
    [
        (
            'static void loader_log_put_locked(char c);\n',
            NEW_FUNCS + 'static void loader_log_put_locked(char c);\n',
            1,
        ),
        (
            'loader_checkpoint(uint64_t n)\n{\n\tif (loader_stub_slot[2] == n) {',
            'loader_checkpoint(uint64_t n)\n{\n'
            '\tloader_stage(n);      /* the loader reads this when the kernel does not come up */\n'
            '\tif (loader_stub_slot[2] == n) {',
            1,
        ),
    ],
)

# ---------------------------------------------------------------- arm_init.c
patch(
    os.path.join(SRC, 'osfmk/arm/arm_init.c'),
    [
        (
            '__startup_func\n/* Bring-up checkpoints, see osfmk/arm64/loader_return.c */\n'
            'extern void loader_checkpoint(uint64_t n);\n',
            '__startup_func\n/* Bring-up checkpoints, see osfmk/arm64/loader_return.c */\n'
            'extern void loader_checkpoint(uint64_t n);\n'
            '#if defined(__arm64__)\n'
            'extern void loader_log_reset(void);\n'
            'extern void loader_stage(uint64_t n);\n'
            '#endif\n',
            1,
        ),
        (
            '\tunsigned int dt_entry_size = 0;\n\n\tarm_setup_pre_sign();\n',
            '\tunsigned int dt_entry_size = 0;\n\n'
            '#if defined(__arm64__)\n'
            '\t/*\n'
            '\t * The loader\'s log ring is in .bss: it still holds the text of the last run, and\n'
            '\t * the loader would show that as if it were this run\'s. Empty it, and leave the\n'
            '\t * milestones of the boot in it: a kernel that hangs before it has printed\n'
            '\t * anything still says how far it got.\n'
            '\t */\n'
            '\tloader_log_reset();\n'
            '\tloader_stage(1);\n'
            '#endif\n\n'
            '\tarm_setup_pre_sign();\n',
            1,
        ),
        (
            'void\narm_init_cpu(\n\tcpu_data_t      *cpu_data_ptr)\n{\n#if __ARM_PAN_AVAILABLE__\n',
            'void\narm_init_cpu(\n\tcpu_data_t      *cpu_data_ptr)\n{\n'
            '#if defined(__arm64__)\n'
            '\tloader_stage(100 + (uint64_t)(cpu_data_ptr != NULL ? cpu_data_ptr->cpu_number : 0));\n'
            '#endif\n'
            '#if __ARM_PAN_AVAILABLE__\n',
            1,
        ),
    ],
)

# ---------------------------------------------------------------- pe_init.c
patch(
    os.path.join(SRC, 'pexpert/arm/pe_init.c'),
    [
        (
            'PE_init_platform(boolean_t vm_initialized, void *args)\n{\n\tDTEntry         entry;\n',
            '#if defined(__arm64__)\n'
            'extern void loader_stage(uint64_t n);\n'
            '#endif\n\n'
            'PE_init_platform(boolean_t vm_initialized, void *args)\n{\n\tDTEntry         entry;\n',
            1,
        ),
        (
            '\t} else {\n\t\tpe_arm_init_interrupts(args);\n\t\tpe_arm_init_debug(args);\n\t}\n',
            '\t} else {\n'
            '#if defined(__arm64__)\n'
            '\t\tloader_stage(2);        /* before the interrupt controller */\n'
            '#endif\n'
            '\t\tpe_arm_init_interrupts(args);\n'
            '#if defined(__arm64__)\n'
            '\t\tloader_stage(3);        /* after it */\n'
            '#endif\n'
            '\t\tpe_arm_init_debug(args);\n\t}\n',
            1,
        ),
    ],
)

# ---------------------------------------------------------------- GenericARMPE.cpp
patch(
    os.path.join(SRC, 'iokit/Kernel/GenericARMPE.cpp'),
    [
        (
            'void gic_v3_irq_signal(uint32_t phys_id);\n}\n',
            'void gic_v3_irq_signal(uint32_t phys_id);\n'
            'void loader_stage(uint64_t n);\n}\n',
            1,
        ),
        (
            'bool\nGenericARMPE::start(IOService * provider)\n{\n'
            '\tif (!super::start(provider)) {\n',
            'bool\nGenericARMPE::start(IOService * provider)\n{\n'
            '\tloader_stage(4);            /* the platform expert begins */\n'
            '\tif (!super::start(provider)) {\n',
            1,
        ),
        (
            '\t\tml_set_max_cpus(count);\n',
            '\t\tml_set_max_cpus(count);\n\t\tloader_stage(5);    /* the processors are registered */\n',
            1,
        ),
        (
            '\t\tcpus[master_cpu]->run();\n',
            '\t\tcpus[master_cpu]->run();\n\t\tloader_stage(6);    /* the boot processor runs */\n',
            1,
        ),
        (
            '\t\tif (later != 0) {\n\t\t\tuint64_t deadline;\n',
            '\t\tloader_stage(7);            /* the other processors are running too */\n'
            '\t\tif (later != 0) {\n\t\t\tuint64_t deadline;\n',
            1,
        ),
    ],
)

# ---------------------------------------------------------------- loader.c
patch(
    LOADER,
    [
        (
            '\t\t\t\tprint("THE KERNEL HUNG on core %x: no sign of life for %d seconds; its log follows\\n", kernel_mpidr,\n'
            '\t\t\t\t    (uint64_t)SILENCE_SECONDS);\n',
            '\t\t\t\tprint("THE KERNEL HUNG on core %x: no sign of life for %d seconds; its log follows\\n", kernel_mpidr,\n'
            '\t\t\t\t    (uint64_t)SILENCE_SECONDS);\n'
            '\t\t\t\tprint("that log holds the stages the kernel went through (\\"stage: N\\"); an empty one means it never got to its first line of C\\n");\n',
            1,
        ),
    ],
)

print('patched:')
for c in changed:
    print('  ', c)
