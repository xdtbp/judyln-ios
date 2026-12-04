#!/bin/bash
X=/root/dipper-xnu/work/hackios/xnu-src/xnu-8796.121.2
echo "=== ml_parse_cpu_topology 位置 ==="
grep -rn "ml_parse_cpu_topology" $X/osfmk/arm/*.c $X/osfmk/arm64/*.c 2>/dev/null | head
echo
echo "=== 实现（找 reg / device_type / enable-method 解析）==="
F=$(grep -rln "ml_parse_cpu_topology" $X/osfmk/arm/*.c $X/osfmk/arm64/*.c 2>/dev/null | head -1)
echo "文件: $F"
grep -n "reg\|device_type\|enable-method\|phys_id\|cpu_id\|cpu\b" "$F" 2>/dev/null | head -40
