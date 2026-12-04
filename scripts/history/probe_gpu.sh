#!/bin/bash
K=/g/klog.txt
echo "=== Metal / GL 初始化 ==="
grep -a 'Failed to initialize Metal\|redwood-gl: an OpenGL\|redwood-gl: frame' "$K" | head -8
echo
echo "=== frame 统计 ==="
echo -n "frame 总数: "; grep -ac 'redwood-gl: frame' "$K"
echo "最后 5 帧:"; grep -a 'redwood-gl: frame' "$K" | tail -5
echo
echo "=== mi8gpu submission / cost ==="
echo -n "submission 次数: "; grep -ac 'mi8gpu: submission' "$K"
grep -a 'mi8gpu: cost' "$K" | tail -3
echo
echo "=== MESA 错误类型统计 ==="
grep -a 'MESA: error' "$K" | sed 's/.*error: //' | cut -d: -f1 | sort | uniq -c | sort -rn | head
echo
echo "=== 第一条 MESA 错误上下文 ==="
grep -an 'MESA: error' "$K" | head -3
echo
echo "=== submit failed / timeout ==="
grep -a 'submit failed\|ETIMEDOUT\|timeout\|timed out' "$K" | head -8
