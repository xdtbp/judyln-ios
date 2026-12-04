#!/usr/bin/env python3
# 修正版：精确字符串替换（不删多余内容），把 AFFINITY_INFO 判断改为无条件加入。
path = "/root/dipper-xnu/work/hackios/xnuloader/loader.c"
s = open(path, encoding="utf-8").read()

old = (
    "\t\t\t\tstate = psci_call(PSCI_AFFINITY_INFO, mpidr, 0, 0);\n"
    "\t\t\t\tif (state == 1 || state == PSCI_NOT_SUPPORTED) {\n"
    "\t\t\t\t\tcpu_mpidr[cpu_count++] = mpidr;\n"
    "\t\t\t\t} else if (state >= 0) {\n"
    "\t\t\t\t\tprint(\"core %x is not off (the firmware says %d): not the kernel's to take\\n\", mpidr, (uint64_t)state);\n"
    "\t\t\t\t}\n"
)
new = (
    "\t\t\t\tstate = psci_call(PSCI_AFFINITY_INFO, mpidr, 0, 0);\n"
    "\t\t\t\tcpu_mpidr[cpu_count++] = mpidr;\n"
    "\t\t\t\tprint(\"core %x: affinity says %lld; given to the kernel\\n\", mpidr, (long long)state);\n"
)

if old not in s:
    print("ERROR: old block not found")
    # 打印实际内容帮助调试
    import re
    m = re.search(r"state = psci_call\(PSCI_AFFINITY_INFO, mpidr, 0, 0\);", s)
    if m:
        print("--- 实际上下文 ---")
        print(repr(s[m.start()-10:m.start()+400]))
    raise SystemExit(1)

s = s.replace(old, new, 1)
open(path, "w", encoding="utf-8").write(s)
print("patched: unconditional CPU enumeration (precise replace)")
