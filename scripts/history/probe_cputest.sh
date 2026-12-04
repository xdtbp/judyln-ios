#!/bin/bash
echo "=== 找 cpu_test 源码 ==="
find /root/dipper-xnu /root/hackios -name 'cpu_test.c' 2>/dev/null | head
echo
echo "=== 内容（关键测量部分）==="
F=$(find /root/dipper-xnu /root/hackios -name 'cpu_test.c' 2>/dev/null | head -1)
echo "文件: $F"
grep -n "processors at work\|were given\|took\|thread" "$F" 2>/dev/null | head -20
