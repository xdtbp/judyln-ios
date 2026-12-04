#!/bin/bash
U=/root/dipper-xnu/work/hackios/userland
R=/root/sda-boot/rootx
echo "=== 谁调用 metal_props（rc/init/inject）==="
grep -rn "metal_props" "$U"/src "$U"/rc.* "$U"/*.sh 2>/dev/null | grep -v Binary | head -20
echo
echo "=== rootx/bin 是否有 metal_props ==="
ls -la "$R/bin/metal_props" 2>/dev/null || echo "缺 metal_props"
echo
echo "=== rootx/bin 全部 ==="
ls "$R/bin" 2>/dev/null
echo
echo "=== rc 启动脚本里 metal 相关 ==="
grep -rln "metal" "$R" 2>/dev/null | head -10
echo
echo "=== libredwoodmetal 的类符号 ==="
llvm-nm --defined-only "$R/lib/libredwoodmetal.dylib" 2>/dev/null | grep -iE "OBJC_CLASS.*RedwoodMetal|RedwoodMetalDevice" | head -5
echo
echo "=== RedwoodMetal bundle 的类符号 ==="
llvm-nm --defined-only "$R/lib/RedwoodMetal.bundle/RedwoodMetal" 2>/dev/null | grep -iE "OBJC_CLASS.*RedwoodMetal|RedwoodMetalDevice" | head -5
echo
echo "=== air_run 依赖 ==="
llvm-objdump --macho --dylibs-used "$R/bin/air_run" 2>/dev/null | head -6
