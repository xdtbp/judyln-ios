#!/bin/bash
F=/root/dipper-xnu/work/hackios/xnu-src/xnu-8796.121.2/bsd/dev/mi8_adreno.c
echo "=== 5020-5080 启动门控 ==="
sed -n '5020,5080p' "$F"
echo
echo "=== 1140-1155 区域表 ==="
sed -n '1140,1155p' "$F"
echo
echo "=== 1218-1278 SQE 加载 ==="
sed -n '1218,1278p' "$F"
echo
echo "=== 2204-2226 DCVS ==="
sed -n '2204,2226p' "$F"
