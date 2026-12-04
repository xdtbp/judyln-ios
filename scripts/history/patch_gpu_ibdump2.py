#!/usr/bin/env python3
# 精简 mi8_gpu_report 的 IB dump（按行处理，避免缩进不匹配）。
path = "/root/dipper-xnu/work/hackios/xnu-src/xnu-8796.121.2/bsd/dev/mi8_adreno.c"
lines = open(path, encoding="utf-8").read().split("\n")

changed = [0]

def replace_line(old_stripped, new_line):
    for i, ln in enumerate(lines):
        if ln.strip() == old_stripped:
            # 保留原缩进
            indent = ln[: len(ln) - len(ln.lstrip())]
            lines[i] = indent + new_line
            changed[0] += 1
            return True
    return False

# 1) 去掉 (void)from; 并把 IB1 dump 起点/长度改小
replace_line("(void)from;",
    "for (uint32_t w = from; w < keep_history[at].words && w < from + 36; w += 6) {")

# 2) IB2 dump 上限 3600 -> 60
replace_line("for (uint32_t w = 0; ib2 != 0 && w < 3600; w += 6) {",
    "for (uint32_t w = 0; ib2 != 0 && w < 60; w += 6) {")

open(path, "w", encoding="utf-8").write("\n".join(lines))
print("done, changes:", changed[0])
