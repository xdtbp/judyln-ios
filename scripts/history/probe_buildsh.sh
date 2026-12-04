#!/bin/bash
B=/root/dipper-xnu/work/hackios/userland/build.sh
echo "=== build.sh 行数 ==="
wc -l "$B"
echo "=== 430-495 行（root 组装 + 安装）==="
sed -n '430,495p' "$B"
echo
echo "=== 全文中 metal / air 安装相关 ==="
grep -n 'libredwoodmetal\|libredwoodair\|RedwoodMetal\.bundle\|metal_plugin\|obj/metal' "$B"
echo
echo "=== rootx 现有 lib 列表 ==="
ls /root/sda-boot/rootx/lib/ 2>/dev/null
echo
echo "=== rootx 是否有 RedwoodMetal.bundle ==="
ls -la /root/sda-boot/rootx/lib/RedwoodMetal.bundle 2>/dev/null || echo "无"
