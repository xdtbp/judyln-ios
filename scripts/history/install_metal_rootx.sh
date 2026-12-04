#!/bin/bash
set -e
U=/root/dipper-xnu/work/hackios/userland
R=/root/sda-boot/rootx
echo "=== 1) 拷入 rootx/lib ==="
cp $U/obj/libredwoodmetal.dylib $R/lib/
cp $U/obj/libredwoodair.dylib $R/lib/
echo "=== 2) 组装 RedwoodMetal.bundle ==="
mkdir -p $R/lib/RedwoodMetal.bundle
cp $U/obj/RedwoodMetal $R/lib/RedwoodMetal.bundle/
cp $U/src/metal_plugin.plist $R/lib/RedwoodMetal.bundle/Info.plist
echo "=== 3) air_run 放 /redwood/bin（自检程序）==="
mkdir -p $R/bin
cp $U/obj/air_run $R/bin/
chmod +x $R/bin/air_run
echo "=== 4) 核对 ==="
ls -la $R/lib/libredwoodmetal.dylib $R/lib/libredwoodair.dylib $R/lib/RedwoodMetal.bundle/ $R/bin/air_run
echo "--- bundle Info.plist ---"
cat $R/lib/RedwoodMetal.bundle/Info.plist
echo "--- install names ---"
llvm-objdump --macho --dylibs-used $R/lib/libredwoodmetal.dylib | head -2
llvm-objdump --macho --dylibs-used $R/lib/libredwoodair.dylib | head -2
echo "=== 5) rootx 体积 ==="
du -sh $R
