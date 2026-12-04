#!/bin/bash
B=/root/dipper-xnu/work/hackios/userland/build.sh
echo "=== metal 编译块的门控（200-245 行，找 if/开关）==="
sed -n '200,245p' "$B"
echo
echo "=== mk-mesa.sh 里的 AIR 开关 ==="
grep -nE "AIR|air|libredwoodair|air_run" /root/dipper-xnu/work/hackios/tools/mk-mesa.sh 2>/dev/null | head -30
echo
echo "=== 我们编的 Mesa 是否产出 libredwoodair.dylib / air_run ==="
ls -la /root/dipper-xnu/work/hackios/xnu-deps/build/mesa/out/libredwoodair.dylib /root/dipper-xnu/work/hackios/xnu-deps/build/mesa/out/air_run 2>&1 | head
find /root/dipper-xnu/work/hackios/xnu-deps/build/mesa -name "libredwoodair.dylib" -o -name "air_run" 2>/dev/null | head
