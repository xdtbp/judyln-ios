#!/bin/bash
R=/root/sda-boot/rootx
echo "=== 两个二进制的 inode / 链接数 / 大小 / sha ==="
ls -li "$R/lib/libredwoodmetal.dylib" "$R/lib/RedwoodMetal.bundle/RedwoodMetal"
sha256sum "$R/lib/libredwoodmetal.dylib" "$R/lib/RedwoodMetal.bundle/RedwoodMetal"
echo
echo "=== 两者是否都含新串 ==="
for f in "$R/lib/libredwoodmetal.dylib" "$R/lib/RedwoodMetal.bundle/RedwoodMetal"; do
  echo "--- $f ---"
  python3 - "$f" <<'PY'
import sys
d=open(sys.argv[1],'rb').read()
for s in [b"metal_profile stays at the default", b"RedwoodMetalDevice", b"feature profile"]:
    print("  ", s.decode(), d.count(s))
PY
done
echo
echo "=== 从 U 盘 payload 的 ramdisk 里抽这两份（当前实际会挂载的）==="
cd /mnt/c/Users/user/WorkBuddy/2026-10-30-21-03-58/judyln-port/out
7z e -so ramdisk-check.apfs lib/RedwoodMetal.bundle/RedwoodMetal 2>/dev/null | python3 -c "
import sys
d=sys.stdin.buffer.read(); print('bundle binary', len(d)); print(' new string:', d.count(b'metal_profile stays at the default'))
"
