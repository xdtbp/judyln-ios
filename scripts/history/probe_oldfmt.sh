#!/bin/bash
echo "=== 在 /root 全盘搜索旧格式串（二进制）==="
timeout 600 grep -rl --binary-files=text 'feature profile %lu, which' /root 2>/dev/null | head -20
echo "=== 搜另一种可能：无字节数的描述串 ==="
timeout 600 grep -rl --binary-files=text "capability surface out of (metal_profile= to change it" /root 2>/dev/null | head -20
