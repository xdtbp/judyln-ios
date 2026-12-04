#!/bin/bash
echo "=== 全树搜 begin_update -> ==="
grep -rln "begin_update ->" /root/dipper-xnu /root/hackios 2>/dev/null | head -10
echo
echo "=== 搜 no accelerated renderer ==="
grep -rln "no accelerated renderer" /root/dipper-xnu /root/hackios 2>/dev/null | head -10
