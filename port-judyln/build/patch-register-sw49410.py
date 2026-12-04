#!/usr/bin/env python3
"""把 redwood_sw49410.c 注册进 XNU 构建：files 列表 + 头文件声明 + init 调用。"""
from pathlib import Path

root = Path("/root/dipper-xnu/work/hackios/xnu-src/xnu-8796.121.2")

# 1) bsd/conf/files
p = root / "bsd/conf/files"
t = p.read_text(encoding="utf-8", errors="surrogateescape")
old = "bsd/dev/mi8_fts.c\tstandard\n"
assert old in t, "files anchor"
t = t.replace(old, old + "bsd/dev/redwood_sw49410.c\tstandard\n", 1)
p.write_text(t, encoding="utf-8", errors="surrogateescape")
print("files: registered")

# 2) redwood_input.h
p = root / "bsd/sys/redwood_input.h"
t = p.read_text(encoding="utf-8", errors="surrogateescape")
old = "void mi8_fts_init(void);"
assert old in t, "h anchor"
t = t.replace(old, old + "\nvoid redwood_sw49410_init(void);           /* boot-arg sw49410=1: the LG G7 SW49410 SPI touch screen */", 1)
p.write_text(t, encoding="utf-8", errors="surrogateescape")
print("redwood_input.h: declared")

# 3) redwood_input.c
p = root / "bsd/dev/redwood_input.c"
t = p.read_text(encoding="utf-8", errors="surrogateescape")
old = "\tmi8_fts_init();\n"
assert old in t, "c anchor"
t = t.replace(old, old + "\tredwood_sw49410_init();\n", 1)
p.write_text(t, encoding="utf-8", errors="surrogateescape")
print("redwood_input.c: called")
