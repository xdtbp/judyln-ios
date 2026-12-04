#!/usr/bin/env python3
# 修复 loader 的 CPU 枚举：不依赖 PSCI_AFFINITY_INFO 的结果，无条件把核交给内核，
# 并打印 affinity 返回值用于诊断。
path = "/root/dipper-xnu/work/hackios/xnuloader/loader.c"
lines = open(path, encoding="utf-8").read().split("\n")

# 找到 SDM845 枚举分支里的 AFFINITY_INFO 判断，替换为「无条件加入 + 诊断打印」
# 定位：行内容 strip 后以 'state = psci_call(PSCI_AFFINITY_INFO' 开头
i = None
for idx, ln in enumerate(lines):
    if ln.strip() == "state = psci_call(PSCI_AFFINITY_INFO, mpidr, 0, 0);":
        # 这个分支前面的 for 用 mpidr = (cl << core_shift) | n（SDM845 分支）
        # 确认是第一个（SDM845）还是第二个（老逻辑）。SDM845 分支在上面。
        i = idx
        break

if i is None:
    print("ERROR: AFFINITY_INFO call not found")
    raise SystemExit(1)

# 替换这一行及后面的 if 块（3 行）
indent = lines[i][: len(lines[i]) - len(lines[i].lstrip())]
# 原代码结构：
#   state = psci_call(PSCI_AFFINITY_INFO, mpidr, 0, 0);
#   if (state == 1 || state == PSCI_NOT_SUPPORTED) {
#       cpu_mpidr[cpu_count++] = mpidr;
#   } else if (state >= 0) {
#       print("core %x is not off ...");
#   }
# 改成：
#   state = psci_call(PSCI_AFFINITY_INFO, mpidr, 0, 0);
#   cpu_mpidr[cpu_count++] = mpidr;
#   print("core %x: affinity says %lld; given to the kernel\n", mpidr, (long long)state);

new_block = [
    indent + "state = psci_call(PSCI_AFFINITY_INFO, mpidr, 0, 0);",
    indent + "cpu_mpidr[cpu_count++] = mpidr;",
    indent + 'print("core %x: affinity says %lld; given to the kernel\\n", mpidr, (long long)state);',
]

# 原 if 块可能跨 5 行（if / cpu_mpidr / } else if / print / }）
# 直接替换 1..N 行，直到遇到匹配的闭合。用简单方式：替换从 i 开始的连续行，删掉原 if/else 结构。
# 检查第 i 行后面几行的内容
j = i + 1
# 找到 if 块的结束（第 i+1 行是 if(...)，i+2 是 cpu_mpidr，i+3 是 } else if...，i+4 是 print，i+5 是 }）
# 我们替换 lines[i..j] 的这段。

# 安全检查：i+1 应该是 if (state == 1 ...
assert "if (state == 1" in lines[i+1], f"unexpected next line: {lines[i+1]}"

# 找到 else if 块的结束 '}' 行（从 i+2 开始，找到第一个以 '}' 结尾的 else-if 结构的 '}'）
# 实际结构：
#   if (...) {        <- i+1
#       cpu_mpidr...  <- i+2
#   } else if ... {   <- i+3
#       print(...)    <- i+4
#   }                 <- i+5
end = i + 1
depth = 0
for k in range(i+1, len(lines)):
    ln = lines[k]
    if "{": depth += ln.count("{")
    if "}": depth -= ln.count("}")
    if depth <= 0 and ln.strip().startswith("}"):
        end = k
        break

lines[i:i+end+1] = new_block

open(path, "w", encoding="utf-8").write("\n".join(lines))
print("patched: unconditional CPU enumeration, replaced lines", i, "..", end)
