#!/bin/bash
D=/mnt/d/DL/refs/hackios-web-main/hackios-web-main/content
echo "==================== 1. 文档里提到 fps / 每帧耗时的地方 ===================="
grep -rn "fps\|frame time\|每帧\|22 fps\|60 fps" $D/docs/*.md $D/docs/**/*.md 2>/dev/null | head -40

echo
echo "==================== 2. EXP-017x/018x 性能实验条目 ===================="
grep -rn "EXP-01[6-9][0-9]" $D/docs/*.md 2>/dev/null | head -30

echo
echo "==================== 3. 文档列表 ===================="
find $D/docs -name "*.md" | sort
