#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""用参考项目那份 a630_sqe.fw（linux-firmware 原版，34188 字节）跑一次。

我们的驱动把 SQE 区域定在 0x8000（32 KB），并且要求 `a630_sqe.fw` 去掉前 4 字节后能装进去
—— 也就是**我们镜像里那份最多 32772 字节**。而 linux-firmware 的 a630_sqe.fw 是 34188 字节，
装不进去，说明我们用的是另一份（更小的）微码。

CP 的微码是一段程序：短一截，就意味着某些码路（比如真正的绘制/装箱那几条）根本没在 SQE 里，
核心跑到那儿自然停 —— 这和"前面几次提交都能跑完、到第 8 次就死"完全吻合。

所以这一版：
  1. SQE 区域挪到 0x10020000、放大到 0x9000（36 KB），不动 ring/memptrs 的地址
  2. 把 linux-firmware 的 a630_sqe.fw 编进内核（bsd/dev/mi8_sqe_fw.h，来自参考项目）
  3. boot-arg `sqe_builtin=1` 时用它，否则仍旧读镜像里的文件（一行就能回退）
"""
import io

P = "/root/dipper-xnu/work/hackios/xnu-src/xnu-8796.121.2/bsd/dev/mi8_adreno.c"
src = io.open(P, encoding="utf-8").read()

# 1) 内嵌固件
old = '#include <vm/vm_kern.h>\n'
new = '#include <vm/vm_kern.h>\n#include "mi8_sqe_fw.h"                 /* a630_sqe.fw as linux-firmware ships it (34188 B) */\n'
assert old in src, "include 锚点不匹配"
src = src.replace(old, new, 1)

# 2) SQE 区域：0x10000000/0x8000 -> 0x10020000/0x9000
old = '\t{ "sqe", 0x10000000ull, 0x8000, 0 },    /* the SQE microcode (a630_sqe.fw less its first 4 bytes, adreno_fw_create_bo) */\n'
new = ('\t/* 0x9000: linux-firmware\'s a630_sqe.fw is 34188 bytes, less the 4 the CP does not want -> 34184;\n'
       '\t * the 32 KB the old layout gave it only fit the phone image\'s (shorter) copy. Moved clear of the ring. */\n'
       '\t{ "sqe", 0x10020000ull, 0x9000, 0 },\n')
assert old in src, "sqe 区域定义不匹配"
src = src.replace(old, new, 1)

# 3) 选择来源
old = """	uint64_t fw_size = 0;
	const uint8_t *fw = redwood_wifi_file("a630_sqe.fw", &fw_size);

	if (fw == NULL || fw_size <= G3D_SQE_FILE_SKIP || fw_size - G3D_SQE_FILE_SKIP > g3d_regions[0].size) {
		printf("mi8gpu: a630_sqe.fw missing or not the expected size (%llu)\\n", fw_size);
		return false;
	}
"""
new = """	uint64_t fw_size = 0;
	const uint8_t *fw;
	{
		static int builtin = -1;

		if (builtin < 0) {
			uint32_t v = 0;

			PE_parse_boot_argn("sqe_builtin", &v, sizeof(v));
			builtin = v != 0;
		}
		if (builtin) {
			fw = mi8_sqe_builtin;
			fw_size = sizeof(mi8_sqe_builtin);
		} else {
			fw = redwood_wifi_file("a630_sqe.fw", &fw_size);
		}
	}

	if (fw == NULL || fw_size <= G3D_SQE_FILE_SKIP || fw_size - G3D_SQE_FILE_SKIP > g3d_regions[0].size) {
		printf("mi8gpu: a630_sqe.fw missing or too big for the %#x bytes of its region (%llu)\\n", g3d_regions[0].size, fw_size);
		return false;
	}
"""
assert old in src, "固件读取块不匹配"
src = src.replace(old, new, 1)

# 4) 报告里说清用的是哪份
old = """	printf("mi8gpu: a630_sqe.fw: %llu bytes, first words %08x %08x %08x %08x\\n", fw_size, ((const uint32_t *)fw)[0],"""
new = """	printf("mi8gpu: a630_sqe.fw: %llu bytes (%s), first words %08x %08x %08x %08x\\n", fw_size,
	    fw == mi8_sqe_builtin ? "the built-in one, linux-firmware's" : "the image's", ((const uint32_t *)fw)[0],"""
assert old in src, "固件报告不匹配"
src = src.replace(old, new, 1)

io.open(P, "w", encoding="utf-8").write(src)
print("mi8_adreno.c: SQE 区域 0x10020000/0x9000 + 可切换 linux-firmware 的 a630_sqe.fw（sqe_builtin=1）")
