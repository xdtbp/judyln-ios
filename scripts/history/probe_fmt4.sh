#!/bin/bash
cd /root/dipper-xnu/work/hackios || exit 1
E=userland/src/eagl.c
echo "==================== eagl.c 行数 ===================="
wc -l $E

echo
echo "==================== surface_shared ===================="
sed -n '/^surface_shared(/,/^}/p' $E

echo
echo "==================== surface_mirrored ===================="
sed -n '/^surface_mirrored(/,/^}/p' $E

echo
echo "==================== my_attachImage ===================="
sed -n '/^my_attachImage(/,/^}/p' $E
