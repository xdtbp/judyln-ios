#!/usr/bin/env python3
# 修复：删除多余的旧 IB1 for 循环行。
path = "/root/dipper-xnu/work/hackios/xnu-src/xnu-8796.121.2/bsd/dev/mi8_adreno.c"
lines = open(path, encoding="utf-8").read().split("\n")

target = "for (uint32_t w = 0; w < keep_history[at].words; w += 6) {"
removed = 0
out = []
for ln in lines:
    if ln.strip() == target and removed == 0:
        removed += 1
        continue  # 删掉这一行
    out.append(ln)

open(path, "w", encoding="utf-8").write("\n".join(out))
print("removed:", removed)
