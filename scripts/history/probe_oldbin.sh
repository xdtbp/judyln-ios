#!/bin/bash
cd /root/dipper-xnu/work/hackios || exit 1
echo "=== 当前源码是否有 RedwoodGPU client ==="
grep -n "RedwoodGPU client" userland/src/redwoodmetal.m | head
echo "=== 旧备份里是否有 ==="
for f in userland/src/redwoodmetal.m.before-profile-default userland/src/redwoodmetal.m.before-zero-guard userland/src/redwoodmetal.m.before-origin userland/src/redwoodmetal.m.before-blit; do
  printf '%-55s %s\n' "$(basename $f)" "$(grep -c 'RedwoodGPU client opened' $f)"
done
echo "=== 当前源码里设备 init 的开头日志 ==="
sed -n '1336,1400p' userland/src/redwoodmetal.m
