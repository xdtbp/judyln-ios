#!/bin/bash
set -e
L=/root/dipper-xnu/work/hackios/xnuloader/loader.c
cp "$L" "$L.before-smp" 2>/dev/null || true
python3 - "$L" <<'PYEOF'
import sys
p = sys.argv[1]
s = open(p, encoding='utf-8', errors='surrogateescape').read()

# ---- 1) struct platform 加 cores_per_cluster ----
old = "\tint core_shift;                  /* ... in this bit of MPIDR: the phone numbers them in the second affinity field */"
new = ("\tint core_shift;                  /* ... in this bit of MPIDR: the phone numbers them in the second affinity field */\n"
       "\tint cores_per_cluster;           /* nonzero: MPIDR is (cluster << core_shift) | core-in-cluster -- SDM845 style */")
assert old in s, "struct 字段锚点没找到"
s = s.replace(old, new, 1)

# ---- 2) dipper 条目设 4 ----
old2 = """	.cores = 8, .core_shift = 8,
	/* Kryo 385: cores 0-3 Silver (part 0x803, A55 class), 4-7 Gold (part 0x802, A75 class). */
	.small_cores = 0x0f,"""
new2 = """	.cores = 8, .core_shift = 8, .cores_per_cluster = 4,
	/* Kryo 385: cores 0-3 Silver (part 0x803, A55 class), 4-7 Gold (part 0x802, A75 class). */
	.small_cores = 0x0f,"""
assert old2 in s, "dipper 条目锚点没找到"
s = s.replace(old2, new2, 1)

# ---- 3) 枚举循环：加 cluster x Aff0 分支 ----
old3 = """	if (more_cores) {
		for (int distance = 1; distance < plat->cores; distance++) {"""
new3 = """	if (more_cores && plat->cores_per_cluster > 0) {
		/*
		 * SDM845 这样的芯片：MPIDR 的 Aff0 是簇内编号 0..3，Aff1 是簇号（0 小核 / 1 大核）。
		 * 老代码按 core << core_shift 枚举，只会得到 0x000 / 0x100 / 0x200 … 而 0x200 以上都不存在，
		 * 所以 8 个核里最多只能拿到 2 个。这里按 簇 x 簇内编号 展开。
		 * 顺序：先同簇的其他核，再下一簇 —— 让内核优先拿到同一簇的兄弟核。
		 */
		int clusters = plat->cores / plat->cores_per_cluster;
		int boot_cl = (int)((kernel_mpidr >> plat->core_shift) & 0xFF);

		for (int pass = 0; pass < clusters; pass++) {
			int cl = (boot_cl + pass) % clusters;

			for (int n = 0; (n < plat->cores_per_cluster) && (cpu_count < 8); n++) {
				uint64_t mpidr = ((uint64_t)cl << plat->core_shift) | (uint64_t)n;
				int64_t state;

				if ((mpidr == this_mpidr) || (mpidr == kernel_mpidr)) {
					continue;
				}
				state = psci_call(PSCI_AFFINITY_INFO, mpidr, 0, 0);
				if (state == 1 || state == PSCI_NOT_SUPPORTED) {
					cpu_mpidr[cpu_count++] = mpidr;
				} else if (state >= 0) {
					print("core %x is not off (the firmware says %d): not the kernel's to take\\n", mpidr, (uint64_t)state);
				}
			}
		}
	} else if (more_cores) {
		for (int distance = 1; distance < plat->cores; distance++) {"""
assert old3 in s, "枚举循环锚点没找到"
s = s.replace(old3, new3, 1)

# ---- 4) small-core 判断：簇内编号要重新折算成 0..7 ----
old4 = """		if (plat->small_cores & (1u << ((cpu_mpidr[i] >> plat->core_shift) & 31))) {
			dt_prop_u32(&w, "small-core", 1);
		}"""
new4 = """		{
			/*
			 * small_cores 的位号是「核的线性编号」0..7。SDM845 上 MPIDR>>8 只给簇号 0/1，
			 * 直接拿来当位号会把大核（0x1xx 落在 bit1）也标成小核，所以这里折算回线性编号。
			 */
			int ci = (plat->cores_per_cluster > 0)
				? ((int)((cpu_mpidr[i] >> plat->core_shift) & 0xFF) * plat->cores_per_cluster
				   + (int)(cpu_mpidr[i] & 0xFF))
				: (int)(cpu_mpidr[i] >> plat->core_shift);

			if (plat->small_cores & (1u << (ci & 31))) {
				dt_prop_u32(&w, "small-core", 1);
			}
		}"""
assert old4 in s, "small-core 锚点没找到"
s = s.replace(old4, new4, 1)

open(p, 'w', encoding='utf-8', errors='surrogateescape').write(s)
print("loader.c patched for SMP enumeration")
PYEOF
echo "=== 编译 loader ==="
cd /root/dipper-xnu/work/hackios/xnuloader && bash build.sh 2>&1 | tail -12
