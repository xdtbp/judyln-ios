#!/bin/bash
set -e
cd /root/dipper-xnu/work/hackios/userland
source ../xnu-env.sh
export THEOS=/root/dipper-xnu/local/theos
mkdir -p obj
echo "=== 1) libredwoodmetal.dylib ==="
xnu-clang -arch arm64 -isysroot $THEOS/sdks/iPhoneOS16.5.sdk -O1 \
  -dynamiclib -install_name /redwood/lib/libredwoodmetal.dylib \
  -framework Foundation -framework IOKit -framework Metal -lobjc \
  -o obj/libredwoodmetal.dylib src/redwoodmetal.m src/redwooddrawable.m
ls -la obj/libredwoodmetal.dylib
echo "=== 2) RedwoodMetal bundle binary ==="
xnu-clang -arch arm64 -isysroot $THEOS/sdks/iPhoneOS16.5.sdk -O1 \
  -bundle -framework Foundation -framework IOKit -framework Metal -lobjc \
  -o obj/RedwoodMetal src/redwoodmetal.m src/redwooddrawable.m
ls -la obj/RedwoodMetal
echo "=== 3) 拷贝 air 产物到 obj ==="
M=../xnu-deps/build/mesa/out
cp $M/libredwoodair.dylib obj/
[ -f $M/air_run ] && cp $M/air_run obj/
ls -la obj/libredwoodair.dylib obj/air_run
echo "=== 4) 依赖与符号核对 ==="
llvm-objdump --macho --dylibs-used obj/libredwoodmetal.dylib | head -8
echo "--- rwa_ 引用（driver 侧）---"
llvm-nm -u obj/libredwoodmetal.dylib 2>/dev/null | grep -c rwa_ || true
echo "--- rwa_ 定义（air 侧）---"
llvm-nm --defined-only $M/libredwoodair.dylib 2>/dev/null | grep -c ' _rwa_' || true
