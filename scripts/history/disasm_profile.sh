#!/bin/bash
F=/root/sda-boot/rootx/lib/RedwoodMetal.bundle/RedwoodMetal
echo "=== 符号地址 ==="
llvm-nm --defined-only "$F" 2>/dev/null | grep -i "featureProfile" | head
echo
echo "=== 反汇编 featureProfile 开头 60 行 ==="
llvm-objdump --macho --disassemble --symbolize-operands "$F" 2>/dev/null | grep -A60 "featureProfile" | head -65
