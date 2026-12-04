#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""找那个地址是 0 的 CP_INDIRECT_BUFFER。

事实：CP 在 submission 8 停住，FAR 最初是 0（后来给 IOVA 0 放了一页零页才变成 0x3400），
说明命令流里有某个包把 0 当地址交给核心 —— 核心跳过去，把全零当包流取指，然后死掉。

Mesa 交下来的每个 buffer 都是一段 PM4：a6xx 的 CP_INDIRECT_BUFFER 是 type7 opcode 0x3f，
3 个 dword 负载（地址低、地址高、长度）。所以提交前把它们全部走一遍，凡是地址为 0、
或不在我们的 IOVA 窗口（0x40000000..0xf0000000）里的，直接指名道姓打出来 ——
包括它在哪个 buffer、第几个 word。

ibskip=1：找到这样的 buffer 就整个不提交（这一帧少画点东西，但核心不会被带死）。
"""
import io

P = "/root/dipper-xnu/work/hackios/xnu-src/xnu-8796.121.2/bsd/dev/mi8_adreno.c"
src = io.open(P, encoding="utf-8").read()

# ------------------------------------------------------------------ 检查器
anchor = """static uint32_t mi8_gpu_submit_inner(const uint64_t *addresses, const uint32_t *words, uint32_t count);
void mi8_gpu_report(const char *why);
static bool keep_stalled;       /* the ring is full and the core stopped reading it */
"""
assert anchor in src, "锚点不匹配"

checker = """/*
 * Walk one command stream and name every CP_INDIRECT_BUFFER that points nowhere. The command
 * processor does not refuse such a packet: it jumps to the address, and a jump to 0 lands in
 * unwritten memory that reads as zeros, which it then takes for packets -- which is how the
 * core leaves the command stream for good (submission 8, FAR 0 to begin with).
 */
static unsigned
keep_bad_stream(uint64_t iova, uint32_t words, uint32_t submission, uint32_t which, bool tell)
{
	unsigned bad = 0, said = 0;
	uint32_t at = 0;

	while (at < words && words - at >= 2) {
		uint32_t w = keep_peek(iova + 4 * at), size;

		if ((w & 0xf0000000u) == 0x40000000u) {
			size = (w & 0x7fu) + 1;                 /* type 4: register write */
		} else if ((w & 0xf0000000u) == 0x70000000u) {
			uint32_t opcode = (w >> 16) & 0x7fu;

			size = (w & 0x3fffu) + 1;               /* type 7: count in the low 14 bits */
			if (opcode == CP_INDIRECT_BUFFER_OP && size >= 4 && words - at >= 4) {
				uint64_t target = keep_peek(iova + 4 * (at + 1));

				target |= (uint64_t)keep_peek(iova + 4 * (at + 2)) << 32;
				if (target < 0x40000000ull || target >= 0xf0000000ull) {
					bad++;
					if (tell && said < 8) {
						said++;
						printf("mi8gpu: submission %u buffer %u (at %#llx): word %u: CP_INDIRECT_BUFFER to %#llx, "
						    "%u words -- the core would jump out of the stream\\n",
						    submission, which, iova, at, target, keep_peek(iova + 4 * (at + 3)));
					}
				}
			}
		} else if ((w & 0xc0000000u) == 0) {
			size = ((w >> 16) & 0x3fffu) + 1;       /* type 0 */
		} else {
			size = 1;                               /* type 2 / type 3: not in a6xx streams */
		}
		if (size == 0 || at + size > words) {
			break;                                  /* the stream does not add up: say no more */
		}
		at += size;
	}
	return bad;
}

static bool
keep_skips_bad(void)
{
	static int on = -1;

	if (on < 0) {
		uint32_t v = 0;

		on = (PE_parse_boot_argn("ibskip", &v, sizeof(v)) && v) ? 1 : 0;
	}
	return on != 0;
}

"""
src = src.replace(anchor, checker + anchor, 1)

# ------------------------------------------------------------------ 提交时检查
old = """	for (uint32_t i = 0; i < count; i++) {
		keep_ring_cmd(CP_INDIRECT_BUFFER_OP, 3);
		keep_ring((uint32_t)addresses[i]);
		keep_ring((uint32_t)(addresses[i] >> 32));
		keep_ring(words[i]);
	}
"""
new = """	for (uint32_t i = 0; i < count; i++) {
		/*
		 * The first 64 submissions are where this phone's core leaves the stream; after
		 * that the cost of the walk is not worth paying for every frame.
		 */
		if (keep_submissions < 64) {
			unsigned bad = keep_bad_stream(addresses[i], words[i], keep_submissions + 1, i, true);

			if (bad != 0 && keep_skips_bad()) {
				printf("mi8gpu: submission %u buffer %u left out: %u packet(s) in it point nowhere\\n",
				    keep_submissions + 1, i, bad);
				continue;
			}
		}
		keep_ring_cmd(CP_INDIRECT_BUFFER_OP, 3);
		keep_ring((uint32_t)addresses[i]);
		keep_ring((uint32_t)(addresses[i] >> 32));
		keep_ring(words[i]);
	}
"""
assert old in src, "ring 循环不匹配"
src = src.replace(old, new, 1)

io.open(P, "w", encoding="utf-8").write(src)
print("mi8_adreno.c: 提交前走一遍命令流，点名指向 0 的 CP_INDIRECT_BUFFER（ibskip=1 可跳过该 buffer）")
