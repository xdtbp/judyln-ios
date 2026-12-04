#!/bin/bash
B=/root/dipper-xnu/work/hackios/userland/build.sh
echo "=== DYN / CC / SDK 定义 ==="
grep -nE '^DYN=|^CC=|^SDK=|^LDID=|DYN=' "$B" | head -10
echo
echo "=== 318-345（RedwoodMetal bundle binary）==="
sed -n '318,345p' "$B"
echo
echo "=== 产物核对 ==="
M=/root/dipper-xnu/work/hackios/xnu-deps/build/mesa/out
ls -la $M/air_run $M/libredwoodair.dylib $M/libOSMesa.8.dylib $M/built-from-air 2>&1
echo "--- install name ---"
install_name_tool -id 2>/dev/null; llvm-objdump --macho --dylibs-used $M/libredwoodair.dylib 2>/dev/null | head -3
echo "--- rwa 符号数 ---"
nm -gU $M/libredwoodair.dylib 2>/dev/null | grep -c ' _rwa_'
echo
echo "=== mesa-air.log 头部（是否重解压/重配）==="
head -20 /root/dipper-xnu/work/hackios/mesa-air.log
