#!/bin/bash
echo "=== work 目录 ==="
ls -la /root/dipper-xnu/work/ 2>/dev/null
echo
echo "=== hackios 树 git 状态 ==="
cd /root/dipper-xnu/work/hackios 2>/dev/null || exit 1
git status --short 2>/dev/null | head -30
echo "--- git log ---"
git log --oneline -5 2>/dev/null
echo
echo "=== psci_smp.c 的历史 ==="
git log --oneline -5 -- xnu/files/osfmk/arm64/psci_smp.c 2>/dev/null
echo
echo "=== 所有 psci_smp.c 副本 ==="
find /root -name 'psci_smp.c*' 2>/dev/null | head -20
echo
echo "=== 备份文件 ==="
ls -la /root/dipper-xnu/work/hackios/xnu/files/osfmk/arm64/ | grep -i psci
