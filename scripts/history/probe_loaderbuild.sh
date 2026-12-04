#!/bin/bash
cd /root/dipper-xnu/work/hackios || exit 1
echo "=== xnuloader 目录 ==="
ls -la xnuloader/ | head -20
echo
echo "=== loader 编译脚本 ==="
cat xnuloader/build.sh 2>/dev/null | head -40
echo "--- Makefile ---"
head -40 xnuloader/Makefile 2>/dev/null
echo
echo "=== out 里的 loader.efi ==="
ls -la /mnt/c/Users/user/WorkBuddy/2026-10-30-21-03-58/judyln-port/out/loader*.efi 2>/dev/null
ls -la /root/dipper-xnu/work/hackios/out/*.efi 2>/dev/null | head
