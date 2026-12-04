#!/bin/bash
echo "=== edk2-sdm845 里 charger/smb2/USBIN 相关 ==="
grep -rli 'usbin\|smb2\|charger' /root/edk2-sdm845/Silicon/Qualcomm/QcomPkg/Include 2>/dev/null | head -20
echo
echo "=== PMIC 相关头文件 ==="
ls /root/edk2-sdm845/Silicon/Qualcomm/QcomPkg/Include/ 2>/dev/null | head -40
echo
echo "=== 找 PMIC protocol ==="
ls /root/edk2-sdm845/Silicon/Qualcomm/QcomPkg/Include/Protocol/ 2>/dev/null | head -60
