#!/bin/bash
cd /root/sda-boot/rootx/lib || exit 1
echo "=== 每个库里是否引用 RedwoodMetal / MTLDevice / Metal 框架 ==="
for f in *.dylib RedwoodMetal.bundle/RedwoodMetal RedwoodAudio.driver/RedwoodAudio; do
  [ -f "$f" ] || continue
  rm=$(grep -ac 'RedwoodMetal' "$f" 2>/dev/null)
  mtl=$(grep -ac 'MTLCreateSystemDefaultDevice' "$f" 2>/dev/null)
  mtlfw=$(grep -ac 'Metal.framework' "$f" 2>/dev/null)
  old=$(grep -ac 'feature profile %lu, which' "$f" 2>/dev/null)
  prof=$(grep -ac 'feature profile' "$f" 2>/dev/null)
  if [ "$rm" != "0" ] || [ "$mtl" != "0" ] || [ "$mtlfw" != "0" ] || [ "$prof" != "0" ]; then
    printf '%-34s RedwoodMetal=%s MTLDevice=%s MetalFW=%s prof=%s oldfmt=%s\n' "$f" "$rm" "$mtl" "$mtlfw" "$prof" "$old"
  fi
done
echo
echo "=== bin 目录同样检查 ==="
cd /root/sda-boot/rootx/bin 2>/dev/null && for f in *; do
  [ -f "$f" ] || continue
  rm=$(grep -ac 'RedwoodMetal' "$f" 2>/dev/null)
  mtl=$(grep -ac 'MTLCreateSystemDefaultDevice' "$f" 2>/dev/null)
  prof=$(grep -ac 'feature profile' "$f" 2>/dev/null)
  if [ "$rm" != "0" ] || [ "$mtl" != "0" ] || [ "$prof" != "0" ]; then
    printf '%-24s RedwoodMetal=%s MTLDevice=%s prof=%s\n' "$f" "$rm" "$mtl" "$prof"
  fi
done
