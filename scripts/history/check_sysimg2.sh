#!/bin/bash
F=/root/hackios/userland/system.apfs
echo "=== System/Library/Extensions 下的条目 ==="
7z l "$F" 2>/dev/null | grep -F "System/Library/Extensions/" | head -20
echo "条数:"
7z l "$F" 2>/dev/null | grep -cF "System/Library/Extensions/"
echo
echo "=== 精确找 RedwoodMetal ==="
7z l "$F" 2>/dev/null | grep -F "RedwoodMetal" | head -5
echo "条数:"
7z l "$F" 2>/dev/null | grep -cF "RedwoodMetal"
echo
echo "=== System/Library 下前 20 条（确认路径存在）==="
7z l "$F" 2>/dev/null | grep -F "System/Library/" | head -12
