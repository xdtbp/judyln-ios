#!/bin/bash
cd /root/sda-boot/rootx/lib || exit 1
for f in libredwood-sb.dylib libredwoodmetal.dylib RedwoodMetal.bundle/RedwoodMetal libredwood.dylib libredwood-gl.dylib libredwood-tweaks.dylib; do
  size=$(stat -c%s "$f" 2>/dev/null)
  new=$(grep -ac 'bootargs %zu bytes' "$f" 2>/dev/null)
  old=$(grep -ac 'feature profile %lu, which' "$f" 2>/dev/null)
  org=$(grep -ac 'plugin image' "$f" 2>/dev/null)
  printf '%-34s %8s  new=%s old=%s origin=%s\n' "$f" "$size" "$new" "$old" "$org"
done
echo "--- 各文件里的 feature profile 片段 ---"
for f in libredwood-sb.dylib libredwoodmetal.dylib RedwoodMetal.bundle/RedwoodMetal; do
  echo "== $f"
  grep -ao 'feature profile.\{0,40\}' "$f" 2>/dev/null | head -3
done
