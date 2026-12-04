#!/bin/bash
D=/root/sda-boot/rootx/lib/RedwoodMetal.bundle/RedwoodMetal
echo "=== 零值保护（strtoul 之后的 cbnz）==="
llvm-objdump --macho --disassemble --symbolize-operands "$D" 2>/dev/null | grep -B2 -A10 "strtoul" | head -20
echo
echo "=== 字符串 ==="
python3 - "$D" <<'PY'
import sys
d = open(sys.argv[1], 'rb').read()
for s in [b"bootargs %zu bytes", b"a zero here means the argument was cut"]:
    print(" ", s.decode(), d.count(s))
PY
