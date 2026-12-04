#!/bin/bash
B=/root/dipper-xnu/work/hackios/userland/build.sh
echo "=== build.sh 顶部参数默认值 ==="
grep -nE '^(METAL|AIR|GL|ADSP|RC|INJECT|REST|EXTRA)=' "$B" | head -30
echo
echo "=== 355-390 行（air 拷贝 + metal 产物拷贝）==="
sed -n '355,390p' "$B"
echo
echo "=== 805-825 行（RedwoodMetal bundle）==="
sed -n '805,825p' "$B"
echo
echo "=== 229-275 行（redwoodmetal 编译段）==="
sed -n '229,275p' "$B"
