#!/bin/bash
echo "=== build 目录里的 patch 脚本 ==="
ls /root/dipper-xnu/work/hackios/build/*.py 2>/dev/null
echo
echo "=== loader 编译入口 ==="
grep -rn 'loader' /root/dipper-xnu/work/hackios/build/*.sh 2>/dev/null | head -20
echo
echo "=== 找 mkboot / buildloader 之类 ==="
ls /root/dipper-xnu/work/hackios/build/ 2>/dev/null | head -40
echo
echo "=== check: patch-loader 脚本列表 ==="
find /root/dipper-xnu/work/hackios -name 'patch-loader*' 2>/dev/null
