#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""扩展 keep_bad_stream：除了 CP_INDIRECT_BUFFER，再扫写回指令的目标地址。

fault 是"地址 0 + 偏移"的写（0x20900/0x21480），而 IB 末尾只有 fence 写回（正常）。
这些写回在 IB 中间：CP_EVENT_WRITE(0x46)/CP_MEM_WRITE(0x3d)/CP_REG_TO_MEM(0x3c)
的目标地址如果 < 0x40000000，就是元凶。
"""
import io

P = "/root/dipper-xnu/work/hackios/xnu-src/xnu-8796.121.2/bsd/dev/mi8_adreno.c"
s = io.open(P, encoding="utf-8").read()

# 1) 加 CP_REG_TO_MEM opcode 宏
old = "#define CP_INDIRECT_BUFFER_OP   0x3fu\n#define CP_EVENT_WRITE_OP       0x46u\n"
new = "#define CP_INDIRECT_BUFFER_OP   0x3fu\n#define CP_EVENT_WRITE_OP       0x46u\n#define CP_REG_TO_MEM_OP        0x3cu\n"
assert old in s, "opcode 宏锚点不匹配"
s = s.replace(old, new, 1)

# 2) 在 CP_INDIRECT_BUFFER 检查块后加写回指令检查
old = """			if (opcode == CP_INDIRECT_BUFFER_OP && size >= 4 && words - at >= 4) {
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
"""
new = """			if (opcode == CP_INDIRECT_BUFFER_OP && size >= 4 && words - at >= 4) {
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
			if ((opcode == CP_EVENT_WRITE_OP || opcode == CP_MEM_WRITE_OPCODE || opcode == CP_REG_TO_MEM_OP) &&
			    size >= 4 && words - at >= 4) {
				uint64_t target;

				if (opcode == CP_MEM_WRITE_OPCODE) {
					target = keep_peek(iova + 4 * (at + 1)) | ((uint64_t)keep_peek(iova + 4 * (at + 2)) << 32);
				} else {
					target = keep_peek(iova + 4 * (at + 2)) | ((uint64_t)keep_peek(iova + 4 * (at + 3)) << 32);
				}
				if (target < 0x40000000ull) {
					bad++;
					if (tell && said < 12) {
						said++;
						printf("mi8gpu: submission %u buffer %u (at %#llx): word %u: %s writes to %#llx -- below the window\\n",
						    submission, which, iova, at,
						    opcode == CP_EVENT_WRITE_OP ? "CP_EVENT_WRITE" : opcode == CP_MEM_WRITE_OPCODE ? "CP_MEM_WRITE" : "CP_REG_TO_MEM",
						    target);
					}
				}
			}
"""
assert old in s, "CP_INDIRECT_BUFFER 检查块锚点不匹配"
s = s.replace(old, new, 1)

io.open(P, "w", encoding="utf-8").write(s)
print("keep_bad_stream 扩展：写回指令目标地址扫描已加")
