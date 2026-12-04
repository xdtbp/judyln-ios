#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""dump 每个 IB 的末尾 12 个字：写回指令（fence/查询结果）在末尾，目标地址直接可见。"""
import io

P = "/root/dipper-xnu/work/hackios/xnu-src/xnu-8796.121.2/bsd/dev/mi8_adreno.c"
s = io.open(P, encoding="utf-8").read()

old = """	if (keep_submissions <= 40) {
		for (uint32_t i = 0; i < count; i++) {
			printf("mi8gpu: submission %u buffer %u: %#llx, %u words\\n", keep_submissions, i, addresses[i], words[i]);
		}
	}
"""
new = """	if (keep_submissions <= 40) {
		for (uint32_t i = 0; i < count; i++) {
			printf("mi8gpu: submission %u buffer %u: %#llx, %u words\\n", keep_submissions, i, addresses[i], words[i]);
		}
	}
	/*
	 * The write faults are at low addresses (0x21480, 0x72b00): a buffer's IOVA of 0 with a small
	 * offset. The IB address itself is fine (above), so the 0 is inside the stream: the tail of an
	 * IB is where fence/query/state writes go, and this dump shows the address each one writes.
	 */
	if (keep_submissions <= 24) {
		for (uint32_t i = 0; i < count; i++) {
			uint32_t start = words[i] > 12 ? words[i] - 12 : 0;

			printf("mi8gpu: submission %u buffer %u tail:", keep_submissions, i);
			for (uint32_t w = start; w < words[i]; w++) {
				printf(" %08x", keep_peek(addresses[i] + (uint64_t)w * 4));
			}
			printf("\\n");
		}
	}
"""
assert old in s, "submission 打印块锚点不匹配"
s = s.replace(old, new, 1)
io.open(P, "w", encoding="utf-8").write(s)
print("mi8_adreno.c: IB 末尾 dump 已加")
