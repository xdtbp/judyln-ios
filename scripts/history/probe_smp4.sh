#!/bin/bash
X=/root/dipper-xnu/work/hackios/xnu-src/xnu-8796.121.2
echo "=== PE_cpu_start 定义 ==="
grep -rn "PE_cpu_start" $X 2>/dev/null | grep -v "\.h:" | head -10
echo
echo "=== processor_start 调用者 ==="
grep -rn "processor_start(" $X/osfmk 2>/dev/null | grep -v "^.*processor.c:10" | head -15
echo
echo "=== machine_startup / 启动处理器的循环 ==="
grep -rn "action_queue\|ml_start_cpu\|start_cpu(" $X/osfmk/arm64/*.c $X/osfmk/arm64/*.cpp 2>/dev/null | head -15
