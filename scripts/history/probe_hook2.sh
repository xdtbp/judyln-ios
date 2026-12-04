#!/bin/bash
SRC=/root/dipper-xnu/work/hackios/xnu-src/xnu-8796.121.2
cd "$SRC" || exit 1
echo "=== loader_return.c 中 loader_log 的定义与写入 ==="
grep -n "loader_log\|log_len\|log_ring\|log_head\|log_wrapped" osfmk/arm64/loader_return.c | head -40
echo
echo "=== 日志写入函数体 ==="
sed -n '/loader_log\[/,+6p' osfmk/arm64/loader_return.c | head -20
echo "---"
awk '/^loader_log\[|^static.*loader_log|loader_log_write|void$/{print NR": "$0}' osfmk/arm64/loader_return.c | head -20
