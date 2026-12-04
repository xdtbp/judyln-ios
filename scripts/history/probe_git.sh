#!/bin/bash
F=/root/dipper-xnu/work/hackios/xnu-src/xnu-8796.121.2/iokit/Kernel/MiniIOMobileFramebuffer.cpp
echo "=== git 状态 ==="
cd /root/dipper-xnu/work/hackios/xnu-src/xnu-8796.121.2 2>/dev/null && git status --short 2>/dev/null | head -20
echo "=== git diff 统计（本文件）==="
git diff --stat "$F" 2>/dev/null
echo "=== 是否有 git ==="
git rev-parse --is-inside-work-tree 2>&1 | head -1
