#!/bin/bash
X=/root/dipper-xnu/work/hackios/xnu-src/xnu-8796.121.2
echo "=== arm_init.c 690-740 (GENERIC_PSCI_SMP 分支) ==="
sed -n '690,745p' $X/osfmk/arm/arm_init.c
echo
echo "=== model_dep.c 1150-1190 ==="
sed -n '1150,1195p' $X/osfmk/arm/model_dep.c
