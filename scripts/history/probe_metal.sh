#!/bin/bash
echo "=== redwoodmetal.m 行数 ==="
wc -l /root/dipper-xnu/work/hackios/userland/src/redwoodmetal.m
echo "=== redwoodmetal.m 头部 70 行 ==="
sed -n '1,70p' /root/dipper-xnu/work/hackios/userland/src/redwoodmetal.m
echo
echo "=== build.sh 里 metal 相关 ==="
grep -nE "metal|METAL|redwoodmetal|metal_" /root/dipper-xnu/work/hackios/userland/build.sh | head -40
echo
echo "=== 各 metal 源文件行数 ==="
wc -l /root/dipper-xnu/work/hackios/userland/src/metal_caps.m /root/dipper-xnu/work/hackios/userland/src/metal_dev.m /root/dipper-xnu/work/hackios/userland/src/metal_stubdev.m /root/dipper-xnu/work/hackios/userland/src/metal_test.m /root/dipper-xnu/work/hackios/userland/src/metal_props.c 2>/dev/null
