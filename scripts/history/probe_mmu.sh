#!/bin/bash
echo "=== 平台 MMU / 页表映射配置 ==="
grep -rn "PcdPteMemoryAreas\|InitMmu\|TranslationTable\|Mmu" /root/edk2/JudylnSd/pkg/JudylnSd.dsc 2>/dev/null | head -20
echo
echo "=== JudylnSd 里的 .dsc / .fdf ==="
ls /root/edk2/JudylnSd/pkg/ 2>/dev/null
echo
echo "=== 平台 dsc 里引用 ArmMmu / Pcd ==="
grep -rniE "mmu|pagetable|pte" /root/edk2/JudylnSd/pkg/*.dsc /root/edk2/JudylnSd/pkg/*.fdf 2>/dev/null | head -20
echo
echo "=== ArmPkg ArmMmuLib 默认配置 PCD ==="
grep -rn "PcdPteMemoryAreas" /root/edk2/ArmPkg/ArmPkg.dec /root/edk2/ArmPkg/Library/ArmMmuLib/*.c 2>/dev/null | head
echo
echo "=== 找 0xc600000 / 0xc440000 在平台代码里 ==="
grep -rn "0xc600000\|0xC600000\|0xc440000\|0xC440000" /root/edk2/JudylnSd /root/edk2/ArmPkg 2>/dev/null | head -20
