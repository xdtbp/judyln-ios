#!/usr/bin/env python3
"""给 loader 的 DT 补 timer 和 cpu-debug-interface 节点，消除内核两个 failed to find 报错。"""
from pathlib import Path

p = Path("/root/dipper-xnu/work/hackios/xnuloader/loader.c")
t = p.read_text(encoding="utf-8", errors="surrogateescape")

old = '''\t\tdt_prop_u32(&w, "boot-console", 1);
\t\tdt_end(&w);
\t}
\tdt_end(&w);'''

new = '''\t\tdt_prop_u32(&w, "boot-console", 1);
\t\tdt_end(&w);
\t}
\t/* ARM memory-mapped timer (SDM845 QTMR @ 0x17C90000) and the CPU debug interface
\t * (CoreSight cpu-debug @ 0x0B010000), each with the device_type the kernel looks for. */
\tdt_begin(&w, "timer");
\tdt_prop_str(&w, "device_type", "timer");
\treg2[0] = 0x17C90000ULL - plat->io_base;
\treg2[1] = 0x1000;
\tdt_prop(&w, "reg", reg2, sizeof(reg2));
\tdt_end(&w);
\tdt_begin(&w, "cpu-debug-interface");
\tdt_prop_str(&w, "device_type", "cpu-debug-interface");
\treg2[0] = 0x0B010000ULL - plat->io_base;
\treg2[1] = 0x1000;
\tdt_prop(&w, "reg", reg2, sizeof(reg2));
\tdt_end(&w);
\tdt_end(&w);'''

assert old in t, "anchor missing"
t = t.replace(old, new, 1)
p.write_text(t, encoding="utf-8", errors="surrogateescape")
print("patched: timer + cpu-debug-interface nodes")
