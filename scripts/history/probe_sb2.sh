#!/bin/bash
D=/root/sda-boot/rootx/lib/libredwood-sb.dylib
echo "=== 依赖库 ==="
strings -a "$D" | grep -iE '^/redwood|^/System/Library/(Frameworks|PrivateFrameworks)|\.dylib$' | sort -u | head -30
echo
echo "=== 是否引用 Metal / RedwoodMetal ==="
for s in RedwoodMetal libredwoodmetal MTLCreateSystemDefaultDevice MTLDevice MetalPluginName dlopen; do
  printf '%-34s %s\n' "$s" "$(grep -ac "$s" "$D")"
done
echo
echo "=== 出现 RedwoodMetal 的上下文片段 ==="
grep -ao '.\{0,50\}RedwoodMetal.\{0,50\}' "$D" | head -10
echo
echo "=== 入口函数名 ==="
strings -a "$D" | grep -iE '^redwood_|inject|constructor' | head -20
