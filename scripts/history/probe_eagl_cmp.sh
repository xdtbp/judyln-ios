#!/bin/bash
cd /root/dipper-xnu/work/hackios || exit 1
echo "=== 我们的 eagl.c 是否有参考补丁的诊断 ==="
for s in dmg_any dmg_full slot_us drm_calls share_surfaces glcopy GL_LINEAR; do
  printf '%-14s %s\n' "$s" "$(grep -c "$s" userland/src/eagl.c)"
done
echo "=== 行数 ==="
wc -l userland/src/eagl.c
